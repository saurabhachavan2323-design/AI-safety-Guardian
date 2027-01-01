(function () {
  const $ = (id) => document.getElementById(id);
  const el = (tag, cls, txt) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (txt !== undefined) n.textContent = txt;
    return n;
  };
  const esc = (s) =>
    String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const toast = (m) => {
    const t = $("toast");
    t.textContent = m;
    t.classList.add("show");
    clearTimeout(toast.h);
    toast.h = setTimeout(() => t.classList.remove("show"), 3400);
  };

  let activeUser = null;
  let selectedOrgId = null;
  let activePeriod = "all";
  let currentCameras = [];
  let currentSites = [];
  let currentZones = [];
  let currentIncidentId = null;

  /* Phone-link / Samsung / virtual cameras are never offered or picked */
  const BLOCKED_CAM = /samsung|windows virtual camera|phone link|link to windows/i;
  (function hideBlockedCameras() {
    const md = navigator.mediaDevices;
    if (!md || !md.getUserMedia) return;
    const orig = md.getUserMedia.bind(md);
    md.getUserMedia = async (c) => {
      let s = await orig(c);
      try {
        if (c && c.video && !c.video.deviceId) {
          const tr = s.getVideoTracks()[0];
          if (tr && BLOCKED_CAM.test(tr.label || "")) {
            const good = (await md.enumerateDevices()).filter((d) => d.kind === "videoinput" && !BLOCKED_CAM.test(d.label || ""));
            if (good.length) {
              s.getTracks().forEach((x) => x.stop());
              const v = typeof c.video === "object" ? { ...c.video } : {};
              delete v.facingMode;
              v.deviceId = { exact: good[0].deviceId };
              s = await orig({ ...c, video: v });
            }
          }
        }
      } catch (e) {}
      return s;
    };
  })();

  function withOrg(url) {
    if (!selectedOrgId || !activeUser || activeUser.role !== "super_admin") return url;
    const sep = url.includes("?") ? "&" : "?";
    return `${url}${sep}org_id=${encodeURIComponent(selectedOrgId)}`;
  }

  async function j(url, opts) {
    const r = await fetch(withOrg(url), opts);
    if (r.status === 401) {
      bootstrapSession();
      throw new Error("401");
    }
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || String(r.status));
    return data;
  }

  /* Database times are UTC; always show them in the viewer's local time */
  const fmtTime = (s) => {
    if (!s) return "—";
    const str = String(s);
    const d = new Date(/[zZ]$|[+-]\d\d:?\d\d$/.test(str) ? str.replace(" ", "T") : str.replace(" ", "T") + "Z");
    return isNaN(d) ? str : d.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  };

  /* Clock (12-hour format) */
  function tick() {
    const d = new Date();
    if ($("clockT")) {
      $("clockT").textContent = d.toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: true });
    }
    if ($("clockD")) {
      $("clockD").textContent = d.toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric" });
    }
  }
  tick();
  setInterval(tick, 1000);

  /* Persistent preferences across refreshes, browser closes & server restarts */
  const PREF_KEY = "asg_prefs_v1";
  let savedPrefs = {};
  try { savedPrefs = JSON.parse(localStorage.getItem(PREF_KEY) || "{}") || {}; } catch (e) { savedPrefs = {}; }

  function saveUiPrefs(patch) {
    Object.assign(savedPrefs, patch);
    try { localStorage.setItem(PREF_KEY, JSON.stringify(savedPrefs)); } catch (e) {}
    if (activeUser) {
      fetch("/api/ui_settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patch),
      }).catch(() => {});
    }
  }

  /* ---------------- Continuous alarm sounds (played by this PC, no extra hardware) ----------------
     missing PPE -> warning beep 2200 Hz | dangerous zone -> factory warning buzzer 1500 Hz
     restricted zone -> evacuation alarm whoop 800-2600 Hz | fire / alarm -> red alert alarm 1800/2600 Hz
     The sound repeats without a gap while the problem is on a camera and stops by itself when it is gone. */
  let soundOn = savedPrefs.sound_on !== undefined ? String(savedPrefs.sound_on) !== "false" && savedPrefs.sound_on !== "0" : true;
  let soundVolume = savedPrefs.sound_volume !== undefined ? Math.max(0.1, Math.min(1, Number(savedPrefs.sound_volume) || 1)) : 1;
  let audioCtx = null;
  function ensureAudioCtx() {
    if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    if (audioCtx.state === "suspended") audioCtx.resume().catch(() => {});
    return audioCtx;
  }
  ["click", "keydown", "touchstart"].forEach((ev) => document.addEventListener(ev, () => { try { ensureAudioCtx(); } catch (e) {} }, { once: true }));
  /* one bus: compressor keeps the alarms loud without distortion, then the volume control */
  function audioBus() {
    const c = ensureAudioCtx();
    if (!audioBus.node) {
      const comp = c.createDynamicsCompressor();
      comp.threshold.value = -14;
      comp.ratio.value = 12;
      const g = c.createGain();
      comp.connect(g);
      g.connect(c.destination);
      audioBus.node = comp;
      audioBus.gain = g;
    }
    audioBus.gain.gain.value = soundVolume;
    return audioBus.node;
  }

  const ALARM_LABEL = {
    ppe: "Warning beep (no PPE kit)",
    danger: "High-frequency wailing siren (dangerous zone)",
    restricted: "Evacuation alarm whoop (restricted zone)",
    fall: "Fast intermittent siren (worker fall)",
    fire: "Red alert alarm (emergency)",
  };
  const ALARM_LEN = { ppe: 1.2, fall: 0.96, danger: 1.4, restricted: 2.2, fire: 1.2 };

  function aOsc(a, dest, wave, t0, dur) {
    const o = a.createOscillator();
    o.type = wave;
    o.connect(dest);
    o.start(t0);
    o.stop(t0 + dur + 0.02);
    return o;
  }
  function aEnv(a, bus, t0, dur, vol) {
    const g = a.createGain();
    g.gain.setValueAtTime(0.0001, t0);
    g.gain.linearRampToValueAtTime(vol, t0 + 0.005);
    g.gain.setValueAtTime(vol, Math.max(t0 + 0.006, t0 + dur - 0.006));
    g.gain.linearRampToValueAtTime(0.0001, t0 + dur);
    g.connect(bus);
    return g;
  }

  /* schedules one loop segment of `kind` starting at t0 into `bus` */
  function alarmSegment(kind, a, bus, t0) {
    if (kind === "ppe") {                       /* 2200 Hz beeps, 0.18 s on every 0.30 s */
      for (let k = 0; k < 4; k++) aOsc(a, aEnv(a, bus, t0 + k * 0.3, 0.18, 0.9), "square", t0 + k * 0.3, 0.18).frequency.value = 2200;
    } else if (kind === "fall") {               /* fast intermittent siren: 2800 Hz rapid pulses, 0.10 s on every 0.16 s */
      for (let k = 0; k < 6; k++) aOsc(a, aEnv(a, bus, t0 + k * 0.16, 0.10, 0.95), "square", t0 + k * 0.16, 0.10).frequency.value = 2800;
    } else if (kind === "danger") {             /* high-frequency wailing siren: 1400 -> 3000 -> 1400 Hz over 1.4 s */
      const o = aOsc(a, aEnv(a, bus, t0, 1.4, 0.95), "sawtooth", t0, 1.4);
      o.frequency.setValueAtTime(1400, t0);
      o.frequency.linearRampToValueAtTime(3000, t0 + 0.7);
      o.frequency.linearRampToValueAtTime(1400, t0 + 1.4);
    } else if (kind === "restricted") {         /* whoop: 800 -> 2600 Hz over 0.9 s, every 1.1 s */
      for (let k = 0; k < 2; k++) {
        const s = t0 + k * 1.1, o = aOsc(a, aEnv(a, bus, s, 0.9, 0.9), "sawtooth", s, 0.9);
        o.frequency.setValueAtTime(800, s);
        o.frequency.linearRampToValueAtTime(2600, s + 0.9);
      }
    } else {                                    /* red alert: 1800 / 2600 Hz every 0.2 s, no gaps */
      const o = aOsc(a, aEnv(a, bus, t0, 1.2, 0.9), "square", t0, 1.2);
      for (let k = 0; k < 6; k++) o.frequency.setValueAtTime(k % 2 ? 2600 : 1800, t0 + k * 0.2);
    }
  }

  const alarm = { kind: null, bus: null, next: 0, timer: null, server: null, serverAt: 0, test: null, testUntil: 0 };
  function alarmWanted() {
    if (!soundOn) return null;
    if (alarm.test && Date.now() < alarm.testUntil) return alarm.test;
    if (Date.now() - alarm.serverAt > 4500) return null; /* no fresh answer from the server: stay silent */
    return alarm.server;
  }
  function alarmTick() {
    const want = alarmWanted();
    if (want !== alarm.kind) {
      if (alarm.bus && audioCtx) {
        const old = alarm.bus;
        old.gain.cancelScheduledValues(audioCtx.currentTime);
        old.gain.setTargetAtTime(0, audioCtx.currentTime, 0.01);
        setTimeout(() => { try { old.disconnect(); } catch (e) {} }, 300);
      }
      alarm.bus = null;
      alarm.kind = want;
      if (want) {
        const a = ensureAudioCtx();
        alarm.bus = a.createGain();
        alarm.bus.connect(audioBus());
        alarm.next = a.currentTime + 0.03;
      }
    }
    if (!alarm.kind) {
      clearInterval(alarm.timer);
      alarm.timer = null;
      return;
    }
    audioBus();
    while (alarm.next < audioCtx.currentTime + 1.0) {
      alarmSegment(alarm.kind, audioCtx, alarm.bus, alarm.next);
      alarm.next += ALARM_LEN[alarm.kind];
    }
  }
  function alarmKick() {
    if (!alarm.timer) alarm.timer = setInterval(alarmTick, 150);
    alarmTick();
  }

  let testStep = 0;
  function alarmTest() {
    const order = ["ppe", "danger", "restricted", "fall", "fire"];
    const kind = order[testStep % order.length];
    testStep++;
    if (!soundOn) { toast("Switch Sound alerts on first"); return; }
    ensureAudioCtx();
    alarm.test = kind;
    alarm.testUntil = Date.now() + 3600;
    toast(`${ALARM_LABEL[kind]}. Click again for the next sound.`);
    alarmKick();
  }

  let lastBlockedToast = 0;
  async function pollAlarmState() {
    if (!activeUser) return;
    try {
      const running = !!audioCtx && audioCtx.state === "running";
      /* tell the server this dashboard handles the sound (working audio, or muted on purpose) so it stays quiet */
      const r = await j("/api/alarm_state", running || !soundOn ? { headers: { "X-Sound-Listener": "1" } } : undefined);
      alarm.server = r.kind || null;
      alarm.serverAt = Date.now();
      if (r.kind && soundOn && !running && Date.now() - lastBlockedToast > 20000) {
        lastBlockedToast = Date.now();
        toast("Sound is blocked by the browser. Click anywhere on the page to enable the alarm.");
      }
      if (alarmWanted() || alarm.kind) alarmKick();
    } catch (e) {}
  }

  /* ---------------- Sign in ---------------- */
  let selectedPortal = "";
  const PORTAL_NAMES = {
    admin: "Admin Portal — Platform & Site Administration",
    apex: "Apex Polymers — Apex Polymer & Solvents Inc.",
    chemcore: "ChemCore Industries — ChemCore Petrochemicals Ltd.",
  };

  function showPortalChoices() {
    selectedPortal = "";
    if ($("portalStep")) $("portalStep").hidden = false;
    if ($("loginForm")) $("loginForm").hidden = true;
    if ($("authErr")) $("authErr").hidden = true;
  }

  function selectPortal(portal) {
    selectedPortal = portal;
    if ($("portalStep")) $("portalStep").hidden = true;
    if ($("loginForm")) $("loginForm").hidden = false;
    if ($("portalSelectedLabel")) $("portalSelectedLabel").textContent = PORTAL_NAMES[portal] || portal.toUpperCase();
    if ($("authErr")) $("authErr").hidden = true;
    if ($("loginUser")) $("loginUser").focus();
  }

  document.querySelectorAll(".portal-btn[data-portal]").forEach((btn) =>
    btn.addEventListener("click", () => selectPortal(btn.dataset.portal))
  );
  if ($("btnChangePortal")) $("btnChangePortal").addEventListener("click", showPortalChoices);

  function showAuthGate() {
    $("authScreen").hidden = false;
    $("authErr").hidden = true;
    showPortalChoices();
  }

  async function performLogin(username, password) {
    const errBox = $("authErr");
    errBox.hidden = true;
    try {
      const r = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username, password, portal: selectedPortal }),
      });
      const data = await r.json();
      if (!r.ok) {
        errBox.textContent = data.error || "Sign in failed";
        errBox.hidden = false;
        return;
      }
      if (data.user && data.user.role === "super_admin") {
        if (selectedPortal === "apex") saveUiPrefs({ active_org_id: "2" });
        else if (selectedPortal === "chemcore") saveUiPrefs({ active_org_id: "1" });
      }
      try { sessionStorage.setItem("asg_tab", "1"); } catch (e) {}
      await bootstrapSession();
    } catch (e) {
      errBox.textContent = "Server unreachable";
      errBox.hidden = false;
    }
  }

  $("loginForm").addEventListener("submit", (e) => {
    e.preventDefault();
    performLogin($("loginUser").value, $("loginPass").value);
  });

  async function doLogout() {
    stopMonitoring();
    sessionRestored = false;
    try { sessionStorage.removeItem("asg_tab"); } catch (e) {}
    await fetch("/api/auth/logout", { method: "POST" }).catch(() => {});
    activeUser = null;
    selectedOrgId = null;
    $("loginPass").value = "";
    applyAccountNav();
    showAuthGate();
  }
  $("btnLogout").addEventListener("click", doLogout);
  if ($("btnLogoutMobile")) $("btnLogoutMobile").addEventListener("click", doLogout);

  async function bootstrapSession() {
    try {
      const r = await fetch("/api/auth/me");
      const data = await r.json();
      if (!data.authenticated) {
        showAuthGate();
        return;
      }
      /* the browser was closed and reopened: ask for username and password again */
      let tabOk = true;
      try { tabOk = !!sessionStorage.getItem("asg_tab"); } catch (e) {}
      if (!tabOk) {
        await fetch("/api/auth/logout", { method: "POST" }).catch(() => {});
        showAuthGate();
        return;
      }
      $("authScreen").hidden = true;
      activeUser = data.user;

      /* Restore saved preferences from SQLite & localStorage so settings persist across restarts */
      try {
        const prefRes = await fetch("/api/ui_settings").then((pr) => (pr.ok ? pr.json() : null)).catch(() => null);
        if (prefRes && prefRes.preferences) {
          Object.assign(savedPrefs, prefRes.preferences);
          try { localStorage.setItem(PREF_KEY, JSON.stringify(savedPrefs)); } catch (e) {}
        }
      } catch (e) {}

      if (savedPrefs.sound_on !== undefined) {
        soundOn = String(savedPrefs.sound_on) !== "false" && savedPrefs.sound_on !== "0";
      }
      if (savedPrefs.sound_volume !== undefined) {
        soundVolume = Math.max(0.1, Math.min(1, Number(savedPrefs.sound_volume) || 1));
      }
      syncSoundControls();
      if (savedPrefs.active_period && ["all", "daily", "monthly", "yearly"].includes(savedPrefs.active_period)) {
        activePeriod = savedPrefs.active_period;
        document.querySelectorAll("[data-period]").forEach((x) => x.classList.toggle("active-filter", x.dataset.period === activePeriod));
      }
      if (savedPrefs.wall_cols && $("wallGrid")) {
        $("wallGrid").style.setProperty("--cols", savedPrefs.wall_cols);
        document.querySelectorAll("[data-wall-cols]").forEach((x) => x.classList.toggle("active-filter", x.dataset.wallCols === String(savedPrefs.wall_cols)));
      }
      if (savedPrefs.theme_mode) applyTheme(savedPrefs.theme_mode, false);
      if (savedPrefs.lang) applyLanguage(savedPrefs.lang, false);

      if (activeUser.role === "super_admin" && savedPrefs.active_org_id && (data.organizations || []).some((o) => o.id === Number(savedPrefs.active_org_id))) {
        selectedOrgId = Number(savedPrefs.active_org_id);
      } else if (!selectedOrgId || activeUser.role !== "super_admin") {
        selectedOrgId = activeUser.org_id;
      }

      $("userName").textContent = activeUser.full_name;
      $("userRole").textContent = activeUser.role === "super_admin" ? "Super Admin" : `${activeUser.role.replace("_", " ")} · ${activeUser.org_name}`;
      $("userAvatar").textContent = (activeUser.full_name || "AG").slice(0, 2).toUpperCase();
      applyAccountNav();
      if ($("orgCrumb")) $("orgCrumb").textContent = activeUser.org_name;
      updateGreeting();

      const switcher = $("orgSwitcher");
      switcher.textContent = "";
      if (activeUser.role === "super_admin" && (data.organizations || []).length > 1) {
        switcher.hidden = false;
        data.organizations.forEach((o) => {
          const opt = el("option", "", `${o.name} (${o.industry})`);
          opt.value = String(o.id);
          if (o.id === Number(selectedOrgId)) opt.selected = true;
          switcher.appendChild(opt);
        });
      } else {
        switcher.hidden = true;
      }

      currentSites = data.sites || [];
      populateSiteSelect();
      await refreshAllData();
      if (savedPrefs.active_view && names[savedPrefs.active_view]) {
        show(savedPrefs.active_view);
      }
      restoreSession();
    } catch (e) {}
  }

  /* After the website was closed or restarted: bring back the lens, camera choice, running cameras and monitoring */
  let sessionRestored = false;
  function restoreSession() {
    if (sessionRestored) return;
    sessionRestored = true;
    if (savedPrefs.facing === "user" || savedPrefs.facing === "environment") {
      facingMode = savedPrefs.facing;
      if (btnFacing) btnFacing.textContent = "Lens: " + (facingMode === "environment" ? "Rear" : "Front");
    }
    if (savedPrefs.device_id) selectedDeviceId = String(savedPrefs.device_id);
    String(savedPrefs.cams_on || "").split(",").map((x) => Number(x)).filter((n) => n && currentCameras.some((c) => c.id === n && c.stream_type !== "rtsp")).forEach((n) => wallCamOn.add(n));
    updateWallBrowserBtn();
    if (wallCamOn.size && $("view-cameras").classList.contains("active")) wallSync();
    if (String(savedPrefs.monitoring) === "true" && !running) startMonitoring();
  }

  $("orgSwitcher").addEventListener("change", async () => {
    selectedOrgId = Number($("orgSwitcher").value);
    saveUiPrefs({ active_org_id: selectedOrgId });
    const orgOpt = $("orgSwitcher").selectedOptions[0];
    if (orgOpt && $("orgCrumb")) $("orgCrumb").textContent = orgOpt.textContent;
    const orgData = await j("/api/organizations").catch(() => null);
    if (orgData) {
      currentSites = orgData.sites || [];
      populateSiteSelect();
    }
    await refreshAllData();
    toast("Switched active company view");
  });

  function populateSiteSelect() {
    const sel = $("camSite");
    if (!sel) return;
    sel.textContent = "";
    currentSites.forEach((s) => {
      const opt = el("option", "", s.name);
      opt.value = String(s.id);
      sel.appendChild(opt);
    });
  }

  /* ---------------- Navigation ---------------- */
  const names = {
    overview: "Dashboard",
    monitoring: "Live Monitoring",
    cameras: "Cameras & Sites",
    incidents: "Incident Management",
    zones: "Safety Zones & Rules",
    analytics: "Safety Analytics",
    reports: "Reports & Reports Archive",
    settings: "Worker Profiles",
    users: "Users & Permissions",
    accounts: "Add New Account",
    audit: "Audit & Activity Logs",
    register: "Worker Register",
    "attendance-hours": "Total Attendance & Working Hours",
    guardian: "GUARDIAN AI Assistant",
    permits: "Permit to Work",
    chemicals: "Chemical Management",
    training: "Training & Certificates",
    system: "System Health",
  };
  let activeNavKey = "overview";
  let activeAuditFilter = "logins";

  let activeLang = "en";
  const LANG_SPEECH = { en: "en-US", mr: "mr-IN", hi: "hi-IN" };
  const I18N = {
    en: {
      overview: "Dashboard", monitoring: "Live Monitoring", cameras: "Cameras & Sites",
      chemicals: "Chemical Management", permits: "Permit to Work", training: "Training & Certificates",
      register: "Worker Register", settings: "Worker Profiles", "attendance-hours": "Total Attendance & Working Hours",
      incidents: "Incident Reports", zones: "Safety Zones & Rules", guardian: "GUARDIAN AI Assistant",
      analytics: "Safety Analytics", reports: "Reports & Reports Archive", users: "Users & Permissions",
      audit: "Audit & Activity Logs", system: "System Health",
      greet_m: "Good Morning", greet_a: "Good Afternoon", greet_e: "Good Evening",
    },
    mr: {
      overview: "ओव्हरव्ह्यू", monitoring: "थेट मॉनिटरिंग", cameras: "कॅमेरा व साईट व्यवस्थापन",
      chemicals: "रासायनिक साठा", permits: "कामाचा परवाना", training: "प्रशिक्षण व प्रमाणपत्रे",
      register: "कामगार नोंदणी", settings: "कामगार प्रोफाइल", "attendance-hours": "एकूण हजेरी व कामाचे तास",
      incidents: "अपघात अहवाल", zones: "सुरक्षा व्यवस्थापन", guardian: "गार्डियन AI सहाय्यक",
      analytics: "सुरक्षा विश्लेषण", reports: "अहवाल व आकडेवारी", users: "वापरकर्ता व भूमिका",
      audit: "ऑडिट नोंदी", system: "सिस्टम स्थिती व सेटिंग्ज",
      greet_m: "शुभ सकाळ", greet_a: "शुभ दुपार", greet_e: "शुभ संध्याकाळ",
    },
    hi: {
      overview: "ओवरव्यू", monitoring: "लाइव मॉनिटरिंग", cameras: "कैमरा और साइट प्रबंधन",
      chemicals: "केमिकल इन्वेंटरी", permits: "वर्क परमिट", training: "प्रशिक्षण और प्रमाणपत्र",
      register: "वर्कर रजिस्टर", settings: "वर्कर प्रोफाइल", "attendance-hours": "कुल उपस्थिति और कार्य घंटे",
      incidents: "घटना रिपोर्ट", zones: "सुरक्षा प्रबंधन", guardian: "गार्डियन AI सहायक",
      analytics: "सुरक्षा एनालिटिक्स", reports: "रिपोर्ट और सांख्यिकी", users: "यूज़र और रोल प्रबंधन",
      audit: "ऑडिट लॉग", system: "सिस्टम स्थिति और सेटिंग्स",
      greet_m: "सुप्रभात", greet_a: "नमस्कार", greet_e: "शुभ संध्या",
    },
  };

  const TEXT_I18N = {
    // Sidebar sections, groups, sub-items
    "Main": { mr: "मुख्य", hi: "मुख्य" },
    "Analytics & Reporting": { mr: "विश्लेषण व अहवाल", hi: "एनालिटिक्स और रिपोर्टिंग" },
    "Administration": { mr: "प्रशासन", hi: "प्रशासन" },
    "Workforce Management": { mr: "कामगार व्यवस्थापन", hi: "कार्यबल प्रबंधन" },
    "Incident Management": { mr: "अपघात व्यवस्थापन", hi: "घटना प्रबंधन" },
    "Emergency Alerts": { mr: "आपत्कालीन सूचना", hi: "आपातकालीन अलर्ट" },
    "Daily Updates": { mr: "दैनिक अद्यतने", hi: "दैनिक अपडेट" },
    // Mobile quick nav
    "Overview": { mr: "ओव्हरव्ह्यू", hi: "ओवरव्यू" },
    "Live": { mr: "थेट", hi: "लाइव" },
    "Cameras": { mr: "कॅमेरे", hi: "कैमरे" },
    "Workers": { mr: "कामगार", hi: "वर्कर्स" },
    "Chemicals": { mr: "रसायने", hi: "केमिकल्स" },
    "Permits": { mr: "परवाने", hi: "परमिट" },
    "Certificates": { mr: "प्रमाणपत्रे", hi: "प्रमाणपत्र" },
    "Incidents": { mr: "अपघात", hi: "घटनाएं" },
    "Zones": { mr: "झोन", hi: "ज़ोन" },
    "Analytics": { mr: "विश्लेषण", hi: "एनालिटिक्स" },
    "Settings": { mr: "सेटिंग्ज", hi: "सेटिंग्स" },
    "Sign out": { mr: "बाहेर पडा", hi: "साइन आउट" },
    // Top banners, theme, buttons, common headings
    "Safety monitoring ready": { mr: "सुरक्षा मॉनिटरिंग सज्ज आहे", hi: "सुरक्षा मॉनिटरिंग तैयार है" },
    "SAFETY MONITORING READY": { mr: "सुरक्षा मॉनिटरिंग सज्ज आहे", hi: "सुरक्षा मॉनिटरिंग तैयार है" },
    "Ask GUARDIAN": { mr: "GUARDIAN ला विचारा", hi: "GUARDIAN से पूछें" },
    "☾ Dark": { mr: "☾ गडद", hi: "☾ डार्क" },
    "☀ White": { mr: "☀ पांढरा", hi: "☀ लाइट" },
    "Exit": { mr: "बाहेर", hi: "बाहर" },
    "Incident reports": { mr: "अपघात अहवाल", hi: "घटना रिपोर्ट" },
    "Open live monitoring": { mr: "थेट मॉनिटरिंग उघडा", hi: "लाइव मॉनिटरिंग खोलें" },
    "Plant Safety Score": { mr: "प्लांट सुरक्षा गुण", hi: "प्लांट सुरक्षा स्कोर" },
    "Today's Safety Priority": { mr: "आजची सुरक्षा प्राधान्य", hi: "आज की सुरक्षा प्राथमिकता" },
    "Total incidents": { mr: "एकूण अपघात", hi: "कुल घटनाएं" },
    "Critical": { mr: "गंभीर", hi: "गंभीर" },
    "High risk": { mr: "उच्च धोका", hi: "उच्च जोखिम" },
    "Medium / Low": { mr: "मध्यम / कमी", hi: "मध्यम / कम" },
    "Resolved": { mr: "निराकरण झाले", hi: "हल किया गया" },
    "Active cameras": { mr: "सक्रिय कॅमेरे", hi: "सक्रिय कैमरे" },
    "Incidents by violation type": { mr: "उल्लंघन प्रकारानुसार अपघात", hi: "उल्लंघन प्रकार के अनुसार घटनाएं" },
    "Incidents by severity": { mr: "तीव्रतेनुसार अपघात", hi: "गंभीरता के अनुसार घटनाएं" },
    "Monitoring centre": { mr: "मॉनिटरिंग केंद्र", hi: "मॉनिटरिंग केंद्र" },
    "Active safety zones": { mr: "सक्रिय सुरक्षा झोन", hi: "सक्रिय सुरक्षा ज़ोन" },
    "Daily incident trend": { mr: "दैनिक अपघात कल", hi: "दैनिक घटना रुझान" },
    "Recent incidents": { mr: "अलीकडील अपघात", hi: "हालिया घटनाएं" },
    "Live monitoring": { mr: "थेट मॉनिटरिंग", hi: "लाइव मॉनिटरिंग" },
    "Cameras & sites": { mr: "कॅमेरे व साईट्स", hi: "कैमरे और साइट्स" },
    "Worker register": { mr: "कामगार नोंदणी", hi: "वर्कर रजिस्टर" },
    "Worker profiles": { mr: "कामगार प्रोफाइल", hi: "वर्कर प्रोफाइल" },
    "Permit to work": { mr: "कामाचा परवाना", hi: "वर्क परमिट" },
    "Chemical inventory & safety data sheets": { mr: "रासायनिक साठा व सुरक्षा माहितीपत्रक", hi: "केमिकल इन्वेंटरी और सुरक्षा डेटा शीट" },
    "Chemicals on site": { mr: "साईटवरील रसायने", hi: "साइट पर केमिकल्स" },
    "Training & certificates": { mr: "प्रशिक्षण व प्रमाणपत्रे", hi: "प्रशिक्षण और प्रमाणपत्र" },
    "Worker certificates": { mr: "कामगार प्रमाणपत्रे", hi: "वर्कर प्रमाणपत्र" },
    "Safety zones": { mr: "सुरक्षा झोन", hi: "सुरक्षा ज़ोन" },
    "Safety analytics": { mr: "सुरक्षा विश्लेषण", hi: "सुरक्षा एनालिटिक्स" },
    "Reports & statistics": { mr: "अहवाल व आकडेवारी", hi: "रिपोर्ट और सांख्यिकी" },
    "User & role management": { mr: "वापरकर्ता व भूमिका व्यवस्थापन", hi: "यूज़र और रोल प्रबंधन" },
    "Audit logs & daily updates": { mr: "ऑडिट नोंदी व दैनिक अद्यतने", hi: "ऑडिट लॉग और दैनिक अपडेट" },
    "System status & settings": { mr: "सिस्टम स्थिती व सेटिंग्ज", hi: "सिस्टम स्थिति और सेटिंग्स" },
    "Website language": { mr: "वेबसाइट भाषा", hi: "वेबसाइट भाषा" },
    "Select language for dashboard & GUARDIAN voice:": { mr: "डॅशबोर्ड व GUARDIAN आवाजासाठी भाषा निवडा:", hi: "डैशबोर्ड और GUARDIAN आवाज़ के लिए भाषा चुनें:" },
    "Refresh": { mr: "रिफ्रेश", hi: "रिफ्रेश" },
    "Send": { mr: "पाठवा", hi: "भेजें" },
    "+ New permit": { mr: "+ नवीन परवाना", hi: "+ नया परमिट" },
    "+ Add chemical": { mr: "+ रसायन जोडा", hi: "+ केमिकल जोड़ें" },
    "+ Upload certificate": { mr: "+ प्रमाणपत्र अपलोड करा", hi: "+ प्रमाणपत्र अपलोड करें" },
    "Export CSV": { mr: "CSV निर्यात", hi: "CSV एक्सपोर्ट" },
    "Print Report": { mr: "अहवाल प्रिंट", hi: "रिपोर्ट प्रिंट" },
    "Preferences": { mr: "प्राधान्ये", hi: "प्राथमिकताएं" },
    "Diagnostics & preferences": { mr: "निदान व प्राधान्ये", hi: "डायग्नोस्टिक्स और प्राथमिकताएं" },
  };

  function translateElementText(elNode, l) {
    if (!elNode) return;
    if (!elNode.dataset.origText) elNode.dataset.origText = elNode.textContent;
    const orig = elNode.dataset.origText.trim();
    if (l === "en") {
      elNode.textContent = elNode.dataset.origText;
      return;
    }
    const entry = TEXT_I18N[orig];
    if (entry && entry[l]) elNode.textContent = entry[l];
  }

  function translatePageText(l) {
    document.querySelectorAll("aside .nav-label, aside .nav-parent > span:not(.ic):not(.nav-arrow):not(.pill-count), aside .nav-sub button, .mobile-nav button, .page-head h2, .page-head .eyebrow, .card-head h3, .card-head .eyebrow, .kpi .eyebrow, #bannerTag, #guardianFab span:last-child, .theme-btn, #logoutBtn, label[for='langSelect'], .page-head .btn, #refreshUserProfile, #guardianSendBtn").forEach((node) => {
      if (node.children.length === 0) translateElementText(node, l);
    });
  }

  function applyLanguage(lang, persist) {
    const l = I18N[lang] ? lang : "en";
    activeLang = l;
    document.documentElement.lang = l;
    if ($("langSelect")) $("langSelect").value = l;
    const dict = I18N[l];
    document.querySelectorAll("aside nav button[data-view]").forEach((btn) => {
      const v = btn.getAttribute("data-view");
      const navKey = btn.getAttribute("data-nav");
      const label = navKey === "inc-alerts"
        ? (TEXT_I18N["Emergency Alerts"][l] || "Emergency Alerts")
        : navKey === "inc-daily"
        ? (TEXT_I18N["Daily Updates"][l] || "Daily Updates")
        : dict[v];
      if (!label) return;
      const ic = btn.querySelector(".ic");
      const pills = Array.from(btn.querySelectorAll(".pill-live, .pill-count"));
      if (ic || pills.length) {
        btn.textContent = "";
        if (ic) btn.appendChild(ic);
        btn.appendChild(document.createTextNode(label));
        pills.forEach((p) => btn.appendChild(p));
      } else {
        btn.textContent = label;
      }
    });
    translatePageText(l);
    updateGreeting();
    try { localStorage.setItem("sg_lang", l); } catch (e) {}
    if (persist) saveUiPrefs({ lang: l });
  }
  applyLanguage((() => { try { return localStorage.getItem("sg_lang") || "en"; } catch (e) { return "en"; } })(), false);
  if ($("langSelect")) {
    $("langSelect").addEventListener("change", (e) => {
      applyLanguage(e.target.value, true);
      toast("Language updated");
    });
  }

  function updateGreeting() {
    const gt = $("greetTitle");
    if (!gt) return;
    const h = new Date().getHours();
    const dict = I18N[activeLang] || I18N.en;
    const sal = h < 12 ? dict.greet_m : h < 17 ? dict.greet_a : dict.greet_e;
    const name = activeUser && activeUser.full_name ? activeUser.full_name : "Safety Officer";
    gt.textContent = `${sal}, ${name}`;
    const gs = $("greetSite");
    if (gs) gs.hidden = true;
  }

  function closeDrawer() {
    document.body.classList.remove("drawer-open");
    if ($("drawerBackdrop")) $("drawerBackdrop").hidden = true;
  }
  function openDrawer() {
    document.body.classList.add("drawer-open");
    if ($("drawerBackdrop")) $("drawerBackdrop").hidden = false;
  }
  if ($("btnOpenDrawer")) $("btnOpenDrawer").addEventListener("click", openDrawer);
  if ($("btnCloseDrawer")) $("btnCloseDrawer").addEventListener("click", closeDrawer);
  if ($("drawerBackdrop")) $("drawerBackdrop").addEventListener("click", closeDrawer);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDrawer(); });

  /* Installable PWA App support: hide Download App once installed or running standalone */
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
  function isAppInstalled() {
    try {
      if (window.matchMedia && window.matchMedia("(display-mode: standalone)").matches) return true;
      if (window.navigator.standalone === true) return true;
      if (localStorage.getItem("asg_installed") === "1") return true;
    } catch (e) {}
    return false;
  }
  function syncInstallBtn() {
    if ($("btnInstallApp")) $("btnInstallApp").hidden = isAppInstalled();
  }
  syncInstallBtn();
  let deferredInstallPrompt = null;
  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    deferredInstallPrompt = e;
    try { localStorage.removeItem("asg_installed"); } catch (ex) {}
    syncInstallBtn();
  });
  window.addEventListener("appinstalled", () => {
    deferredInstallPrompt = null;
    try { localStorage.setItem("asg_installed", "1"); } catch (e) {}
    syncInstallBtn();
    toast("App downloaded successfully");
  });
  if ($("btnInstallApp")) {
    $("btnInstallApp").addEventListener("click", async () => {
      if (deferredInstallPrompt) {
        deferredInstallPrompt.prompt();
        const choice = await deferredInstallPrompt.userChoice.catch(() => null);
        if (choice && choice.outcome === "accepted") {
          try { localStorage.setItem("asg_installed", "1"); } catch (e) {}
          syncInstallBtn();
        }
        deferredInstallPrompt = null;
        return;
      }
      const isIOS = /iPad|iPhone|iPod/.test(navigator.userAgent);
      if (isIOS) {
        toast("On iPhone/iPad: tap Share (↑) and select 'Add to Home Screen' to download the app.");
      } else if (window.location.protocol !== "https:" && window.location.hostname !== "localhost" && window.location.hostname !== "127.0.0.1") {
        toast("Tap browser menu (⋮) → 'Add to Home screen' / 'Install app' (or open over https:// for 1-tap install).");
      } else {
        toast("Tap browser menu (⋮) → 'Install app' or 'Add to Home screen'.");
      }
    });
  }

  function show(v, scrollTarget, navKey) {
    closeDrawer();
    saveUiPrefs({ active_view: v });
    if (navKey) activeNavKey = navKey;
    document.querySelectorAll(".view").forEach((e) => e.classList.toggle("active", e.id === "view-" + v));
    const navBtns = Array.from(document.querySelectorAll("nav button[data-view]"));
    const matchedBtn = (navKey && navBtns.find((b) => b.dataset.nav === navKey)) || navBtns.find((b) => b.dataset.view === v);
    navBtns.forEach((b) => (b === matchedBtn ? b.setAttribute("aria-current", "page") : b.removeAttribute("aria-current")));

    // Exclusive accordion: open only the parent group containing the active item (if any)
    document.querySelectorAll(".nav-group").forEach((grp) => {
      const parent = grp.querySelector(".nav-parent");
      const sub = grp.querySelector(".nav-sub");
      const containsMatched = matchedBtn ? grp.contains(matchedBtn) : false;
      if (parent && sub) {
        parent.setAttribute("aria-expanded", containsMatched ? "true" : "false");
        sub.hidden = !containsMatched;
      }
    });

    if ($("crumb")) $("crumb").textContent = names[v] || v;
    if (v === "monitoring" || v === "overview") {
      const slot = $("stageSlot-" + v);
      if (slot && stageEl && stageEl.parentNode !== slot) slot.appendChild(stageEl);
    }
    if (v === "cameras" || v === "monitoring") loadCameras();
    if (v === "cameras") startWall(); else stopWall();
    if (v === "register" || v === "attendance-hours") loadRegister();
    if (v === "incidents") {
      loadAlerts();
      loadIncidents();
    }
    if (v === "zones") loadZones(); else stopZoneLive();
    if (v === "analytics" || v === "reports") {
      loadDetections();
      loadMetrics();
    }
    if (v === "settings") loadSettings();
    if (v === "users") loadUserProfile();
    if (v === "accounts") loadAccounts();
    if (v === "guardian") loadGuardianStatus();
    if (v === "audit") loadAuditLogs();
    if (v === "permits") loadPermits();
    if (v === "chemicals") loadChemicals();
    if (v === "training") loadTraining();
    if (v === "system") loadSystem();
    if (activeLang !== "en") translatePageText(activeLang);
    if ($("guardianFab")) $("guardianFab").hidden = (v === "guardian");
    if (scrollTarget) {
      setTimeout(() => {
        const elTarget = $(scrollTarget);
        if (elTarget) elTarget.scrollIntoView({ behavior: "smooth", block: "start" });
      }, 120);
    }
  }
  document.querySelectorAll(".nav-parent").forEach((p) => {
    p.addEventListener("click", () => {
      const willOpen = p.getAttribute("aria-expanded") !== "true";
      // Close all other categories so only one subcategory opens at a time
      document.querySelectorAll(".nav-group").forEach((grp) => {
        const op = grp.querySelector(".nav-parent");
        const os = grp.querySelector(".nav-sub");
        if (op && os) {
          const isThis = op === p;
          const open = isThis ? willOpen : false;
          op.setAttribute("aria-expanded", open ? "true" : "false");
          os.hidden = !open;
        }
      });
    });
  });
  document.querySelectorAll("nav button[data-view]").forEach((b) =>
    b.addEventListener("click", () => {
      if (b.dataset.auditFilter) {
        activeAuditFilter = b.dataset.auditFilter;
        document.querySelectorAll("[data-audit-tab]").forEach((t) =>
          t.classList.toggle("active-filter", t.dataset.auditTab === activeAuditFilter)
        );
      }
      show(b.dataset.view, b.dataset.scroll || null, b.dataset.nav || null);
    })
  );
  document.querySelectorAll("[data-goto]").forEach((b) => b.addEventListener("click", () => show(b.dataset.goto)));

  /* ---------------- Interactive SVG Pie Charts (Zero-Blue Industrial Copper-Orange Palette) ---------------- */
  const PIE_PALETTE = ["#ea580c", "#15803d", "#dc2626", "#d97706", "#6d4c41", "#9a3412", "#4b5563"];
  const SEVERITY_COLORS = { critical: "#dc2626", high: "#ea580c", medium: "#d97706", low: "#6d4c41" };
  const STATUS_COLORS = { open: "#dc2626", investigating: "#d97706", action_taken: "#ea580c", resolved: "#15803d", closed: "#575049", false_alarm: "#a8a29e" };
  const HEALTH_COLORS = { fit: "#15803d", restricted: "#d97706", leave: "#dc2626" };

  function showPieTip(evt, label, count, pct) {
    const tip = $("pieTooltip");
    tip.textContent = `${label}: ${count} (${pct}%)`;
    tip.style.left = evt.clientX + 12 + "px";
    tip.style.top = evt.clientY - 28 + "px";
    tip.classList.add("show");
  }
  function hidePieTip() {
    $("pieTooltip").classList.remove("show");
  }

  function renderPieChart(containerId, rawItems, options = {}) {
    const container = $(containerId);
    if (!container) return;
    container.textContent = "";

    const items = (rawItems || []).filter((x) => x.count > 0);
    const total = items.reduce((sum, x) => sum + x.count, 0);

    if (total === 0) {
      const empty = el("div", "empty");
      empty.append(el("b", "", options.emptyTitle || "No records yet"));
      container.appendChild(empty);
      return;
    }

    const colorMap = options.colorMap || {};
    const wrap = el("div", "pie-wrap");
    const svgBox = el("div", "pie-svg-box");
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 180 180");
    svg.setAttribute("class", "pie-svg");

    const center = el("div", "pie-center");
    const centerVal = el("b", "", String(total));
    const centerLbl = el("small", "", options.centerLabel || "Total");
    center.append(centerVal, centerLbl);
    svgBox.append(svg, center);

    const legend = el("div", "pie-legend");
    const cx = 90, cy = 90, outerR = 76, innerR = 44;
    let startAngle = -Math.PI / 2;

    const sliceEls = [];
    const legEls = [];

    function setActive(idx) {
      sliceEls.forEach((s, i) => s.classList.toggle("active", i === idx));
      legEls.forEach((l, i) => l.classList.toggle("active", i === idx));
      if (idx >= 0) {
        centerVal.textContent = String(items[idx].count);
        centerLbl.textContent = items[idx].label;
      } else {
        centerVal.textContent = String(total);
        centerLbl.textContent = options.centerLabel || "Total";
      }
    }

    items.forEach((item, idx) => {
      const color = colorMap[item.key] || PIE_PALETTE[idx % PIE_PALETTE.length];
      const frac = item.count / total;
      const pct = (frac * 100).toFixed(1);
      const sweep = frac * Math.PI * 2;
      const endAngle = startAngle + sweep;

      let shape;
      if (items.length === 1) {
        shape = document.createElementNS("http://www.w3.org/2000/svg", "path");
        const d = [
          `M ${cx} ${cy - outerR}`,
          `A ${outerR} ${outerR} 0 1 1 ${cx - 0.01} ${cy - outerR}`,
          `L ${cx - 0.01} ${cy - innerR}`,
          `A ${innerR} ${innerR} 0 1 0 ${cx} ${cy - innerR}`,
          "Z",
        ].join(" ");
        shape.setAttribute("d", d);
      } else {
        const largeArc = sweep > Math.PI ? 1 : 0;
        const x1 = cx + outerR * Math.cos(startAngle);
        const y1 = cy + outerR * Math.sin(startAngle);
        const x2 = cx + outerR * Math.cos(endAngle);
        const y2 = cy + outerR * Math.sin(endAngle);
        const ix1 = cx + innerR * Math.cos(endAngle);
        const iy1 = cy + innerR * Math.sin(endAngle);
        const ix2 = cx + innerR * Math.cos(startAngle);
        const iy2 = cy + innerR * Math.sin(startAngle);

        shape = document.createElementNS("http://www.w3.org/2000/svg", "path");
        const d = [
          `M ${x1.toFixed(2)} ${y1.toFixed(2)}`,
          `A ${outerR} ${outerR} 0 ${largeArc} 1 ${x2.toFixed(2)} ${y2.toFixed(2)}`,
          `L ${ix1.toFixed(2)} ${iy1.toFixed(2)}`,
          `A ${innerR} ${innerR} 0 ${largeArc} 0 ${ix2.toFixed(2)} ${iy2.toFixed(2)}`,
          "Z",
        ].join(" ");
        shape.setAttribute("d", d);
      }

      shape.setAttribute("fill", color);
      shape.setAttribute("stroke", "#ffffff");
      shape.setAttribute("stroke-width", "2");
      shape.setAttribute("class", "pie-slice");
      startAngle = endAngle;

      const leg = el("div", "pie-leg-item");
      const sw = el("i", "pie-swatch");
      sw.style.background = color;
      const lbl = el("span", "", item.label);
      const val = el("span", "pie-leg-val", `${item.count} (${pct}%)`);
      leg.append(sw, lbl, val);

      const handleEnter = (e) => {
        setActive(idx);
        if (e && e.clientX) showPieTip(e, item.label, item.count, pct);
      };
      const handleLeave = () => {
        setActive(-1);
        hidePieTip();
      };
      const handleClick = () => {
        if (options.onSliceClick) options.onSliceClick(item);
      };

      shape.addEventListener("mousemove", handleEnter);
      shape.addEventListener("mouseleave", handleLeave);
      shape.addEventListener("click", handleClick);

      leg.addEventListener("mouseenter", () => setActive(idx));
      leg.addEventListener("mouseleave", () => setActive(-1));
      leg.addEventListener("click", handleClick);

      svg.appendChild(shape);
      legend.appendChild(leg);
      sliceEls.push(shape);
      legEls.push(leg);
    });

    wrap.append(svgBox, legend);
    container.appendChild(wrap);
  }

  /* ---------------- Line, column, stacked and bar charts (SVG) ---------------- */
  const SVGNS = "http://www.w3.org/2000/svg";
  const svgEl = (tag, attrs, txt) => {
    const n = document.createElementNS(SVGNS, tag);
    Object.entries(attrs || {}).forEach(([k, v]) => n.setAttribute(k, String(v)));
    if (txt !== undefined) n.textContent = txt;
    return n;
  };
  function showTip(evt, text) {
    const tip = $("pieTooltip");
    tip.textContent = text;
    tip.style.left = evt.clientX + 12 + "px";
    tip.style.top = evt.clientY - 28 + "px";
    tip.classList.add("show");
  }
  function chartEmpty(container, title) {
    const e = el("div", "empty");
    e.append(el("b", "", title));
    container.appendChild(e);
  }
  function chartFrame(label, w, h, pad, maxVal) {
    const svg = svgEl("svg", { viewBox: `0 0 ${w} ${h}`, class: "chart-svg", role: "img", "aria-label": label });
    const step = Math.max(1, Math.ceil(maxVal / 4)), top = step * 4;
    const plotH = h - pad.t - pad.b;
    for (let i = 0; i <= 4; i++) {
      const y = pad.t + plotH - (i / 4) * plotH;
      svg.appendChild(svgEl("line", { x1: pad.l, x2: w - pad.r, y1: y, y2: y, class: "chart-grid" }));
      svg.appendChild(svgEl("text", { x: pad.l - 6, y: y + 3.5, "text-anchor": "end", class: "chart-tick" }, String(i * step)));
    }
    return { svg, top, plotH, plotW: w - pad.l - pad.r };
  }

  function renderLineChart(containerId, data, opts = {}) {
    const container = $(containerId);
    if (!container) return;
    container.textContent = "";
    if (!data || !data.some((d) => d.value > 0)) { chartEmpty(container, opts.emptyTitle || "No incidents in this period"); return; }
    const w = 520, h = 220, pad = { l: 34, r: 14, t: 18, b: 30 };
    const { svg, top, plotH, plotW } = chartFrame(opts.label || "Trend", w, h, pad, Math.max(...data.map((d) => d.value), 1));
    const n = data.length;
    const xAt = (i) => pad.l + (n === 1 ? plotW / 2 : (i / (n - 1)) * plotW);
    const yAt = (v) => pad.t + plotH - (v / top) * plotH;
    const color = opts.color || "#0b8fb5";
    const line = data.map((d, i) => `${i ? "L" : "M"} ${xAt(i).toFixed(1)} ${yAt(d.value).toFixed(1)}`).join(" ");
    svg.appendChild(svgEl("path", { d: `${line} L ${xAt(n - 1).toFixed(1)} ${pad.t + plotH} L ${xAt(0).toFixed(1)} ${pad.t + plotH} Z`, fill: color, "fill-opacity": 0.14 }));
    svg.appendChild(svgEl("path", { d: line, fill: "none", stroke: color, "stroke-width": 2.5, "stroke-linejoin": "round", "stroke-linecap": "round" }));
    const every = Math.ceil(n / 7);
    data.forEach((d, i) => {
      const x = xAt(i), y = yAt(d.value);
      const dot = svgEl("circle", { cx: x.toFixed(1), cy: y.toFixed(1), r: 4, fill: "#fff", stroke: color, "stroke-width": 2, class: "chart-dot" });
      dot.addEventListener("mousemove", (e) => showTip(e, `${d.label}: ${d.value}`));
      dot.addEventListener("mouseleave", hidePieTip);
      svg.appendChild(dot);
      if (d.value > 0) svg.appendChild(svgEl("text", { x: x.toFixed(1), y: (y - 9).toFixed(1), "text-anchor": "middle", class: "chart-val" }, String(d.value)));
      if (i % every === 0) svg.appendChild(svgEl("text", { x: x.toFixed(1), y: h - 8, "text-anchor": "middle", class: "chart-tick" }, d.label));
    });
    container.appendChild(svg);
  }

  function renderColumnChart(containerId, data, opts = {}) {
    const container = $(containerId);
    if (!container) return;
    container.textContent = "";
    if (!data || !data.some((d) => d.value > 0)) { chartEmpty(container, opts.emptyTitle || "No incidents in this period"); return; }
    const w = 520, h = 220, pad = { l: 34, r: 14, t: 18, b: 30 };
    const { svg, top, plotH, plotW } = chartFrame(opts.label || "Chart", w, h, pad, Math.max(...data.map((d) => d.value), 1));
    const slot = plotW / data.length, bw = Math.max(6, Math.min(26, slot * 0.7));
    const color = opts.color || "#0b8fb5", every = opts.labelEvery || 1;
    data.forEach((d, i) => {
      const bh = (d.value / top) * plotH, x = pad.l + i * slot + (slot - bw) / 2, y = pad.t + plotH - bh;
      const r = svgEl("rect", { x: x.toFixed(1), y: y.toFixed(1), width: bw.toFixed(1), height: Math.max(d.value ? 2 : 0, bh).toFixed(1), rx: 3, fill: color, class: "chart-bar" });
      r.addEventListener("mousemove", (e) => showTip(e, `${opts.unit || ""}${d.label}: ${d.value}`));
      r.addEventListener("mouseleave", hidePieTip);
      svg.appendChild(r);
      if (d.value > 0 && slot >= 14) svg.appendChild(svgEl("text", { x: (x + bw / 2).toFixed(1), y: (y - 4).toFixed(1), "text-anchor": "middle", class: "chart-val" }, String(d.value)));
      if (i % every === 0) svg.appendChild(svgEl("text", { x: (x + bw / 2).toFixed(1), y: h - 8, "text-anchor": "middle", class: "chart-tick" }, d.label));
    });
    container.appendChild(svg);
  }

  function renderStackedChart(containerId, days) {
    const container = $(containerId);
    if (!container) return;
    container.textContent = "";
    const order = ["low", "medium", "high", "critical"];
    const sum = (d) => order.reduce((s, k) => s + (d[k] || 0), 0);
    if (!days || !days.some((d) => sum(d) > 0)) { chartEmpty(container, "No incidents in this period"); return; }
    const w = 520, h = 220, pad = { l: 34, r: 14, t: 18, b: 30 };
    const { svg, top, plotH, plotW } = chartFrame("Incidents per day by severity", w, h, pad, Math.max(...days.map(sum), 1));
    const slot = plotW / days.length, bw = Math.max(8, Math.min(26, slot * 0.7)), every = Math.ceil(days.length / 7);
    days.forEach((d, i) => {
      const x = pad.l + i * slot + (slot - bw) / 2;
      let yBase = pad.t + plotH;
      const tip = `${d.date}: ` + ["critical", "high", "medium", "low"].map((k) => `${k} ${d[k] || 0}`).join(", ");
      order.forEach((k) => {
        const bh = ((d[k] || 0) / top) * plotH;
        if (!bh) return;
        yBase -= bh;
        const r = svgEl("rect", { x: x.toFixed(1), y: yBase.toFixed(1), width: bw.toFixed(1), height: bh.toFixed(1), fill: SEVERITY_COLORS[k], class: "chart-bar", stroke: "#fff", "stroke-width": 0.8 });
        r.addEventListener("mousemove", (e) => showTip(e, tip));
        r.addEventListener("mouseleave", hidePieTip);
        svg.appendChild(r);
      });
      if (sum(d) > 0) svg.appendChild(svgEl("text", { x: (x + bw / 2).toFixed(1), y: (yBase - 4).toFixed(1), "text-anchor": "middle", class: "chart-val" }, String(sum(d))));
      if (i % every === 0) svg.appendChild(svgEl("text", { x: (x + bw / 2).toFixed(1), y: h - 8, "text-anchor": "middle", class: "chart-tick" }, d.date.slice(5)));
    });
    container.appendChild(svg);
    const legend = el("div", "chart-legend");
    ["critical", "high", "medium", "low"].forEach((k) => {
      const sp = el("span"), sw = el("i", "pie-swatch");
      sw.style.background = SEVERITY_COLORS[k];
      sp.append(sw, k[0].toUpperCase() + k.slice(1));
      legend.appendChild(sp);
    });
    container.appendChild(legend);
  }

  function renderBarList(containerId, items, opts = {}) {
    const container = $(containerId);
    if (!container) return;
    container.textContent = "";
    const rows = (items || []).filter((x) => x.count > 0).sort((a, b) => b.count - a.count);
    if (!rows.length) { chartEmpty(container, "No records yet"); return; }
    const max = rows[0].count, colors = opts.colorMap || {};
    rows.forEach((item, idx) => {
      const row = el("div", "hbar-row" + (opts.onClick ? " click" : ""));
      const track = el("div", "hbar-track"), fill = el("div", "hbar-fill");
      fill.style.width = (item.count / max) * 100 + "%";
      fill.style.background = colors[item.key] || PIE_PALETTE[idx % PIE_PALETTE.length];
      track.appendChild(fill);
      row.append(el("span", "hbar-label", item.label), track, el("b", "hbar-val", String(item.count)));
      if (opts.onClick) row.addEventListener("click", () => opts.onClick(item));
      container.appendChild(row);
    });
  }

  /* ---------------- Camera Stage (Shared) ---------------- */
  const stageEl = document.createElement("div");
  stageEl.appendChild($("stageTpl").content.cloneNode(true));
  $("stageSlot-overview").appendChild(stageEl);

  const cam = stageEl.querySelector("#cam"),
    out = stageEl.querySelector("#out"),
    overlay = stageEl.querySelector("#overlay");
  const btnMon = stageEl.querySelector("#btnMon"),
    btnRec = stageEl.querySelector("#btnRec"),
    btnFacing = stageEl.querySelector("#btnFacing"),
    camDeviceSelect = stageEl.querySelector("#camDeviceSelect"),
    btnSound = stageEl.querySelector("#btnSound"),
    msg = stageEl.querySelector("#msg");
  const bRight = stageEl.querySelector("#bRight"),
    retry = stageEl.querySelector("#retry");
  const ovTitle = stageEl.querySelector("#ovTitle"),
    ovText = stageEl.querySelector("#ovText");
  const stDot = stageEl.querySelector("#stDot"),
    stText = stageEl.querySelector("#stText");

  let stream = null, running = false, recording = false, busy = false;
  let facingMode = "environment", selectedDeviceId = "";
  const canvas = document.createElement("canvas");
  canvas.width = 640;
  canvas.height = 480;
  const ctx = canvas.getContext("2d");

  function drawVideoFit(video, context, targetW, targetH) {
    const vw = video.videoWidth || targetW;
    const vh = video.videoHeight || targetH;
    context.fillStyle = "#050d18";
    context.fillRect(0, 0, targetW, targetH);
    const scale = Math.min(targetW / vw, targetH / vh);
    const dw = vw * scale;
    const dh = vh * scale;
    const dx = (targetW - dw) / 2;
    const dy = (targetH - dh) / 2;
    context.drawImage(video, dx, dy, dw, dh);
  }

  const isSamsungOrVirtualMobileCam = (label) => BLOCKED_CAM.test(label || "");

  async function refreshLocalCameraDevices() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.enumerateDevices) return;
    try {
      const devices = await navigator.mediaDevices.enumerateDevices();
      const allVideo = devices.filter((d) => d.kind === "videoinput");
      const filtered = allVideo.filter((d) => !isSamsungOrVirtualMobileCam(d.label));
      const videoInputs = filtered;
      if (selectedDeviceId && !videoInputs.some((d) => d.deviceId === selectedDeviceId)) {
        selectedDeviceId = "";
      }
      camDeviceSelect.textContent = "";
      if (videoInputs.length > 1) {
        camDeviceSelect.hidden = false;
        videoInputs.forEach((d, idx) => {
          const opt = el("option", "", d.label || `Camera ${idx + 1}`);
          opt.value = d.deviceId;
          if (d.deviceId === selectedDeviceId) opt.selected = true;
          camDeviceSelect.appendChild(opt);
        });
      } else {
        camDeviceSelect.hidden = true;
      }
    } catch (e) {}
  }

  function syncSoundControls() {
    if (btnSound) {
      btnSound.textContent = "Sound alerts: " + (soundOn ? "On" : "Off");
      btnSound.classList.toggle("primary", soundOn);
    }
    const sv = stageEl.querySelector("#soundVol");
    if (sv) sv.value = String(Math.round(soundVolume * 100));
  }

  if (btnFacing) {
    btnFacing.addEventListener("click", async () => {
      facingMode = facingMode === "environment" ? "user" : "environment";
      selectedDeviceId = "";
      btnFacing.textContent = "Lens: " + (facingMode === "environment" ? "Rear" : "Front");
      saveUiPrefs({ facing: facingMode, device_id: "" });
      if (running) {
        stopMonitoring(true);
        await startMonitoring();
      }
    });
  }

  if (camDeviceSelect) {
    camDeviceSelect.addEventListener("change", async () => {
      selectedDeviceId = camDeviceSelect.value;
      saveUiPrefs({ device_id: selectedDeviceId });
      if (running) {
        stopMonitoring(true);
        await startMonitoring();
      }
    });
  }

  btnSound.addEventListener("click", () => {
    soundOn = !soundOn;
    syncSoundControls();
    saveUiPrefs({ sound_on: soundOn });
    if (soundOn) ensureAudioCtx();
    alarmKick();
  });

  const soundVol = stageEl.querySelector("#soundVol"), btnTestSiren = stageEl.querySelector("#btnTestSiren");
  if (soundVol) soundVol.addEventListener("input", () => {
    soundVolume = Number(soundVol.value) / 100;
    saveUiPrefs({ sound_volume: soundVolume });
  });
  if (btnTestSiren) btnTestSiren.addEventListener("click", alarmTest);
  syncSoundControls();

  function setState() {
    $("tagState").textContent = running ? (recording ? "Recording" : "Live") : "Stopped";
    $("tagState").className = "tag" + (running ? (recording ? " rec" : " live") : "");
    $("navLive").textContent = running ? "LIVE" : "OFF";
    $("navLive").classList.toggle("on", running);
    btnMon.textContent = running ? "Stop monitoring" : "Start monitoring";
    btnMon.className = "btn " + (running ? "danger" : "primary");
    btnRec.disabled = !running;
    btnRec.textContent = recording ? "Stop recording" : "Start recording";
    bRight.className = "badge r" + (recording ? " rec" : "");
    bRight.textContent = "";
    if (recording) bRight.append(el("i"), "Recording");
    else bRight.textContent = "Not recording";
    stDot.className = "dot " + (running ? "" : "off");
    stText.textContent = running ? (recording ? "Detecting & recording" : "Detecting PPE & zones") : "Idle";
    const chipCam = $("chipCam");
    if (chipCam) {
      chipCam.textContent = "";
      chipCam.className = "chip" + (running ? " ok" : "");
      chipCam.append(el("span", "dot " + (running ? "" : "off")), "Camera: " + (running ? "live" : "off"));
    }
    overlay.hidden = running;
    overlay.classList.remove("err");
    out.classList.toggle("show", running);
    if ($("mCamConn")) $("mCamConn").innerHTML = `<span style="color:${running ? "var(--ok)" : "var(--ink3)"}">${running ? "Live" : "Off"}</span>`;
    if ($("mRecStat")) $("mRecStat").innerHTML = `<span style="color:${recording ? "var(--bad)" : "var(--ink2)"}">${recording ? "Recording" : "Standby"}</span>`;
    if (!running && $("mLiveFps")) $("mLiveFps").innerHTML = `<span>0.0</span>`;
  }

  function showError(title, text) {
    overlay.hidden = false;
    overlay.classList.add("err");
    ovTitle.textContent = title;
    ovText.textContent = text;
    retry.hidden = false;
    out.classList.remove("show");
  }

  async function acquireCameraStream(preferredDeviceId, preferredFacing) {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      throw Object.assign(new Error("HTTPS required"), { name: "HttpsRequired" });
    }
    const attempts = [];
    if (preferredDeviceId) {
      attempts.push({ deviceId: { exact: preferredDeviceId }, width: { ideal: 640 }, height: { ideal: 480 } });
      attempts.push({ deviceId: { ideal: preferredDeviceId } });
    }
    if (preferredFacing) {
      attempts.push({ facingMode: { ideal: preferredFacing }, width: { ideal: 640 }, height: { ideal: 480 } });
    }
    attempts.push({ width: { ideal: 640 }, height: { ideal: 480 } });
    attempts.push(true);

    let lastErr = null;
    for (const vConstraint of attempts) {
      try {
        return await navigator.mediaDevices.getUserMedia({ video: vConstraint, audio: false });
      } catch (e) {
        lastErr = e;
        if (e && e.name === "NotAllowedError") throw e;
      }
    }
    // Last resort: try every available physical camera device
    try {
      const devs = (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === "videoinput" && !isSamsungOrVirtualMobileCam(d.label));
      for (const d of devs) {
        try {
          return await navigator.mediaDevices.getUserMedia({ video: { deviceId: { exact: d.deviceId } }, audio: false });
        } catch (e2) {
          lastErr = e2;
        }
      }
    } catch (e3) {}
    throw lastErr || new Error("Camera unavailable");
  }

  async function startMonitoring() {
    retry.hidden = true;
    if (typeof stopWallBrowserStream === "function") stopWallBrowserStream();
    const selectedCamObj = currentCameras.find((c) => String(c.id) === ($("liveCamSelect") && $("liveCamSelect").value));
    if (selectedCamObj && (selectedCamObj.stream_type === "rtsp" || selectedCamObj.stream_type === "ip_webcam")) {
      if ($("tagCam1")) $("tagCam1").textContent = selectedCamObj.stream_type === "ip_webcam" ? "IP Webcam" : "Industrial RTSP";
      running = true;
      setState();
      saveUiPrefs({ monitoring: true });
      msg.textContent = `Pulling frames from ${selectedCamObj.camera_code}…`;
      loopRemotePrimary(selectedCamObj.id);
      return;
    }

    if ($("tagCam1")) $("tagCam1").textContent = "Live Camera";
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      showError(
        "Browser camera needs HTTPS",
        "Open this site over https:// (Railway URL) or http://localhost to use your device camera."
      );
      return;
    }
    msg.textContent = "Requesting camera…";
    try {
      stream = await acquireCameraStream(selectedDeviceId, facingMode);
      await refreshLocalCameraDevices();
    } catch (e) {
      selectedDeviceId = "";
      const denied = e && e.name === "NotAllowedError",
        used = e && e.name === "NotReadableError",
        none = e && e.name === "NotFoundError";
      showError(
        denied ? "Camera permission denied" : used ? "Camera is in use" : none ? "No camera found" : "Camera unavailable",
        denied
          ? "Click the camera icon in your browser address bar and allow camera access, then press Retry."
          : used
          ? "Close other apps/tabs using your webcam and press Retry."
          : "Connect a webcam or choose IP Webcam / Industrial RTSP in Cameras & Sites."
      );
      msg.textContent = "Camera unavailable.";
      return;
    }
    cam.setAttribute("playsinline", "");
    cam.muted = true;
    cam.srcObject = stream;
    await cam.play();
    running = true;
    setState();
    saveUiPrefs({ monitoring: true });
    msg.textContent = "Monitoring PPE & safety zones…";
    loop();
  }

  function stopMonitoring(keepFlag) {
    running = false;
    if (!keepFlag) saveUiPrefs({ monitoring: false });
    if (recording) toggleRecording();
    if (stream) {
      stream.getTracks().forEach((t) => t.stop());
      stream = null;
    }
    cam.srcObject = null;
    setState();
    msg.textContent = "Camera is off.";
    renderLive([], []);
    updateBanner([]);
  }

  function handleFrameResult(r, targetOut, targetList) {
    targetOut.src = "data:image/jpeg;base64," + r.image;
    if (r.ai_paused) {
      msg.textContent = "AI is paused on this camera.";
    }
    if (targetList === "primary") {
      renderLive(r.detections || [], r.workers || []);
    }
    updateBanner(r.violations || [], r.ai_paused);
    if (r.metrics) applyMetrics(r.metrics);
    if (r.new_events_logged > 0) {
      const v0 = r.violations[0];
      toast("ALERT: " + (v0 ? v0.message : "Safety violation detected"));
      loadIncidents();
      loadAlerts();
    }
    /* the alarm sound is driven by the server (see pollAlarmState), so it also works for 24/7 cameras */
  }

  async function loopRemotePrimary(cameraId) {
    let last = performance.now();
    while (running) {
      if (!busy) {
        busy = true;
        try {
          const t0 = performance.now();
          const camObj = currentCameras.find((c) => c.id === cameraId);
          const r =
            camObj && camObj.monitor_24x7
              ? await j(`/api/cameras/${cameraId}/latest_frame`)
              : await j(`/api/cameras/${cameraId}/pull_frame`, { method: "POST" });
          if (!running) break;
          handleFrameResult(r, out, "primary");
          if (!r.ai_paused) {
            msg.textContent = r.background_24x7 ? "Viewing 24/7 background monitor (stays active if closed)" : "Pulling mobile/IP stream…";
          }
          const now = performance.now();
          const fpsVal = (1000 / Math.max(1, now - last)).toFixed(1);
          $("fps").textContent = fpsVal + " FPS";
          if ($("mLiveFps")) $("mLiveFps").innerHTML = `<span>${fpsVal}</span>`;
          $("latency").textContent = Math.round(now - t0) + " ms";
          last = now;
        } catch (e) {
          msg.textContent = e.message || "Camera stream unreachable — retrying…";
          await new Promise((r) => setTimeout(r, 1200));
        } finally {
          busy = false;
        }
      }
      await new Promise((r) => setTimeout(r, 150));
    }
  }

  async function loop() {
    let last = performance.now();
    while (running) {
      if (cam.readyState >= 2 && cam.videoWidth > 0 && cam.videoHeight > 0 && !busy) {
        busy = true;
        try {
          drawVideoFit(cam, ctx, 640, 480);
          const t0 = performance.now();
          const camId = $("liveCamSelect") && $("liveCamSelect").value ? Number($("liveCamSelect").value) : null;
          const r = await j("/api/process_frame", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ image: canvas.toDataURL("image/jpeg", 0.7), camera_id: camId }),
          });
          if (!running) break;
          handleFrameResult(r, out, "primary");
          const now = performance.now();
          const fpsVal = (1000 / Math.max(1, now - last)).toFixed(1);
          $("fps").textContent = fpsVal + " FPS";
          if ($("mLiveFps")) $("mLiveFps").innerHTML = `<span>${fpsVal}</span>`;
          $("latency").textContent = Math.round(now - t0) + " ms";
          last = now;
        } catch (e) {
          msg.textContent = "Server error — retrying…";
          await new Promise((r) => setTimeout(r, 1000));
        } finally {
          busy = false;
        }
      }
      await new Promise((r) => setTimeout(r, 40));
    }
  }

  function updateBanner(violations, aiPaused) {
    const banner = $("alertBanner"), tag = $("bannerTag"), txt = $("bannerText"), btn = $("bannerAction");
    if (aiPaused) {
      banner.classList.add("alerting");
      tag.textContent = "AI Detection is PAUSED on selected camera";
      txt.textContent = "";
      btn.hidden = false;
    } else if (violations.length > 0) {
      banner.classList.add("alerting");
      tag.textContent = `Real-time safety violation detected (${violations.length})`;
      txt.textContent = violations.map((v) => v.message).slice(0, 3).join(" · ");
      btn.hidden = false;
    } else {
      banner.classList.remove("alerting");
      tag.textContent = running ? "Live safety monitoring active" : "Safety monitoring ready";
      txt.textContent = "";
      btn.hidden = true;
    }
  }
  $("bannerAction").addEventListener("click", () => show("incidents"));

  function renderLive(dets, workers) {
    const wList = workers || [];
    const dList = dets || [];
    if ($("mPeopleCnt")) $("mPeopleCnt").innerHTML = `<span>${wList.length}</span>`;
    const violCount = wList.filter((w) => !w.compliant).length;
    if ($("mViolCnt")) $("mViolCnt").innerHTML = `<span>${violCount}</span>`;
    const confs = wList.map((w) => Number(w.confidence || 0)).filter((c) => c > 0);
    if (!confs.length) dList.forEach((d) => { if (d.confidence) confs.push(Number(d.confidence)); });
    const avgConf = confs.length ? (confs.reduce((a, b) => a + b, 0) / confs.length).toFixed(0) + "%" : "—";
    if ($("mConfPct")) $("mConfPct").innerHTML = `<span>${avgConf}</span>`;
    const wBox = $("workerList");
    wBox.textContent = "";
    if (!workers.length) {
      const empty = el("div", "empty");
      empty.append(el("b", "", "No workers in frame"));
      wBox.appendChild(empty);
    } else {
      workers.forEach((w) => {
        const card = el("div", "worker-card");
        const top = el("div", "top");
        top.append(el("span", "", "Worker #" + w.id), el("span", "pill " + (w.compliant ? "ok" : "bad"), w.compliant ? "Compliant" : "Violation"));
        const pills = el("div", "worker-pills");
        if (w.ppe_checked === false) {
          pills.append(el("span", "pill muted", "PPE not monitored (no PPE model)"));
        } else {
          const ppePill = (key, label, ok) => {
            const req = !w.required || w.required.includes(key);
            return el("span", "pill " + (ok ? "ok" : req ? "bad" : "muted"), ok ? `${label}: OK` : req ? `No ${label}` : `${label}: n/a`);
          };
          pills.append(
            ppePill("helmet", "Helmet", w.helmet_ok),
            ppePill("vest", "Vest", w.vest_ok),
            ppePill("gloves", "Gloves", w.gloves_ok),
            ppePill("mask", "Mask", w.mask_ok),
            ppePill("shoes", "Shoes", w.shoes_ok !== false)
          );
        }
        if (w.fall_detected) {
          pills.append(el("span", "pill bad", "FALL DETECTED"));
        }
        if (w.zones && w.zones.length) {
          w.zones.forEach((zn, idx) => {
            const zt = (w.zone_types && w.zone_types[idx]) || "safe";
            pills.append(el("span", "pill " + (zt === "restricted" ? "bad" : zt === "dangerous" ? "warn" : "ok"), "Zone: " + zn));
          });
        } else {
          pills.append(el("span", "pill muted", "Outside configured zones"));
        }
        card.append(top, pills);
        wBox.appendChild(card);
      });
    }

    const ul = $("liveList");
    ul.textContent = "";
    if (!dets.length) {
      const li = el("li", "empty"), sp = el("span");
      sp.append(el("b", "", "Nothing detected"));
      li.appendChild(sp);
      ul.appendChild(li);
      return;
    }
    const counts = {};
    dets.forEach((d) => (counts[d.class] = counts[d.class] || []).push(d.confidence));
    Object.entries(counts).forEach(([k, v]) => {
      const li = el("li"), a = el("span", "", k + (v.length > 1 ? " ×" + v.length : "")), b = el("span", "conf", Math.max(...v).toFixed(1) + "%");
      li.append(a, b);
      ul.appendChild(li);
    });
  }

  let localRecorder = null;
  let localRecChunks = [];

  async function notifyDownloadDone(fname) {
    toast("Download done · Saved to device storage: " + fname);
    if (!("Notification" in window)) return;
    try {
      if (Notification.permission === "default") await Notification.requestPermission();
      if (Notification.permission === "granted") {
        const opts = {
          body: `Recording saved to your device storage (${fname})`,
          icon: "/static/logo.png",
          badge: "/static/logo.png",
          tag: "sg-recording-saved",
        };
        if (navigator.serviceWorker && navigator.serviceWorker.getRegistration) {
          const reg = await navigator.serviceWorker.getRegistration().catch(() => null);
          if (reg && reg.showNotification) {
            await reg.showNotification("Download Done — AI Safety Guardian", opts);
            return;
          }
        }
        new Notification("Download Done — AI Safety Guardian", opts);
      }
    } catch (e) {}
  }

  function triggerDeviceDownload(blobOrUrl, fname) {
    const a = document.createElement("a");
    let objUrl = null;
    if (blobOrUrl instanceof Blob) {
      objUrl = URL.createObjectURL(blobOrUrl);
      a.href = objUrl;
    } else {
      a.href = blobOrUrl;
    }
    a.download = fname;
    a.style.display = "none";
    document.body.appendChild(a);
    a.click();
    setTimeout(() => {
      a.remove();
      if (objUrl) URL.revokeObjectURL(objUrl);
    }, 1500);
  }

  function startLocalMediaRecorder() {
    localRecChunks = [];
    localRecorder = null;
    if (typeof MediaRecorder === "undefined") return;
    const recStream = stream || (canvas && canvas.captureStream ? canvas.captureStream(10) : null);
    if (!recStream) return;
    const mimePrefs = ["video/mp4", "video/webm;codecs=vp9", "video/webm;codecs=vp8", "video/webm"];
    const mime = mimePrefs.find((m) => MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(m)) || "";
    try {
      localRecorder = mime ? new MediaRecorder(recStream, { mimeType: mime }) : new MediaRecorder(recStream);
      localRecorder.ondataavailable = (ev) => { if (ev.data && ev.data.size > 0) localRecChunks.push(ev.data); };
      localRecorder.start(1000);
    } catch (e) {
      localRecorder = null;
    }
  }

  function stopLocalMediaRecorder() {
    return new Promise((resolve) => {
      if (!localRecorder || localRecorder.state === "inactive") { resolve(null); return; }
      const mime = localRecorder.mimeType || "video/webm";
      localRecorder.onstop = () => {
        const blob = localRecChunks.length ? new Blob(localRecChunks, { type: mime }) : null;
        localRecChunks = [];
        localRecorder = null;
        resolve(blob);
      };
      try { localRecorder.stop(); } catch (e) { resolve(null); }
    });
  }

  async function toggleRecording() {
    try {
      if (!recording) {
        if ("Notification" in window && Notification.permission === "default") {
          Notification.requestPermission().catch(() => {});
        }
        const r = await j("/api/record/start", { method: "POST" });
        recording = true;
        startLocalMediaRecorder();
        toast("Recording started (will save to your device storage)");
      } else {
        const r = await j("/api/record/stop", { method: "POST" });
        recording = false;
        const blob = await stopLocalMediaRecorder();
        const stamp = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19);
        if (blob && blob.size > 0) {
          const ext = (blob.type || "").includes("mp4") ? "mp4" : "webm";
          const fname = `safety_recording_${stamp}.${ext}`;
          triggerDeviceDownload(blob, fname);
          notifyDownloadDone(fname);
        } else if (r.download_url && r.filename) {
          triggerDeviceDownload(withOrg(r.download_url), r.filename);
          notifyDownloadDone(r.filename);
        } else {
          toast("Saved " + (r.filename || "recording"));
        }
      }
    } catch (e) {
      toast("Recording failed");
    }
    setState();
  }

  btnMon.addEventListener("click", () => (running ? stopMonitoring() : startMonitoring()));
  const stageBox = stageEl.querySelector("#stage"), btnFull = stageEl.querySelector("#btnFull");
  function toggleFullscreen() {
    if (document.fullscreenElement) document.exitFullscreen();
    else if (stageBox.requestFullscreen) stageBox.requestFullscreen().catch(() => toast("Full screen is not available in this browser."));
  }
  if (btnFull) btnFull.addEventListener("click", toggleFullscreen);
  stageBox.addEventListener("dblclick", toggleFullscreen);
  document.addEventListener("fullscreenchange", () => {
    if (btnFull) btnFull.textContent = document.fullscreenElement ? "Exit full screen" : "Fullscreen";
  });
  btnRec.addEventListener("click", toggleRecording);
  retry.addEventListener("click", startMonitoring);
  window.addEventListener("beforeunload", () => {
    if (stream) stream.getTracks().forEach((t) => t.stop());
  });
  setState();

  /* ---------------- Metrics, Pie Charts & Analytics ---------------- */
  function jumpToFilteredIncidents(filterPatch) {
    if (filterPatch.violation_type !== undefined) $("fViolation").value = filterPatch.violation_type;
    if (filterPatch.severity !== undefined) $("fSeverity").value = filterPatch.severity;
    if (filterPatch.status !== undefined) $("fStatus").value = filterPatch.status;
    show("incidents");
  }

  function applyMetrics(m) {
    $("kTotalInc").textContent = "";
    $("kTotalInc").append(el("span", "", String(m.total_incidents ?? 0)));
    $("kTotalNote").textContent = `${m.open_incidents ?? 0} open · ${m.total_detections ?? 0} detections`;

    $("kCritInc").textContent = "";
    $("kCritInc").append(el("span", "", String(m.critical_incidents ?? 0)));

    $("kHighInc").textContent = "";
    $("kHighInc").append(el("span", "", String(m.high_incidents ?? 0)));

    $("kMedLowInc").textContent = "";
    $("kMedLowInc").append(el("span", "", String((m.medium_incidents ?? 0) + (m.low_incidents ?? 0))));

    $("kResInc").textContent = "";
    $("kResInc").append(el("span", "", String(m.resolved_incidents ?? 0)));
    $("kPpeNote").textContent = m.compliance_rate !== null && m.compliance_rate !== undefined ? `PPE Compliance: ${m.compliance_rate}%` : "PPE: Waiting for workers";

    $("kActiveCams").textContent = "";
    $("kActiveCams").append(el("span", "", `${m.active_cameras ?? 0}/${m.total_cameras ?? 0}`));
    $("kAlertsNote").textContent = `${m.active_alerts ?? 0} active alerts`;
    $("navAlertCount").textContent = m.active_alerts > 0 ? String(m.active_alerts) : "";

    /* Update Greeting pill, Plant Safety Score Ring & Today's Safety Priority */
    updateGreeting();
    if ($("greetCamPill")) $("greetCamPill").textContent = `${m.active_cameras ?? 0}/${m.total_cameras ?? 0} Cameras Online`;
    if ($("scoreCamTxt")) $("scoreCamTxt").textContent = `${m.active_cameras ?? 0} / ${m.total_cameras ?? 0}`;
    if ($("scoreAlertTxt")) $("scoreAlertTxt").textContent = `${m.active_alerts ?? 0} Active`;
    if ($("scorePpeTxt")) {
      const hasPpe = m.compliance_rate !== null && m.compliance_rate !== undefined;
      $("scorePpeTxt").textContent = hasPpe ? `${m.compliance_rate}%` : "Waiting";
      $("scorePpeTxt").style.color = !hasPpe ? "var(--ink2)" : m.compliance_rate >= 80 ? "var(--ok)" : m.compliance_rate >= 55 ? "var(--warn)" : "var(--bad)";
    }
    const baseScore = m.compliance_rate !== null && m.compliance_rate !== undefined ? Number(m.compliance_rate) : 90;
    const penalty = Math.min(45, (m.active_alerts || 0) * 6 + (m.critical_incidents || 0) > 0 && (m.active_alerts || 0) > 0 ? 10 : 0);
    const safetyScore = Math.max(0, Math.min(100, Math.round(baseScore - penalty)));
    const arc = $("scoreRingArc");
    if (arc) {
      const circ = 326.73;
      arc.setAttribute("stroke-dashoffset", String((circ * (1 - safetyScore / 100)).toFixed(1)));
      arc.setAttribute("stroke", safetyScore >= 80 ? "#15803d" : safetyScore >= 55 ? "#d97706" : "#dc2626");
    }
    if ($("scoreRingVal")) {
      $("scoreRingVal").textContent = String(safetyScore);
      $("scoreRingVal").style.color = safetyScore >= 80 ? "var(--ok)" : safetyScore >= 55 ? "var(--warn)" : "var(--bad)";
    }
    if ($("scoreRingLbl")) $("scoreRingLbl").textContent = safetyScore >= 85 ? "Excellent" : safetyScore >= 70 ? "Good" : safetyScore >= 50 ? "Caution" : "Alert";
    if ($("priorityRiskTag") && $("priorityTitle") && $("priorityDesc")) {
      const aa = m.active_alerts || 0;
      if (aa > 0) {
        $("priorityRiskTag").textContent = aa >= 3 ? "High Risk" : "Moderate Risk";
        $("priorityTitle").textContent = `${aa} active safety alert${aa === 1 ? "" : "s"} need review`;
        $("priorityDesc").textContent = `Check Incident Reports to review captured snapshots and assign corrective actions. ${m.open_incidents || 0} open incident(s) currently tracked.`;
      } else {
        $("priorityRiskTag").textContent = "Low Risk";
        $("priorityTitle").textContent = "All monitored safety zones are clear";
        $("priorityDesc").textContent = `Plant safety score is ${safetyScore}/100 with ${m.active_cameras ?? 0}/${m.total_cameras ?? 0} cameras online.`;
      }
    }

    const charts = m.charts || {};
    renderPieChart("ovPieViolations", charts.by_violation, {
      centerLabel: "Incidents",
      onSliceClick: (item) => jumpToFilteredIncidents({ violation_type: item.key, severity: "", status: "" }),
    });
    renderPieChart("ovPieSeverity", charts.by_severity, {
      centerLabel: "Severity",
      colorMap: SEVERITY_COLORS,
      onSliceClick: (item) => jumpToFilteredIncidents({ severity: item.key, violation_type: "", status: "" }),
    });
    const trend = (charts.daily_trend || []).map((d) => ({ label: d.date.slice(5), value: d.count }));
    renderLineChart("ovTrendChart", trend, { label: "Incidents per day, last 14 days" });
    renderLineChart("anTrendChart", trend, { label: "Incidents per day, last 14 days" });
    renderStackedChart("anStackedChart", charts.daily_severity || []);
    renderColumnChart("anHourChart", (charts.by_hour || []).map((x) => ({ label: String(x.hour).padStart(2, "0"), value: x.count })), { label: "Incidents by hour of day", labelEvery: 3, unit: "Hour " });
    renderBarList("anBarViolations", charts.by_violation, {
      onClick: (item) => jumpToFilteredIncidents({ violation_type: item.key, severity: "", status: "" }),
    });

    renderPieChart("anPieViolations", charts.by_violation, {
      centerLabel: "Violations",
      onSliceClick: (item) => jumpToFilteredIncidents({ violation_type: item.key, severity: "", status: "" }),
    });
    renderPieChart("anPieSeverity", charts.by_severity, {
      centerLabel: "Severity",
      colorMap: SEVERITY_COLORS,
      onSliceClick: (item) => jumpToFilteredIncidents({ severity: item.key, violation_type: "", status: "" }),
    });
    renderPieChart("anPieStatus", charts.by_status, {
      centerLabel: "Lifecycle",
      colorMap: STATUS_COLORS,
      onSliceClick: (item) => jumpToFilteredIncidents({ status: item.key, severity: "", violation_type: "" }),
    });
    renderPieChart("anPieWorkerHealth", charts.worker_health, {
      centerLabel: "Workers",
      colorMap: HEALTH_COLORS,
      onSliceClick: () => show("settings"),
    });

    renderMetricBars(m, charts);
  }

  function renderMetricBars(m, charts) {
    const ppeBars = $("ppeBars");
    ppeBars.textContent = "";
    if (m.compliance_rate === null || m.compliance_rate === undefined) {
      const empty = el("div", "empty");
      empty.append(el("b", "", "No PPE checks yet"));
      ppeBars.appendChild(empty);
    } else {
      [
        ["Overall PPE Compliance", m.compliance_rate],
        ["Safety Helmet Compliance", m.helmet_rate],
        ["Safety Vest Compliance", m.vest_rate],
        ["Safety Gloves Compliance", m.gloves_rate ?? 0],
        ["Safety Mask Compliance", m.mask_rate ?? 0],
      ].forEach(([label, pct]) => {
        const w = el("div", "bar"), row = el("div");
        row.append(el("span", "", label), el("b", "", pct + "%"));
        const tr = el("div", "track"), f = el("div", "fill " + (pct >= 80 ? "ok" : pct >= 50 ? "warn" : "bad"));
        f.style.width = pct + "%";
        tr.appendChild(f);
        w.append(row, tr);
        ppeBars.appendChild(w);
      });
    }

    const scBars = $("siteCamBars");
    scBars.textContent = "";
    const combined = [
      ...(charts.by_site || []).map((x) => ({ label: "Site: " + x.name, count: x.count })),
      ...(charts.by_camera || []).map((x) => ({ label: "Camera: " + x.name, count: x.count })),
      ...(charts.by_area || []).map((x) => ({ label: "Area: " + x.name, count: x.count })),
    ];
    if (!combined.length) {
      const empty = el("div", "empty");
      empty.append(el("b", "", "No site/camera incidents yet"));
      scBars.appendChild(empty);
    } else {
      const max = Math.max(...combined.map((x) => x.count), 1);
      combined.slice(0, 10).forEach((item) => {
        const w = el("div", "bar"), row = el("div");
        row.append(el("span", "", item.label), el("b", "", String(item.count)));
        const tr = el("div", "track"), f = el("div", "fill");
        f.style.width = (item.count / max) * 100 + "%";
        tr.appendChild(f);
        w.append(row, tr);
        scBars.appendChild(w);
      });
    }
  }

  async function loadMetrics() {
    try {
      const m = await j(`/api/metrics?period=${activePeriod}`);
      applyMetrics(m);
      return m;
    } catch (e) {}
  }

  document.querySelectorAll("[data-period]").forEach((b) =>
    b.addEventListener("click", () => {
      activePeriod = b.dataset.period;
      saveUiPrefs({ active_period: activePeriod });
      document.querySelectorAll("[data-period]").forEach((x) => x.classList.toggle("active-filter", x === b));
      loadMetrics();
    })
  );

  function exportCsv() {
    window.location.href = withOrg(`/api/reports/export?period=${activePeriod}`);
  }
  $("btnExportCsv").addEventListener("click", exportCsv);
  $("btnExportCsvInc").addEventListener("click", exportCsv);
  if ($("btnExportCsvRep")) $("btnExportCsvRep").addEventListener("click", exportCsv);
  $("btnPrintReport").addEventListener("click", () => window.print());
  if ($("btnPrintReportRep")) $("btnPrintReportRep").addEventListener("click", () => window.print());
  window.addEventListener("beforeprint", () => {
    const h = $("printHead");
    if (!h) return;
    const active = document.querySelector(".view.active");
    const title = active ? (names[active.id.replace("view-", "")] || "") : "";
    h.textContent = `AI Safety Guardian · ${activeUser ? activeUser.org_name : ""} · ${title} · Printed ${new Date().toLocaleString()}`;
  });

  /* ---------------- Detections ---------------- */
  async function loadDetections() {
    try {
      const r = await j("/api/detections");
      const c = {};
      (r.detections || []).forEach((d) => (c[d.object_name] = (c[d.object_name] || 0) + 1));
      const bars = $("bars");
      bars.textContent = "";
      const entries = Object.entries(c).sort((a, b) => b[1] - a[1]);
      if (!entries.length) {
        const empty = el("div", "empty");
        empty.append(el("b", "", "No object detections yet"));
        bars.appendChild(empty);
        return;
      }
      const max = entries[0][1];
      entries.forEach(([k, v]) => {
        const w = el("div", "bar"), row = el("div");
        row.append(el("span", "", k), el("b", "", String(v)));
        const tr = el("div", "track"), f = el("div", "fill");
        f.style.width = (v / max) * 100 + "%";
        tr.appendChild(f);
        w.append(row, tr);
        bars.appendChild(w);
      });
    } catch (e) {}
  }

  /* ---------------- Cameras & Sites ---------------- */
  function resetCameraForm() {
    if (!$("cameraForm")) return;
    $("camEditId").value = "";
    ["camCode", "camZoneType"].forEach((id) => { if ($(id)) $(id).disabled = false; });
    $("cameraForm").reset();
    $("camAi").checked = true;
    if ($("cam24x7")) $("cam24x7").checked = false;
    if ($("camFormEyebrow")) $("camFormEyebrow").textContent = "Register feed";
    if ($("camFormTitle")) $("camFormTitle").textContent = "Add new camera";
    if ($("camSubmitBtn")) $("camSubmitBtn").textContent = "Add camera";
    if ($("camCancelBtn")) $("camCancelBtn").hidden = true;
    if ($("camUrl")) $("camUrl").placeholder = "http://192.168.1.105:8080/shot.jpg or /video";
  }

  function populateCameraForm(c) {
    if (!$("cameraForm")) return;
    $("camEditId").value = String(c.id);
    $("camCode").value = c.camera_code || "";
    ["camCode", "camZoneType"].forEach((id) => { if ($(id)) $(id).disabled = true; });
    $("camName").value = c.name || "";
    if ($("camSiteName")) $("camSiteName").value = c.site_name || "";
    if ($("camZoneType")) $("camZoneType").value = c.zone_type || "safe";
    $("camArea").value = c.area || "";
    $("camType").value = c.stream_type || "browser";
    $("camUrl").value = "";
    $("camUrl").placeholder = c.stream_url_masked
      ? `Current: ${c.stream_url_masked} (leave blank to keep)`
      : "http://192.168.1.105:8080/shot.jpg or /video";
    $("camAi").checked = !!c.ai_enabled;
    if ($("cam24x7")) $("cam24x7").checked = !!c.monitor_24x7;
    if ($("camFormEyebrow")) $("camFormEyebrow").textContent = "Edit feed";
    if ($("camFormTitle")) $("camFormTitle").textContent = `Edit camera: ${c.camera_code}`;
    if ($("camSubmitBtn")) $("camSubmitBtn").textContent = "Save camera changes";
    if ($("camCancelBtn")) $("camCancelBtn").hidden = false;
    $("cameraForm").scrollIntoView({ behavior: "smooth", block: "nearest" });
    $("camName").focus();
  }

  async function loadCameras() {
    try {
      const r = await j("/api/cameras");
      currentCameras = r.cameras || [];

      const liveSel = $("liveCamSelect");
      const fCam = $("fCamera");
      const zCamSel = $("zoneCamSelect");
      const prevLive = liveSel ? liveSel.value : "";
      const prevF = fCam ? fCam.value : "";
      const prevZ = zCamSel ? zCamSel.value : "";

      if (liveSel) {
        liveSel.textContent = "";
        currentCameras.forEach((c) => {
          const opt = el("option", "", `${c.camera_code} · ${c.name} (${c.area}) [${c.stream_type === "rtsp" ? (c.monitor_24x7 ? "24/7 RTSP" : "RTSP / IP") : "Device"}]`);
          opt.value = String(c.id);
          liveSel.appendChild(opt);
        });
        const wantLive = prevLive || (savedPrefs.live_camera_id ? String(savedPrefs.live_camera_id) : "");
        if (wantLive && Array.from(liveSel.options).some((o) => o.value === wantLive)) liveSel.value = wantLive;
      }
      if (zCamSel) {
        zCamSel.textContent = "";
        zCamSel.appendChild(el("option", "", "All Cameras (3 Zones)")).value = "";
        currentCameras.forEach((c) => {
          const opt = el("option", "", `${c.camera_code} · ${c.name}`);
          opt.value = String(c.id);
          zCamSel.appendChild(opt);
        });
        const wantZ = prevZ || (savedPrefs.zone_camera_id ? String(savedPrefs.zone_camera_id) : "");
        if (wantZ && Array.from(zCamSel.options).some((o) => o.value === wantZ)) zCamSel.value = wantZ;
      }
      if (fCam) {
        fCam.textContent = "";
        fCam.appendChild(el("option", "", "All cameras")).value = "";
        currentCameras.forEach((c) => {
          const opt = el("option", "", `${c.camera_code} · ${c.name}`);
          opt.value = String(c.id);
          fCam.appendChild(opt);
        });
        if (prevF) fCam.value = prevF;
      }

      const healthBody = $("liveCamHealthBody");
      if (healthBody) {
        healthBody.textContent = "";
        currentCameras.forEach((c) => {
          const tr = document.createElement("tr");
          tr.append(
            el("td", "", c.camera_code),
            el("td", "", c.name),
            el("td", "", c.site_name || "Site"),
            el("td", "", c.area),
            el("td", "", c.stream_type === "rtsp" ? "IP camera" : "This device")
          );
          const tdConn = el("td");
          tdConn.append(el("span", "pill " + (c.status === "online" ? "ok" : "bad"), c.status.toUpperCase()));
          const tdAi = el("td");
          tdAi.append(el("span", "pill " + (c.ai_enabled ? "ok" : "muted"), c.ai_enabled ? "ACTIVE" : "PAUSED"));
          tr.append(tdConn, tdAi, el("td", "", c.last_incident_at ? fmtTime(c.last_incident_at) : "None"));
          healthBody.appendChild(tr);
        });
      }

      const tbody = $("camerasTbody");
      if (tbody) {
        tbody.textContent = "";
        if (!currentCameras.length) {
          const tr = document.createElement("tr"), td = document.createElement("td");
          td.colSpan = 7;
          td.className = "empty";
          td.append(el("b", "", "No cameras registered"));
          tr.appendChild(td);
          tbody.appendChild(tr);
          return;
        }
        currentCameras.forEach((c) => {
          const tr = document.createElement("tr");
          tr.append(
            el("td", "", c.camera_code),
            el("td", "", c.name),
            el("td", "", `${c.site_name || ""} · ${c.area}`),
            (() => {
              const td = el("td"), on = cameraIsRunning(c);
              const b = el("button", "btn sm" + (on ? " primary" : ""), on ? "Stop" : "Start");
              b.type = "button";
              b.addEventListener("click", () => toggleCameraRun(c));
              td.appendChild(b);
              if (c.stream_type === "rtsp" && c.stream_url_masked) td.appendChild(el("div", "incident-meta", c.stream_url_masked));
              return td;
            })()
          );
          const tdSt = el("td");
          tdSt.append(el("span", "pill " + (c.status === "online" ? "ok" : "bad"), c.status.toUpperCase()));
          const tdAi = el("td");
          tdAi.append(
            el("span", "pill " + (c.ai_enabled ? "ok" : "muted"), c.ai_enabled ? "AI ON" : "AI OFF"),
            c.monitor_24x7 ? " " : "",
            c.monitor_24x7 ? el("span", "pill " + (c.bg_running ? "ok" : "warn"), c.bg_running ? "24/7 LIVE" : "24/7 ON") : ""
          );
          const tdAct = el("td");
          const grp = el("div", "group");

          const btnEdit = el("button", "btn sm", "Edit");
          btnEdit.type = "button";
          btnEdit.addEventListener("click", () => populateCameraForm(c));
          grp.appendChild(btnEdit);

          if (c.stream_type === "rtsp") {
            const btn24 = el("button", "btn sm " + (c.monitor_24x7 ? "primary" : ""), c.monitor_24x7 ? "Stop 24/7" : "Start 24/7");
            btn24.type = "button";
            btn24.addEventListener("click", async () => {
              try {
                await j(`/api/cameras/${c.id}`, {
                  method: "PUT",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ monitor_24x7: !c.monitor_24x7, ai_enabled: true }),
                });
                await loadCameras();
                wallSync();
                toast(`${!c.monitor_24x7 ? "Started" : "Stopped"} 24/7 background monitoring for ${c.camera_code}`);
              } catch (e) {
                toast(e.message);
              }
            });
            const btnBr = el("button", "btn sm", "Use Browser");
            btnBr.type = "button";
            btnBr.addEventListener("click", async () => {
              try {
                await j(`/api/cameras/${c.id}`, {
                  method: "PUT",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ stream_type: "browser", monitor_24x7: false, ai_enabled: true }),
                });
                await loadCameras();
                if (wallOn) await ensureWallBrowserStream();
                wallSync();
                toast(`${c.camera_code} switched to Browser webcam`);
              } catch (e) {
                toast(e.message);
              }
            });
            /* Start / Stop now lives in the Run column */
          }

          const btnAi = el("button", "btn sm", c.ai_enabled ? "Pause AI" : "Enable AI");
          btnAi.type = "button";
          btnAi.addEventListener("click", async () => {
            try {
              await j(`/api/cameras/${c.id}`, {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ ai_enabled: !c.ai_enabled }),
              });
              await loadCameras();
              wallSync();
              toast(`AI monitoring ${!c.ai_enabled ? "enabled" : "paused"} for ${c.camera_code}`);
            } catch (e) {
              toast(e.message);
            }
          });

          const btnStat = el("button", "btn sm", c.status === "online" ? "Set Offline" : "Set Online");
          btnStat.type = "button";
          btnStat.addEventListener("click", async () => {
            try {
              await j(`/api/cameras/${c.id}`, {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ status: c.status === "online" ? "offline" : "online" }),
              });
              await loadCameras();
              wallSync();
              loadMetrics();
            } catch (e) {
              toast(e.message);
            }
          });

          const btnDel = el("button", "btn sm danger", "Delete");
          btnDel.type = "button";
          btnDel.addEventListener("click", async () => {
            if (!window.confirm(`Delete camera "${c.camera_code} · ${c.name}"?\nIts zones and settings will be removed. This cannot be undone.`)) return;
            try {
              await j(`/api/cameras/${c.id}`, { method: "DELETE" });
              if ($("camEditId") && $("camEditId").value === String(c.id)) resetCameraForm();
              await loadCameras();
              loadZones();
              wallSync();
              loadMetrics();
              loadDetections();
              toast(`Removed ${c.camera_code} and its zone(s)`);
            } catch (e) {
              toast(e.message);
            }
          });

          grp.append(btnAi, btnStat, btnDel);
          tdAct.appendChild(grp);
          tr.append(tdSt, tdAi, tdAct);
          tbody.appendChild(tr);
        });
      }
    } catch (e) {}
  }

  $("cameraForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const editId = $("camEditId") ? $("camEditId").value : "";
    const urlVal = $("camUrl").value.trim();
    let streamTypeVal = $("camType").value;
    if (urlVal && streamTypeVal === "browser" && /^(https?|rtsps?):\/\//i.test(urlVal)) {
      streamTypeVal = "rtsp";
      $("camType").value = "rtsp";
    }
    const payload = {
      camera_code: $("camCode").value,
      name: $("camName").value,
      site_name: $("camSiteName") ? $("camSiteName").value.trim() : "",
      zone_type: $("camZoneType") ? $("camZoneType").value : "safe",
      area: $("camArea").value,
      stream_type: streamTypeVal,
      ai_enabled: $("camAi").checked,
      monitor_24x7: $("cam24x7") ? $("cam24x7").checked : false,
    };
    if (urlVal || !editId) {
      payload.stream_url = urlVal;
    }
    try {
      const endpoint = editId ? `/api/cameras/${editId}` : "/api/cameras";
      const method = editId ? "PUT" : "POST";
      await j(endpoint, {
        method,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      resetCameraForm();
      await loadCameras();
      
      wallSync();
      loadZones();
      loadMetrics();
      toast(editId ? "Camera updated" : "Camera added");
    } catch (err) {
      toast(err.message || (editId ? "Could not update camera" : "Could not add camera"));
    }
  });
  if ($("camCancelBtn")) {
    $("camCancelBtn").addEventListener("click", resetCameraForm);
  }
  if ($("camType")) {
    $("camType").addEventListener("change", () => {
      if ($("camType").value === "browser" && $("cam24x7")) $("cam24x7").checked = false;
    });
  }

  /* ---------------- Live camera wall (inside Cameras & Sites) ---------------- */
  const wallTiles = new Map();
  let wallOn = false, wallTimer = null;
  let wallBrowserStream = null, wallBrowserErr = "";
  const wallVideo = document.createElement("video");
  wallVideo.setAttribute("playsinline", "");
  wallVideo.muted = true;
  const wallCanvas = document.createElement("canvas");
  wallCanvas.width = 640;
  wallCanvas.height = 480;
  const wallCtx = wallCanvas.getContext("2d");
  let wallProcessQueue = Promise.resolve();

  const wallLen = (x) => (Array.isArray(x) ? x.length : Number(x) || 0);
  const wallMode = (c) => {
    if (c.status === "offline") return "offline";
    if (c.stream_type !== "rtsp") return "browser";
    if (c.monitor_24x7) return "ai24x7";
    return "preview";
  };

  function updateWallBrowserBtn() {
    const b = $("btnWallBrowser");
    if (!b) return;
    const active = (running && stream && cam.readyState >= 2) || !!wallBrowserStream;
    b.textContent = wallCamOn.size ? "Stop all" : "Start all";
    b.classList.toggle("primary", active);
  }

  function getWallVideoSource() {
    if (running && stream && cam.readyState >= 2 && cam.videoWidth > 0) return cam;
    if (wallBrowserStream && wallVideo.readyState >= 2 && wallVideo.videoWidth > 0) return wallVideo;
    return null;
  }

  async function ensureWallBrowserStream() {
    if (running && stream) {
      wallBrowserErr = "";
      updateWallBrowserBtn();
      return true;
    }
    if (wallBrowserStream) {
      wallBrowserErr = "";
      updateWallBrowserBtn();
      return true;
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      wallBrowserErr = "Browser camera needs HTTPS or localhost.";
      updateWallBrowserBtn();
      return false;
    }
    try {
      if (running) stopMonitoring(true);
      wallBrowserStream = await acquireCameraStream(selectedDeviceId, facingMode);
      wallVideo.srcObject = wallBrowserStream;
      await wallVideo.play();
      wallBrowserErr = "";
      updateWallBrowserBtn();
      return true;
    } catch (e) {
      const denied = e.name === "NotAllowedError", used = e.name === "NotReadableError", none = e.name === "NotFoundError";
      wallBrowserErr = denied
        ? "Camera permission denied."
        : used
        ? "Camera in use by another app."
        : none
        ? "No webcam found on this device."
        : "Browser camera unavailable.";
      updateWallBrowserBtn();
      return false;
    }
  }

  function stopWallBrowserStream() {
    if (wallBrowserStream) {
      wallBrowserStream.getTracks().forEach((tr) => tr.stop());
      wallBrowserStream = null;
    }
    wallVideo.srcObject = null;
    updateWallBrowserBtn();
  }

  if ($("btnWallBrowser")) {
    $("btnWallBrowser").addEventListener("click", toggleAllBrowserCams);
    const _oldWallButton = (async () => { /* replaced by toggleAllBrowserCams */
      if (wallBrowserStream) {
        stopWallBrowserStream();
        wallTiles.forEach((t) => {
          if (wallMode(t.cam) === "browser") {
            t.img.style.display = "none";
            t.ph.style.display = "block";
            t.ph.textContent = "Browser camera paused. Click Start Browser Cams to resume.";
            wallState(t, false, "Paused");
          }
        });
        wallSummary();
        return;
      }
      const ok = await ensureWallBrowserStream();
      if (!ok && wallBrowserErr) toast(wallBrowserErr);
      wallTiles.forEach((t) => {
        if (wallMode(t.cam) === "browser") {
          clearTimeout(t.timer);
          wallLoop(t);
        }
      });
    });
  }

  function wallSummary() {
    let on = 0, ai = 0, w = 0, v = 0;
    wallTiles.forEach((t) => {
      const m = wallMode(t.cam);
      if (t.live) on++;
      if ((m === "ai24x7" || m === "rtsp_live" || m === "browser") && t.cam.ai_enabled) {
        ai++;
        if (t.live) { w += t.w; v += t.v; }
      }
    });
    const s = $("wallSummary");
    if (s) s.textContent = wallTiles.size ? `${on} of ${wallTiles.size} cameras capturing · ${ai} AI-enabled · ${w} workers in frames · ${v} violations right now` : "No cameras yet. Add one below.";
  }

  function wallPaint(t) {
    const c = t.cam, m = wallMode(c);
    const idx = currentCameras.findIndex((x) => x.id === c.id) + 1;
    t.nm.textContent = idx ? `Cam ${idx} · ${c.name}` : c.name;
    if (t.actRun) {
      const on = cameraIsRunning(c);
      t.actRun.textContent = on ? "Stop" : "Start";
      t.actRun.classList.toggle("primary", on);
      t.actRun.hidden = c.status === "offline";
    }
    t.sub.textContent = `${c.camera_code} · ${c.area || ""}`;
    t.mo.textContent =
      m === "ai24x7" ? "AI 24/7" :
      m === "rtsp_live" ? "IP AI Live" :
      m === "preview" ? "IP Preview" :
      m === "browser" ? (c.ai_enabled ? "AI on this device" : "This device") :
      "Offline";
  }

  function wallState(t, live, label) {
    t.live = live;
    t.st.textContent = (live ? "● " : "○ ") + label;
    t.st.classList.toggle("on", live);
  }

  function wallMake(camObj) {
    const root = el("div", "wall-tile"), vid = el("div", "wall-vid"), img = el("img"), ph = el("div", "wall-ph", "Connecting…");
    const st = el("span", "wall-badge l", "○ Connecting"), mo = el("span", "wall-badge r"), ts = el("span", "wall-badge b");
    vid.append(img, ph, st, mo, ts);
    const meta = el("div", "wall-meta"), left = el("div"), right = el("div", "wall-counts");
    const nm = el("b"), sub = el("small");
    left.append(nm, sub);
    const acts = el("div", "wall-acts"), actRun = el("button", "btn sm", "Start"), actEdit = el("button", "btn sm", "Edit");
    actRun.type = "button";
    actEdit.type = "button";
    acts.append(actRun);
    meta.append(left, right, acts);
    root.append(vid, meta);
    const t = { cam: camObj, root, img, ph, st, mo, ts, nm, sub, right, actRun, live: false, blob: null, timer: null, w: 0, v: 0 };
    vid.addEventListener("click", () => {
      const s = $("liveCamSelect");
      if (s) s.value = String(t.cam.id);
      show("monitoring");
      toast(`${t.cam.camera_code} selected in Live monitoring`);
    });
    actRun.addEventListener("click", () => toggleCameraRun(t.cam));
    
    wallTiles.set(camObj.id, t);
    $("wallGrid").appendChild(root);
    wallPaint(t);
    wallLoop(t);
    return t;
  }

  function wallApplyAiPayload(t, r) {
    if (!r || !r.image) return false;
    t.img.src = "data:image/jpeg;base64," + r.image;
    t.img.style.display = "block";
    t.ph.style.display = "none";
    t.w = wallLen(r.workers);
    t.v = wallLen(r.violations);
    t.right.textContent = r.ai_paused
      ? "AI paused (raw feed)"
      : `${t.w} worker${t.w === 1 ? "" : "s"} · ${t.v ? t.v + " violation" + (t.v === 1 ? "" : "s") : "all clear"}`;
    t.right.classList.toggle("bad", t.v > 0);
    t.root.classList.toggle("alerting", t.v > 0);
    t.ts.textContent = new Date().toLocaleTimeString();
    wallState(t, true, "Capturing");
    if (r.new_events_logged > 0) {
      loadIncidents();
      loadAlerts();
    }
    return true;
  }

  async function wallLoop(t) {
    if (!wallOn || wallTiles.get(t.cam.id) !== t) return;
    const c = t.cam, m = wallMode(c);
    let delay = 2200;
    try {
      if (m === "offline") {
        t.img.style.display = "none";
        t.ph.style.display = "block";
        t.ph.textContent = "Camera is marked Offline.";
        t.right.textContent = "Offline";
        t.right.classList.remove("bad");
        t.root.classList.remove("alerting");
        wallState(t, false, "Offline");
        delay = 8000;
      } else if (m === "browser" && !wallCamOn.has(c.id)) {
        t.img.style.display = "none";
        t.ph.style.display = "block";
        t.ph.textContent = "Stopped";
        t.right.textContent = "";
        t.right.classList.remove("bad");
        t.root.classList.remove("alerting");
        wallState(t, false, "Stopped");
        delay = 2500;
      } else if (m === "browser") {
        let srcVideo = getWallVideoSource();
        if (!srcVideo && !wallBrowserErr) { await ensureWallBrowserStream(); srcVideo = getWallVideoSource(); }
        if (!srcVideo) {
          t.img.style.display = "none";
          t.ph.style.display = "block";
          t.ph.textContent = wallBrowserErr || "Starting camera…";
          wallState(t, false, "No camera");
          delay = 3500;
        } else {
          const r = await (wallProcessQueue = wallProcessQueue.catch(() => {}).then(async () => {
            if (!wallOn || wallTiles.get(t.cam.id) !== t) return null;
            const liveSrc = getWallVideoSource();
            if (!liveSrc) return null;
            drawVideoFit(liveSrc, wallCtx, 640, 480);
            return j("/api/process_frame", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ image: wallCanvas.toDataURL("image/jpeg", 0.7), camera_id: c.id }),
            });
          }));
          if (!wallOn || wallTiles.get(t.cam.id) !== t) return;
          if (r && wallApplyAiPayload(t, r)) {
            delay = 1100;
          } else {
            t.ph.style.display = "block";
            t.ph.textContent = "Waiting for browser frame…";
            wallState(t, false, "Starting");
            delay = 1500;
          }
        }
      } else if (m === "ai24x7") {
        const r = await j(`/api/cameras/${c.id}/latest_frame`);
        if (!wallOn || wallTiles.get(t.cam.id) !== t) return;
        if (wallApplyAiPayload(t, r)) {
          delay = 1500;
        } else {
          t.ph.style.display = "block";
          t.ph.textContent = r.error || "Waiting for the first frame…";
          wallState(t, false, "Starting");
        }
      } else if (m === "rtsp_live") {
        const r = await j(`/api/cameras/${c.id}/pull_frame`, { method: "POST" });
        if (!wallOn || wallTiles.get(t.cam.id) !== t) return;
        if (wallApplyAiPayload(t, r)) {
          delay = 1500;
        } else {
          t.ph.style.display = "block";
          t.ph.textContent = r.error || "Waiting for IP stream…";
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
        t.right.textContent = "Preview only (AI paused)";
        t.right.classList.remove("bad");
        t.root.classList.remove("alerting");
        t.ts.textContent = new Date().toLocaleTimeString();
        wallState(t, true, "Capturing");
      }
    } catch (e) {
      t.img.style.display = "none";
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

  async function startWall() {
    if (wallOn) return;
    wallOn = true;
    await loadCameras();
    if (!wallOn) return;
    if (false) { /* device cameras now start from their own Start button */
      await ensureWallBrowserStream();
    }
    if (!wallOn) return;
    wallSync();
    wallTimer = setInterval(() => loadCameras().then(wallSync), 20000);
  }

  function stopWall() {
    wallOn = false;
    clearInterval(wallTimer);
    stopWallBrowserStream();
    wallTiles.forEach((t) => { clearTimeout(t.timer); if (t.blob) URL.revokeObjectURL(t.blob); t.root.remove(); });
    wallTiles.clear();
  }

  if ($("liveCamSelect")) {
    $("liveCamSelect").addEventListener("change", () => saveUiPrefs({ live_camera_id: $("liveCamSelect").value }));
  }

  document.querySelectorAll("[data-wall-cols]").forEach((b) =>
    b.addEventListener("click", () => {
      document.querySelectorAll("[data-wall-cols]").forEach((x) => x.classList.toggle("active-filter", x === b));
      $("wallGrid").style.setProperty("--cols", b.dataset.wallCols);
      saveUiPrefs({ wall_cols: b.dataset.wallCols });
    })
  );

  /* camera setup v3 */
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
    saveUiPrefs({ cams_on: Array.from(wallCamOn).join(",") });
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

  /* ---------------- Worker register (attendance from badge scans) ---------------- */
  let registerRows = [];
  let registerDailyRows = [];
  const regTime = fmtTime;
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
      registerDailyRows = r.daily_visits || [];
      $("regInside").textContent = "";
      $("regInside").append(el("span", "", String(r.inside_now || 0)));
      $("regTotal").textContent = "";
      $("regTotal").append(el("span", "", String(registerRows.length)));
      if ($("regVisitDays")) {
        $("regVisitDays").textContent = "";
        $("regVisitDays").append(el("span", "", String(r.total_visit_days ?? 0)));
      }
      if ($("regVisitsTillDate")) {
        $("regVisitsTillDate").textContent = "";
        $("regVisitsTillDate").append(el("span", "", String(r.total_visits_till_date ?? 0)));
      }
      if ($("ahInside")) { $("ahInside").textContent = ""; $("ahInside").append(el("span", "", String(r.inside_now || 0))); }
      if ($("ahTotal")) { $("ahTotal").textContent = ""; $("ahTotal").append(el("span", "", String(registerRows.length))); }
      if ($("ahVisitDays")) { $("ahVisitDays").textContent = ""; $("ahVisitDays").append(el("span", "", String(r.total_visit_days ?? 0))); }
      if ($("ahVisitsTillDate")) { $("ahVisitsTillDate").textContent = ""; $("ahVisitsTillDate").append(el("span", "", String(r.total_visits_till_date ?? 0))); }
      renderRegister();
      renderRegisterDaily();
    } catch (e) {}
  }

  function renderRegister() {
    const tbody = $("registerTbody");
    tbody.textContent = "";
    const q = ($("regSearch").value || "").trim().toLowerCase();
    const rows = registerRows.filter((w) => !q || [w.employee_code, w.full_name, w.department].some((v) => (v || "").toLowerCase().includes(q)));
    if (!rows.length) {
      const tr = document.createElement("tr"), td = document.createElement("td");
      td.colSpan = 11;
      td.className = "empty";
      td.append(el("b", "", "No workers found"));
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }
    rows.forEach((w) => {
      const tr = document.createElement("tr");
      tr.className = "clickable";
      const tdSt = el("td");
      tdSt.append(el("span", "pill " + (w.inside_now ? "ok" : "muted"), w.checked_in ? "INSIDE · ON" : w.inside_now ? "INSIDE" : "OUTSIDE"));
      const tdTime = el("td");
      tdTime.append(el("b", "", w.total_time));
      const tdAct = el("td");
      const actGrp = el("div", "group");
      /* one button: worker is inside -> Check out, worker is outside -> Check in */
      const inside = !!w.inside_now;
      const btnChk = el("button", "btn sm " + (inside ? "danger" : "primary"), inside ? "Check out" : "Check in");
      btnChk.type = "button";
      btnChk.addEventListener("click", async (ev) => {
        ev.stopPropagation();
        btnChk.disabled = true;
        try {
          await j(inside ? "/api/attendance/check_out" : "/api/attendance/check_in", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ worker_id: w.id }),
          });
          toast(inside ? `${w.full_name} checked out (out from work)` : `${w.full_name} checked in (going to work)`);
          await loadRegister();
          loadSettings();
        } catch (err) {
          btnChk.disabled = false;
          toast(err.message || (inside ? "Could not check out" : "Could not check in"));
        }
      });
      actGrp.append(btnChk);
      tdAct.appendChild(actGrp);
      const daysN = Number(w.visit_days || 0);
      const tdDays = el("td", "", `${daysN} ${daysN === 1 ? "day" : "days"}`);
      const tdTillDate = el("td");
      tdTillDate.append(el("b", "", String(w.total_visits_till_date ?? w.visits ?? 0)));
      tr.append(el("td", "", w.employee_code), el("td", "", w.full_name), el("td", "", w.department || ""), tdSt, el("td", "", String(w.visits)), tdDays, tdTillDate, el("td", "conf", regTime(w.first_in)), el("td", "conf", regTime(w.last_out)), tdTime, tdAct);
      tr.addEventListener("click", () => toggleRegisterSessions(tr, w));
      tbody.appendChild(tr);
    });
  }

  async function toggleRegisterSessions(tr, w) {
    const next = tr.nextElementSibling;
    if (next && next.classList.contains("reg-detail")) { next.remove(); return; }
    const d = document.createElement("tr"), td = document.createElement("td");
    d.className = "reg-detail";
    td.colSpan = 11;
    td.textContent = "Loading…";
    d.appendChild(td);
    tr.after(d);
    try {
      const tz = -new Date().getTimezoneOffset();
      const r = await j(`/api/attendance/worker/${w.id}?tz=${tz}`);
      td.textContent = "";
      const daily = r.daily_history || [];
      if (daily.length) {
        const hdr = el("div", "eyebrow", "Stored daily visits & cumulative total till day");
        hdr.style.marginBottom = "6px";
        td.appendChild(hdr);
        daily.forEach((dh) => {
          td.appendChild(el("div", "", `${dh.visit_date}: ${dh.visits_count} visit(s) · Total till day: ${dh.total_visits_till_day} (${dh.total_time})`));
        });
      }
      if (!r.sessions.length) {
        if (!daily.length) td.textContent = "No visits recorded yet.";
        return;
      }
      const shdr = el("div", "eyebrow", "Session check-in / check-out log");
      shdr.style.marginTop = daily.length ? "10px" : "0";
      shdr.style.marginBottom = "4px";
      td.appendChild(shdr);
      r.sessions.forEach((s) => td.appendChild(el("div", "", `${regTime(s.check_in)}  →  ${s.inside_now ? "still inside" : regTime(s.check_out)}   (${s.duration}, ${s.source})`)));
    } catch (e) {
      td.textContent = e.message || "Could not load history";
    }
  }

  function renderRegisterDaily() {
    const tbody = $("registerDailyTbody");
    if (!tbody) return;
    tbody.textContent = "";
    const q = ($("regSearch").value || "").trim().toLowerCase();
    const rows = registerDailyRows.filter((d) => !q || [d.employee_code, d.full_name, d.visit_date].some((v) => (v || "").toLowerCase().includes(q)));
    if (!rows.length) {
      const tr = document.createElement("tr"), td = document.createElement("td");
      td.colSpan = 8;
      td.className = "empty";
      td.append(el("b", "", "No daily visit records yet"));
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }
    rows.forEach((d) => {
      const tr = document.createElement("tr");
      const tdTill = el("td");
      tdTill.append(el("b", "", String(d.total_visits_till_day ?? 0)));
      tr.append(
        el("td", "conf", d.visit_date),
        el("td", "", d.employee_code),
        el("td", "", d.full_name),
        el("td", "", String(d.visits_count ?? 0)),
        tdTill,
        el("td", "conf", regTime(d.first_in)),
        el("td", "conf", regTime(d.last_out)),
        el("td", "", d.total_time || "0h 00m")
      );
      tbody.appendChild(tr);
    });
  }

  function localDateStr(d) {
    return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
  }

  if ($("regDaysRange")) {
    $("regDaysRange").addEventListener("change", () => {
      const val = $("regDaysRange").value;
      const now = new Date();
      if (val === "all") {
        $("regFrom").value = "";
        $("regTo").value = "";
      } else if (val === "month") {
        const start = new Date(now.getFullYear(), now.getMonth(), 1);
        $("regFrom").value = localDateStr(start);
        $("regTo").value = localDateStr(now);
      } else {
        const days = Math.max(1, parseInt(val, 10) || 1);
        const start = new Date(now);
        start.setDate(now.getDate() - (days - 1));
        $("regFrom").value = localDateStr(start);
        $("regTo").value = localDateStr(now);
      }
      loadRegister();
    });
  }

  if ($("btnRefreshAttendanceHours")) $("btnRefreshAttendanceHours").addEventListener("click", loadRegister);

  $("btnRegApply").addEventListener("click", loadRegister);
  $("regSearch").addEventListener("input", () => { renderRegister(); renderRegisterDaily(); });
  $("btnRegClear").addEventListener("click", () => {
    if ($("regDaysRange")) $("regDaysRange").value = "all";
    $("regFrom").value = "";
    $("regTo").value = "";
    $("regSearch").value = "";
    loadRegister();
  });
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

  /* ---------------- Incidents, Alerts, Evidence & Corrective Actions ---------------- */
  async function loadAlerts() {
    try {
      const r = await j("/api/alerts");
      const feed = $("alertsFeed");
      feed.textContent = "";
      if (!r.alerts.length) {
        const empty = el("div", "empty");
        empty.append(el("b", "", "No alerts recorded"));
        feed.appendChild(empty);
        return;
      }
      r.alerts.slice(0, 12).forEach((a) => {
        const row = el("div", "incident-row");
        const left = el("div");
        const sevCls = a.severity === "critical" ? "bad" : a.severity === "high" ? "warn" : a.severity === "low" ? "low" : "warn";
        left.append(
          el("span", "pill " + (a.status === "active" ? "bad" : "muted"), a.status.toUpperCase()),
          " ",
          el("span", "pill " + sevCls, (a.severity || "high").toUpperCase()),
          el("b", "", " " + a.message),
          el("div", "incident-meta", `${a.alert_type} · ${fmtTime(a.created_at)}`)
        );
        row.appendChild(left);
        const right = el("div", "group");
        if (a.incident_id) {
          const btnInv = el("button", "btn sm", "Investigate");
          btnInv.addEventListener("click", () => openIncidentModal(a.incident_id));
          right.appendChild(btnInv);
        }
        if (a.status === "active") {
          const btnAck = el("button", "btn sm", "Acknowledge");
          btnAck.addEventListener("click", async () => {
            await j(`/api/alerts/${a.id}/acknowledge`, { method: "POST" });
            loadAlerts();
            loadMetrics();
          });
          right.appendChild(btnAck);
        }
        row.appendChild(right);
        feed.appendChild(row);
      });
    } catch (e) {}
  }

  function buildIncidentQuery() {
    const p = new URLSearchParams();
    if ($("fStatus").value) p.set("status", $("fStatus").value);
    if ($("fSeverity").value) p.set("severity", $("fSeverity").value);
    if ($("fViolation").value) p.set("violation_type", $("fViolation").value);
    if ($("fCamera").value) p.set("camera_id", $("fCamera").value);
    if ($("fDateFrom").value) p.set("date_from", $("fDateFrom").value);
    if ($("fDateTo").value) p.set("date_to", $("fDateTo").value);
    const qs = p.toString();
    return qs ? `/api/incidents?${qs}` : "/api/incidents";
  }

  function sevPillClass(sev) {
    if (sev === "critical") return "bad";
    if (sev === "high" || sev === "medium") return "warn";
    return "low";
  }
  function statusPillClass(st) {
    if (st === "resolved" || st === "closed" || st === "false_alarm") return "ok";
    if (st === "action_taken") return "low";
    if (st === "investigating") return "warn";
    return "bad";
  }

  async function loadIncidents() {
    try {
      const r = await j(buildIncidentQuery());
      const incidents = r.incidents || [];

      const ov = $("overviewIncidents");
      ov.textContent = "";
      if (!incidents.length) {
        const li = el("li", "empty"), sp = el("span");
        sp.append(el("b", "", "No safety incidents"));
        li.appendChild(sp);
        ov.appendChild(li);
      } else {
        incidents.slice(0, 6).forEach((inc) => {
          const li = el("li");
          li.style.cursor = "pointer";
          const left = el("span");
          left.append(el("span", "pill " + sevPillClass(inc.severity), inc.severity.toUpperCase()), " ", `${inc.incident_code} · ${inc.title}`);
          const right = el("span", "conf", `${inc.status.toUpperCase()} · ${fmtTime(inc.created_at)}`);
          li.append(left, right);
          li.addEventListener("click", () => openIncidentModal(inc.id));
          ov.appendChild(li);
        });
      }

      const tbody = $("incidentsTbody");
      tbody.textContent = "";
      if (!incidents.length) {
        const tr = document.createElement("tr"), td = document.createElement("td");
        td.colSpan = 9;
        td.className = "empty";
        td.append(el("b", "", "No incidents match your filters"));
        tr.appendChild(td);
        tbody.appendChild(tr);
        return;
      }
      incidents.forEach((inc) => {
        const tr = document.createElement("tr");
        tr.className = "clickable";
        tr.addEventListener("click", () => openIncidentModal(inc.id));

        const tdId = el("td");
        tdId.append(el("b", "", inc.incident_code));
        const tdViol = el("td", "", inc.title);
        const tdWorker = el("td", "", inc.worker_label || "Frame Worker");
        const tdLoc = el("td", "", `${inc.site_name || ""} · ${inc.area} (${inc.camera_code || "CAM"})`);
        const tdSev = el("td");
        tdSev.append(el("span", "pill " + sevPillClass(inc.severity), inc.severity.toUpperCase()));
        const tdEv = el("td", "", `${inc.has_evidence ? "Captured" : "None"} · ${inc.action_count || 0} actions`);
        const tdSt = el("td");
        tdSt.append(el("span", "pill " + statusPillClass(inc.status), inc.status.replace("_", " ").toUpperCase()));
        const tdAct = el("td");
        const btnInv = el("button", "btn sm", inc.assigned_to ? "Investigating" : "Assign investigation");
        btnInv.type = "button";
        btnInv.addEventListener("click", (ev) => { ev.stopPropagation(); openIncidentModal(inc.id); });
        tdAct.appendChild(btnInv);
        const tdTime = el("td", "conf", fmtTime(inc.created_at));

        tr.append(tdId, tdViol, tdWorker, tdLoc, tdSev, tdEv, tdSt, tdAct, tdTime);
        tbody.appendChild(tr);
      });
    } catch (e) {}
  }

  $("btnApplyFilters").addEventListener("click", loadIncidents);
  $("btnClearFilters").addEventListener("click", () => {
    ["fStatus", "fSeverity", "fViolation", "fCamera", "fDateFrom", "fDateTo"].forEach((id) => ($(id).value = ""));
    loadIncidents();
  });
  $("refreshAlerts").addEventListener("click", loadAlerts);
  $("btnAckAll").addEventListener("click", async () => {
    await j("/api/alerts/acknowledge_all", { method: "POST" });
    toast("All alerts acknowledged");
    loadAlerts();
    loadMetrics();
  });
  $("btnResolveAll").addEventListener("click", async () => {
    if (!window.confirm("Resolve ALL open incidents?")) return;
    await j("/api/incidents/clear", { method: "POST" });
    toast("All open incidents resolved");
    loadIncidents();
    loadMetrics();
  });

  async function openIncidentModal(incidentId) {
    currentIncidentId = incidentId;
    try {
      const data = await j(`/api/incidents/${incidentId}`);
      const inc = data.incident;
      $("modMeta").textContent = `${inc.incident_code} · ${inc.company_name || ""} · ${fmtTime(inc.created_at)}`;
      $("modTitle").textContent = inc.title;
      [$("modStatusSel"), $("actNewStatus")].forEach((sel) => {
        if (sel && !Array.from(sel.options).some((o) => o.value === "false_alarm")) {
          const o = el("option", "", "False alarm");
          o.value = "false_alarm";
          sel.appendChild(o);
        }
      });
      $("modStatusSel").value = inc.status;
      $("actPerson").value = activeUser ? activeUser.full_name : "Safety Officer";

      const evGrid = $("modEvidence");
      evGrid.textContent = "";
      if (data.evidence) {
        [
          ["Annotated Detection Evidence", withOrg(`/api/evidence/${inc.id}/annotated?t=${Date.now()}`)],
          ["Original Captured Frame", withOrg(`/api/evidence/${inc.id}/raw?t=${Date.now()}`)],
        ].forEach(([title, src]) => {
          const box = el("div", "ev-box");
          const hdr = document.createElement("header");
          hdr.textContent = title;
          const img = document.createElement("img");
          img.src = src;
          img.alt = title;
          box.append(hdr, img);
          evGrid.appendChild(box);
        });
      } else {
        const empty = el("div", "empty");
        empty.style.gridColumn = "1/-1";
        empty.append(el("b", "", "No screenshot attached"));
        evGrid.appendChild(empty);
      }

      const kv = $("modKv");
      kv.textContent = "";
      [
        ["Worker", inc.worker_label || "Frame Worker"],
        ["Severity", inc.severity.toUpperCase()],
        ["Status", inc.status.replace("_", " ").toUpperCase()],
        ["Site / Area", `${inc.site_name || ""} · ${inc.area}`],
        ["Camera", `${inc.camera_code || ""} (${inc.camera_name || ""})`],
        ["Confidence", `${inc.confidence || 0}%`],
        ["Acknowledged By", inc.acknowledged_by ? `${inc.acknowledged_by} (${fmtTime(inc.acknowledged_at)})` : "Pending"],
        ["Assigned To", inc.assigned_to || "Unassigned"],
        ["Closure Approval", inc.closure_approved_by ? `${inc.closure_approved_by} (${fmtTime(inc.closure_approved_at)})` : "Pending"],
        ["Description", inc.description || "—"],
      ].forEach(([k, v]) => kv.append(el("dt", "", k), el("dd", "", v)));
      if ($("modAssignTo")) $("modAssignTo").value = inc.assigned_to || (activeUser ? activeUser.full_name : "");
      if ($("modInvestNotes")) $("modInvestNotes").value = inc.investigation_notes || "";

      const actList = $("modActionsList");
      actList.textContent = "";
      if (!data.actions.length) {
        const empty = el("div", "empty");
        empty.append(el("b", "", "No corrective actions recorded yet"));
        actList.appendChild(empty);
      } else {
        data.actions.forEach((a) => {
          const card = el("div", "action-card");
          card.append(
            el("b", "", a.action_description),
            el("div", "incident-meta", `Responsible: ${a.responsible_person} · Verification: ${a.verification_status.toUpperCase()} · ${fmtTime(a.created_at)}`),
            el("div", "incident-meta", a.remarks ? `Remarks: ${a.remarks}` : "")
          );
          actList.appendChild(card);
        });
      }

      $("incidentModal").hidden = false;
    } catch (e) {
      toast("Could not load incident details");
    }
  }

  $("modClose").addEventListener("click", () => ($("incidentModal").hidden = true));
  $("incidentModal").addEventListener("click", (e) => {
    if (e.target === $("incidentModal")) $("incidentModal").hidden = true;
  });
  if ($("btnAckIncident")) {
    $("btnAckIncident").addEventListener("click", async () => {
      if (!currentIncidentId) return;
      try {
        await j(`/api/incidents/${currentIncidentId}/acknowledge`, { method: "POST" });
        toast("Incident acknowledged");
        openIncidentModal(currentIncidentId);
        loadIncidents();
      } catch (err) { toast(err.message || "Could not acknowledge"); }
    });
  }
  if ($("btnSaveInvest")) {
    $("btnSaveInvest").addEventListener("click", async () => {
      if (!currentIncidentId) return;
      try {
        await j(`/api/incidents/${currentIncidentId}/investigate`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            assigned_to: $("modAssignTo") ? $("modAssignTo").value : "",
            investigation_notes: $("modInvestNotes") ? $("modInvestNotes").value : "",
          }),
        });
        toast("Investigation assigned & notes saved");
        openIncidentModal(currentIncidentId);
        loadIncidents();
      } catch (err) { toast(err.message || "Could not save investigation"); }
    });
  }
  if ($("btnApproveClosure")) {
    $("btnApproveClosure").addEventListener("click", async () => {
      if (!currentIncidentId) return;
      try {
        await j(`/api/incidents/${currentIncidentId}/approve_closure`, { method: "POST" });
        toast("Incident closure approved");
        openIncidentModal(currentIncidentId);
        loadIncidents();
        loadMetrics();
      } catch (err) { toast(err.message || "Could not approve closure"); }
    });
  }

  $("modSaveStatus").addEventListener("click", async () => {
    if (!currentIncidentId) return;
    try {
      await j(`/api/incidents/${currentIncidentId}/status`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status: $("modStatusSel").value }),
      });
      toast("Incident status updated");
      openIncidentModal(currentIncidentId);
      loadIncidents();
      loadMetrics();
    } catch (e) {
      toast(e.message);
    }
  });

  $("actionForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!currentIncidentId) return;
    try {
      await j(`/api/incidents/${currentIncidentId}/actions`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action_description: $("actDesc").value,
          responsible_person: $("actPerson").value,
          verification_status: $("actVerify").value,
          assigned_date: $("actAssign").value,
          completion_date: $("actComplete").value,
          remarks: $("actRemarks").value,
          incident_status: $("actNewStatus").value,
        }),
      });
      $("actionForm").reset();
      toast("Corrective action saved");
      openIncidentModal(currentIncidentId);
      loadIncidents();
      loadMetrics();
    } catch (err) {
      toast(err.message);
    }
  });

  /* ---------------- Safety Zones ---------------- */
  let zoneBackdrop = null, zoneDrag = null;
  let zoneMapW = 640, zoneMapH = 480;

  function applyZoneMapSize(sizeStr, rescaleZones) {
    const parts = String(sizeStr || "640x480").split("x").map(Number);
    const nw = parts[0] || 640, nh = parts[1] || 480;
    const oldW = zoneMapW, oldH = zoneMapH;
    zoneMapW = nw;
    zoneMapH = nh;
    const zc = $("zoneCanvas");
    if (zc) {
      zc.width = nw;
      zc.height = nh;
      zc.style.aspectRatio = `${nw} / ${nh}`;
    }
    if ($("zoneMapTitle")) $("zoneMapTitle").textContent = `${nw} × ${nh} Camera zone map`;
    if (rescaleZones && (oldW !== nw || oldH !== nh) && currentZones.length) {
      const sx = nw / oldW, sy = nh / oldH;
      currentZones.forEach((z) => {
        z.x1 = Math.round(z.x1 * sx);
        z.y1 = Math.round(z.y1 * sy);
        z.x2 = Math.round(z.x2 * sx);
        z.y2 = Math.round(z.y2 * sy);
      });
      renderZones(currentZones);
    } else {
      drawZonePreview(currentZones);
    }
    try { localStorage.setItem("sg_zone_map_size", `${nw}x${nh}`); } catch (e) {}
  }

  function zonePointer(e) {
    const r = $("zoneCanvas").getBoundingClientRect();
    return [(e.clientX - r.left) * (zoneMapW / r.width), (e.clientY - r.top) * (zoneMapH / r.height)];
  }

  function zoneHit(px, py) {
    const cands = currentZones.filter((z) => z.enabled);
    for (const z of cands) {
      const corners = { nw: [z.x1, z.y1], ne: [z.x2, z.y1], sw: [z.x1, z.y2], se: [z.x2, z.y2] };
      for (const [k, [cx, cy]] of Object.entries(corners)) {
        if (Math.abs(px - cx) <= 10 && Math.abs(py - cy) <= 10) return { z, mode: k };
      }
    }
    let best = null, bestArea = Infinity;
    cands.forEach((z) => {
      if (px >= z.x1 && px <= z.x2 && py >= z.y1 && py <= z.y2) {
        const a = (z.x2 - z.x1) * (z.y2 - z.y1);
        if (a < bestArea) { bestArea = a; best = z; }
      }
    });
    return best ? { z: best, mode: "move" } : null;
  }

  async function loadZoneBackdrop(notify) {
    zoneBackdrop = null;
    const cid = $("zoneCamSelect") ? $("zoneCamSelect").value : "";
    if (!cid) { stopZoneLive(); zoneBtnSync(null); drawZonePreview(currentZones); return; }
    const zCam = currentCameras.find((c) => String(c.id) === String(cid));
    if (zCam && zCam.stream_type !== "rtsp") { stopZoneLive(); zoneBtnSync(zCam); drawZonePreview(currentZones); return; }
    zoneBtnSync(zCam);
    stopZoneLive();
    try {
      const r = await fetch(withOrg(`/api/cameras/${encodeURIComponent(cid)}/snapshot?t=${Date.now()}`));
      if (!r.ok) {
        const d = await r.json().catch(() => ({}));
        throw new Error(d.error || String(r.status));
      }
      const url = URL.createObjectURL(await r.blob());
      const img = new Image();
      img.onload = () => {
        zoneBackdrop = img;
        drawZonePreview(currentZones);
        URL.revokeObjectURL(url);
      };
      img.src = url;
      if (notify) toast("Camera preview updated");
    } catch (e) {
      drawZonePreview(currentZones);
      if (notify) toast(e.message || "Could not load camera preview");
    }
  }

  function setupZoneDrag() {
    const zc = $("zoneCanvas");
    if ($("btnZoneExpand") && $("zonesGrid")) {
      $("btnZoneExpand").addEventListener("click", () => {
        const expanded = $("zonesGrid").classList.toggle("zone-grid-expanded");
        $("btnZoneExpand").textContent = expanded ? "⤡ Normal View" : "⤢ Larger View";
      });
    }
    if ($("zoneMapSizeSelect")) {
      const savedSize = (() => { try { return localStorage.getItem("sg_zone_map_size") || "640x480"; } catch (e) { return "640x480"; } })();
      $("zoneMapSizeSelect").value = savedSize;
      applyZoneMapSize(savedSize, false);
      $("zoneMapSizeSelect").addEventListener("change", (e) => {
        applyZoneMapSize(e.target.value, true);
        toast(`Zone map resized to ${e.target.value.replace("x", " × ")}`);
      });
    }
    if ($("btnZoneFullscreen") && $("zonePreviewWrap")) {
      $("btnZoneFullscreen").addEventListener("click", () => {
        const wrap = $("zonePreviewWrap");
        if (document.fullscreenElement) document.exitFullscreen();
        else if (wrap.requestFullscreen) wrap.requestFullscreen().catch(() => toast("Fullscreen not available"));
      });
    }
    if (!zc) return;
    zc.style.touchAction = "none";
    zc.addEventListener("pointerdown", (e) => {
      const [px, py] = zonePointer(e);
      const hit = zoneHit(px, py);
      if (!hit) return;
      const z = hit.z;
      zoneDrag = { z, mode: hit.mode, px, py, orig: { x1: z.x1, y1: z.y1, x2: z.x2, y2: z.y2 }, moved: false };
      zc.setPointerCapture(e.pointerId);
      e.preventDefault();
    });
    zc.addEventListener("pointermove", (e) => {
      const [px, py] = zonePointer(e);
      if (!zoneDrag) {
        const h = zoneHit(px, py);
        zc.style.cursor = !h ? "default" : h.mode === "move" ? "move" : h.mode === "nw" || h.mode === "se" ? "nwse-resize" : "nesw-resize";
        return;
      }
      const d = zoneDrag, o = d.orig, z = d.z, MIN = 20;
      const dx = Math.round(px - d.px), dy = Math.round(py - d.py);
      if (d.mode === "move") {
        const w = o.x2 - o.x1, h = o.y2 - o.y1;
        z.x1 = Math.max(0, Math.min(zoneMapW - w, o.x1 + dx));
        z.y1 = Math.max(0, Math.min(zoneMapH - h, o.y1 + dy));
        z.x2 = z.x1 + w;
        z.y2 = z.y1 + h;
      } else {
        if (d.mode.includes("w")) z.x1 = Math.max(0, Math.min(o.x2 - MIN, o.x1 + dx));
        if (d.mode.includes("e")) z.x2 = Math.min(zoneMapW, Math.max(o.x1 + MIN, o.x2 + dx));
        if (d.mode.includes("n")) z.y1 = Math.max(0, Math.min(o.y2 - MIN, o.y1 + dy));
        if (d.mode.includes("s")) z.y2 = Math.min(zoneMapH, Math.max(o.y1 + MIN, o.y2 + dy));
      }
      d.moved = true;
      drawZonePreview(currentZones);
    });
    const end = () => {
      if (zoneDrag && zoneDrag.moved) {
        renderZones(currentZones);
        toast("Zone adjusted (not saved yet)");
      }
      zoneDrag = null;
    };
    zc.addEventListener("pointerup", end);
    zc.addEventListener("pointercancel", end);

    const sel = $("zoneCamSelect");
    if (sel && !$("btnZoneSnap")) {
      const b = el("button", "btn sm", "Refresh camera preview");
      b.type = "button";
      b.id = "btnZoneSnap";
      b.style.marginLeft = "8px";
      b.addEventListener("click", () => loadZoneBackdrop(true));
      sel.insertAdjacentElement("afterend", b);
    }
  }

  function drawZonePreview(zones) {
    const zc = $("zoneCanvas");
    if (!zc) return;
    const zctx = zc.getContext("2d");
    zctx.fillStyle = "#050d18";
    zctx.fillRect(0, 0, zoneMapW, zoneMapH);
    if (zoneBackdrop) { if (zoneBackdrop instanceof HTMLVideoElement) drawVideoFit(zoneBackdrop, zctx, zoneMapW, zoneMapH); else zctx.drawImage(zoneBackdrop, 0, 0, zoneMapW, zoneMapH); }
    zctx.strokeStyle = zoneBackdrop ? "rgba(0,0,0,0)" : "#0d2440";
    zctx.lineWidth = 1;
    const step = zoneMapW >= 1280 ? 80 : 40;
    for (let x = 0; x <= zoneMapW; x += step) {
      zctx.beginPath();
      zctx.moveTo(x, 0);
      zctx.lineTo(x, zoneMapH);
      zctx.stroke();
    }
    for (let y = 0; y <= zoneMapH; y += step) {
      zctx.beginPath();
      zctx.moveTo(0, y);
      zctx.lineTo(zoneMapW, y);
      zctx.stroke();
    }

    const palette = {
      safe: ["rgba(31,143,92,0.22)", "#22c55e"],
      dangerous: ["rgba(176,116,26,0.24)", "#f59e0b"],
      restricted: ["rgba(176,47,71,0.28)", "#ef4444"],
    };
    zones.forEach((z) => {
      if (!z.enabled) return;
      const [fill, stroke] = palette[z.zone_type] || palette.safe;
      const w = Math.max(20, z.x2 - z.x1),
        h = Math.max(20, z.y2 - z.y1);
      zctx.fillStyle = fill;
      zctx.fillRect(z.x1, z.y1, w, h);
      zctx.strokeStyle = stroke;
      zctx.lineWidth = 2;
      zctx.strokeRect(z.x1, z.y1, w, h);
      zctx.fillStyle = stroke;
      zctx.font = "bold 13px Inter,Segoe UI,sans-serif";
      zctx.fillText(`${z.name} (${z.zone_type.toUpperCase()})`, z.x1 + 8, Math.max(18, z.y1 + 20));
      zctx.fillStyle = "#ffffff";
      [[z.x1, z.y1], [z.x2, z.y1], [z.x1, z.y2], [z.x2, z.y2]].forEach(([hx, hy]) => {
        zctx.fillRect(hx - 5, hy - 5, 10, 10);
        zctx.strokeRect(hx - 5, hy - 5, 10, 10);
      });
    });
    if (!zoneBackdrop) {
      zctx.fillStyle = "#7f93ad";
      zctx.font = "12px Inter,Segoe UI,sans-serif";
      
    }
  }

  function renderZones(zones) {
    currentZones = zones;
    drawZonePreview(zones);

    const ov = $("overviewZones");
    ov.textContent = "";
    zones.slice(0, 6).forEach((z, i) => {
      const box = el("div", "zone z-" + z.zone_type + (z.enabled ? "" : " z-off"));
      const left = el("div");
      const camTag = z.camera_code ? ` · ${z.camera_code}` : "";
      left.append(
        el("small", "", `0${i + 1} · ${z.zone_type.toUpperCase()}${camTag}`),
        el("b", "", z.name),
        el("span", "", z.enabled ? `Active (${z.x1},${z.y1})–(${z.x2},${z.y2})` : "Disabled")
      );
      const badge = el("span", "pill " + (z.zone_type === "restricted" ? "bad" : z.zone_type === "dangerous" ? "warn" : "ok"), z.require_ppe ? "PPE Required" : "Monitoring");
      box.append(left, badge);
      ov.appendChild(box);
    });

    const ed = $("zonesEditorList");
    ed.textContent = "";
    zones.forEach((z) => {
      const card = el("div", "zone-editor");
      const head = el("div", "card-head");
      head.style.marginBottom = "8px";
      const camLabel = z.camera_code ? `${z.camera_code} · ${z.name}` : z.name;
      head.append(el("b", "", camLabel), el("span", "pill " + (z.zone_type === "restricted" ? "bad" : z.zone_type === "dangerous" ? "warn" : "ok"), z.zone_type.toUpperCase()));
      const fields = el("div", "zone-fields");

      const mkField = (lbl, input) => {
        const f = el("div", "field");
        f.append(el("label", "", lbl), input);
        return f;
      };
      const inName = el("input");
      inName.type = "text";
      inName.value = z.name;
      const selType = el("select");
      ["safe", "dangerous", "restricted"].forEach((t) => {
        const o = el("option", "", t);
        o.value = t;
        if (z.zone_type === t) o.selected = true;
        selType.appendChild(o);
      });
      const selCam = el("select");
      currentCameras.forEach((c) => {
        const o = el("option", "", `${c.camera_code} · ${c.name}`);
        o.value = String(c.id);
        if (Number(z.camera_id) === Number(c.id)) o.selected = true;
        selCam.appendChild(o);
      });
      const inX1 = el("input");
      inX1.type = "number";
      inX1.min = 0;
      inX1.max = 620;
      inX1.value = z.x1;
      const inY1 = el("input");
      inY1.type = "number";
      inY1.min = 0;
      inY1.max = 460;
      inY1.value = z.y1;
      const inX2 = el("input");
      inX2.type = "number";
      inX2.min = 20;
      inX2.max = 640;
      inX2.value = z.x2;
      const inY2 = el("input");
      inY2.type = "number";
      inY2.min = 20;
      inY2.max = 480;
      inY2.value = z.y2;

      const chkEn = el("input");
      chkEn.type = "checkbox";
      chkEn.checked = !!z.enabled;
      const chkPpe = el("input");
      chkPpe.type = "checkbox";
      chkPpe.checked = !!z.require_ppe;

      const previewUpdate = () => {
        z.name = inName.value;
        z.zone_type = selType.value;
        if (selCam.value) z.camera_id = Number(selCam.value);
        z.x1 = Number(inX1.value);
        z.y1 = Number(inY1.value);
        z.x2 = Number(inX2.value);
        z.y2 = Number(inY2.value);
        z.enabled = chkEn.checked ? 1 : 0;
        z.require_ppe = chkPpe.checked ? 1 : 0;
        drawZonePreview(currentZones);
      };
      [inName, selType, selCam, inX1, inY1, inX2, inY2, chkEn, chkPpe].forEach((inp) => inp.addEventListener("input", previewUpdate));

      fields.append(
        mkField("Zone name", inName),
        mkField("Zone type", selType),
        mkField("Assigned camera", selCam),
        mkField("X1 (left)", inX1),
        mkField("Y1 (top)", inY1),
        mkField("X2 (right)", inX2),
        mkField("Y2 (bottom)", inY2)
      );

      const foot = el("div", "controls");
      foot.style.marginTop = "10px";
      const lblEn = el("label", "field-check");
      lblEn.append(chkEn, "Enabled");
      const lblPpe = el("label", "field-check");
      lblPpe.append(chkPpe, "Require PPE");
      const btnGrp = el("div", "group");
      btnGrp.style.marginLeft = "auto";
      const delBtn = el("button", "btn danger sm", "Delete zone");
      delBtn.type = "button";
      delBtn.addEventListener("click", async () => {
        if (!window.confirm(`Delete zone "${z.name}"?\nThis cannot be undone.`)) return;
        try {
          const fCid = $("zoneCamSelect") ? $("zoneCamSelect").value : "";
          const q = fCid ? `?camera_id=${encodeURIComponent(fCid)}` : "";
          const r = await j(`/api/zones/${z.id}${q}`, { method: "DELETE" });
          renderZones(r.zones || []);
          loadMetrics();
          toast("Deleted " + z.name);
        } catch (e) {
          toast(e.message || "Could not delete zone");
        }
      });
      const saveBtn = el("button", "btn primary sm", "Save zone");
      saveBtn.type = "button";
      saveBtn.addEventListener("click", async () => {
        try {
          const fCid = $("zoneCamSelect") ? $("zoneCamSelect").value : "";
          const q = fCid ? `?camera_id=${encodeURIComponent(fCid)}` : "";
          const r = await j(`/api/zones/${z.id}${q}`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(z),
          });
          renderZones(r.zones);
          loadMetrics();
          toast("Saved " + z.name);
        } catch (e) {
          toast(e.message || "Could not save zone");
        }
      });
      btnGrp.append(delBtn, saveBtn);
      foot.append(lblEn, lblPpe, btnGrp);
      card.append(head, fields, foot);
      ed.appendChild(card);
    });
  }

  async function loadZones() {
    try {
      const fCid = $("zoneCamSelect") ? $("zoneCamSelect").value : "";
      const url = fCid ? `/api/zones?camera_id=${encodeURIComponent(fCid)}` : "/api/zones";
      const r = await j(url);
      renderZones(r.zones || []);
      await loadZoneBackdrop(false);
    } catch (e) {}
  }
  if ($("zoneCamSelect")) {
    $("zoneCamSelect").addEventListener("change", () => {
      saveUiPrefs({ zone_camera_id: $("zoneCamSelect").value });
      loadZones();
    });
  }
  setupZoneDrag();
  $("btnResetZones").addEventListener("click", async () => {
    if (!window.confirm("Reset to the default zones?\nYour current zone boxes for this camera will be replaced.")) return;
    try {
      const fCid = $("zoneCamSelect") ? $("zoneCamSelect").value : "";
      const r = await j("/api/zones/reset", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ camera_id: fCid ? Number(fCid) : null }),
      });
      renderZones(r.zones || []);
      loadMetrics();
      toast("Default camera zones restored");
    } catch (e) {
      toast(e.message || "Failed to reset zones");
    }
  });

  /* camera setup v3 */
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

  /* zone start + fullscreen v4 */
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

  /* ---------------- System Settings: Chemical Workforce & Illness ---------------- */
  let cachedWorkers = [], workerFilter = "all";
  function hasIllness(illness) {
    const v = (illness || "").trim().toLowerCase();
    return v !== "" && v !== "none" && v !== "healthy" && v !== "nil" && v !== "n/a";
  }
  function resetWorkerForm() {
    $("wEditId").value = "";
    $("workerForm").reset();
    $("wIllness").value = "None";
    $("wFitness").value = "fit";
    if ($("wCheckedIn")) $("wCheckedIn").checked = false;
    $("workerFormTitle").textContent = "Add worker & illness details";
    $("wSubmitBtn").textContent = "Add worker";
    $("wCancelBtn").hidden = true;
  }
  function populateWorkerForm(w) {
    $("wEditId").value = String(w.id);
    $("wCode").value = w.employee_code;
    $("wName").value = w.full_name;
    $("wDept").value = w.department;
    $("wZone").value = w.assigned_zone;
    $("wIllness").value = w.illness;
    $("wFitness").value = w.fitness_status;
    $("wNotes").value = w.medical_notes || "";
    if ($("wCheckedIn")) $("wCheckedIn").checked = !!w.checked_in;
    $("workerFormTitle").textContent = "Edit worker: " + w.full_name;
    $("wSubmitBtn").textContent = "Save worker changes";
    $("wCancelBtn").hidden = false;
    $("wName").focus();
  }
  function renderSettingsData(data) {
    const fac = data.facility || {}, sum = data.summary || {};
    $("facIndustry").value = fac.industry_type || "Chemical Industry";
    $("facName").value = fac.facility_name || "";
    $("facTotalWorkers").value = fac.total_workers ?? 0;
    $("facShift").value = fac.shift_name || "";
    $("facContact").value = fac.emergency_contact || "";
    if ($("facPpeEnabled")) $("facPpeEnabled").checked = fac.ppe_enabled !== "0";
    const reqSet = new Set(String(fac.required_ppe || "helmet,vest,gloves,mask").split(",").map((s) => s.trim().toLowerCase()).filter(Boolean));
    document.querySelectorAll(".ppe-req-chk").forEach((chk) => { chk.checked = reqSet.has(chk.value); });

    $("sTotalWorkers").textContent = "";
    $("sTotalWorkers").append(el("span", "", String(sum.total_workers ?? 0)));
    $("sIndustryNote").textContent = `${fac.industry_type || "Chemical Industry"} · ${fac.shift_name || "Active shift"}`;
    $("sRegWorkers").textContent = "";
    $("sRegWorkers").append(el("span", "", String(sum.registered_workers ?? 0)));
    $("sIllnessCount").textContent = "";
    $("sIllnessCount").className = "val " + ((sum.illness_reported || 0) > 0 ? "warn" : "ok");
    $("sIllnessCount").append(el("span", "", String(sum.illness_reported ?? 0)));
    $("sRestrictedCount").textContent = "";
    $("sRestrictedCount").className = "val " + ((sum.restricted_or_leave || 0) > 0 ? "bad" : "ok");
    $("sRestrictedCount").append(el("span", "", String(sum.restricted_or_leave ?? 0)));

    cachedWorkers = data.workers || [];
    renderWorkersTable();
  }
  function renderWorkersTable() {
    const tbody = $("workersTbody");
    tbody.textContent = "";
    const q = ($("workerSearch").value || "").trim().toLowerCase();
    const filtered = cachedWorkers.filter((w) => {
      if (workerFilter === "illness" && !hasIllness(w.illness)) return false;
      if (workerFilter === "restricted" && w.fitness_status === "fit") return false;
      if (!q) return true;
      return [w.employee_code, w.full_name, w.department, w.illness, w.assigned_zone].some((v) =>
        (v || "").toLowerCase().includes(q)
      );
    });
    if (!filtered.length) {
      const tr = document.createElement("tr"), td = document.createElement("td");
      td.colSpan = 11;
      td.className = "empty";
      td.append(el("b", "", "No workers match this filter"));
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }
    const statusMap = { fit: ["ok", "Fit for duty"], restricted: ["warn", "Restricted"], leave: ["bad", "Medical leave"] };
    filtered.forEach((w) => {
      const tr = document.createElement("tr");
      const ill = hasIllness(w.illness);
      const [stCls, stLbl] = statusMap[w.fitness_status] || ["muted", w.fitness_status];

      const tdCode = el("td", "", w.employee_code);
      const tdName = el("td");
      tdName.append(el("b", "", w.full_name));
      const tdDept = el("td", "", w.department);
      const tdZone = el("td", "", w.assigned_zone);
      const tdIll = el("td");
      tdIll.append(el("span", "pill " + (ill ? "warn" : "ok"), w.illness || "None"));
      const tdFit = el("td");
      tdFit.append(el("span", "pill " + stCls, stLbl));
      const tdChk = el("td");
      const chkGrp = el("div", "group");
      const onDuty = !!w.checked_in;
      const btnWChk = el("button", "btn sm " + (onDuty ? "danger" : "primary"), onDuty ? "Check out" : "Check in");
      btnWChk.type = "button";
      btnWChk.addEventListener("click", async () => {
        btnWChk.disabled = true;
        try {
          const res = await j(`/api/workers/${w.id}/check_in_toggle`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ checked_in: !onDuty }),
          });
          renderSettingsData(res);
          loadRegister();
          loadMetrics();
          toast(onDuty ? `${w.full_name} checked out (out from work)` : `${w.full_name} checked in (going to work)`);
        } catch (e) {
          btnWChk.disabled = false;
          toast(e.message || "Could not change check-in");
        }
      });
      chkGrp.append(btnWChk);
      tdChk.appendChild(chkGrp);
      const tdNotes = el("td", "", w.medical_notes || "—");
      const tdAct = el("td");
      const grp = el("div", "group");
      const btnEdit = el("button", "btn sm", "Edit");
      btnEdit.type = "button";
      btnEdit.addEventListener("click", () => populateWorkerForm(w));
      const btnDel = el("button", "btn sm danger", "Delete");
      btnDel.type = "button";
      btnDel.addEventListener("click", async () => {
        if (!window.confirm(`Delete worker "${w.full_name}" (${w.employee_code})?\nThis cannot be undone.`)) return;
        try {
          const res = await j(`/api/workers/${w.id}`, { method: "DELETE" });
          renderSettingsData(res);
          loadRegister();
          loadMetrics();
          toast("Removed " + w.full_name);
          if ($("wEditId").value === String(w.id)) resetWorkerForm();
        } catch (e) {
          toast(e.message || "Could not remove worker");
        }
      });
      grp.append(btnEdit, btnDel);
      tdAct.appendChild(grp);
      tr.append(tdCode, tdName, tdDept, tdZone, tdIll, tdFit, tdChk, tdNotes, tdAct);
      tbody.appendChild(tr);
    });
  }
  async function loadSettings() {
    try {
      const res = await j("/api/settings");
      renderSettingsData(res);
    } catch (e) {}
  }
  $("facilityForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const reqPpe = Array.from(document.querySelectorAll(".ppe-req-chk"))
      .filter((c) => c.checked)
      .map((c) => c.value)
      .join(",");
    try {
      const res = await j("/api/settings/facility", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          industry_type: $("facIndustry").value,
          facility_name: $("facName").value,
          total_workers: Number($("facTotalWorkers").value),
          shift_name: $("facShift").value,
          emergency_contact: $("facContact").value,
          ppe_enabled: $("facPpeEnabled") ? $("facPpeEnabled").checked : true,
          required_ppe: reqPpe || "helmet,vest",
        }),
      });
      renderSettingsData(res);
      loadMetrics();
      toast("Chemical plant & PPE settings saved permanently");
    } catch (err) {
      toast(err.message || "Could not save facility settings");
    }
  });
  $("workerForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const editId = $("wEditId").value;
    const payload = {
      employee_code: $("wCode").value,
      full_name: $("wName").value,
      department: $("wDept").value,
      assigned_zone: $("wZone").value,
      illness: $("wIllness").value,
      fitness_status: $("wFitness").value,
      medical_notes: $("wNotes").value,
      checked_in: $("wCheckedIn") ? $("wCheckedIn").checked : false,
    };
    try {
      const url = editId ? `/api/workers/${editId}` : "/api/workers";
      const method = editId ? "PUT" : "POST";
      const res = await j(url, {
        method,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      renderSettingsData(res);
      loadRegister();
      loadMetrics();
      toast(editId ? "Updated worker profile" : "Added worker " + payload.full_name);
      resetWorkerForm();
    } catch (err) {
      toast(err.message || "Failed to save worker");
    }
  });
  $("wCancelBtn").addEventListener("click", resetWorkerForm);
  $("workerSearch").addEventListener("input", renderWorkersTable);
  document.querySelectorAll("[data-w-filter]").forEach((b) =>
    b.addEventListener("click", () => {
      workerFilter = b.dataset.wFilter;
      document.querySelectorAll("[data-w-filter]").forEach((x) => x.classList.toggle("active-filter", x === b));
      renderWorkersTable();
    })
  );

  /* ---------------- User & Role Management, Audit Logs & System Status ---------------- */
  async function loadUserProfile() {
    const kv = $("userProfileKv");
    const tbody = $("userLoginsTbody");
    if (!kv || !tbody) return;
    kv.textContent = "";
    tbody.textContent = "";
    try {
      const r = await j("/api/users/me");
      const p = r.profile || {};
      if ($("uStatusTag")) {
        $("uStatusTag").textContent = p.active ? "Active" : "Disabled";
        $("uStatusTag").className = "tag " + (p.active ? "live" : "bad");
      }
      const rows = [
        ["Username", p.username || "—"],
        ["Full Name", p.full_name || "—"],
        ["Role", String(p.role || "").replace("_", " ")],
        ["Permissions", p.permissions || "—"],
        ["Organization", p.organization_name || "—"],
        ["Assigned Site", p.site_name || "All Sites"],
        ["Account Created", fmtTime(p.created_at)],
      ];
      rows.forEach(([k, v]) => kv.append(el("dt", "", k), el("dd", "", v)));

      const logins = r.login_history || [];
      if (!logins.length) {
        const tr = document.createElement("tr"), td = document.createElement("td");
        td.colSpan = 3;
        td.className = "empty";
        td.append(el("b", "", "No login entries recorded yet"));
        tr.appendChild(td);
        tbody.appendChild(tr);
        return;
      }
      logins.forEach((l) => {
        const tr = document.createElement("tr");
        const actTd = el("td");
        actTd.append(el("span", "pill " + (l.action === "LOGIN_FAILED" ? "bad" : "ok"), l.action));
        tr.append(el("td", "conf", fmtTime(l.created_at)), actTd, el("td", "", l.details || "—"));
        tbody.appendChild(tr);
      });
    } catch (e) {
      kv.textContent = "Could not load user details.";
    }
    await loadAccountManagement();
  }

  let accountRolesMeta = [];
  const ACCOUNT_CREATOR_ROLES = ["super_admin", "company_admin", "manager"];
  async function loadAccountManagement() {
    const grid = $("accountMgmtGrid");
    if (!grid) return;
    if (!activeUser || !ACCOUNT_CREATOR_ROLES.includes(activeUser.role)) {
      grid.hidden = true;
      grid.style.display = "none";
      if ($("accRole")) $("accRole").textContent = "";
      if ($("accountsTbody")) $("accountsTbody").textContent = "";
      if ($("accOrgWrap")) $("accOrgWrap").hidden = true;
      return;
    }
    try {
      const [meta, list] = await Promise.all([j("/api/users/meta"), j("/api/users")]);
      grid.hidden = false;
      grid.style.display = "";
      accountRolesMeta = meta.roles || [];
      const rSel = $("accRole");
      if (rSel) {
        const prev = rSel.value;
        rSel.textContent = "";
        accountRolesMeta.forEach((item) => {
          rSel.appendChild(el("option", "", item.role.replace("_", " ")));
          rSel.lastChild.value = item.role;
        });
        if (prev && accountRolesMeta.some((x) => x.role === prev)) rSel.value = prev;
        const curMeta = accountRolesMeta.find((x) => x.role === rSel.value);
        if ($("accRoleDesc")) $("accRoleDesc").textContent = curMeta ? curMeta.description : "";
      }
      const oSel = $("accOrg");
      const oWrap = $("accOrgWrap");
      if (oSel && oWrap) {
        oSel.textContent = "";
        (meta.organizations || []).forEach((o) => {
          const opt = el("option", "", o.name);
          opt.value = String(o.id);
          oSel.appendChild(opt);
        });
        oWrap.hidden = !((meta.me && meta.me.role === "super_admin") && rSel && rSel.value !== "super_admin");
      }
      const tbody = $("accountsTbody");
      if (tbody) {
        tbody.textContent = "";
        (list.users || []).forEach((u) => {
          const tr = document.createElement("tr");
          const stTd = el("td");
          stTd.append(el("span", "pill " + (u.active ? "ok" : "bad"), u.active ? "Active" : "Disabled"));
          const actTd = el("td");
          const grp = el("div", "group");
          if (!u.is_self) {
            const btnTog = el("button", "btn sm " + (u.active ? "danger" : "primary"), u.active ? "Disable" : "Enable");
            btnTog.type = "button";
            btnTog.addEventListener("click", async () => {
              try {
                await j(`/api/users/${u.id}`, {
                  method: "PUT",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ active: !u.active }),
                });
                toast(`${u.username} ${u.active ? "disabled" : "enabled"}`);
                loadAccountManagement();
              } catch (err) { toast(err.message); }
            });
            const btnPw = el("button", "btn sm", "Reset PW");
            btnPw.type = "button";
            btnPw.addEventListener("click", async () => {
              const np = window.prompt(`Enter new password for ${u.username} (min 10 chars, upper/lower/digit):`);
              if (!np) return;
              try {
                await j(`/api/users/${u.id}/password`, {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ password: np }),
                });
                toast(`Password reset for ${u.username}`);
              } catch (err) { toast(err.message); }
            });
            grp.append(btnTog, btnPw);
            if (!u.active) {
              const btnDel = el("button", "btn danger sm", "Delete");
              btnDel.type = "button";
              btnDel.addEventListener("click", async () => {
                if (!window.confirm(`Permanently delete disabled account '${u.username}'?`)) return;
                try {
                  await j(`/api/users/${u.id}`, { method: "DELETE" });
                  toast(`Deleted account ${u.username}`);
                  loadAccountManagement();
                } catch (err) { toast(err.message); }
              });
              grp.append(btnDel);
            }
          } else {
            grp.append(el("span", "conf", "You"));
          }
          actTd.appendChild(grp);
          tr.append(
            el("td", "", u.username),
            el("td", "", u.full_name || "—"),
            el("td", "", u.role.replace("_", " ")),
            el("td", "", u.org_name || "—"),
            stTd,
            actTd
          );
          tbody.appendChild(tr);
        });
      }
    } catch (e) {
      grid.hidden = true;
    }
  }
  if ($("accRole")) {
    $("accRole").addEventListener("change", () => {
      const m = accountRolesMeta.find((x) => x.role === $("accRole").value);
      if ($("accRoleDesc")) $("accRoleDesc").textContent = m ? m.description : "";
      if ($("accOrgWrap")) $("accOrgWrap").hidden = ($("accRole").value === "super_admin") || (activeUser && activeUser.role !== "super_admin");
    });
  }
  if ($("createAccountForm")) {
    $("createAccountForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const pw = $("accPassword").value;
      const cpw = $("accConfirmPassword").value;
      if (pw !== cpw) {
        toast("Password and confirm password do not match.");
        return;
      }
      const payload = {
        role: $("accRole").value,
        full_name: $("accFullName").value.trim(),
        username: $("accUsername").value.trim(),
        password: pw,
        confirm_password: cpw,
      };
      if ($("accOrg") && !$("accOrgWrap").hidden) {
        payload.org_id = Number($("accOrg").value || 0);
      }
      try {
        const res = await j("/api/users", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        $("createAccountForm").reset();
        toast(`Created ${res.user.role.replace("_", " ")} account '${res.user.username}'`);
        loadAccountManagement();
      } catch (err) {
        toast(err.message || "Could not create account");
      }
    });
  }
  if ($("refreshUserProfile")) $("refreshUserProfile").addEventListener("click", loadUserProfile);


  /* ---------------- Add New Account (create logins, roles, passwords) ---------------- */
  const ACC_MANAGERS = ["super_admin", "company_admin", "manager"];
  const ROLE_NAME = { super_admin: "Super admin", company_admin: "Company admin", manager: "Manager", safety_officer: "Safety officer", operator: "Operator", worker: "Worker" };
  const roleName = (r) => ROLE_NAME[r] || String(r || "").replace(/_/g, " ");
  let accMeta = null;
  const canManageAccounts = () => !!activeUser && ACC_MANAGERS.includes(activeUser.role);
  function applyAccountNav() {
    const b = $("navAccounts");
    if (b) b.style.display = canManageAccounts() ? "" : "none";
    const grid = $("accountMgmtGrid");
    if (grid && !canManageAccounts()) {
      grid.hidden = true;
      grid.style.display = "none";
      if ($("accRole")) $("accRole").textContent = "";
      if ($("accountsTbody")) $("accountsTbody").textContent = "";
    }
  }
  function accSend(url, method, body) {
    return j(url, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
  }
  function accMsg(text, bad) {
    const m = $("accMsg");
    if (!m) return;
    m.textContent = text;
    m.style.color = bad ? "var(--bad, #dc2626)" : "";
  }
  function accErr(e) {
    const t = e && e.message === "404" ? "Account service is not installed yet. Add user_admin.py to the project and restart." : (e && e.message) || "Something went wrong";
    toast(t);
    accMsg(t, true);
  }
  function accSites(orgId) {
    return ((accMeta && accMeta.sites) || []).filter((s) => !orgId || String(s.organization_id) === String(orgId));
  }
  function fillSelect(sel, items, firstLabel) {
    if (!sel) return;
    sel.textContent = "";
    if (firstLabel) { const o = el("option", "", firstLabel); o.value = ""; sel.appendChild(o); }
    items.forEach((i) => { const o = el("option", "", i.label); o.value = String(i.value); sel.appendChild(o); });
  }
  function accRefreshSites() {
    const sup = activeUser && activeUser.role === "super_admin";
    fillSelect($("accSite"), accSites(sup ? $("accOrg").value : activeUser && activeUser.org_id).map((s) => ({ value: s.id, label: s.name })), "All sites of the company");
  }
  function accRoleHint() {
    const r = accMeta && accMeta.roles.find((x) => x.role === $("accRole").value);
    $("accRoleHint").textContent = r ? r.description : "";
    const org = $("accOrgField");
    if (org) org.style.display = activeUser && activeUser.role === "super_admin" && $("accRole").value !== "super_admin" ? "" : "none";
  }
  function accPasswordMaker() {
    const sets = ["ABCDEFGHJKLMNPQRSTUVWXYZ", "abcdefghijkmnpqrstuvwxyz", "23456789", "!@#$%&*?"];
    const all = sets.join("");
    const rnd = (n) => { const a = new Uint32Array(1); crypto.getRandomValues(a); return a[0] % n; };
    const out = sets.map((x) => x[rnd(x.length)]);
    while (out.length < 14) out.push(all[rnd(all.length)]);
    for (let i = out.length - 1; i > 0; i--) { const k = rnd(i + 1); [out[i], out[k]] = [out[k], out[i]]; }
    return out.join("");
  }

  async function loadAccounts() {
    const tbody = $("accountsTbody");
    if (!tbody) return;
    tbody.textContent = "";
    const msgRow = (t) => { const tr = document.createElement("tr"), td = document.createElement("td"); td.colSpan = 7; td.className = "empty"; td.append(el("b", "", t)); tr.appendChild(td); tbody.appendChild(tr); };
    if (!canManageAccounts()) {
      $("accountForm").style.display = "none";
      msgRow("Only super admins, company admins and admins can manage accounts.");
      return;
    }
    $("accountForm").style.display = "";
    try {
      accMeta = await j("/api/users/meta");
      fillSelect($("accRole"), accMeta.roles.map((r) => ({ value: r.role, label: roleName(r.role) })));
      const pick = accMeta.roles.some((r) => r.role === "operator") ? "operator" : accMeta.roles[accMeta.roles.length - 1].role;
      $("accRole").value = pick;
      const sup = activeUser.role === "super_admin";
      if (sup) fillSelect($("accOrg"), accMeta.organizations.map((o) => ({ value: o.id, label: o.name })));
      accRefreshSites();
      accRoleHint();
      const guide = $("accRoleGuide");
      guide.textContent = "";
      accMeta.roles.forEach((r) => guide.append(el("dt", "", roleName(r.role)), el("dd", "", r.description)));
      const d = await j("/api/users");
      $("accCount").textContent = String(d.users.length);
      if (!d.users.length) { msgRow("No accounts yet"); return; }
      d.users.forEach((u) => tbody.appendChild(accountRow(u)));
    } catch (e) {
      msgRow(e.message === "404" ? "Account service is not installed yet. Add user_admin.py to the project and restart." : e.message === "403" || /permission/i.test(e.message) ? "Only admins can manage accounts." : "Could not load accounts: " + e.message);
    }
  }

  function accountRow(u) {
    const tr = document.createElement("tr");
    if (!u.active) tr.style.opacity = ".6";
    const st = el("td");
    st.append(el("span", "pill " + (u.active ? "ok" : "bad"), u.active ? "Active" : "Switched off"));
    const rl = el("td");
    rl.append(el("span", "pill", roleName(u.role)));
    const act = el("td");
    const grp = el("div", "group");
    const canAct = !u.is_self && (accMeta.roles.some((r) => r.role === u.role) || (activeUser && activeUser.role === "super_admin"));
    if (canAct) {
      const edit = el("button", "btn sm", "Edit"); edit.type = "button";
      const pw = el("button", "btn sm", "Reset password"); pw.type = "button";
      const tg = el("button", "btn sm", u.active ? "Switch off" : "Switch on"); tg.type = "button";
      edit.addEventListener("click", () => accountEditor(tr, u, "edit"));
      pw.addEventListener("click", () => accountEditor(tr, u, "password"));
      tg.addEventListener("click", async () => {
        const q = u.active ? `Switch off "${u.username}"?\nThey will be signed out and cannot log in until you switch the account on again.` : `Switch on "${u.username}"?`;
        if (!window.confirm(q)) return;
        try { await accSend(`/api/users/${u.id}`, "PUT", { active: !u.active }); toast(u.active ? "Account switched off." : "Account switched on."); loadAccounts(); } catch (e) { accErr(e); }
      });
      grp.append(edit, pw, tg);
    } else {
      grp.append(el("span", "", u.is_self ? "You" : "—"));
    }
    act.appendChild(grp);
    tr.append(el("td", "", u.full_name || u.username), el("td", "conf", u.username), rl, el("td", "", u.org_name || "—"), el("td", "", u.site_name || "All sites"), st, act);
    return tr;
  }

  function accountEditor(afterRow, u, mode) {
    const old = document.getElementById("accEditorRow");
    if (old) old.remove();
    const tr = document.createElement("tr");
    tr.id = "accEditorRow";
    const td = document.createElement("td");
    td.colSpan = 7;
    const form = el("div", "form-grid");
    const mk = (label, node) => { const f = el("div", "field"); f.append(el("label", "", label), node); return f; };
    const done = () => tr.remove();
    const save = el("button", "btn primary sm", "Save"); save.type = "button";
    const cancel = el("button", "btn sm", "Cancel"); cancel.type = "button";
    cancel.addEventListener("click", done);
    if (mode === "edit") {
      const fn = el("input"); fn.type = "text"; fn.value = u.full_name || ""; fn.maxLength = 100;
      const role = el("select");
      accMeta.roles.forEach((r) => { const o = el("option", "", roleName(r.role)); o.value = r.role; if (r.role === u.role) o.selected = true; role.appendChild(o); });
      const site = el("select"); const o0 = el("option", "", "All sites of the company"); o0.value = ""; site.appendChild(o0);
      accSites(u.org_id).forEach((s) => { const o = el("option", "", s.name); o.value = String(s.id); if (s.id === u.site_id) o.selected = true; site.appendChild(o); });
      form.append(mk("Full name", fn), mk("Role", role), mk("Site", site));
      save.addEventListener("click", async () => {
        try { await accSend(`/api/users/${u.id}`, "PUT", { full_name: fn.value, role: role.value, site_id: site.value || null }); toast("Account updated."); loadAccounts(); } catch (e) { accErr(e); }
      });
    } else {
      const p1 = el("input"); p1.type = "password"; p1.autocomplete = "new-password"; p1.placeholder = "New password";
      const p2 = el("input"); p2.type = "password"; p2.autocomplete = "new-password"; p2.placeholder = "Confirm new password";
      form.append(mk("New password", p1), mk("Confirm password", p2));
      save.textContent = "Set password";
      save.addEventListener("click", async () => {
        if (p1.value !== p2.value) { toast("The two passwords do not match."); return; }
        try { await accSend(`/api/users/${u.id}/password`, "POST", { password: p1.value }); toast(`Password changed. Share it with ${u.username} privately.`); loadAccounts(); } catch (e) { accErr(e); }
      });
    }
    const ctl = el("div", "full controls"); ctl.append(save, cancel);
    form.appendChild(ctl);
    td.append(el("b", "", (mode === "edit" ? "Edit " : "Reset password for ") + u.username), form);
    tr.appendChild(td);
    afterRow.after(tr);
  }

  if ($("accRole")) {
    $("accRole").addEventListener("change", accRoleHint);
    if ($("accOrg")) $("accOrg").addEventListener("change", accRefreshSites);
    if ($("refreshAccounts")) $("refreshAccounts").addEventListener("click", loadAccounts);
    if ($("accShowPass")) {
      $("accShowPass").addEventListener("change", () => {
        const t = $("accShowPass").checked ? "text" : "password";
        if ($("accPass")) $("accPass").type = t;
        if ($("accPass2")) $("accPass2").type = t;
      });
    }
    if ($("accGenBtn")) {
      $("accGenBtn").addEventListener("click", () => {
        const pw = accPasswordMaker();
        if ($("accPass")) $("accPass").value = pw;
        if ($("accPass2")) $("accPass2").value = pw;
        if ($("accShowPass")) $("accShowPass").checked = true;
        if ($("accPass")) $("accPass").type = "text";
        if ($("accPass2")) $("accPass2").type = "text";
        accMsg("A strong password was filled in. Copy it now and share it privately.");
      });
    }
    if ($("accountForm")) $("accountForm").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const pass = $("accPass").value;
      if (pass !== $("accPass2").value) { accMsg("The two passwords do not match.", true); toast("The two passwords do not match."); return; }
      const body = { full_name: $("accFullName").value, username: $("accUsername").value, password: pass, role: $("accRole").value, site_id: $("accSite").value || null };
      if (activeUser.role === "super_admin" && body.role !== "super_admin") body.org_id = $("accOrg").value;
      const btn = $("accSubmitBtn");
      btn.disabled = true;
      try {
        const r = await accSend("/api/users", "POST", body);
        accMsg(`Account created: ${r.user.username} (${roleName(r.user.role)}). Share the username and password with them privately.`);
        toast("Account created.");
        $("accountForm").reset();
        $("accPass").type = "password"; $("accPass2").type = "password";
        accRefreshSites(); accRoleHint();
        loadAccounts();
      } catch (e) { accErr(e); } finally { btn.disabled = false; }
    });
  }

  function auditQuery() {
    const p = new URLSearchParams();
    if (activeAuditFilter && activeAuditFilter !== "all") p.set("filter", activeAuditFilter);
    if ($("auditFrom") && $("auditFrom").value) p.set("from", $("auditFrom").value);
    if ($("auditTo") && $("auditTo").value) p.set("to", $("auditTo").value);
    if ($("auditSearch") && $("auditSearch").value.trim()) p.set("q", $("auditSearch").value.trim());
    p.set("tz", String(-new Date().getTimezoneOffset()));
    return p.toString();
  }

  async function loadAuditLogs() {
    try {
      if ($("auditPageTitle")) {
        $("auditPageTitle").textContent = activeAuditFilter === "updates" ? "Daily updates (Cameras, Zones & Website)" : "Audit logs & login history";
      }
      const qs = auditQuery();
      const r = await j("/api/audit_logs" + (qs ? "?" + qs : ""));
      if ($("auditRangeNote")) {
        $("auditRangeNote").textContent = r.first_date
          ? `Stored: ${r.first_date} → ${r.last_date} (${r.total ?? (r.logs || []).length} events)`
          : "No events in selected range";
      }
      const tbody = $("auditTbody");
      tbody.textContent = "";
      if (!(r.logs || []).length) {
        const tr = document.createElement("tr"), td = document.createElement("td");
        td.colSpan = 4;
        td.className = "empty";
        td.append(el("b", "", "No audit events found for this date range"));
        tr.appendChild(td);
        tbody.appendChild(tr);
        return;
      }
      r.logs.forEach((l) => {
        const tr = document.createElement("tr");
        tr.append(
          el("td", "conf", fmtTime(l.created_at)),
          el("td", "", l.username),
          el("td", "", l.action),
          el("td", "", l.details || "—")
        );
        tbody.appendChild(tr);
      });
    } catch (e) {}
  }
  document.querySelectorAll("[data-audit-tab]").forEach((btn) =>
    btn.addEventListener("click", () => {
      activeAuditFilter = btn.dataset.auditTab;
      document.querySelectorAll("[data-audit-tab]").forEach((b) => b.classList.toggle("active-filter", b === btn));
      loadAuditLogs();
    })
  );
  if ($("btnAuditApply")) $("btnAuditApply").addEventListener("click", loadAuditLogs);
  if ($("auditSearch")) $("auditSearch").addEventListener("input", loadAuditLogs);
  if ($("btnAuditToday")) {
    $("btnAuditToday").addEventListener("click", () => {
      const s = localDateStr(new Date());
      if ($("auditFrom")) $("auditFrom").value = s;
      if ($("auditTo")) $("auditTo").value = s;
      loadAuditLogs();
    });
  }
  if ($("btnAuditClear")) {
    $("btnAuditClear").addEventListener("click", () => {
      if ($("auditFrom")) $("auditFrom").value = "";
      if ($("auditTo")) $("auditTo").value = "";
      if ($("auditSearch")) $("auditSearch").value = "";
      loadAuditLogs();
    });
  }
  if ($("btnAuditExport")) {
    $("btnAuditExport").addEventListener("click", () => {
      const qs = auditQuery();
      window.location.href = withOrg("/api/audit_logs/export" + (qs ? "?" + qs : ""));
    });
  }
  $("refreshAudit").addEventListener("click", loadAuditLogs);

  async function health() {
    try {
      const r = await fetch("/api/health");
      const h = await r.json();
      const chipApp = $("chipApp");
      if (chipApp) {
        chipApp.textContent = "";
        chipApp.className = "chip ok";
        chipApp.append(el("span", "dot"), "Application online");
      }
      const chipModel = $("chipModel");
      if (chipModel) {
        chipModel.textContent = "";
        chipModel.className = "chip ok";
        chipModel.append(el("span", "dot"), "Model: " + h.model);
      }
      $("ppeModeText").textContent = "AI: " + h.ppe_mode;
      if ($("sideDot")) $("sideDot").className = "dot";
      return h;
    } catch (e) {
      const chipApp = $("chipApp");
      if (chipApp) {
        chipApp.textContent = "";
        chipApp.className = "chip bad";
        chipApp.append(el("span", "dot bad"), "Server unreachable");
      }
      if ($("sideDot")) $("sideDot").className = "dot bad";
    }
  }

  async function loadSystem() {
    const kv = $("sysKv");
    kv.textContent = "";
    try {
      const [h, m] = await Promise.all([fetch("/api/health").then((r) => r.json()), j("/api/metrics")]);
      const rows = [
        ["Status", h.status],
        ["Project", h.project],
        ["Version", h.version],
        ["Active Organization", m.organization],
        ["Industry Focus", m.industry],
        ["Multi-tenant Isolation", m.multi_tenant_isolation ? "Enforced" : "Off"],
        ["Base Model", h.model],
        ["PPE Detection Mode", m.ppe_mode],
        ["24/7 Background Monitors", String(h.active_24x7_monitors ?? 0)],
        ["Incident tracking", m.incident_tracking ? "Enabled" : "Disabled"],
        ["PPE tracking", m.ppe_tracking ? "Enabled" : "Disabled"],
        ["Alert tracking", m.alerts_tracking ? "Enabled" : "Disabled"],
        ["Zone monitoring", m.zone_monitoring ? "Enabled" : "Disabled"],
        ["Total plant workers", String(m.total_workers ?? 0)],
        ["Registered worker profiles", String(m.registered_workers ?? 0)],
        ["Workers with illness", String(m.workers_with_illness ?? 0)],
        ["Active alerts", String(m.active_alerts)],
        ["Open incidents", String(m.open_incidents)],
      ];
      rows.forEach(([a, b]) => kv.append(el("dt", "", a), el("dd", "", b)));
    } catch (e) {
      kv.textContent = "Could not reach the server.";
    }
  }

  /* ---------------- GUARDIAN AI Assistant ---------------- */
  let guardianHistory = [];
  let guardianCoords = { lat: null, lon: null };

  function applyTheme(mode, persist) {
    const m = mode === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", m);
    document.body.setAttribute("data-theme", m);
    document.documentElement.style.colorScheme = m;
    document.body.style.colorScheme = m;
    const metaTheme = document.querySelector('meta[name="theme-color"]');
    if (metaTheme) metaTheme.setAttribute("content", m === "dark" ? "#120d0a" : "#f4f2ec");
    if ($("btnThemeDark")) $("btnThemeDark").classList.toggle("active", m === "dark");
    if ($("btnThemeLight")) $("btnThemeLight").classList.toggle("active", m === "light");
    try { localStorage.setItem("sg_theme", m); } catch (e) {}
    if (persist) saveUiPrefs({ theme_mode: m });
  }
  applyTheme((() => { try { return localStorage.getItem("sg_theme") || "light"; } catch (e) { return "light"; } })(), false);
  if ($("btnThemeDark")) $("btnThemeDark").addEventListener("click", (e) => { e.preventDefault(); applyTheme("dark", true); });
  if ($("btnThemeLight")) $("btnThemeLight").addEventListener("click", (e) => { e.preventDefault(); applyTheme("light", true); });
  document.addEventListener("click", (e) => {
    const btn = e.target && e.target.closest ? e.target.closest(".theme-btn[data-theme]") : null;
    if (btn) applyTheme(btn.dataset.theme, true);
  });

  function renderGuardianMarkdown(text) {
    const frag = document.createDocumentFragment();
    const lines = String(text || "").split(/\r?\n/);
    let listEl = null;
    let listTag = null;

    function appendInline(target, raw) {
      const parts = String(raw || "").split(/(\*\*[^*]+\*\*|`[^`]+`|\*[^*]+\*|_[^_]+_)/g);
      parts.forEach((p) => {
        if (p.startsWith("**") && p.endsWith("**") && p.length > 4) {
          target.appendChild(el("strong", "", p.slice(2, -2)));
        } else if (p.startsWith("`") && p.endsWith("`") && p.length > 2) {
          target.appendChild(el("code", "", p.slice(1, -1)));
        } else if (((p.startsWith("*") && p.endsWith("*")) || (p.startsWith("_") && p.endsWith("_"))) && p.length > 2) {
          const em = document.createElement("em");
          em.textContent = p.slice(1, -1);
          target.appendChild(em);
        } else {
          target.appendChild(document.createTextNode(p));
        }
      });
    }

    function flushList() {
      if (listEl) {
        frag.appendChild(listEl);
        listEl = null;
        listTag = null;
      }
    }

    lines.forEach((rawLine) => {
      const line = rawLine.trim();
      if (!line) {
        flushList();
        return;
      }
      const hMatch = line.match(/^#{1,4}\s+(.*)$/);
      if (hMatch) {
        flushList();
        const h = document.createElement("h4");
        appendInline(h, hMatch[1]);
        frag.appendChild(h);
        return;
      }
      const ulMatch = line.match(/^[-*•]\s+(.*)$/);
      if (ulMatch) {
        if (listTag !== "ul") { flushList(); listTag = "ul"; listEl = document.createElement("ul"); }
        const li = document.createElement("li");
        appendInline(li, ulMatch[1]);
        listEl.appendChild(li);
        return;
      }
      const olMatch = line.match(/^\d+[.)]\s+(.*)$/);
      if (olMatch) {
        if (listTag !== "ol") { flushList(); listTag = "ol"; listEl = document.createElement("ol"); }
        const li = document.createElement("li");
        appendInline(li, olMatch[1]);
        listEl.appendChild(li);
        return;
      }
      flushList();
      const p = document.createElement("div");
      p.style.margin = "3px 0";
      appendInline(p, rawLine);
      frag.appendChild(p);
    });
    flushList();
    return frag;
  }

  const GUARDIAN_WHITE_LOGO_SVG = '<img src="/static/logo.png" alt="GUARDIAN" class="white-guardian-logo">';

  function appendGuardianMsg(role, text, intentLabel, timeStr) {
    const box = $("guardianMessages");
    if (!box) return;
    const row = el("div", "g-msg " + (role === "user" ? "user" : "bot"));
    const av = el("div", "g-msg-av", role === "user" ? (activeUser && activeUser.username ? activeUser.username.slice(0, 2).toUpperCase() : "OP") : "");
    if (role !== "user") {
      av.innerHTML = GUARDIAN_WHITE_LOGO_SVG;
    }
    const bubble = el("div", "g-bubble");
    const body = el("div");
    body.appendChild(renderGuardianMarkdown(text));
    const meta = el("div", "g-meta");
    const leftMeta = el("span", "g-intent-tag", intentLabel || (role === "user" ? "You" : "GUARDIAN"));
    const rightMeta = el("span", "group");
    if (role !== "user") {
      const speakBtn = el("button", "g-copy-btn", "🔊 Speak");
      speakBtn.type = "button";
      speakBtn.addEventListener("click", () => speakGuardianText(text, speakBtn));
      const copyBtn = el("button", "g-copy-btn", "Copy");
      copyBtn.type = "button";
      copyBtn.addEventListener("click", () => {
        navigator.clipboard?.writeText(text).then(() => toast("Copied reply")).catch(() => toast("Copy not permitted"));
      });
      rightMeta.append(speakBtn, copyBtn);
    }
    rightMeta.appendChild(el("span", "", timeStr || new Date().toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit", hour12: true })));
    meta.append(leftMeta, rightMeta);
    bubble.append(body, meta);
    row.append(av, bubble);
    box.appendChild(row);
    box.scrollTop = box.scrollHeight;
  }

  function ensureGuardianWelcome() {
    const box = $("guardianMessages");
    if (!box || box.children.length > 0) return;
    appendGuardianMsg(
      "bot",
      "Ask me about **website features**, **industrial safety rules**, **live monitoring & incidents**, **worker attendance**, **troubleshooting**, or **current time & temperature**.",
      "Website Assistant"
    );
  }

  const INTENT_SAMPLE_QUESTIONS = {
    "Website Assistant": "What is AI Safety Guardian and how do I use Live Monitoring and Safety Zones?",
    "Industrial Safety": "What PPE is required in chemical hazard areas and what is a restricted zone?",
    "Monitoring Assistant": "How many incidents were detected today and are all cameras online?",
    "Worker Information": "How many workers are registered and checked in right now?",
    "Technical Support": "Why is my mobile or IP camera disconnected and how do I fix it?",
  };

  function applyGuardianStats(data) {
    if (!data) return;
    if (data.incidents && $("gIncToday")) {
      $("gIncToday").textContent = "";
      $("gIncToday").append(el("span", "", String(data.incidents.detected_today ?? 0)));
    }
    if (data.monitoring && $("gCamOnlineNote")) {
      $("gCamOnlineNote").textContent = `${data.monitoring.online_cameras ?? 0}/${data.monitoring.total_cameras ?? 0} cameras online`;
    }
    if (data.stats) {
      if ($("gChatsToday")) {
        $("gChatsToday").textContent = "";
        $("gChatsToday").append(el("span", "", String(data.stats.chats_today ?? 0)));
      }
      if ($("gChatsTotalNote")) $("gChatsTotalNote").textContent = `${data.stats.total_chats ?? 0} total queries`;
      if ($("gActivityChart") && data.stats.daily_activity) {
        const trend = data.stats.daily_activity.map((d) => ({ label: d.date.slice(5), value: d.count }));
        renderLineChart("gActivityChart", trend, { label: "GUARDIAN queries per day" });
      }
      const bars = $("gTopIntents");
      if (bars) {
        bars.textContent = "";
        const items = data.stats.top_intents || [];
        const max = Math.max(1, ...items.map((i) => i.count || 0));
        items.forEach((it) => {
          const w = el("div", "bar g-intent-row");
          w.title = `Click to ask a ${it.intent} question`;
          w.addEventListener("click", () => sendGuardianMessage(INTENT_SAMPLE_QUESTIONS[it.intent] || `Tell me about ${it.intent}`));
          const row = el("div");
          row.append(el("span", "", it.intent), el("b", "", String(it.count || 0)));
          const tr = el("div", "track"), f = el("div", "fill");
          f.style.width = ((it.count || 0) / max * 100) + "%";
          tr.appendChild(f);
          w.append(row, tr);
          bars.appendChild(w);
        });
      }
    }
  }

  async function loadGuardianStatus() {
    ensureGuardianWelcome();
    try {
      const p = new URLSearchParams();
      p.set("tz", String(-new Date().getTimezoneOffset()));
      if (guardianCoords.lat !== null && guardianCoords.lon !== null) {
        p.set("lat", String(guardianCoords.lat));
        p.set("lon", String(guardianCoords.lon));
      }
      const r = await j(`/api/guardian/status?${p.toString()}`);
      applyGuardianStats(r);
    } catch (e) {}
  }

  let guardianSpeechFromMic = false;
  function speakGuardianText(text, btn) {
    if (!("speechSynthesis" in window)) { toast("Audio playback is not supported in this browser"); return; }
    if (window.speechSynthesis.speaking) {
      window.speechSynthesis.cancel();
      if (btn) { btn.textContent = "🔊 Speak"; return; }
    }
    const clean = String(text || "").replace(/[*#`>_]/g, " ").replace(/\s+/g, " ").trim();
    if (!clean) return;
    const utt = new SpeechSynthesisUtterance(clean);
    utt.lang = LANG_SPEECH[activeLang] || "en-US";
    utt.rate = 1.02;
    if (btn) btn.textContent = "■ Stop";
    utt.onend = utt.onerror = () => { if (btn) btn.textContent = "🔊 Speak"; };
    window.speechSynthesis.speak(utt);
  }

  async function sendGuardianMessage(text, fromMic) {
    const q = (text || "").trim();
    if (!q) return;
    guardianSpeechFromMic = !!fromMic;
    ensureGuardianWelcome();
    appendGuardianMsg("user", q, "You");
    guardianHistory.push({ role: "user", text: q });
    const btn = $("guardianSendBtn");
    const inp = $("guardianInput");
    if (btn) { btn.disabled = true; btn.textContent = "Thinking…"; }
    if (inp) inp.value = "";
    const box = $("guardianMessages");
    let typingRow = null;
    if (box) {
      typingRow = el("div", "g-msg bot");
      const av = el("div", "g-msg-av");
      av.innerHTML = GUARDIAN_WHITE_LOGO_SVG;
      const bub = el("div", "g-bubble");
      const typ = el("span", "g-typing", "GUARDIAN is typing ");
      typ.append(el("i"), el("i"), el("i"));
      bub.appendChild(typ);
      typingRow.append(av, bub);
      box.appendChild(typingRow);
      box.scrollTop = box.scrollHeight;
    }
    try {
      const r = await j("/api/guardian/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message: q,
          history: guardianHistory.slice(-8),
          lat: guardianCoords.lat,
          lon: guardianCoords.lon,
          tz_minutes: -new Date().getTimezoneOffset(),
        }),
      });
      if (typingRow) typingRow.remove();
      appendGuardianMsg("bot", r.reply, r.intent || "GUARDIAN");
      guardianHistory.push({ role: "bot", text: r.reply });
      if (guardianSpeechFromMic) {
        guardianSpeechFromMic = false;
        speakGuardianText(r.reply);
      }
      if ($("guardianModeTag")) {
        $("guardianModeTag").textContent = r.used_gemini ? "Online" : "Basic mode";
      }
      applyGuardianStats(r);
    } catch (e) {
      if (typingRow) typingRow.remove();
      appendGuardianMsg("bot", "Assistant is temporarily unavailable. Please try again in a moment.", "Technical Support");
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "Send"; }
      if (inp) inp.focus();
    }
  }

  if ($("guardianForm")) {
    $("guardianForm").addEventListener("submit", (e) => {
      e.preventDefault();
      sendGuardianMessage($("guardianInput").value);
    });
  }
  if ($("guardianMicBtn")) {
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    let rec = null;
    let listening = false;
    const setMicUI = (on) => {
      listening = on;
      const b = $("guardianMicBtn");
      if (!b) return;
      b.classList.toggle("listening", on);
      b.setAttribute("aria-label", on ? "Listening" : "Voice input");
      b.title = on ? "Listening… click to stop" : "Speak with microphone";
    };
    $("guardianMicBtn").addEventListener("click", () => {
      if (!SpeechRec) {
        toast("Voice mic is not supported in this browser. Use Chrome or Edge.");
        return;
      }
      if (listening && rec) {
        rec.stop();
        return;
      }
      try {
        rec = new SpeechRec();
        rec.lang = LANG_SPEECH[activeLang] || "en-US";
        rec.interimResults = true;
        rec.maxAlternatives = 1;
        setMicUI(true);
        rec.onresult = (ev) => {
          let transcript = "";
          let isFinal = false;
          for (let i = ev.resultIndex; i < ev.results.length; i++) {
            transcript += ev.results[i][0].transcript;
            if (ev.results[i].isFinal) isFinal = true;
          }
          if ($("guardianInput")) $("guardianInput").value = transcript.trim();
          if (isFinal && transcript.trim()) {
            setMicUI(false);
            sendGuardianMessage(transcript.trim(), true);
          }
        };
        rec.onerror = (ev) => {
          setMicUI(false);
          if (ev.error === "not-allowed") toast("Microphone permission denied. Allow mic access in browser settings.");
          else if (ev.error !== "no-speech" && ev.error !== "aborted") toast("Mic error: " + ev.error);
        };
        rec.onend = () => setMicUI(false);
        rec.start();
      } catch (e) {
        setMicUI(false);
        toast("Could not start microphone");
      }
    });
  }
  if ($("guardianPrompts")) {
    $("guardianPrompts").querySelectorAll("[data-q]").forEach((b) =>
      b.addEventListener("click", () => sendGuardianMessage(b.dataset.q))
    );
  }
  if ($("btnGuardianClear")) {
    $("btnGuardianClear").addEventListener("click", () => {
      guardianHistory = [];
      if ($("guardianMessages")) $("guardianMessages").textContent = "";
      ensureGuardianWelcome();
    });
  }
  if ($("btnGuardianLoc")) {
    $("btnGuardianLoc").addEventListener("click", () => {
      if (!navigator.geolocation) { toast("Geolocation not supported in this browser"); return; }
      navigator.geolocation.getCurrentPosition(
        (pos) => {
          guardianCoords = { lat: pos.coords.latitude, lon: pos.coords.longitude };
          toast("Location updated for live weather");
          loadGuardianStatus();
        },
        () => toast("Location permission denied; using default plant weather")
      );
    });
  }
  if ($("guardianFab")) {
    $("guardianFab").addEventListener("click", () => show("guardian"));
  }

  /* ==================== PLANT OPERATIONS MODULES ==================== */
  /* ---- PERMIT TO WORK ---- */
  let permitsCache = [];
  let selectedPermitId = null;

  function permitStatusClass(st) {
    if (st === "Active") return "ok";
    if (st === "Pending approval") return "warn";
    if (st === "Expired") return "bad";
    return "info";
  }

  function renderPermitDetail(p) {
    if (!p) {
      selectedPermitId = null;
      if ($("ptwDetailTitle")) $("ptwDetailTitle").textContent = "Select a permit";
      if ($("ptwDetailMeta")) $("ptwDetailMeta").textContent = "Click any row to inspect checklist & controls";
      if ($("ptwChecklist")) $("ptwChecklist").innerHTML = "";
      if ($("ptwInsideTitle")) $("ptwInsideTitle").textContent = "Inside now: 0 workers";
      if ($("ptwInsideSub")) $("ptwInsideSub").textContent = "Cameras count entries and exits";
      if ($("btnPtwApprove")) $("btnPtwApprove").hidden = true;
      return;
    }
    selectedPermitId = p.id;
    if ($("ptwDetailTitle")) $("ptwDetailTitle").textContent = `${p.permit_code} · ${p.permit_type}`;
    if ($("ptwDetailMeta")) $("ptwDetailMeta").textContent = `${p.zone} · Issued ${p.issued_at || "09:00"} by ${p.issued_by || "Safety Officer"}`;
    const list = $("ptwChecklist");
    if (list) {
      const items = p.checklist || [];
      list.innerHTML = items.length
        ? items
            .map(
              (c) => `<li><span class="ptw-chk ${c.done ? "ok" : "warn"}">${c.done ? "✓" : "!"}</span><span>${esc(c.label)}</span></li>`
            )
            .join("")
        : `<li><span class="ptw-chk ok">✓</span><span>Standard site safety checklist verified</span></li>`;
    }
    if ($("ptwInsideTitle")) $("ptwInsideTitle").textContent = `Inside now: ${p.inside_count || 0} workers`;
    if ($("ptwInsideSub")) {
      $("ptwInsideSub").textContent = p.entry_time
        ? `Entry ${p.entry_time} · cameras count entries and exits`
        : "Cameras count entries and exits";
    }
    if ($("btnPtwApprove")) $("btnPtwApprove").hidden = p.status !== "Pending approval";
  }

  async function deletePermitById(id) {
    if (!id) return;
    try {
      await j(`/api/permits/${id}`, { method: "DELETE" });
      if (selectedPermitId === Number(id)) selectedPermitId = null;
      toast("Permit deleted");
      loadPermits();
    } catch (e) {
      toast(e.message || "Could not delete permit");
    }
  }

  async function loadPermits() {
    try {
      const r = await j("/api/permits");
      permitsCache = r.permits || [];
      const k = r.kpis || {};
      if ($("kPtwActive")) $("kPtwActive").innerHTML = `<span>${k.active || 0}</span>`;
      if ($("kPtwPending")) $("kPtwPending").innerHTML = `<span>${k.pending || 0}</span>`;
      if ($("kPtwExpiring")) $("kPtwExpiring").innerHTML = `<span>${k.expiring_2h || 0}</span>`;
      if ($("kPtwClosed")) $("kPtwClosed").innerHTML = `<span>${k.expired_closed || 0}</span>`;

      const tbody = $("ptwTbody");
      if (tbody) {
        if (!permitsCache.length) {
          tbody.innerHTML = `<tr><td colspan="6" style="text-align:center;color:var(--ink2);padding:18px">No permits recorded. Click <b>+ New permit</b> to create one.</td></tr>`;
          renderPermitDetail(null);
          return;
        }
        if (!selectedPermitId || !permitsCache.some((x) => x.id === selectedPermitId)) {
          selectedPermitId = permitsCache[0].id;
        }
        tbody.innerHTML = permitsCache
          .map(
            (p) => `
            <tr class="ptw-row ${p.id === selectedPermitId ? "selected" : ""}" data-ptw-id="${p.id}">
              <td><b>${esc(p.permit_code)}</b></td>
              <td>${esc(p.permit_type)}</td>
              <td>${esc(p.zone)}</td>
              <td>${esc(p.valid_until)}</td>
              <td><span class="op-pill ${permitStatusClass(p.status)}">${esc(p.status)}</span></td>
              <td><button type="button" class="btn danger sm" data-del-ptw="${p.id}">Delete</button></td>
            </tr>`
          )
          .join("");
        tbody.querySelectorAll("[data-ptw-id]").forEach((rowEl) => {
          rowEl.addEventListener("click", (ev) => {
            if (ev.target && ev.target.closest("[data-del-ptw]")) return;
            const id = Number(rowEl.getAttribute("data-ptw-id"));
            const found = permitsCache.find((x) => x.id === id);
            tbody.querySelectorAll(".ptw-row").forEach((r2) => r2.classList.remove("selected"));
            rowEl.classList.add("selected");
            renderPermitDetail(found);
          });
        });
        tbody.querySelectorAll("[data-del-ptw]").forEach((btn) => {
          btn.addEventListener("click", (ev) => {
            ev.stopPropagation();
            deletePermitById(btn.getAttribute("data-del-ptw"));
          });
        });
        const cur = permitsCache.find((x) => x.id === selectedPermitId) || permitsCache[0];
        renderPermitDetail(cur);
      }
    } catch (e) { console.error("loadPermits:", e); }
  }

  async function doPermitAction(action) {
    if (!selectedPermitId) return;
    try {
      await j(`/api/permits/${selectedPermitId}/action`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action }),
      });
      toast(`Permit ${action}d`);
      loadPermits();
    } catch (e) {
      toast(e.message || "Permit action failed");
    }
  }
  if ($("btnPtwApprove")) $("btnPtwApprove").addEventListener("click", () => doPermitAction("approve"));
  if ($("btnPtwExtend")) $("btnPtwExtend").addEventListener("click", () => doPermitAction("extend"));
  if ($("btnPtwClose")) $("btnPtwClose").addEventListener("click", () => doPermitAction("close"));
  if ($("btnPtwDelete")) $("btnPtwDelete").addEventListener("click", () => deletePermitById(selectedPermitId));

  function openPermitModal(defaultType, defaultZone) {
    if ($("ptwNewType") && defaultType) $("ptwNewType").value = defaultType;
    if ($("ptwNewZone") && defaultZone) $("ptwNewZone").value = defaultZone;
    if ($("ptwNewValid") && !$("ptwNewValid").value) {
      $("ptwNewValid").value = new Date().toISOString().slice(0, 10);
    }
    if ($("permitModal")) $("permitModal").hidden = false;
  }
  if ($("btnNewPermit")) $("btnNewPermit").addEventListener("click", () => openPermitModal("Hot work", "Solvent Store"));
  if ($("ptwModClose")) $("ptwModClose").addEventListener("click", () => { if ($("permitModal")) $("permitModal").hidden = true; });
  if ($("permitCreateForm")) {
    $("permitCreateForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await j("/api/permits", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            permit_type: $("ptwNewType").value,
            zone: $("ptwNewZone").value,
            valid_until: $("ptwNewValid").value,
            status: $("ptwNewStatus").value,
          }),
        });
        $("permitModal").hidden = true;
        toast("Permit created");
        loadPermits();
      } catch (err) {
        toast(err.message || "Could not create permit");
      }
    });
  }

  /* ---- CHEMICAL INVENTORY & SDS ---- */
  let chemicalsCache = [];
  function hazardPillClass(h) {
    const low = String(h || "").toLowerCase();
    if (low.includes("toxic") || low.includes("flammable")) return "bad";
    if (low.includes("oxidiser") || low.includes("oxidizer")) return "purple";
    return "warn";
  }

  async function loadChemicals() {
    try {
      const r = await j("/api/chemicals");
      chemicalsCache = r.chemicals || [];
      const tbody = $("chemTbody");
      if (tbody) {
        if (!chemicalsCache.length) {
          tbody.innerHTML = `<tr><td colspan="6" style="text-align:center;color:var(--ink2);padding:18px">No chemicals recorded. Click <b>+ Add chemical</b> to add one.</td></tr>`;
          return;
        }
        tbody.innerHTML = chemicalsCache
          .map(
            (c) => `
            <tr>
              <td><b>${esc(c.name)}</b><br><small style="color:var(--ink2)">${esc(c.formula)}</small></td>
              <td>${(c.hazards || []).map((h) => `<span class="op-pill ${hazardPillClass(h)}">${esc(h)}</span>`).join(" ")}</td>
              <td>${esc(c.location_label)}</td>
              <td>${esc(c.quantity)}</td>
              <td><button type="button" class="btn sm" data-open-sds="${c.id}">Open</button></td>
              <td><button type="button" class="btn danger sm" data-del-chem="${c.id}">Delete</button></td>
            </tr>`
          )
          .join("");
        tbody.querySelectorAll("[data-open-sds]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const id = Number(btn.getAttribute("data-open-sds"));
            const c = chemicalsCache.find((x) => x.id === id);
            if (!c) return;
            if ($("sdsModFormula")) $("sdsModFormula").textContent = `${c.formula} · ${c.location_label}`;
            if ($("sdsModTitle")) $("sdsModTitle").textContent = `${c.name} — Safety Data Sheet`;
            if ($("sdsModKv")) {
              $("sdsModKv").innerHTML = `
                <dt>Quantity on site</dt><dd>${esc(c.quantity)}</dd>
                <dt>Section 4 · First Aid</dt><dd>${esc(c.sds_section4)}</dd>
                <dt>Section 6 · Spill</dt><dd>${esc(c.sds_spill)}</dd>
                <dt>Section 7 · Storage</dt><dd>${esc(c.sds_storage)}</dd>
                <dt>Section 8 · PPE</dt><dd>${esc(c.sds_ppe)}</dd>
              `;
            }
            if ($("sdsModal")) $("sdsModal").hidden = false;
          });
        });
        tbody.querySelectorAll("[data-del-chem]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const id = btn.getAttribute("data-del-chem");
            try {
              await j(`/api/chemicals/${id}`, { method: "DELETE" });
              toast("Chemical deleted");
              loadChemicals();
            } catch (e) {
              toast(e.message || "Could not delete chemical");
            }
          });
        });
      }
    } catch (e) { console.error("loadChemicals:", e); }
  }

  if ($("sdsModClose")) $("sdsModClose").addEventListener("click", () => { if ($("sdsModal")) $("sdsModal").hidden = true; });
  if ($("btnAddChem")) $("btnAddChem").addEventListener("click", () => {
    if ($("chemModal")) $("chemModal").hidden = false;
    if ($("chemNewClass") && $("chemNewClassCustom")) {
      const isC = $("chemNewClass").value === "__custom__";
      $("chemNewClassCustom").hidden = !isC;
      $("chemNewClassCustom").required = isC;
    }
    if ($("chemNewBay") && $("chemNewBayCustom")) {
      const isB = $("chemNewBay").value === "__custom__";
      $("chemNewBayCustom").hidden = !isB;
      $("chemNewBayCustom").required = isB;
    }
  });
  if ($("chemModClose")) $("chemModClose").addEventListener("click", () => { if ($("chemModal")) $("chemModal").hidden = true; });
  if ($("chemNewClass")) $("chemNewClass").addEventListener("change", () => {
    const c = $("chemNewClassCustom");
    if (!c) return;
    const isCustom = $("chemNewClass").value === "__custom__";
    c.hidden = !isCustom;
    c.required = isCustom;
    if (isCustom) c.focus();
  });
  if ($("chemNewBay")) $("chemNewBay").addEventListener("change", () => {
    const b = $("chemNewBayCustom");
    if (!b) return;
    const isCustom = $("chemNewBay").value === "__custom__";
    b.hidden = !isCustom;
    b.required = isCustom;
    if (isCustom) b.focus();
  });
  if ($("chemCreateForm")) {
    $("chemCreateForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const rawClass = $("chemNewClass").value;
      const compatClass = rawClass === "__custom__" ? ($("chemNewClassCustom")?.value.trim() || "other") : rawClass;
      const rawBay = $("chemNewBay").value;
      const storageBay = rawBay === "__custom__" ? ($("chemNewBayCustom")?.value.trim() || "Bay A") : rawBay;
      try {
        await j("/api/chemicals", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            name: $("chemNewName").value,
            formula: $("chemNewFormula").value,
            hazards: $("chemNewHazards").value,
            compat_class: compatClass,
            bay: storageBay,
            quantity: $("chemNewQty").value,
            sds_section4: $("chemNewSds4").value,
          }),
        });
        $("chemModal").hidden = true;
        if ($("chemNewClassCustom")) { $("chemNewClassCustom").value = ""; $("chemNewClassCustom").hidden = true; $("chemNewClassCustom").required = false; }
        if ($("chemNewBayCustom")) { $("chemNewBayCustom").value = ""; $("chemNewBayCustom").hidden = true; $("chemNewBayCustom").required = false; }
        toast("Chemical added");
        loadChemicals();
      } catch (err) {
        toast(err.message || "Could not add chemical");
      }
    });
  }

  /* ---- TRAINING & CERTIFICATES ---- */
  function certClass(st) {
    if (st === "valid") return "ok";
    if (st === "expiring") return "warn";
    return "bad";
  }
  function accessClass(acc) {
    if (acc === "All zones") return "ok";
    if (acc === "Limited") return "warn";
    return "bad";
  }

  async function loadTraining() {
    try {
      const r = await j("/api/training");
      const k = r.kpis || {};
      if ($("kTrValid")) $("kTrValid").innerHTML = `<span>${k.valid || 0}</span>`;
      if ($("kTrExpiring")) $("kTrExpiring").innerHTML = `<span>${k.expiring_30d || 0}</span>`;
      if ($("kTrExpired")) $("kTrExpired").innerHTML = `<span>${k.expired || 0}</span>`;
      if ($("kTrBlocked")) $("kTrBlocked").innerHTML = `<span>${k.blocked || 0}</span>`;
      if ($("trProgressFill")) {
        const tot = (k.valid || 0) + (k.expiring_30d || 0) + (k.expired || 0);
        const pct = tot > 0 ? Math.round(((k.valid || 0) / tot) * 100) : 100;
        $("trProgressFill").style.width = `${pct}%`;
      }

      const tbody = $("trainingTbody");
      if (tbody) {
        const workers = r.workers || [];
        if (!workers.length) {
          tbody.innerHTML = `<tr><td colspan="7" style="text-align:center;color:var(--ink2);padding:18px">No worker certificates uploaded yet. Click <b>+ Upload certificate</b> to add one.</td></tr>`;
        } else {
          tbody.innerHTML = workers
            .map(
              (w) => `
              <tr>
                <td><b>${esc(w.worker_name)}</b></td>
                <td><span class="op-pill ${certClass(w.fire_status)}">${esc(w.fire_fighting)}</span></td>
                <td><span class="op-pill ${certClass(w.gas_status)}">${esc(w.gas_handling)}</span></td>
                <td><span class="op-pill ${certClass(w.first_aid_status)}">${esc(w.first_aid)}</span></td>
                <td><span class="op-pill ${certClass(w.confined_status)}">${esc(w.confined_space)}</span></td>
                <td><span class="op-pill ${accessClass(w.zone_access)}">${esc(w.zone_access)}</span></td>
                <td class="group">${
                  w.zone_access !== "All zones" || w.fire_status !== "valid" || w.gas_status !== "valid" || w.first_aid_status !== "valid" || w.confined_status !== "valid"
                    ? `<button type="button" class="btn sm" data-renew-cert="${w.id}">Renew</button>`
                    : ""
                }${w.cert_file ? `<a class="btn sm" href="/api/training/file/${encodeURIComponent(w.cert_file)}" target="_blank">View</a>` : ""}<button type="button" class="btn danger sm" data-del-cert="${w.id}">Delete</button></td>
              </tr>`
            )
            .join("");
          tbody.querySelectorAll("[data-renew-cert]").forEach((btn) => {
            btn.addEventListener("click", async () => {
              const id = btn.getAttribute("data-renew-cert");
              try {
                await j(`/api/training/renew/${id}`, {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ field: "all", valid_until: "Dec 2027" }),
                });
                toast("Certificate renewed & zone access restored");
                loadTraining();
              } catch (e) {
                toast(e.message || "Renewal failed");
              }
            });
          });
          tbody.querySelectorAll("[data-del-cert]").forEach((btn) => {
            btn.addEventListener("click", async () => {
              const id = btn.getAttribute("data-del-cert");
              try {
                await j(`/api/training/${id}`, { method: "DELETE" });
                toast("Certificate deleted");
                loadTraining();
              } catch (e) {
                toast(e.message || "Could not delete certificate");
              }
            });
          });
        }
      }

      const al = $("trainingAlertsList");
      if (al) {
        const alerts = r.alerts || [];
        al.innerHTML = alerts.length
          ? alerts
              .map(
                (a) => `
                <div class="tr-alert-item">
                  <b>${esc(a.title)}</b>
                  <small>${esc(a.detail)}</small>
                </div>`
              )
              .join("")
          : `<div class="tr-alert-item"><b>No active certificate alerts</b><small>All workers entering hazard zones hold valid certificates.</small></div>`;
      }
    } catch (e) { console.error("loadTraining:", e); }
  }

  if ($("btnUploadCert")) $("btnUploadCert").addEventListener("click", () => { if ($("certUploadModal")) $("certUploadModal").hidden = false; });
  if ($("certModClose")) $("certModClose").addEventListener("click", () => { if ($("certUploadModal")) $("certUploadModal").hidden = true; });
  if ($("certUploadForm")) {
    $("certUploadForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData();
        fd.append("worker_name", $("certWorkerName").value);
        fd.append("worker_code", $("certWorkerCode").value);
        fd.append("cert_type", $("certType").value);
        fd.append("valid_until", $("certValidUntil").value);
        const f = $("certFileInput") && $("certFileInput").files[0];
        if (f) fd.append("file", f);
        const r = await fetch(withOrg("/api/training/upload"), { method: "POST", body: fd });
        const d = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(d.error || "Upload failed");
        $("certUploadModal").hidden = true;
        $("certUploadForm").reset();
        toast("Certificate uploaded & saved");
        loadTraining();
      } catch (err) {
        toast(err.message || "Could not upload certificate");
      }
    });
  }

  /* Four-step tabbed registration form in Worker Profiles */
  function setWorkerRegStep(stepNum) {
    document.querySelectorAll(".step-tab[data-step-tab]").forEach((b) => {
      b.classList.toggle("active", b.getAttribute("data-step-tab") === String(stepNum));
    });
    document.querySelectorAll(".step-panel[data-step-panel]").forEach((p) => {
      const match = p.getAttribute("data-step-panel") === String(stepNum);
      p.classList.toggle("active", match);
      p.hidden = !match;
    });
  }
  document.querySelectorAll(".step-tab[data-step-tab]").forEach((b) => {
    b.addEventListener("click", () => setWorkerRegStep(b.getAttribute("data-step-tab")));
  });
  document.querySelectorAll("[data-step-goto]").forEach((b) => {
    b.addEventListener("click", () => setWorkerRegStep(b.getAttribute("data-step-goto")));
  });

  function refreshAnalytics() {
    loadMetrics();
    loadDetections();
  }

  async function refreshAllData() {
    await Promise.all([loadCameras(), loadZones(), loadMetrics(), loadDetections(), loadIncidents(), loadAlerts(), loadSettings(), loadPermits(), loadChemicals(), loadTraining()]);
  }

  /* Alarm sound on every page: ask the server what is wrong right now, once a second */
  setInterval(pollAlarmState, 1000);

  health();
  bootstrapSession();
  setInterval(health, 8000);
  setInterval(() => {
    if (!document.hidden && activeUser) {
      refreshAnalytics();
      loadIncidents();
      loadAlerts();
    }
  }, 6000);
})();