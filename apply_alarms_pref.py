"""Alarm sounds + saved settings + full-page print (run once from the folder that contains app.py):

    python apply_alarms_prefs.py

  * Continuous alarms while a problem is on screen (stop by themselves when it is gone):
      missing PPE      -> warning beep
      dangerous zone   -> factory warning buzzer
      restricted zone  -> evacuation alarm whoop
      fire / emergency -> red alert alarm        (highest priority wins)
    All pitches are raised and louder; set ALARM_VOLUME in static/app.js to tune.
  * Your display settings are remembered in the browser (page, wall columns, started cameras,
    selected cameras, sound on/off, lens) even if the website is closed and reopened.
  * Samsung / phone-link camera is hidden from the camera list and is never picked by default.
  * Print Report prints the whole page instead of one cut-off sheet.
Backups: *.before-alarms-prefs.  Nothing is written unless every required edit can be applied.
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APPJS, CSSF = ROOT / "static/app.js", ROOT / "static/style.css"
MARK = "/* alarms + prefs v5 */"
warnings = []


def once(t, old, new, label):
    n = t.count(old)
    if n != 1:
        sys.exit(f"Could not patch ({label}): expected 1 match, found {n}. Nothing was changed.")
    return t.replace(old, new, 1)


def soft(t, old, new, label):
    if t.count(old) != 1:
        warnings.append(label)
        return t
    return t.replace(old, new, 1)


PREFS_JS = MARK + r'''
  const PREFS_KEY = "sg_prefs_v1";
  function loadPrefs() {
    try { return JSON.parse(localStorage.getItem(PREFS_KEY) || "{}") || {}; } catch (e) { return {}; }
  }
  function savePref(key, value) {
    try { const p = loadPrefs(); p[key] = value; localStorage.setItem(PREFS_KEY, JSON.stringify(p)); } catch (e) {}
  }

  /* Hide Samsung / phone-link cameras: never choose one when nothing is specified */
  (function hideSamsungCamera() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) return;
    const orig = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    navigator.mediaDevices.getUserMedia = async (constraints) => {
      try {
        if (constraints && constraints.video && !(constraints.video.deviceId)) {
          const cams = (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === "videoinput");
          const good = cams.filter((d) => !/samsung/i.test(d.label || ""));
          if (good.length && good.length < cams.length) {
            const v = typeof constraints.video === "object" ? { ...constraints.video } : {};
            delete v.facingMode;
            v.deviceId = { exact: good[0].deviceId };
            constraints = { ...constraints, video: v };
          }
        }
      } catch (e) {}
      return orig(constraints);
    };
  })();

  '''

ALARM_JS = MARK + r'''
  /* ---------- Continuous alarm engine ---------- */
  const ALARM_VOLUME = 0.6;       /* 0.1 (quiet) .. 1.0 (maximum) */
  const ALARM_HOLD_MS = 2200;     /* keeps sounding this long after the last violation frame */
  const alarmSeen = { ppe: 0, danger: 0, restricted: 0, red: 0 };
  const alarmEng = { type: null, bus: null, next: 0, timer: null };

  function alarmOsc(a, bus, wave, f0, f1, t0, dur, vol) {
    const o = a.createOscillator(), g = a.createGain();
    o.type = wave;
    o.frequency.setValueAtTime(f0, t0);
    if (f1) o.frequency.exponentialRampToValueAtTime(f1, t0 + dur);
    g.gain.setValueAtTime(0.0001, t0);
    g.gain.linearRampToValueAtTime(vol, t0 + 0.012);
    g.gain.setValueAtTime(vol, Math.max(t0 + 0.013, t0 + dur - 0.02));
    g.gain.linearRampToValueAtTime(0.0001, t0 + dur);
    o.connect(g);
    g.connect(bus);
    o.start(t0);
    o.stop(t0 + dur + 0.03);
  }

  /* schedules one cycle starting at t and returns its length in seconds */
  function alarmCycle(type, a, bus, t) {
    if (type === "ppe") {                       /* warning beep: two sharp beeps */
      alarmOsc(a, bus, "square", 2400, 0, t, 0.12, 0.45);
      alarmOsc(a, bus, "square", 2400, 0, t + 0.2, 0.12, 0.45);
      return 0.7;
    }
    if (type === "danger") {                    /* factory warning buzzer: two close tones = rough buzz */
      alarmOsc(a, bus, "square", 900, 0, t, 0.55, 0.4);
      alarmOsc(a, bus, "square", 960, 0, t, 0.55, 0.4);
      return 0.78;
    }
    if (type === "restricted") {                /* evacuation alarm whoop: rising sweep */
      alarmOsc(a, bus, "sawtooth", 700, 2400, t, 0.9, 0.5);
      return 1.05;
    }
    for (let i = 0; i < 6; i++) {               /* red alert: fast high/low two-tone */
      alarmOsc(a, bus, "square", i % 2 ? 1500 : 2600, 0, t + i * 0.12, 0.115, 0.6);
    }
    return 0.76;
  }

  function alarmActiveType() {
    const now = Date.now();
    for (const t of ["red", "restricted", "danger", "ppe"]) if (now - alarmSeen[t] < ALARM_HOLD_MS) return t;
    return null;
  }

  function alarmStopBus() {
    const bus = alarmEng.bus;
    alarmEng.bus = null;
    alarmEng.type = null;
    if (bus && audioCtx) {
      bus.gain.cancelScheduledValues(audioCtx.currentTime);
      bus.gain.setTargetAtTime(0, audioCtx.currentTime, 0.015);
      setTimeout(() => { try { bus.disconnect(); } catch (e) {} }, 250);
    }
  }

  function alarmTick() {
    const want = soundOn ? alarmActiveType() : null;
    if (want !== alarmEng.type) {
      alarmStopBus();
      if (want) {
        const a = ensureAudioCtx();
        if (!alarmEng.master) {
          const comp = a.createDynamicsCompressor(), g = a.createGain();
          g.gain.value = ALARM_VOLUME;
          g.connect(comp);
          comp.connect(a.destination);
          alarmEng.master = g;
        }
        alarmEng.master.gain.value = ALARM_VOLUME;
        alarmEng.bus = a.createGain();
        alarmEng.bus.connect(alarmEng.master);
        alarmEng.type = want;
        alarmEng.next = a.currentTime + 0.02;
      }
    }
    if (!alarmEng.type) {
      clearInterval(alarmEng.timer);
      alarmEng.timer = null;
      return;
    }
    while (alarmEng.next < audioCtx.currentTime + 0.6) {
      alarmEng.next += alarmCycle(alarmEng.type, audioCtx, alarmEng.bus, alarmEng.next);
    }
  }

  function alarmKick() {
    if (!alarmEng.timer) alarmEng.timer = setInterval(alarmTick, 150);
    alarmTick();
  }
  function alarmSilence() {
    for (const k of Object.keys(alarmSeen)) alarmSeen[k] = 0;
    alarmTick();
  }
  function alarmStop() { alarmSilence(); }
  function alarmPreview() {
    alarmSeen.ppe = Date.now() - (ALARM_HOLD_MS - 1200);
    alarmKick();
  }

  function playViolationAudio(violations) {
    if (!soundOn || !violations || !violations.length) return;
    const now = Date.now();
    for (const v of violations) {
      const rule = String(v.rule || "").toUpperCase();
      let type = "ppe";
      if (rule.includes("FIRE") || rule.includes("EMERGENCY") || rule.includes("ALARM")) type = "red";
      else if (rule.includes("RESTRICTED")) type = "restricted";
      else if (rule.includes("DANGEROUS")) type = "danger";
      alarmSeen[type] = now;
    }
    alarmKick();
  }
  function _legacyPlayViolationAudio(violations) {'''

INIT_JS = '''setInterval(health, 8000);
  /* restore saved settings */
  (function restoreSettings() {
    const p = loadPrefs();
    if (p.wallCols) { const b = document.querySelector('[data-wall-cols="' + p.wallCols + '"]'); if (b) b.click(); }
    if (typeof wallCamOn !== "undefined") (p.camsOn || []).forEach((id) => wallCamOn.add(Number(id)));
    if ($("liveCamSelect")) $("liveCamSelect").addEventListener("change", () => savePref("liveCam", $("liveCamSelect").value));
    if ($("zoneCamSelect")) $("zoneCamSelect").addEventListener("change", () => savePref("zoneCam", $("zoneCamSelect").value));
  })();
  (async function restoreView() {
    for (let i = 0; i < 40 && !activeUser; i++) await new Promise((r) => setTimeout(r, 150));
    const v = loadPrefs().view;
    if (activeUser && v && names[v] && v !== "overview") show(v);
  })();'''

SOUND_INIT = '''btnRec.addEventListener("click", toggleRecording);
  btnSound.textContent = "Sound alerts: " + (soundOn ? "On" : "Off");
  btnSound.classList.toggle("primary", soundOn);
  if (btnFacing) btnFacing.textContent = "Lens: " + (facingMode === "environment" ? "Rear" : "Front");'''

CSS_ADD = "\n" + MARK + r'''
@media print {
  @page { size: A4; margin: 10mm; }
  html, body { height: auto !important; display: block !important; background: #fff !important; }
  body { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
  aside, .mobile-nav, .toast, .pie-tooltip, .auth-screen, .modal-backdrop, #alertBanner,
  .top-right, .page-head .group, .filter-bar, .btn, .card-head .btn { display: none !important; }
  main { height: auto !important; overflow: visible !important; padding: 0 !important; display: block !important; }
  .topbar { border: 0 !important; margin: 0 0 8px !important; padding: 0 !important; }
  .view { display: none !important; }
  .view.active { display: block !important; }
  .card, .kpi, .pie-wrap, .trend-svg { break-inside: avoid; page-break-inside: avoid; box-shadow: none !important; }
  .kpis { grid-template-columns: repeat(3, 1fr) !important; }
  .grid2, .grid-eq { grid-template-columns: 1fr 1fr !important; }
  .table-wrap { overflow: visible !important; }
}
'''


def patch_js(t):
    t = once(t, "/* Clock */", PREFS_JS + "/* Clock */", "preferences")
    t = once(t, "let soundOn = true, audioCtx = null,", "let soundOn = loadPrefs().sound !== false, audioCtx = null,", "sound pref")
    t = once(t, "function playViolationAudio(violations) {", ALARM_JS, "alarm engine")
    t = once(t, "if (soundOn) playPpeTone();", 'savePref("sound", soundOn);\n    if (soundOn) alarmPreview(); else alarmSilence();', "sound button")
    t = once(t, 'let facingMode = "environment", selectedDeviceId = "";',
             'let facingMode = loadPrefs().facing === "user" ? "user" : "environment", selectedDeviceId = "";', "lens pref")
    t = once(t, 'btnFacing.textContent = "Lens: " + (facingMode === "environment" ? "Rear" : "Front");',
             'btnFacing.textContent = "Lens: " + (facingMode === "environment" ? "Rear" : "Front");\n      savePref("facing", facingMode);', "lens save")
    t = once(t, 'btnRec.addEventListener("click", toggleRecording);', SOUND_INIT, "sound label")
    t = once(t, 'msg.textContent = "Camera is off.";', 'msg.textContent = "Camera is off.";\n    alarmSilence();', "silence on stop")
    t = once(t, "if (prevLive) liveSel.value = prevLive;",
             'const savedLive = String(loadPrefs().liveCam || "");\n        if (prevLive) liveSel.value = prevLive;\n        else if (savedLive && Array.from(liveSel.options).some((o) => o.value === savedLive)) liveSel.value = savedLive;', "live camera pref")
    t = once(t, "if (prevZ && Array.from(zCamSel.options).some((o) => o.value === prevZ)) zCamSel.value = prevZ;",
             'const savedZone = String(loadPrefs().zoneCam || "");\n        const zPick = prevZ || savedZone;\n        if (zPick && Array.from(zCamSel.options).some((o) => o.value === zPick)) zCamSel.value = zPick;', "zone camera pref")
    t = once(t, '$("crumb").textContent = names[v] || v;', '$("crumb").textContent = names[v] || v;\n    savePref("view", v);', "page pref")
    t = once(t, '$("wallGrid").style.setProperty("--cols", b.dataset.wallCols);',
             '$("wallGrid").style.setProperty("--cols", b.dataset.wallCols);\n      savePref("wallCols", b.dataset.wallCols);', "wall columns pref")
    t = once(t, 'b.textContent = wallCamOn.size ? "Stop all" : "Start all";',
             'savePref("camsOn", Array.from(wallCamOn));\n    b.textContent = wallCamOn.size ? "Stop all" : "Start all";', "started cameras pref")
    t = once(t, 'const videoInputs = devices.filter((d) => d.kind === "videoinput");',
             'const videoInputs = devices.filter((d) => d.kind === "videoinput" && !/samsung/i.test(d.label || ""));', "hide samsung in list")
    t = once(t, "setInterval(health, 8000);", INIT_JS, "restore settings")
    return t


def main():
    for p in (APPJS, CSSF):
        if not p.exists():
            sys.exit(f"Missing {p}. Run this script from the project folder that contains app.py.")
    js = APPJS.read_text(encoding="utf-8")
    if MARK in js:
        print("Already applied, nothing to do.")
        return
    if "/* camera setup v3 */" not in js:
        sys.exit("Run apply_camera_setup.py first (and apply_zone_fullscreen.py), then run this script.")
    new = {APPJS: patch_js(js), CSSF: CSSF.read_text(encoding="utf-8").rstrip("\n") + "\n" + CSS_ADD}
    for p, text in new.items():
        bak = p.with_name(p.name + ".before-alarms-prefs")
        if not bak.exists():
            shutil.copy2(p, bak)
        p.write_text(text, encoding="utf-8")
        print(f"{p.name}: patched (backup: {bak.name})")
    print("Done. Restart the app and press Ctrl+F5 in the browser.")


if __name__ == "__main__":
    main() 