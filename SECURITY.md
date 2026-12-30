# Deploying AI Safety Guardian in a plant - security checklist

**Built in (this repo)**
- No default logins. `DEMO_MODE=0` (default) removes the demo gate/accounts; accounts still using old demo passwords are disabled at startup.
- First start creates one admin; the one-time password is written to `initial_admin_password.txt` (delete it after signing in). Add staff with `python manage_users.py add ...`.
- Password rules (10+ chars, mixed), failed-login lockout (5 tries -> 15 min), sign-in/out and failed attempts in the audit log, 8-hour sessions.
- Worker illness/medical notes are visible to admin roles only, and every view is audited.
- Cross-site request blocking, security headers, camera URLs limited to the local network.

**You still need to do (not something code can do)**
1. **HTTPS.** Put the app behind a reverse proxy with a real certificate (Caddy or nginx), set `TRUST_PROXY=1` and `COOKIE_SECURE=1`, and bind the app to `HOST=127.0.0.1`.
2. **Network.** Keep cameras on their own VLAN; only the server needs to reach them. Firewall the server so only the proxy port is open to the plant LAN. Never expose it to the internet.
3. **Camera accounts.** Change the default passwords on every camera. RTSP URLs with a password are stored in the database - protect the database file and backups.
4. **Backups.** Copy `safety_guardian.db` and `evidence/` somewhere else daily, and test a restore.
5. **Privacy.** The system records workers' images and health information. Get management/HR approval, tell workers, and check the data-protection law that applies (for India, the DPDP Act 2023). Set `RETENTION_DAYS` / `EVIDENCE_RETENTION_DAYS` to what policy allows.
6. **Alarms are an aid, not a safeguard.** Do not rely on this system as the only protection against fire, gas or PPE violations.