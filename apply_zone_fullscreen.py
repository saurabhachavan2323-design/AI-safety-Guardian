"""Second upgrade (run AFTER apply_camera_setup.py, from the folder that contains app.py):

    python apply_zone_fullscreen.py

  * Live Monitoring: Fullscreen button (also: double-click the video; Esc to leave)
  * Safety Zones: Start camera / Stop camera button for device cameras (no more auto-start)
  * Cameras & Sites: Edit button removed from the wall tiles
Backups are saved as *.before-zone-fullscreen. Nothing is written unless every edit can be applied.
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
INDEX, APPJS, CSSF = ROOT / "templates/index.html", ROOT / "static/app.js", ROOT / "static/style.css"
MARK = "/* zone start + fullscreen v4 */"


def once(t, old, new, label):
    n = t.count(old)
    if n != 1:
        sys.exit(f"Could not patch ({label}): expected 1 match, found {n}. Nothing was changed.")
    return t.replace(old, new, 1)


ZONE_START_JS = MARK + r'''
  function zoneBtnSync(camObj) {
    const b = $("btnZoneStart"), snap = $("btnZoneSnap");
    const device = !!camObj && camObj.stream_type !== "rtsp";
    if (b) {
      b.hidden = !device;
      b.textContent = zoneLive ? "Stop camera" : "Start camera";
      b.classList.toggle("primary", zoneLive);
    }
    if (snap) snap.hidden = device;
  }

  function addZoneStartButton() {
    const anchor = $("btnZoneSnap") || $("zoneCamSelect");
    if (!anchor || $("btnZoneStart")) return;
    const b = el("button", "btn sm", "Start camera");
    b.type = "button";
    b.id = "btnZoneStart";
    b.hidden = true;
    b.style.marginLeft = "8px";
    b.addEventListener("click", async () => {
      const camObj = currentCameras.find((c) => String(c.id) === String($("zoneCamSelect").value));
      if (zoneLive) { stopZoneLive(); drawZonePreview(currentZones); } else { await startZoneLive(); }
      zoneBtnSync(camObj);
    });
    anchor.insertAdjacentElement("afterend", b);
  }
  addZoneStartButton();

  '''

FULL_JS = '''btnMon.addEventListener("click", () => (running ? stopMonitoring() : startMonitoring()));
  const stageBox = stageEl.querySelector("#stage"), btnFull = stageEl.querySelector("#btnFull");
  function toggleFullscreen() {
    if (document.fullscreenElement) document.exitFullscreen();
    else if (stageBox.requestFullscreen) stageBox.requestFullscreen().catch(() => toast("Full screen is not available in this browser."));
  }
  if (btnFull) btnFull.addEventListener("click", toggleFullscreen);
  stageBox.addEventListener("dblclick", toggleFullscreen);
  document.addEventListener("fullscreenchange", () => {
    if (btnFull) btnFull.textContent = document.fullscreenElement ? "Exit full screen" : "Fullscreen";
  });'''

CSS_ADD = "\n" + MARK + r'''
.stage:fullscreen{max-height:none;aspect-ratio:auto;width:100%;height:100%;border:0;border-radius:0}
.stage:fullscreen img{object-fit:contain}
'''


def patch_html(t):
    return once(t, '<div class="group"><button class="btn" id="btnFacing" title="Switch front or rear camera on mobile">Lens: Rear</button></div>',
                '<div class="group"><button class="btn" id="btnFull" title="Full screen">Fullscreen</button></div>\n    '
                '<div class="group"><button class="btn" id="btnFacing" title="Switch front or rear camera on mobile">Lens: Rear</button></div>', "fullscreen button")


def patch_js(t):
    t = once(t, 'if (!cid) { stopZoneLive(); drawZonePreview(currentZones); return; }',
             'if (!cid) { stopZoneLive(); zoneBtnSync(null); drawZonePreview(currentZones); return; }', "zone: no camera")
    t = once(t, 'if (zCam && zCam.stream_type !== "rtsp") { await startZoneLive(); return; }',
             'if (zCam && zCam.stream_type !== "rtsp") { stopZoneLive(); zoneBtnSync(zCam); drawZonePreview(currentZones); return; }\n    zoneBtnSync(zCam);', "zone: device camera")
    t = once(t, "acts.append(actRun, actEdit);", "acts.append(actRun);", "tile edit button")
    t = once(t, 'actEdit.addEventListener("click", () => populateCameraForm(t.cam));', "", "tile edit handler")
    marker = "/* ---------------- System Settings: Chemical Workforce & Illness ---------------- */"
    t = once(t, marker, ZONE_START_JS + marker, "zone start code")
    t = once(t, 'btnMon.addEventListener("click", () => (running ? stopMonitoring() : startMonitoring()));', FULL_JS, "fullscreen code")
    return t


def main():
    for p in (INDEX, APPJS, CSSF):
        if not p.exists():
            sys.exit(f"Missing {p}. Run this script from the project folder that contains app.py.")
    js = APPJS.read_text(encoding="utf-8")
    if MARK in js:
        print("Already applied, nothing to do.")
        return
    if "/* camera setup v3 */" not in js:
        sys.exit("Run apply_camera_setup.py first, then run this script.")
    new = {INDEX: patch_html(INDEX.read_text(encoding="utf-8")),
           APPJS: patch_js(js),
           CSSF: CSSF.read_text(encoding="utf-8").rstrip("\n") + "\n" + CSS_ADD}
    for p, text in new.items():
        bak = p.with_name(p.name + ".before-zone-fullscreen")
        if not bak.exists():
            shutil.copy2(p, bak)
        p.write_text(text, encoding="utf-8")
        print(f"{p.name}: patched (backup: {bak.name})")
    print("Done. Restart the app and press Ctrl+F5 in the browser.")


if __name__ == "__main__":
    main()