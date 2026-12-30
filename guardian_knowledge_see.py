[
 {
  "key": "about",
  "category": "Website Assistant",
  "questions": [
   "What is AI Safety Guardian?",
   "Explain AI Safety Guardian",
   "Tell me about this website",
   "What does this platform do?",
   "Project information"
  ],
  "keywords": "overview platform project purpose",
  "answer": "**AI Safety Guardian** is an AI safety-monitoring platform for chemical and industrial plants.\n- Watches camera feeds and finds workers with YOLO\n- Checks PPE (helmet, vest, gloves, mask) and safety zones\n- Sounds loud alarms and saves snapshot evidence as incident reports\n- Keeps a worker register from ID-badge scans or manual check in / check out\n- Each company sees only its own data\n\nPages: Overview, Live Monitoring, Cameras & Sites, Worker Register, Incident Reports, Safety Zones, Safety Analytics, Workers Settings, Audit Logs, System Status."
 },
 {
  "key": "live_monitoring",
  "category": "Website Assistant",
  "questions": [
   "How does Live Monitoring work?",
   "How do I start live monitoring?",
   "How to use the live camera page?",
   "How do I start the camera?"
  ],
  "keywords": "live monitoring start stop camera stream",
  "answer": "**Live Monitoring**\n- Open Live Monitoring and choose the camera at the top right.\n- Press **Start monitoring** and allow the browser camera (IP cameras are pulled automatically).\n- The AI draws boxes on workers; the right side shows each worker's PPE and zone status.\n- A violation turns the banner red, plays the alarm and saves an incident with a snapshot.\n- Extras: Start recording, Fullscreen, Sound alerts, Volume and Test sounds.\nMonitoring is remembered after you close the website."
 },
 {
  "key": "mobile_camera",
  "category": "Website Assistant",
  "questions": [
   "How do I connect my mobile camera?",
   "How to use phone as a camera?",
   "How do I add an IP Webcam?",
   "Connect Android phone camera",
   "How to add RTSP camera?"
  ],
  "keywords": "mobile phone ip webcam rtsp url add connect wifi",
  "answer": "**Connect a phone or IP camera**\n- Start an IP-camera app on the phone (for example IP Webcam). Phone and PC must be on the same Wi-Fi.\n- Open **Cameras & Sites**, then **Add new camera**.\n- Set Stream type to **RTSP / IP Camera URL** and paste the address, e.g. `http://192.168.x.x:8080/shot.jpg` or `rtsp://...`.\n- Save, then press **Start**. Tick **24/7 Background Monitoring** to keep it running with the website closed.\nTo use the phone's own browser camera, open the site over **HTTPS**; browsers block the camera on plain http."
 },
 {
  "key": "add_camera",
  "category": "Website Assistant",
  "questions": [
   "How do I add a new camera?",
   "How to register a camera?",
   "Where can I manage cameras?"
  ],
  "keywords": "camera add edit delete site area",
  "answer": "Open **Cameras & Sites** and fill the **Add new camera** form: camera ID, name, site, dedicated zone, area label, stream type and URL. Use Edit on a camera to change it. **Delete** asks you to confirm because it also removes the camera's zones."
 },
 {
  "key": "monitor_247",
  "category": "Website Assistant",
  "questions": [
   "What is 24/7 background monitoring?",
   "Does monitoring continue when the website is closed?",
   "How do I keep cameras running all the time?"
  ],
  "keywords": "24/7 background closed server always",
  "answer": "**24/7 Background Monitoring** keeps an IP/RTSP camera checked by the server even when no browser is open. Enable it when adding or editing the camera, or press Start on it. Incidents and the siren still work, and the dashboard shows the live view when you open it again."
 },
 {
  "key": "zones_edit",
  "category": "Website Assistant",
  "questions": [
   "How do I edit safety zones?",
   "How to draw a zone?",
   "How can I change the zone area?",
   "How do I resize a zone?"
  ],
  "keywords": "zone edit draw resize move save delete reset",
  "answer": "**Safety Zones**\n- Pick the camera, then drag a zone box to move it or drag a corner to resize (or type the X/Y numbers).\n- Choose the type: safe, dangerous or restricted, then press **Save zone**.\n- **Delete zone** and **Reset default zones** ask for confirmation.\nKeep one zone per area; several zones covering the whole picture cause confusing alerts."
 },
 {
  "key": "incident_reports",
  "category": "Website Assistant",
  "questions": [
   "How do I generate incident reports?",
   "Where can I see incident reports?",
   "How do I download an incident report?",
   "How are incidents created?"
  ],
  "keywords": "incident report evidence snapshot filter",
  "answer": "Incidents are created automatically when a violation is confirmed, with the original and annotated snapshot.\n- **Incident Reports** page: filter by status, severity, type, camera and dates, then click a row to investigate.\n- Update the status (open, investigating, action taken, resolved, closed) and record corrective actions.\n- **Export CSV** is on Incident Reports and Safety Analytics.\n- **Print**: press Print Report on Safety Analytics, or Ctrl+P on any page; it prints the full page with a header."
 },
 {
  "key": "handle_incident",
  "category": "Website Assistant",
  "questions": [
   "How do I resolve an incident?",
   "How do I record a corrective action?",
   "How to acknowledge an alert?",
   "How do I close an incident?"
  ],
  "keywords": "resolve acknowledge corrective action status investigate",
  "answer": "Open **Incident Reports**, click the row, check both snapshots, then set the status and record a **corrective action** (what was done, who is responsible, verification). **Acknowledge** silences an alert. **Resolve all open** asks for confirmation; use it only when everything has really been dealt with."
 },
 {
  "key": "export_print",
  "category": "Website Assistant",
  "questions": [
   "How do I export data to CSV?",
   "How do I print the page?",
   "How to print a full page report?",
   "Can I download the register?"
  ],
  "keywords": "export csv print pdf download report",
  "answer": "- **CSV**: use Export CSV on Incident Reports, Safety Analytics (pick All time / Daily / Monthly / Yearly first) and Worker Register.\n- **Print**: Print Report on Safety Analytics, or press **Ctrl+P** on any page. The whole page prints with a header showing company, page and time. In the print window you can choose Save as PDF."
 },
 {
  "key": "worker_register",
  "category": "Website Assistant",
  "questions": [
   "How does the Worker Register work?",
   "How do I check a worker in?",
   "How do I check a worker out?",
   "What does the check in button do?"
  ],
  "keywords": "register check in out attendance inside outside badge",
  "answer": "**Worker Register** shows who is inside the plant.\n- Workers appear when their ID-badge QR code is seen by a camera.\n- In the Action column one button switches: **Check in** (worker is outside, going to work) or **Check out** (worker is inside, leaving).\n- A worker marked **Checked In** in Workers Settings stays inside until checked out, even if the website closes.\n- Click a row to see all visits."
 },
 {
  "key": "badges",
  "category": "Website Assistant",
  "questions": [
   "How do ID badges work?",
   "What is the QR badge?",
   "Are badges secure?"
  ],
  "keywords": "badge qr id signed scan",
  "answer": "Each worker gets a **signed QR badge**. When a camera sees it, the worker is marked inside and the visit time is counted. Badges are signed so a copied or invented QR code is rejected. Scans only count for the worker's own company."
 },
 {
  "key": "workers_settings",
  "category": "Website Assistant",
  "questions": [
   "Where are the PPE rules set?",
   "How do I choose required PPE?",
   "How do I add a worker?",
   "How do I edit a worker?",
   "Where is Workers Settings?"
  ],
  "keywords": "workers settings facility ppe rules add edit worker",
  "answer": "**Workers Settings** holds plant details and the worker list.\n- **AI PPE Kit Detection Rules**: switch detection on or off and choose the required items (helmet, vest, gloves, mask), then **Save facility settings**.\n- Add or edit a worker (ID, name, department, zone, fitness for duty).\n- **Duty Check-In** column: one button, Check in or Check out.\nDelete asks for confirmation."
 },
 {
  "key": "analytics",
  "category": "Website Assistant",
  "questions": [
   "What do the analytics charts show?",
   "How do I read the pie charts?",
   "What is on Safety Analytics?"
  ],
  "keywords": "analytics charts graphs pie trend hour severity",
  "answer": "**Safety Analytics** shows the daily incident trend, severity by day, incidents by hour, violations by type, pie charts (type, severity, status, worker health), PPE compliance bars and the busiest sites and cameras. Pick All time, Daily, Monthly or Yearly at the top. Click a pie slice to jump to those incidents."
 },
 {
  "key": "alarm_sounds",
  "category": "Website Assistant",
  "questions": [
   "What sounds do the alarms play?",
   "How does the siren work?",
   "What do the alarm sounds mean?",
   "Which sound is for no helmet?"
  ],
  "keywords": "sound alarm siren beep buzzer whoop volume",
  "answer": "Alarms play from the monitoring-room PC and repeat without gaps until the problem is gone.\n- **No PPE kit**: warning beep\n- **Dangerous zone**: factory warning buzzer\n- **Restricted zone**: evacuation alarm whoop\n- **Fire / emergency**: red alert alarm\nUse **Sound alerts**, **Volume** and **Test sounds** on Live Monitoring."
 },
 {
  "key": "audit_logs",
  "category": "Website Assistant",
  "questions": [
   "What are Audit Logs?",
   "How can I see who changed a setting?"
  ],
  "keywords": "audit log history who changed",
  "answer": "**Audit Logs** record who did what and when: sign-ins, camera, zone and worker changes, deletes and status updates. Use it to find out who changed a setting."
 },
 {
  "key": "login_rules",
  "category": "Website Assistant",
  "questions": [
   "Why am I asked to sign in again?",
   "Does the site remember my login?",
   "How does sign in work?"
  ],
  "keywords": "login session password remember browser closed",
  "answer": "You must enter your **username and password every time you reopen the browser**; a page refresh keeps you signed in, and the Exit button signs you out. Your settings (sound, camera, view) are saved and come back after you sign in."
 },
 {
  "key": "roles",
  "category": "Website Assistant",
  "questions": [
   "Who can see worker records?",
   "What can each role do?",
   "Why can't I see workers?"
  ],
  "keywords": "role permission viewer officer admin access",
  "answer": "Worker records are for **supervisors, managers and admins**. Viewers can see monitoring numbers but not worker details. Each company only sees its own data. Medical details are never shown in the chat."
 },
 {
  "key": "install_app",
  "category": "Website Assistant",
  "questions": [
   "How do I install the app?",
   "Can I use it on my phone?",
   "What is the Install App button?"
  ],
  "keywords": "install pwa phone app mobile",
  "answer": "Use the **Install App** button at the top (or your browser's install option) to add Safety Guardian like an app on a PC or phone. On a phone the camera features need the site opened over HTTPS."
 },
 {
  "key": "recording",
  "category": "Website Assistant",
  "questions": [
   "How do I record video?",
   "Where are recordings saved?"
  ],
  "keywords": "record recording video save",
  "answer": "On Live Monitoring press **Start recording** (the camera must be running) and **Stop recording** to save the video file into the project's recordings folder."
 },
 {
  "key": "helmet",
  "category": "Industrial Safety",
  "questions": [
   "Why is a safety helmet necessary?",
   "Why wear a hard hat?",
   "When must I wear a helmet?"
  ],
  "keywords": "helmet head protection",
  "answer": "A safety helmet protects the head from falling objects, impacts, splashes and electrical contact. It is required wherever there is overhead work, moving equipment or process hazards. Wear it with the chin strap fastened, replace it after a hard hit and keep it free of cracks."
 },
 {
  "key": "vest",
  "category": "Industrial Safety",
  "questions": [
   "Why is a high visibility vest needed?",
   "Why wear a safety vest?"
  ],
  "keywords": "vest high visibility reflective",
  "answer": "A high-visibility vest makes workers easy to see for forklift, truck and crane drivers, especially in low light and dust. Wear it closed and keep it clean so the reflective strips work."
 },
 {
  "key": "gloves",
  "category": "Industrial Safety",
  "questions": [
   "Why are safety gloves needed?",
   "Which gloves should I wear for chemicals?"
  ],
  "keywords": "gloves hands chemical heat cut",
  "answer": "Gloves protect hands from chemicals, heat, cuts and abrasion. Use the type that suits the task (chemical-resistant for acids and solvents, heat-resistant near hot surfaces), check for holes before use, and never reuse contaminated or damaged gloves."
 },
 {
  "key": "mask",
  "category": "Industrial Safety",
  "questions": [
   "Why is a mask or respirator needed?",
   "When do I need a respirator?"
  ],
  "keywords": "mask respirator dust fumes vapour lungs",
  "answer": "Masks and respirators protect the lungs from dust, fumes, vapours and low-oxygen air. Use the type the area requires, make sure it fits tightly and is within its filter life. Workers with breathing problems should be assigned away from fume areas."
 },
 {
  "key": "eye_protection",
  "category": "Industrial Safety",
  "questions": [
   "Why wear safety goggles?",
   "When is eye protection needed?"
  ],
  "keywords": "goggles eye face shield splash",
  "answer": "Safety goggles or a face shield protect the eyes from chemical splashes, dust and flying particles. Wear them whenever pouring, sampling, grinding or working near pressurised lines. Regular glasses are not a substitute."
 },
 {
  "key": "ppe",
  "category": "Industrial Safety",
  "questions": [
   "What is PPE?",
   "Why is PPE important?",
   "What PPE is needed in the plant?"
  ],
  "keywords": "ppe personal protective equipment",
  "answer": "**PPE** (Personal Protective Equipment) means helmet, high-visibility vest, gloves and mask or respirator, plus goggles, boots and suits where needed. It is the last line of defence when hazards cannot be removed completely. Safety Guardian checks PPE on camera for the items switched on in Workers Settings."
 },
 {
  "key": "gas_leak",
  "category": "Industrial Safety",
  "questions": [
   "What should workers do during gas leakage?",
   "What to do in a gas leak?",
   "Gas leak procedure",
   "Toxic gas emergency"
  ],
  "keywords": "gas leak toxic emergency evacuate upwind",
  "answer": "**Gas leak**\n- Stop work and warn others; raise the alarm and tell your supervisor.\n- Do not use phones, switches, vehicles or anything that could spark.\n- Move away crosswind or upwind to the assembly point by the nearest safe exit.\n- Do not return. Only trained responders with the right equipment may help.\n- Take a head count and report anyone missing.\n\n_General guidance. Always follow your plant's own procedure._"
 },
 {
  "key": "fire",
  "category": "Industrial Safety",
  "questions": [
   "What should I do in a fire?",
   "Fire emergency procedure",
   "What to do when the fire alarm sounds?"
  ],
  "keywords": "fire alarm extinguisher evacuate",
  "answer": "**Fire**\n- Raise the alarm and call the emergency number.\n- Leave by the nearest safe exit to the assembly point; do not use lifts.\n- Fight only a small fire, only if trained and you have a clear escape route.\n- Do not go back inside until the all-clear.\n\n_General guidance. Always follow your plant's own procedure._"
 },
 {
  "key": "chemical_spill",
  "category": "Industrial Safety",
  "questions": [
   "What should I do during a chemical spill?",
   "How to handle a spill?",
   "Chemical spill procedure"
  ],
  "keywords": "chemical spill leak containment spill kit",
  "answer": "**Chemical spill**\n- Warn people nearby and keep away from the vapour.\n- Report it at once.\n- Only trained people with the correct PPE should contain it (spill kit, stop the source if safe).\n- Never wash unknown chemicals into drains.\n- Check the safety data sheet.\n\n_General guidance. Always follow your plant's own procedure._"
 },
 {
  "key": "chemical_contact",
  "category": "Industrial Safety",
  "questions": [
   "What to do if chemical splashes on skin or eyes?",
   "Chemical in my eye"
  ],
  "keywords": "splash skin eye first aid rinse emergency shower",
  "answer": "**Chemical splash**\n- Go to the nearest emergency shower or eye-wash at once.\n- Rinse with plenty of clean water for at least 15 minutes; remove contaminated clothing while rinsing.\n- Tell your supervisor and get medical help; take the chemical's name or safety data sheet with you.\n\n_General guidance. Always follow your plant's own procedure._"
 },
 {
  "key": "evacuation",
  "category": "Industrial Safety",
  "questions": [
   "What is an evacuation?",
   "How should I evacuate?",
   "What is the assembly point?"
  ],
  "keywords": "evacuation assembly point head count exit",
  "answer": "**Evacuation**: when the alarm sounds, stop work, switch off equipment only if safe, leave by the marked route without running, go to the assembly point, wait for the head count and do not re-enter until the all-clear. In Safety Guardian the evacuation whoop sounds for restricted-zone entry."
 },
 {
  "key": "zone_dangerous",
  "category": "Industrial Safety",
  "questions": [
   "Explain dangerous zones",
   "What is a dangerous zone?",
   "What happens in a dangerous area?"
  ],
  "keywords": "dangerous zone area process reactor high hazard",
  "answer": "A **Dangerous Zone** is a process area (reactors, valves, storage) with high hazards. Workers may enter only with the required PPE. Entering raises a **high** severity incident and plays the **factory warning buzzer** continuously until the worker leaves. Workers marked Restricted or on Medical leave should not be assigned there."
 },
 {
  "key": "zone_restricted",
  "category": "Industrial Safety",
  "questions": [
   "What is a restricted zone?",
   "Explain restricted zones",
   "What happens if someone enters a restricted area?"
  ],
  "keywords": "restricted zone area no-go authorised critical",
  "answer": "A **Restricted Zone** is a no-go area for unauthorised people. Any entry raises a **critical** incident and plays the **evacuation alarm whoop** until the person leaves. Only authorised, properly equipped staff should be inside."
 },
 {
  "key": "zone_safe",
  "category": "Industrial Safety",
  "questions": [
   "What is a safe zone?",
   "What is the entry zone?",
   "What is a PPE inspection zone?"
  ],
  "keywords": "safe zone entry ppe inspection",
  "answer": "A **Safe / Entry zone** (PPE inspection zone) is a normal walking or entry area. No zone alarm is raised, but PPE rules still apply, so a missing helmet or vest still triggers the warning beep."
 },
 {
  "key": "sds",
  "category": "Industrial Safety",
  "questions": [
   "What is a safety data sheet?",
   "What is an SDS?",
   "Where do I find chemical hazard information?"
  ],
  "keywords": "sds msds safety data sheet chemical hazard",
  "answer": "A **Safety Data Sheet (SDS)** tells you a chemical's hazards, safe handling, storage, first aid and spill response. Read it before working with a chemical, and keep a copy where the chemical is used."
 },
 {
  "key": "heat_stress",
  "category": "Industrial Safety",
  "questions": [
   "How do I prevent heat stress?",
   "What are signs of heat exhaustion?"
  ],
  "keywords": "heat stress exhaustion hot water",
  "answer": "Drink water regularly, take breaks in shade or cool areas and avoid heavy work in the hottest hours. Signs of heat exhaustion: heavy sweating, dizziness, headache, nausea. Move the person to a cool place, give water and get medical help if they do not recover.\n\n_General guidance. Always follow your plant's own procedure._"
 },
 {
  "key": "lockout",
  "category": "Industrial Safety",
  "questions": [
   "What is lockout tagout?",
   "How do I isolate equipment safely?"
  ],
  "keywords": "lockout tagout loto isolation maintenance",
  "answer": "**Lockout / tagout** means isolating and locking energy sources (electric, pressure, steam) before maintenance, putting a tag on the lock, and testing that the equipment is dead. Only the person who put on a lock may remove it.\n\n_General guidance. Always follow your plant's own procedure._"
 },
 {
  "key": "near_miss",
  "category": "Industrial Safety",
  "questions": [
   "What is a near miss?",
   "How should I report a near miss?"
  ],
  "keywords": "near miss report unsafe condition",
  "answer": "A **near miss** is an event that could have caused harm but did not. Report it to your supervisor straight away. Reporting near misses prevents real accidents. Record corrective actions in Incident Reports.\n\n_General guidance. Always follow your plant's own procedure._"
 },
 {
  "key": "hearing",
  "category": "Industrial Safety",
  "questions": [
   "Why is hearing protection needed?",
   "When to wear ear plugs?"
  ],
  "keywords": "hearing ear plugs noise",
  "answer": "Hearing protection (ear plugs or muffs) is needed in noisy areas, usually above 85 dB. Noise damage is permanent and builds up slowly, so wear it every time in marked areas."
 },
 {
  "key": "confined_space",
  "category": "Industrial Safety",
  "questions": [
   "What is a confined space?",
   "Confined space entry rules"
  ],
  "keywords": "confined space tank entry permit",
  "answer": "A **confined space** (tank, vessel, pit) has limited entry and poor air. Enter only with a valid permit, tested air, a standby person outside and rescue arrangements ready. Never enter to rescue someone without breathing equipment.\n\n_General guidance. Always follow your plant's own procedure._"
 },
 {
  "key": "camera_offline",
  "category": "Technical Support",
  "questions": [
   "Why is my camera disconnected?",
   "Camera is offline",
   "Why is my camera not connecting?",
   "Camera shows no signal",
   "Why is the camera screen black?"
  ],
  "keywords": "camera offline disconnected no signal black ip phone wifi",
  "answer": "**Camera disconnected - check**\n- Phone / IP camera: the app is running, phone and PC on the same Wi-Fi; open the stream URL in a browser to test it.\n- Cameras & Sites: check the URL, press **Set Online**, then **Start**.\n- Laptop webcam: close other apps using it (Zoom, Teams), allow camera permission, use localhost or HTTPS.\n- Samsung / virtual cameras are hidden on purpose; choose your real webcam.\n- If the picture stays black run `python camera_test.py`."
 },
 {
  "key": "detection_not_working",
  "category": "Technical Support",
  "questions": [
   "Why is detection not working?",
   "Why is object detection not working?",
   "Helmet is not detected",
   "AI is not detecting workers",
   "Detection is wrong"
  ],
  "keywords": "detection not working yolo ppe workers boxes",
  "answer": "**Detection not working - check**\n- Live Monitoring is started and the camera shows a picture.\n- On Cameras & Sites, AI is not paused on that camera.\n- Workers Settings: **Enable AI PPE Kit Detection** is ticked.\n- PPE needs a trained model file (`ppe_model.pt`). Without it the app only guesses from colours and the worker card says 'PPE not monitored'. Train one with `train_ppe.py`.\n- Good light, worker fully visible. Lower `PPE_CONF` / `PERSON_CONF` in .env to catch more.\n- Run `python check_install.py`, restart the app and press Ctrl+F5."
 },
 {
  "key": "false_alarms",
  "category": "Technical Support",
  "questions": [
   "Why are there false alarms?",
   "Why does it say dangerous area when I am in a safe area?",
   "How do I reduce false alerts?"
  ],
  "keywords": "false alarm wrong zone duplicate safe area dangerous",
  "answer": "False alarms usually come from **overlapping or duplicate zones** (for example several zones covering the whole picture) or from PPE guessing without a trained model. Delete duplicate zones in Safety Zones, keep one zone per area, use a trained `ppe_model.pt`, and raise `PPE_CONF` slightly. A violation must be seen several times before an incident is created."
 },
 {
  "key": "database_error",
  "category": "Technical Support",
  "questions": [
   "How can I fix a database connection error?",
   "Database is locked",
   "Database error",
   "App will not start database"
  ],
  "keywords": "database error locked sqlite safety_guardian.db",
  "answer": "**Database problems**\n- 'database is locked': another program (a DB viewer or a second copy of the app) has `safety_guardian.db` open. Close it and restart the app.\n- Run only one copy of the app and make sure the project folder is writable.\n- Back up `safety_guardian.db` before trying fixes. Never delete it; it holds all incidents and settings.\n- Read the last lines in the terminal and run `python check_install.py`."
 },
 {
  "key": "no_sound",
  "category": "Technical Support",
  "questions": [
   "Why is there no alarm sound?",
   "Alarm is not playing",
   "Sound not working",
   "I cannot hear the siren"
  ],
  "keywords": "no sound alarm silent browser click volume siren",
  "answer": "**No alarm sound - check**\n- Click once anywhere on the page (browsers block sound until then).\n- **Sound alerts** is On and **Volume** is up; press **Test sounds**.\n- PC volume and speakers are on.\n- Set `SERVER_SIREN=1` in .env so the server plays the siren even when the browser tab is asleep."
 },
 {
  "key": "slow",
  "category": "Technical Support",
  "questions": [
   "Why is the website slow?",
   "Why is the FPS low?",
   "Live monitoring is laggy"
  ],
  "keywords": "slow lag fps delay performance",
  "answer": "**To speed up**\n- In .env set `PPE_PERSON_CROPS=0` (turns off the close-up PPE pass) or lower `DETECT_IMGSZ` and `PPE_IMGSZ` (for example 480).\n- Run only the cameras you need and close extra browser tabs.\n- Use a PC with an NVIDIA graphics card for much higher FPS.\nRestart the app after changing .env."
 },
 {
  "key": "cant_login",
  "category": "Technical Support",
  "questions": [
   "I forgot my password",
   "I cannot log in",
   "Login is not working"
  ],
  "keywords": "login password forgot cannot sign in reset",
  "answer": "If the password is wrong or forgotten, ask your company admin to reset it (admins can use `manage_users.py`). If you are signed out often, the server may have restarted or the session ended; sign in again."
 },
 {
  "key": "samsung_camera",
  "category": "Technical Support",
  "questions": [
   "Why does the wrong camera open?",
   "How do I hide the Samsung camera?",
   "Windows Virtual Camera problem"
  ],
  "keywords": "samsung virtual camera phone link wrong camera",
  "answer": "The Samsung / Phone Link / Windows Virtual Camera is hidden on purpose and never chosen. If the wrong camera still opens, press **Ctrl+F5** to load the latest page and pick your webcam in the camera list on Live Monitoring. For a phone, add it as an IP camera on Cameras & Sites."
 },
 {
  "key": "https_camera",
  "category": "Technical Support",
  "questions": [
   "Why does the browser camera need HTTPS?",
   "Camera permission denied",
   "Browser camera is not working on my phone"
  ],
  "keywords": "https camera permission denied browser phone secure",
  "answer": "Browsers only allow the camera on **localhost or HTTPS**. On a phone, open the site through the HTTPS start script (`start_mobile_https.ps1`) and accept the certificate. If permission was denied, allow Camera for the site in the browser's site settings and reload."
 },
 {
  "key": "print_problem",
  "category": "Technical Support",
  "questions": [
   "Why does printing cut the page?",
   "Print is not full page"
  ],
  "keywords": "print cut page missing",
  "answer": "Press **Ctrl+Shift+R** to load the newest page, then print with **Ctrl+P**, paper A4, Margins Default and **Background graphics** ticked. The whole page prints with a header; buttons and the camera picture are left out on purpose."
 },
 {
  "key": "after_update",
  "category": "Technical Support",
  "questions": [
   "The website looks old after the update",
   "How do I load the latest version?",
   "Changes are not showing"
  ],
  "keywords": "update restart ctrl f5 cache old version",
  "answer": "Stop the app completely and start it again, then press **Ctrl+F5** in the browser to bypass the cache. Run `python check_install.py` to see whether all files were updated."
 },
 {
  "key": "camera_permission",
  "category": "Technical Support",
  "questions": [
   "Camera is in use by another app",
   "Could not start the camera"
  ],
  "keywords": "camera in use busy another app permission",
  "answer": "Close other programs using the webcam (Zoom, Teams, camera app), allow the camera permission when the browser asks, then press **Retry**. Only one app can use a webcam at a time."
 },
 {
  "key": "privacy_medical",
  "category": "Worker Information",
  "questions": [
   "Can you show a worker's illness?",
   "What medical conditions do workers have?",
   "Show worker medical details"
  ],
  "keywords": "illness medical health privacy condition sensitive",
  "answer": "For privacy I do **not** show workers' illness or medical details in the chat. Authorised staff can see them in **Workers Settings**. I can tell you registered workers, who is inside, working time and visits."
 },
 {
  "key": "working_time",
  "category": "Worker Information",
  "questions": [
   "How is total working time calculated?",
   "What is a worker's total working time?",
   "How does the register count time?"
  ],
  "keywords": "working time total hours calculated visits",
  "answer": "Total working time is the sum of all visits: from check in to check out. Badge visits end when the worker has not been seen for a while; manual check-ins stay open until someone checks the worker out. See each worker's visits in **Worker Register**."
 },
 {
  "key": "worker_numbers",
  "category": "Worker Information",
  "questions": [
   "What does Worker #1 mean?",
   "Why are workers not named in alerts?"
  ],
  "keywords": "worker number anonymous id camera name",
  "answer": "The AI follows people in the camera picture as anonymous **Worker #1, #2...**, so incidents are not tied to named staff. Open the incident's snapshot to see who was involved, then record the corrective action."
 },
 {
  "key": "fitness_status",
  "category": "Worker Information",
  "questions": [
   "What does restricted or medical leave mean?",
   "How do I mark a worker unfit?"
  ],
  "keywords": "fitness restricted leave duty clearance",
  "answer": "In Workers Settings each worker has a **duty clearance**: Fit for duty, Restricted (kept out of hazardous zones) or Medical leave. Change it with Edit on the worker."
 },
 {
  "key": "add_worker",
  "category": "Worker Information",
  "questions": [
   "How do I register a new worker?",
   "How do I delete a worker?"
  ],
  "keywords": "register add delete worker employee",
  "answer": "Open **Workers Settings**, fill Add worker (ID, name, department, zone, fitness) and press Add worker. Use **Edit** to change a worker and **Delete** to remove one (it asks you to confirm)."
 }
]