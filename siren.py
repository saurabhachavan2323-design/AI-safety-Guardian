"""Continuous alarm sounds played by the monitoring-room PC (no external hardware needed).

While a problem is on a camera the matching sound repeats without a gap, and stops a few seconds after
the problem is gone:
    missing PPE      -> warning beep               (2200 Hz)
    dangerous zone   -> factory warning buzzer     (1500 Hz, 30 Hz chop)
    restricted zone  -> evacuation alarm whoop     (800 -> 2600 Hz sweep)
    fire / alarm     -> red alert alarm            (1800 / 2600 Hz two-tone)
If several are active the most serious one sounds: fire > restricted > danger > ppe.

* An open dashboard with sound switched on plays the alarm itself and the server stays quiet.
* SERVER_SIREN=1 lets the server play it on the PC speakers when no dashboard is listening.
* Optional external hooks (SIREN_ON_URL / SIREN_WEBHOOK_URL) are still supported.
Test on the plant PC:   python siren.py fire     (also: danger, restricted, ppe)
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import wave

import numpy as np

RATE = 22050
_SEV = {"low": 1, "medium": 2, "high": 3, "critical": 4}
# length in seconds of one seamless loop segment of each sound
KINDS = {"fire": 1.2, "fall": 0.96, "restricted": 2.2, "danger": 1.4, "ppe": 1.2}
PRIORITY = ["fire", "fall", "restricted", "danger", "ppe"]
_RULE_KIND = {
    "FIRE_EMERGENCY": "fire",
    "WORKER_FALL": "fall",
    "RESTRICTED_ZONE": "restricted",
    "DANGEROUS_ZONE": "danger",
}
HOLD_SECONDS = 3.5
LISTENER_SECONDS = 8.0


def _f(name, default):
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def kind_for(rule):
    rule = (rule or "").upper()
    if rule.startswith("CAMERA_"):
        return None
    return _RULE_KIND.get(rule, "ppe")


def _osc(freq, shape):
    phase = np.cumsum(np.broadcast_to(freq, freq.shape)) / RATE
    frac = phase % 1.0
    if shape == "saw":
        return 2 * frac - 1
    if shape == "square":
        return np.where(frac < 0.5, 1.0, -1.0)
    if shape == "tri":
        return 4 * np.abs(frac - 0.5) - 1
    return np.sin(2 * np.pi * phase)


def synth(kind, seconds=None, volume=1.0):
    """Return WAV bytes (16-bit mono) for one loop segment of an alarm kind."""
    seconds = seconds or KINDS[kind]
    n = int(RATE * seconds)
    t = np.arange(n) / RATE
    if kind == "ppe":  # warning beep: 2200 Hz, 0.18 s on every 0.30 s
        p = t % 0.30
        sig, env = _osc(np.full(n, 2200.0), "square"), (p < 0.18).astype(float)
    elif kind == "fall":  # fast intermittent siren: 2800 Hz rapid pulses, 0.10 s on every 0.16 s
        p = t % 0.16
        sig, env = _osc(np.full(n, 2800.0), "square"), (p < 0.10).astype(float)
    elif kind == "danger":  # high-frequency wailing siren: 1400 -> 3000 -> 1400 Hz continuous sweep
        half = seconds / 2.0
        wail = np.where(t < half, 1400.0 + 1600.0 * (t / half), 3000.0 - 1600.0 * ((t - half) / half))
        sig, env = _osc(wail, "saw"), np.ones(n)
    elif kind == "restricted":  # evacuation whoop: rising sweep 800 -> 2600 Hz over 0.9 s, every 1.1 s
        p = t % 1.1
        sweep = 800.0 + (2600.0 - 800.0) * np.clip(p / 0.9, 0, 1)
        sig, env = _osc(sweep, "saw"), (p < 0.9).astype(float)
    else:  # fire / alarm: red alert, 1800 and 2600 Hz alternating every 0.2 s, no gaps
        sig, env = _osc(np.where((t % 0.4) < 0.2, 1800.0, 2600.0), "square"), np.ones(n)
    pad = np.pad(env, 55, mode="wrap")
    env = np.convolve(pad, np.ones(110) / 110, mode="same")[55:-55]  # 5 ms fades, seamless when looped
    pcm = np.clip(sig * env * 0.95 * max(0.05, min(1.0, volume)), -1, 1)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((pcm * 32767).astype("<i2").tobytes())
    return buf.getvalue()


def _play_wav(data):
    if sys.platform.startswith("win"):
        import winsound
        winsound.PlaySound(data, winsound.SND_MEMORY)
        return
    for cmd in (["paplay"], ["aplay", "-q"], ["afplay"]):
        if shutil.which(cmd[0]):
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
                f.write(data)
            try:
                subprocess.run(cmd + [f.name], timeout=30, check=False)
            finally:
                os.unlink(f.name)
            return
    print("Server siren: no audio player found (install pulseaudio-utils or alsa-utils).")


# ------------------------------------------------------------------ live alarm state
_state_lock = threading.RLock()
_active = {}      # (org_id, kind) -> monotonic expiry
_listeners = {}   # org_id or "all" -> monotonic time of last dashboard poll with working sound
_runner = None
_cache = {}


def sustain(org_id, rule, hold=HOLD_SECONDS):
    """A violation of this rule is happening now: keep its alarm sounding for `hold` more seconds."""
    kind = kind_for(rule)
    if kind is None:
        return None
    with _state_lock:
        _active[(org_id, kind)] = time.monotonic() + hold
    _ensure_runner()
    return kind


def _prune(now):
    for key in [k for k, exp in _active.items() if exp <= now]:
        del _active[key]


def active_kind(org_scope=None):
    """Most serious alarm currently active. org_scope=None means every organisation."""
    now = time.monotonic()
    with _state_lock:
        _prune(now)
        kinds = {k for (o, k) in _active if org_scope is None or o == org_scope}
    for k in PRIORITY:
        if k in kinds:
            return k
    return None


def note_listener(org_scope=None):
    """A dashboard with working sound polled just now: it plays the alarm, so the server stays quiet."""
    with _state_lock:
        _listeners["all" if org_scope is None else org_scope] = time.monotonic()


def _covered(org_id):
    if os.environ.get("SERVER_SIREN_ALWAYS", "0") == "1":
        return False
    now = time.monotonic()
    with _state_lock:
        return any(now - _listeners.get(k, 0.0) < LISTENER_SECONDS for k in ("all", org_id))


def _server_kind():
    now = time.monotonic()
    with _state_lock:
        _prune(now)
        kinds = {k for (o, k) in _active if not _covered(o)}
    for k in PRIORITY:
        if k in kinds:
            return k
    return None


def _segment(kind):
    vol = _f("SERVER_SIREN_VOLUME", 1.0)
    key = (kind, vol)
    if key not in _cache:
        _cache[key] = synth(kind, volume=vol)
    return _cache[key]


def _run():
    global _runner
    idle_since = None
    while True:
        kind = _server_kind()
        if kind is None:
            idle_since = idle_since or time.monotonic()
            if time.monotonic() - idle_since > 2.0:
                with _state_lock:
                    if not _active:
                        _runner = None
                        return
                    idle_since = None
            time.sleep(0.25)
            continue
        idle_since = None
        try:
            _play_wav(_segment(kind))
        except Exception as exc:
            print("Server siren failed:", type(exc).__name__, exc)
            time.sleep(1.0)


def _ensure_runner():
    global _runner
    if os.environ.get("SERVER_SIREN", "0") != "1":
        return
    with _state_lock:
        if _runner is not None and _runner.is_alive():
            return
        _runner = threading.Thread(target=_run, daemon=True)
        _runner.start()


def _http(url, payload=None):
    try:
        if payload is None:
            urllib.request.urlopen(url, timeout=5).read(1024)
        else:
            req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=5).read(1024)
    except Exception as exc:
        print("External siren call failed:", type(exc).__name__)


def trigger(notice):
    """One-shot hooks for an external siren/relay, called for every new incident."""
    kind = kind_for(notice.get("rule"))
    if kind is None:
        return
    min_sev = _SEV.get(os.environ.get("SERVER_SIREN_MIN_SEVERITY", "high").lower(), 3)
    if kind != "fire" and _SEV.get(notice.get("severity"), 0) < min_sev:
        return
    on_url = os.environ.get("SIREN_ON_URL", "").strip()
    if on_url.lower().startswith(("http://", "https://")):
        threading.Thread(target=_http, args=(on_url,), daemon=True).start()
    hook = os.environ.get("SIREN_WEBHOOK_URL", "").strip()
    if hook.lower().startswith(("http://", "https://")):
        body = {"kind": kind, "duration_seconds": HOLD_SECONDS, **{k: notice.get(k) for k in ("rule", "severity", "camera", "zone", "title")}}
        threading.Thread(target=_http, args=(hook, body), daemon=True).start()


if __name__ == "__main__":
    k = sys.argv[1] if len(sys.argv) > 1 else "fire"
    if k not in KINDS:
        sys.exit(f"Choose one of: {', '.join(KINDS)}")
    print(f"Playing '{k}' (3 repeats) ...")
    for _ in range(3):
        _play_wav(synth(k, volume=_f("SERVER_SIREN_VOLUME", 1.0)))