import io, sys, wave
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np
import pytest
import siren


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.delenv("SERVER_SIREN", raising=False)
    monkeypatch.delenv("SERVER_SIREN_ALWAYS", raising=False)
    siren._active.clear(); siren._listeners.clear()


def pcm(kind, vol=1.0):
    w = wave.open(io.BytesIO(siren.synth(kind, volume=vol)))
    return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2"), w


@pytest.mark.parametrize("kind", list(siren.KINDS))
def test_synth_valid_and_loud(kind):
    p, w = pcm(kind)
    assert w.getframerate() == siren.RATE and w.getsampwidth() == 2
    assert abs(w.getnframes() / siren.RATE - siren.KINDS[kind]) < 0.01
    assert p.max() > 25000


def dominant_hz(kind, start, length=0.1):
    p, _ = pcm(kind)
    seg = p[int(start * siren.RATE):int((start + length) * siren.RATE)].astype(float)
    spec = np.abs(np.fft.rfft(seg * np.hanning(len(seg))))
    return np.fft.rfftfreq(len(seg), 1 / siren.RATE)[spec.argmax()]


def test_pitches_are_high():
    assert 2000 < dominant_hz("ppe", 0.03, 0.1) < 2400          # warning beep ~2200
    assert 1300 < dominant_hz("danger", 0.05, 0.1) < 1700       # buzzer ~1500
    assert dominant_hz("fire", 0.02, 0.15) > 1500               # red alert 1800/2600


def test_volume_scales():
    assert pcm("fire", 0.25)[0].max() < 9000


def test_mapping():
    assert siren.kind_for("FIRE_EMERGENCY") == "fire"
    assert siren.kind_for("DANGEROUS_ZONE") == "danger"
    assert siren.kind_for("RESTRICTED_ZONE") == "restricted"
    assert siren.kind_for("NO_HELMET") == "ppe"
    assert siren.kind_for("CAMERA_OFFLINE") is None


def test_sustain_priority_and_expiry():
    siren.sustain(1, "NO_HELMET"); assert siren.active_kind(1) == "ppe"
    siren.sustain(1, "DANGEROUS_ZONE"); assert siren.active_kind(1) == "danger"
    siren.sustain(1, "RESTRICTED_ZONE"); assert siren.active_kind(1) == "restricted"
    siren.sustain(1, "FIRE_EMERGENCY"); assert siren.active_kind(1) == "fire"
    assert siren.active_kind(2) is None and siren.active_kind(None) == "fire"
    for k in list(siren._active): siren._active[k] = 0
    assert siren.active_kind(1) is None


def test_listener_coverage():
    siren.sustain(1, "FIRE_EMERGENCY")
    assert siren._server_kind() == "fire"
    siren.note_listener(1); assert siren._server_kind() is None
    siren._listeners.clear(); siren.note_listener(None); assert siren._server_kind() is None
    siren._listeners.clear(); siren.note_listener(2); assert siren._server_kind() == "fire"


def test_always_overrides_listener(monkeypatch):
    siren.sustain(1, "NO_HELMET"); siren.note_listener(1)
    monkeypatch.setenv("SERVER_SIREN_ALWAYS", "1")
    assert siren._server_kind() == "ppe"


def test_hooks_respect_severity(monkeypatch):
    calls = []
    monkeypatch.setenv("SIREN_ON_URL", "http://x/on")
    monkeypatch.setattr(siren.threading, "Thread", lambda target, args, daemon: type("T", (), {"start": lambda s: calls.append(args)})())
    siren.trigger({"rule": "NO_HELMET", "severity": "low"}); assert calls == []
    siren.trigger({"rule": "NO_HELMET", "severity": "high"}); siren.trigger({"rule": "FIRE_EMERGENCY", "severity": "low"})
    assert len(calls) == 2