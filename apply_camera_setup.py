"""Camera setup upgrade for the dashboard (run once from the folder that contains app.py):

    python apply_camera_setup.py

  * Safety Zones: shows the live camera picture behind the zone box (laptop/phone cameras too)
  * Every camera gets a Start / Stop button (in the camera list and on its wall tile) plus Edit
  * "Browser Webcam" wording removed; tiles are numbered Cam 1, Cam 2, ...
  * Help/instruction text removed from the pages
It edits templates/index.html, static/app.js and static/style.css and saves a backup of each first.
Nothing is written unless every required edit can be applied.
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
INDEX, APPJS, CSSF = ROOT / "templates/index.html", ROOT / "static/app.js", ROOT / "static/style.css"
MARK = "/* camera setup v3 */"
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


# ------------------------------------------------------------------ new JavaScript
RUN_JS = MARK + r'''
  const wallCamOn = new Set();
  const cameraIsRunning = (c) => (c.stream_type === "rtsp" ? !!c.monitor_24x7 : wallCamOn.has(c.id));

  async function setBrowserCam(id, on) {
    let ok = true;
    if (on) {
      wallBrowserErr = "";
      wallCamOn.add(id);
      ok = await ensureWallBrowserStream();
      if (!ok) { wallCamOn.delete(id); if (wallBrowserErr) toast(wallBrowserErr); }
    } else {
      wallCamOn.delete(id);
      if (!wallCamOn.size) stopWallBrowserStream();
    }
    const t = wallTiles.get(id);
    if (t) { wallPaint(t); clearTimeout(t.timer); wallLoop(t); }
    updateWallBrowserBtn();
    return ok;
  }

  async function toggleCameraRun(c) {
    if (c.stream_type === "rtsp") {
      try {
        await j(`/api/cameras/${c.id}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ monitor_24x7: !c.monitor_24x7, ai_enabled: true }),
        });
        await loadCameras();
        wallSync();
        toast(`${c.camera_code} ${c.monitor_24x7 ? "stopped" : "started"}`);
      } catch (e) {
        toast(e.message);
      }
      return;
    }
    await setBrowserCam(c.id, !wallCamOn.has(c.id));
    await loadCameras();
    wallSync();
  }

  async function toggleAllBrowserCams() {
    const list = currentCameras.filter((c) => c.stream_type !== "rtsp" && c.status !== "offline");
    const anyOn = list.some((c) => wallCamOn.has(c.id));
    for (const c of list) {
      const ok = await setBrowserCam(c.id, !anyOn);
      if (!ok && !anyOn) break;
    }
    await loadCameras();
    wallSync();
  }

  '''

ZONE_JS = MARK + r'''
  let zoneVideo = null, zoneStream = null, zoneRaf = 0, zoneLive = false;

  function stopZoneLive() {
    zoneLive = false;
    cancelAnimationFrame(zoneRaf);
    if (zoneStream) { zoneStream.getTracks().forEach((t) => t.stop()); zoneStream = null; }
    if (zoneVideo) zoneVideo.srcObject = null;
    if (zoneBackdrop instanceof HTMLVideoElement) zoneBackdrop = null;
  }

  async function startZoneLive() {
    stopZoneLive();
    let source = null;
    if (running && stream && cam.videoWidth > 0) {
      source = cam;
    } else if (navigator.mediaDevices && navigator.mediaDevices.getUserMedia) {
      try {
        const vc = selectedDeviceId
          ? { deviceId: { exact: selectedDeviceId }, width: { ideal: 640 }, height: { ideal: 480 } }
          : { facingMode: { ideal: facingMode }, width: { ideal: 640 }, height: { ideal: 480 } };
        zoneStream = await navigator.mediaDevices.getUserMedia({ video: vc, audio: false });
        if (!zoneVideo) { zoneVideo = document.createElement("video"); zoneVideo.setAttribute("playsinline", ""); zoneVideo.muted = true; }
        zoneVideo.srcObject = zoneStream;
        await zoneVideo.play();
        source = zoneVideo;
      } catch (e) {
        stopZoneLive();
        toast(e.name === "NotAllowedError" ? "Allow camera permission to see the live picture." : "Camera preview unavailable.");
        drawZonePreview(currentZones);
        return;
      }
    }
    if (!source || !$("view-zones").classList.contains("active")) { stopZoneLive(); drawZonePreview(currentZones); return; }
    zoneLive = true;
    zoneBackdrop = source;
    const frame = () => {
      if (!zoneLive) return;
      if (source.readyState >= 2) drawZonePreview(currentZones);
      zoneRaf = requestAnimationFrame(frame);
    };
    frame();
  }

  '''

CSS_ADD = "\n" + MARK + r'''
.wall-acts{display:flex;gap:6px;flex:none}
.wall-meta{flex-wrap:wrap}
'''

HELP_P = [
    '<p id="overviewSub">Monitor cameras, investigate PPE &amp; zone violations, and track corrective actions.</p>',
    '<p>Select a company camera, stream live video, and inspect PPE &amp; zone compliance in real time.</p>',
    '<p>Run browser webcams and 24/7 RTSP/IP cameras live together, edit camera configuration anytime, and monitor camera health.</p>',
    '<p>Click any incident to inspect captured evidence screenshots and record corrective actions.</p>',
    '<p>Edit each zone according to its assigned camera on the 640×480 video frame.</p>',
    '<p>Interactive pie charts and database-driven metrics across daily, monthly, and yearly horizons.</p>',
    '<p>Manage total chemical plant workers, worker profiles, and worker illness / medical restrictions.</p>',
    '<p>Who the cameras captured and how long each worker has been in the plant.</p>',
    '<p>Trace logins, camera updates, incident status transitions, corrective actions, and exports.</p>',
    '<p>Live data from <code>/api/health</code> and <code>/api/metrics</code>.</p>',
    '<p style="font-size:12px;color:var(--ink2)">Workers entering <b>Restricted</b> zones trigger immediate Critical alerts. Workers in <b>Dangerous</b> zones or without PPE trigger High/Critical violations.</p>',
    '<div class="note">Seen in the last 10 minutes</div>',
    '<div class="note">Click a row for visit history</div>',
]


def patch_html(t):
    t = once(t, '<button type="button" class="btn sm" id="btnWallBrowser">Start Browser Cams</button>',
             '<button type="button" class="btn sm" id="btnWallBrowser">Start all</button>', "wall button")
    t = once(t, "<th>ID</th><th>Camera</th><th>Site / Area</th><th>Stream</th><th>Status</th>",
             "<th>ID</th><th>Camera</th><th>Site / Area</th><th>Run</th><th>Status</th>", "camera table header")
    t = once(t, '<option value="browser">Browser Webcam (Laptop / Phone)</option>',
             '<option value="browser">Device camera (laptop / phone)</option>', "stream type option")
    t = once(t, "/static/style.css?v=9", "/static/style.css?v=10", "css version")
    t = once(t, "/static/app.js?v=9", "/static/app.js?v=10", "js version")
    for p in HELP_P:
        t = soft(t, p, "", "help text: " + p[:48])
    return t


def patch_js(t):
    # --- Safety Zones: live picture behind the zone box
    t = once(t, 'if (v === "zones") loadZones();', 'if (v === "zones") loadZones(); else stopZoneLive();', "leaving zones")
    t = once(t, 'if (!cid) { drawZonePreview(currentZones); return; }',
             '''if (!cid) { stopZoneLive(); drawZonePreview(currentZones); return; }
    const zCam = currentCameras.find((c) => String(c.id) === String(cid));
    if (zCam && zCam.stream_type !== "rtsp") { await startZoneLive(); return; }
    stopZoneLive();''', "zone backdrop")
    t = once(t, 'if (zoneBackdrop) zctx.drawImage(zoneBackdrop, 0, 0, 640, 480);',
             'if (zoneBackdrop) { if (zoneBackdrop instanceof HTMLVideoElement) drawVideoFit(zoneBackdrop, zctx, 640, 480); else zctx.drawImage(zoneBackdrop, 0, 0, 640, 480); }', "zone draw")
    t = soft(t, 'zctx.fillText("Pick one camera above to place its zone over the live view · drag to move, drag corners to resize", 10, 470);', "", "zone hint text")
    marker = "/* ---------------- System Settings: Chemical Workforce & Illness ---------------- */"
    t = once(t, marker, ZONE_JS + marker, "zone live code")

    # --- camera list: Start/Stop column, no "Browser Webcam" wording
    t = once(t, 'el("td", "", c.stream_type === "rtsp" ? `RTSP (${c.stream_url_masked || "configured"})` : "Browser Webcam")',
             '''(() => {
              const td = el("td"), on = cameraIsRunning(c);
              const b = el("button", "btn sm" + (on ? " primary" : ""), on ? "Stop" : "Start");
              b.type = "button";
              b.addEventListener("click", () => toggleCameraRun(c));
              td.appendChild(b);
              if (c.stream_type === "rtsp" && c.stream_url_masked) td.appendChild(el("div", "incident-meta", c.stream_url_masked));
              return td;
            })()''', "camera list run column")
    t = once(t, "grp.append(btn24, btnBr);", "/* Start / Stop now lives in the Run column */", "old 24/7 buttons")
    t = once(t, '(c.monitor_24x7 ? "24/7 RTSP" : "RTSP / IP") : "Browser"}]', '(c.monitor_24x7 ? "24/7 RTSP" : "RTSP / IP") : "Device"}]', "camera select label")
    t = once(t, 'el("td", "", c.stream_type.toUpperCase())', 'el("td", "", c.stream_type === "rtsp" ? "IP camera" : "This device")', "health table stream")

    # --- edit form: fields the server cannot change are locked while editing
    t = once(t, '$("camCode").value = c.camera_code || "";',
             '$("camCode").value = c.camera_code || "";\n    ["camCode", "camSite", "camZoneType"].forEach((id) => { if ($(id)) $(id).disabled = true; });', "lock fields")
    t = once(t, '$("camEditId").value = "";',
             '$("camEditId").value = "";\n    ["camCode", "camSite", "camZoneType"].forEach((id) => { if ($(id)) $(id).disabled = false; });', "unlock fields")

    # --- wall: numbering, per-tile Start/Stop + Edit, cameras start only when asked
    t = once(t, "t.nm.textContent = c.name;",
             '''const idx = currentCameras.findIndex((x) => x.id === c.id) + 1;
    t.nm.textContent = idx ? `Cam ${idx} · ${c.name}` : c.name;
    if (t.actRun) {
      const on = cameraIsRunning(c);
      t.actRun.textContent = on ? "Stop" : "Start";
      t.actRun.classList.toggle("primary", on);
      t.actRun.hidden = c.status === "offline";
    }''', "tile title")
    t = once(t, 'm === "browser" ? (c.ai_enabled ? "Browser AI" : "Browser Cam") :',
             'm === "browser" ? (c.ai_enabled ? "AI on this device" : "This device") :', "tile mode label")
    t = once(t, 'return c.ai_enabled ? "rtsp_live" : "preview";', 'return "preview";', "ip cameras: Start = 24/7")
    t = once(t, "meta.append(left, right);",
             '''const acts = el("div", "wall-acts"), actRun = el("button", "btn sm", "Start"), actEdit = el("button", "btn sm", "Edit");
    actRun.type = "button";
    actEdit.type = "button";
    acts.append(actRun, actEdit);
    meta.append(left, right, acts);''', "tile buttons")
    t = once(t, "const t = { cam: camObj, root, img, ph, st, mo, ts, nm, sub, right, live: false",
             "const t = { cam: camObj, root, img, ph, st, mo, ts, nm, sub, right, actRun, live: false", "tile object")
    t = once(t, "wallTiles.set(camObj.id, t);",
             '''actRun.addEventListener("click", () => toggleCameraRun(t.cam));
    actEdit.addEventListener("click", () => populateCameraForm(t.cam));
    wallTiles.set(camObj.id, t);''', "tile click handlers")
    t = once(t, '} else if (m === "browser") {',
             '''} else if (m === "browser" && !wallCamOn.has(c.id)) {
        t.img.style.display = "none";
        t.ph.style.display = "block";
        t.ph.textContent = "Stopped";
        t.right.textContent = "";
        t.right.classList.remove("bad");
        t.root.classList.remove("alerting");
        wallState(t, false, "Stopped");
        delay = 2500;
      } else if (m === "browser") {''', "stopped browser tile")
    t = once(t, "const srcVideo = getWallVideoSource();",
             "let srcVideo = getWallVideoSource();\n        if (!srcVideo && !wallBrowserErr) { await ensureWallBrowserStream(); srcVideo = getWallVideoSource(); }", "resume camera")
    t = soft(t, 'wallState(t, false, "Browser Off");', 'wallState(t, false, "No camera");', "label Browser Off")
    t = soft(t, '"Starting browser webcam…"', '"Starting camera…"', "label starting")
    t = once(t, "if (currentCameras.some((c) => c.stream_type !== \"rtsp\" && c.status !== \"offline\")) {",
             "if (false) { /* device cameras now start from their own Start button */", "no auto start")
    t = once(t, 'if (wallOn && payload.stream_type === "browser") await ensureWallBrowserStream();', "", "no auto start on save")
    t = once(t, 'b.textContent = active ? "Browser Cams: Live" : "Start Browser Cams";',
             'b.textContent = wallCamOn.size ? "Stop all" : "Start all";', "start all label")
    t = once(t, '$("btnWallBrowser").addEventListener("click", async () => {',
             '''$("btnWallBrowser").addEventListener("click", toggleAllBrowserCams);
    const _oldWallButton = (async () => { /* replaced by toggleAllBrowserCams */''', "start all button")
    marker = "/* ---------------- Worker register (attendance from badge scans) ---------------- */"
    t = once(t, marker, RUN_JS + marker, "run code")
    return t


def main():
    for p in (INDEX, APPJS, CSSF):
        if not p.exists():
            sys.exit(f"Missing {p}. Run this script from the project folder that contains app.py.")
    js = APPJS.read_text(encoding="utf-8")
    if MARK in js:
        print("Already applied, nothing to do.")
        return
    new = {INDEX: patch_html(INDEX.read_text(encoding="utf-8")),
           APPJS: patch_js(js),
           CSSF: CSSF.read_text(encoding="utf-8").rstrip("\n") + "\n" + CSS_ADD}
    for p, text in new.items():
        bak = p.with_name(p.name + ".before-camera-setup")
        if not bak.exists():
            shutil.copy2(p, bak)
        p.write_text(text, encoding="utf-8")
        print(f"{p.name}: patched (backup: {bak.name})")
    if warnings:
        print("Skipped (text not found, probably already changed):", *warnings, sep="\n  - ")
    print("Done. Restart the app and press Ctrl+F5 in the browser.")


if __name__ == "__main__":
    main()