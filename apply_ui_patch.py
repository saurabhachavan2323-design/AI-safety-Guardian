"""Adds the Live camera wall (inside Cameras & Sites) and a Worker Register page to the dashboard.

Run once from the project folder (the one that contains app.py):
    python apply_ui_patch.py
It edits templates/index.html, static/app.js and static/style.css and saves a .bak copy of each first.
Running it a second time does nothing.
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
INDEX, APPJS, CSS_FILE = ROOT / "templates/index.html", ROOT / "static/app.js", ROOT / "static/style.css"

WALL_HTML = r'''<div class="card" style="margin-bottom:18px" id="wallCard">
      <div class="card-head">
        <div><div class="eyebrow">Live camera wall</div><h3>All cameras at a glance</h3></div>
        <div class="group"><button type="button" class="btn sm" data-wall-cols="2">2</button><button type="button" class="btn sm active-filter" data-wall-cols="3">3</button><button type="button" class="btn sm" data-wall-cols="4">4</button></div>
      </div>
      <div class="msg" id="wallSummary" style="margin:0 0 12px">Loading cameras…</div>
      <div class="wall-grid" id="wallGrid"></div>
    </div>
    '''

REGISTER_HTML = r'''<!-- WORKER REGISTER -->
  <section class="view" id="view-register">
    <div class="page-head">
      <div><div class="eyebrow" style="color:var(--accent-d)">● Attendance from ID-badge scans</div><h2>Worker register</h2><p>Who the cameras captured and how long each worker has been in the plant.</p></div>
      <div class="group"><button class="btn" id="btnRegExport">Export CSV</button></div>
    </div>
    <div class="kpis" style="grid-template-columns:repeat(2,minmax(0,240px))">
      <div class="card kpi"><div class="row"><span class="eyebrow">Inside plant now</span><span class="ico ic-green">●</span></div><div class="val ok" id="regInside"><span>0</span></div><div class="note">Seen in the last 10 minutes</div></div>
      <div class="card kpi"><div class="row"><span class="eyebrow">Registered workers</span><span class="ico ic-blue">▤</span></div><div class="val" id="regTotal"><span>0</span></div><div class="note">Click a row for visit history</div></div>
    </div>
    <div class="card">
      <div class="filter-bar">
        <input type="text" class="search-input" id="regSearch" placeholder="Search name or worker no.">
        <input type="date" id="regFrom" title="From date">
        <input type="date" id="regTo" title="To date">
        <button class="btn sm" id="btnRegApply">Apply</button>
        <button class="btn sm" id="btnRegToday">Today</button>
        <button class="btn sm" id="btnRegClear">Reset</button>
      </div>
      <div class="table-wrap">
        <table class="w-table">
          <thead><tr><th>Worker no.</th><th>Name</th><th>Department</th><th>Status</th><th>Visits</th><th>First in</th><th>Last seen / out</th><th>Total time</th><th>Action</th></tr></thead>
          <tbody id="registerTbody"></tbody>
        </table>
      </div>
    </div>
  </section>

  '''

JS = r'''/* ---------------- Live camera wall (inside Cameras & Sites) ---------------- */
  /* wall v2 */
  let lastLiveResult = null;
  const wallTiles = new Map();
  let wallOn = false, wallTimer = null;
  const wallLen = (x) => (Array.isArray(x) ? x.length : Number(x) || 0);
  const wallMode = (c) => (c.stream_type !== "rtsp" ? "browser" : c.bg_running ? "ai" : "preview");

  function wallSummary() {
    let on = 0, ai = 0, w = 0, v = 0;
    wallTiles.forEach((t) => {
      if (t.live) on++;
      if (wallMode(t.cam) === "ai") { ai++; if (t.live) { w += t.w; v += t.v; } }
    });
    const s = $("wallSummary");
    if (s) s.textContent = wallTiles.size ? `${on} of ${wallTiles.size} cameras capturing · ${ai} watched by AI 24/7 · ${w} workers in frames · ${v} violations right now` : "No cameras yet. Add one below.";
  }

  function wallPaint(t) {
    const c = t.cam, m = wallMode(c);
    t.nm.textContent = c.name;
    t.sub.textContent = `${c.camera_code} · ${c.area || ""}`;
    t.mo.textContent = m === "ai" ? "AI 24/7" : m === "preview" ? "Preview only" : "Browser camera";
  }

  function wallState(t, live, label) {
    t.live = live;
    t.st.textContent = (live ? "● " : "○ ") + label;
    t.st.classList.toggle("on", live);
  }

  function wallMake(cam) {
    const root = el("div", "wall-tile"), vid = el("div", "wall-vid"), img = el("img"), ph = el("div", "wall-ph", "Connecting…");
    const st = el("span", "wall-badge l", "○ Connecting"), mo = el("span", "wall-badge r"), ts = el("span", "wall-badge b");
    vid.append(img, ph, st, mo, ts);
    const meta = el("div", "wall-meta"), left = el("div"), right = el("div", "wall-counts");
    const nm = el("b"), sub = el("small");
    left.append(nm, sub);
    meta.append(left, right);
    root.append(vid, meta);
    const t = { cam, root, img, ph, st, mo, ts, nm, sub, right, live: false, blob: null, timer: null, w: 0, v: 0 };
    vid.addEventListener("click", () => {
      const s = $("liveCamSelect");
      if (s) s.value = String(t.cam.id);
      show("monitoring");
      toast(`${t.cam.camera_code} selected. Press Start monitoring.`);
    });
    wallTiles.set(cam.id, t);
    $("wallGrid").appendChild(root);
    wallPaint(t);
    wallLoop(t);
    return t;
  }

  async function wallLoop(t) {
    if (!wallOn || wallTiles.get(t.cam.id) !== t) return;
    const c = t.cam, m = wallMode(c);
    let delay = 2500;
    try {
      if (m === "browser") {
        const mirror = running && $("liveCamSelect") && String($("liveCamSelect").value) === String(c.id) && out.src;
        if (mirror) {
          t.img.src = out.src;
          t.img.style.display = "block";
          t.ph.style.display = "none";
          const r = lastLiveResult || {};
          t.w = wallLen(r.workers);
          t.v = wallLen(r.violations);
          t.right.textContent = `${t.w} worker${t.w === 1 ? "" : "s"} · ${t.v ? t.v + " violation" + (t.v === 1 ? "" : "s") : "all clear"}`;
          t.right.classList.toggle("bad", t.v > 0);
          t.root.classList.toggle("alerting", t.v > 0);
          t.ts.textContent = new Date().toLocaleTimeString();
          wallState(t, true, "Live (this browser)");
          delay = 1000;
        } else {
          t.img.style.display = "none";
          t.ph.style.display = "block";
          t.ph.textContent = running ? "Browser camera. Select it in Live monitoring to see it here." : "Browser camera. Press Start monitoring in Live monitoring to see it here.";
          t.right.textContent = "";
          t.root.classList.remove("alerting");
          wallState(t, false, "Browser");
          delay = 3000;
        }
      } else if (m === "ai") {
        const r = await j(`/api/cameras/${c.id}/latest_frame`);
        if (r.image) {
          t.img.src = "data:image/jpeg;base64," + r.image;
          t.img.style.display = "block";
          t.ph.style.display = "none";
          t.w = wallLen(r.workers);
          t.v = wallLen(r.violations);
          t.right.textContent = `${t.w} worker${t.w === 1 ? "" : "s"} · ${t.v ? t.v + " violation" + (t.v === 1 ? "" : "s") : "all clear"}`;
          t.right.classList.toggle("bad", t.v > 0);
          t.root.classList.toggle("alerting", t.v > 0);
          t.ts.textContent = new Date().toLocaleTimeString();
          wallState(t, true, "Capturing");
          delay = 1500;
        } else {
          t.ph.style.display = "block";
          t.ph.textContent = r.error || "Waiting for the first frame…";
          wallState(t, false, "Starting");
        }
      } else {
        const resp = await fetch(withOrg(`/api/cameras/${c.id}/snapshot?t=${Date.now()}`));
        if (resp.status === 401) { bootstrapSession(); return; }
        if (!resp.ok) {
          const d = await resp.json().catch(() => ({}));
          throw new Error(d.error || "No signal");
        }
        const url = URL.createObjectURL(await resp.blob());
        if (t.blob) URL.revokeObjectURL(t.blob);
        t.blob = url;
        t.img.src = url;
        t.img.style.display = "block";
        t.ph.style.display = "none";
        t.right.textContent = "Preview only (no AI)";
        t.ts.textContent = new Date().toLocaleTimeString();
        wallState(t, true, "Capturing");
      }
    } catch (e) {
      t.ph.style.display = "block";
      t.ph.textContent = e.message || "No signal";
      wallState(t, false, "No signal");
    }
    wallSummary();
    t.timer = setTimeout(() => wallLoop(t), delay);
  }

  function wallSync() {
    if (!wallOn || !$("wallGrid")) return;
    const ids = new Set(currentCameras.map((c) => c.id));
    wallTiles.forEach((t, id) => {
      if (!ids.has(id)) { clearTimeout(t.timer); if (t.blob) URL.revokeObjectURL(t.blob); t.root.remove(); wallTiles.delete(id); }
    });
    currentCameras.forEach((c) => {
      const t = wallTiles.get(c.id);
      if (t) { t.cam = c; wallPaint(t); } else wallMake(c);
    });
    wallSummary();
  }

  function startWall() {
    if (wallOn) return;
    wallOn = true;
    loadCameras().then(wallSync);
    wallTimer = setInterval(() => loadCameras().then(wallSync), 20000);
  }

  function stopWall() {
    wallOn = false;
    clearInterval(wallTimer);
    wallTiles.forEach((t) => { clearTimeout(t.timer); if (t.blob) URL.revokeObjectURL(t.blob); t.root.remove(); });
    wallTiles.clear();
  }

  document.querySelectorAll("[data-wall-cols]").forEach((b) =>
    b.addEventListener("click", () => {
      document.querySelectorAll("[data-wall-cols]").forEach((x) => x.classList.toggle("active-filter", x === b));
      $("wallGrid").style.setProperty("--cols", b.dataset.wallCols);
    })
  );

  /* ---------------- Worker register (attendance from badge scans) ---------------- */
  let registerRows = [];
  const regTime = (s) => (s ? new Date(s.replace(" ", "T") + "Z").toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "—");
  function regQuery() {
    const p = new URLSearchParams();
    if ($("regFrom").value) p.set("from", $("regFrom").value);
    if ($("regTo").value) p.set("to", $("regTo").value);
    p.set("tz", String(-new Date().getTimezoneOffset()));
    return p.toString();
  }

  async function loadRegister() {
    try {
      const qs = regQuery();
      const r = await j("/api/attendance/register" + (qs ? "?" + qs : ""));
      registerRows = r.workers || [];
      $("regInside").textContent = "";
      $("regInside").append(el("span", "", String(r.inside_now || 0)));
      $("regTotal").textContent = "";
      $("regTotal").append(el("span", "", String(registerRows.length)));
      renderRegister();
      if (($("regFrom").value || $("regTo").value) && registerRows.every((w) => !w.visits)) toast("No visits recorded in this date range.");
    } catch (e) {}
  }

  function renderRegister() {
    const tbody = $("registerTbody");
    tbody.textContent = "";
    const q = ($("regSearch").value || "").trim().toLowerCase();
    const rows = registerRows.filter((w) => !q || [w.employee_code, w.full_name, w.department].some((v) => (v || "").toLowerCase().includes(q)));
    if (!rows.length) {
      const tr = document.createElement("tr"), td = document.createElement("td");
      td.colSpan = 9;
      td.className = "empty";
      td.append(el("b", "", "No workers found"), "Add workers in System Settings. They appear here once a camera reads their badge.");
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }
    rows.forEach((w) => {
      const tr = document.createElement("tr");
      tr.className = "clickable";
      const tdSt = el("td");
      tdSt.append(el("span", "pill " + (w.inside_now ? "ok" : "muted"), w.inside_now ? "INSIDE" : "OUTSIDE"));
      const tdTime = el("td");
      tdTime.append(el("b", "", w.total_time));
      const tdAct = el("td");
      const btn = el("button", "btn sm", w.inside_now ? "Check out" : "Check in");
      btn.type = "button";
      btn.addEventListener("click", async (ev) => {
        ev.stopPropagation();
        try {
          await j("/api/attendance/" + (w.inside_now ? "check_out" : "check_in"), {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ worker_id: w.id }),
          });
          loadRegister();
        } catch (err) {
          toast(err.message || "Could not update attendance");
        }
      });
      tdAct.appendChild(btn);
      tr.append(el("td", "", w.employee_code), el("td", "", w.full_name), el("td", "", w.department || ""), tdSt, el("td", "", String(w.visits)), el("td", "conf", regTime(w.first_in)), el("td", "conf", regTime(w.last_out)), tdTime, tdAct);
      tr.addEventListener("click", () => toggleRegisterSessions(tr, w));
      tbody.appendChild(tr);
    });
  }

  async function toggleRegisterSessions(tr, w) {
    const next = tr.nextElementSibling;
    if (next && next.classList.contains("reg-detail")) { next.remove(); return; }
    const d = document.createElement("tr"), td = document.createElement("td");
    d.className = "reg-detail";
    td.colSpan = 9;
    td.textContent = "Loading…";
    d.appendChild(td);
    tr.after(d);
    try {
      const r = await j("/api/attendance/worker/" + w.id);
      td.textContent = "";
      if (!r.sessions.length) { td.textContent = "No visits recorded yet."; return; }
      r.sessions.forEach((s) => td.appendChild(el("div", "", `${regTime(s.check_in)}  →  ${s.inside_now ? "still inside" : regTime(s.check_out)}   (${s.duration}, ${s.source})`)));
    } catch (e) {
      td.textContent = e.message || "Could not load history";
    }
  }

  $("btnRegApply").addEventListener("click", loadRegister);
  $("regSearch").addEventListener("input", renderRegister);
  $("btnRegClear").addEventListener("click", () => { $("regFrom").value = ""; $("regTo").value = ""; $("regSearch").value = ""; loadRegister(); });
  $("btnRegToday").addEventListener("click", () => {
    const d = new Date(), s = d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
    $("regFrom").value = s;
    $("regTo").value = s;
    loadRegister();
  });
  $("btnRegExport").addEventListener("click", () => { window.location.href = withOrg("/api/attendance/export?" + regQuery()); });
  setInterval(() => {
    if (!document.hidden && activeUser && $("view-register").classList.contains("active")) loadRegister();
  }, 15000);
  $("orgSwitcher").addEventListener("change", () => {
    if ($("view-cameras").classList.contains("active")) { stopWall(); startWall(); }
    if ($("view-register").classList.contains("active")) loadRegister();
  });

  '''

CSS = r'''
/* Live camera wall + worker register (added by apply_ui_patch.py) */
.wall-grid{display:grid;gap:14px;grid-template-columns:repeat(var(--cols,3),minmax(0,1fr))}
.wall-tile{border:1px solid var(--line);border-radius:12px;overflow:hidden;background:var(--surface)}
.wall-tile.alerting{border-color:var(--bad);box-shadow:0 0 0 2px rgba(220,38,38,.18)}
.wall-vid{position:relative;aspect-ratio:4/3;background:var(--video);display:flex;align-items:center;justify-content:center;cursor:pointer}
.wall-vid img{width:100%;height:100%;object-fit:cover;display:none}
.wall-ph{color:#9db0c9;font-size:12.5px;text-align:center;padding:12px}
.wall-badge{position:absolute;font-size:11px;font-weight:600;padding:3px 9px;border-radius:999px;background:rgba(5,13,24,.82);color:#e2f2ff;border:1px solid #2b4a70}
.wall-badge.l{top:9px;left:9px}.wall-badge.r{top:9px;right:9px}.wall-badge.b{bottom:9px;left:9px}
.wall-badge.on{color:#86efac;border-color:#1c5a34}
.wall-meta{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:10px 12px}
.wall-meta b{display:block;font-size:13.5px}.wall-meta small{color:var(--ink2);font-size:11.5px}
.wall-counts{font-size:12px;color:var(--ink2);text-align:right}.wall-counts.bad{color:var(--bad);font-weight:700}
@media(max-width:900px){.wall-grid{grid-template-columns:1fr}}
.reg-detail td{background:#f8fafc;font-size:12.5px;color:var(--ink2);line-height:1.8}
'''


def edit(path, steps, marker):
    text = path.read_text(encoding="utf-8")
    if marker in text:
        print(f"{path.name}: already patched, skipped.")
        return
    for fn in steps:
        text = fn(text)
    shutil.copy2(path, path.with_suffix(path.suffix + ".bak"))
    path.write_text(text, encoding="utf-8")
    print(f"{path.name}: patched (backup saved as {path.name}.bak).")


def once(text, old, new, label):
    if text.count(old) != 1:
        sys.exit(f"Could not patch ({label}): expected 1 match, found {text.count(old)}. Nothing was changed for this file.")
    return text.replace(old, new, 1)


def html_steps():
    def nav(t):
        return once(t, '<button data-view="cameras"><span class="ic">▣</span>Cameras &amp; Sites</button>',
                    '<button data-view="cameras"><span class="ic">▣</span>Cameras &amp; Sites</button>\n    <button data-view="register"><span class="ic">☷</span>Worker Register</button>', "sidebar link")

    def mobile(t):
        return once(t, '<button data-view="cameras">Cameras</button>', '<button data-view="cameras">Cameras</button>\n    <button data-view="register">Workers</button>', "mobile link")

    def wall(t):
        m = t.find("<!-- CAMERAS & SITES -->")
        g = t.find('<div class="grid2">', m) if m != -1 else -1
        if g == -1:
            sys.exit("Could not patch (camera wall): Cameras & Sites section not found.")
        return t[:g] + WALL_HTML + t[g:]

    def reg(t):
        return once(t, "<!-- AUDIT LOGS -->", REGISTER_HTML + "<!-- AUDIT LOGS -->", "register page")

    def ver(t):
        t = once(t, "/static/style.css?v=7", "/static/style.css?v=8", "css version")
        return once(t, "/static/app.js?v=7", "/static/app.js?v=8", "js version")
    return [nav, mobile, wall, reg, ver]


def js_steps():
    return [
        lambda t: once(t, 'audit: "Audit Logs",', 'audit: "Audit Logs",\n    register: "Worker Register",', "page names"),
        lambda t: once(t, 'if (v === "cameras" || v === "monitoring") loadCameras();',
                       'if (v === "cameras" || v === "monitoring") loadCameras();\n    if (v === "cameras") startWall(); else stopWall();\n    if (v === "register") loadRegister();', "show()"),
        lambda t: once(t, "/* ---------------- Incidents, Alerts, Evidence & Corrective Actions ---------------- */",
                       JS + "/* ---------------- Incidents, Alerts, Evidence & Corrective Actions ---------------- */", "wall and register code"),
    ]


def patch_appjs():
    text = APPJS.read_text(encoding="utf-8")
    start = "/* ---------------- Live camera wall (inside Cameras & Sites) ---------------- */"
    end = "/* ---------------- Incidents, Alerts, Evidence & Corrective Actions ---------------- */"
    hook_old = 'targetOut.src = "data:image/jpeg;base64," + r.image;'
    if "/* wall v2 */" in text and "lastLiveResult = r;" in text:
        print("app.js: already up to date, skipped.")
        return
    if start in text:  # first version was applied earlier: replace it with the new one
        s, e = text.index(start), text.index(end)
        text = text[:s] + JS + text[e:]
    else:
        for fn in js_steps():
            text = fn(text)
    if "lastLiveResult = r;" not in text:
        text = once(text, hook_old, hook_old + " lastLiveResult = r;", "live frame hook")
    bak = APPJS.with_suffix(".js.bak")
    if not bak.exists():
        shutil.copy2(APPJS, bak)
    APPJS.write_text(text, encoding="utf-8")
    print("app.js: patched.")


def main():
    for p in (INDEX, APPJS, CSS_FILE):
        if not p.exists():
            sys.exit(f"Missing {p}. Run this script from the project folder that contains app.py.")
    edit(INDEX, html_steps(), 'id="view-register"')
    patch_appjs()
    edit(CSS_FILE, [lambda t: t.rstrip("\n") + "\n" + CSS], "Live camera wall + worker register")
    print("Done. Restart the app and press Ctrl+F5 in the browser.")


if __name__ == "__main__":
    main()