"""
Plant Operations module for AI Safety Guardian:
- Evacuation & Muster Headcount
- Permit to Work (PTW)
- Chemical Inventory & Safety Data Sheets (SDS)
- Training & Certificates
"""

import csv
import io
import json
import os
import secrets
import threading
from datetime import datetime, timedelta
from pathlib import Path
from flask import Response, jsonify, request, send_from_directory
from werkzeug.utils import secure_filename

_DATA_DIR = Path(os.environ.get("DATA_DIR") or Path(__file__).resolve().parent)
CERT_UPLOAD_DIR = _DATA_DIR / "uploads" / "certificates"
CERT_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
_PLANT_LOCK = threading.Lock()


def _now_iso():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def ensure_plant_tables(conn):
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS evacuation_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            organization_id INTEGER NOT NULL UNIQUE,
            active INTEGER NOT NULL DEFAULT 1,
            title TEXT NOT NULL,
            started_at TEXT NOT NULL,
            started_by TEXT NOT NULL DEFAULT 'Safety Officer',
            inside_count INTEGER NOT NULL DEFAULT 42,
            at_muster_count INTEGER NOT NULL DEFAULT 31,
            visitors_total INTEGER NOT NULL DEFAULT 2,
            visitors_muster INTEGER NOT NULL DEFAULT 1,
            muster_a_name TEXT NOT NULL DEFAULT 'Muster Point A · Main gate',
            muster_a_count INTEGER NOT NULL DEFAULT 18,
            muster_a_cap INTEGER NOT NULL DEFAULT 24,
            muster_b_name TEXT NOT NULL DEFAULT 'Muster Point B · North car park',
            muster_b_count INTEGER NOT NULL DEFAULT 13,
            muster_b_cap INTEGER NOT NULL DEFAULT 18,
            wind_note TEXT NOT NULL DEFAULT 'Use the north gate route. Chlorine Bay is upwind of Point A.',
            updated_at TEXT NOT NULL
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS evacuation_roster (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            organization_id INTEGER NOT NULL,
            worker_name TEXT NOT NULL,
            worker_code TEXT NOT NULL,
            role TEXT NOT NULL,
            last_seen_cam TEXT NOT NULL,
            last_seen_area TEXT NOT NULL,
            last_seen_time TEXT NOT NULL,
            muster_point TEXT NOT NULL DEFAULT 'Muster Point A · Main gate',
            status TEXT NOT NULL DEFAULT 'missing',
            is_visitor INTEGER NOT NULL DEFAULT 0,
            marked_safe_at TEXT,
            marked_safe_by TEXT
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS work_permits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            organization_id INTEGER NOT NULL,
            permit_code TEXT NOT NULL,
            permit_type TEXT NOT NULL,
            zone TEXT NOT NULL,
            valid_until TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Pending approval',
            issued_by TEXT NOT NULL DEFAULT 'Safety Officer',
            issued_at TEXT NOT NULL DEFAULT '09:00',
            inside_count INTEGER NOT NULL DEFAULT 0,
            entry_time TEXT NOT NULL DEFAULT '',
            checklist_json TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS chemical_inventory (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            organization_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            formula TEXT NOT NULL,
            hazards_json TEXT NOT NULL DEFAULT '[]',
            compat_class TEXT NOT NULL DEFAULT 'other',
            bay TEXT NOT NULL,
            location_label TEXT NOT NULL,
            quantity TEXT NOT NULL,
            sds_section4 TEXT NOT NULL,
            sds_ppe TEXT NOT NULL DEFAULT 'Chemical splash goggles, acid-resistant gloves, face shield, lab apron.',
            sds_storage TEXT NOT NULL DEFAULT 'Store in cool, dry, well-ventilated compatible containment bay.',
            sds_spill TEXT NOT NULL DEFAULT 'Evacuate non-essential staff, contain with inert absorbent, neutralize only if trained.',
            updated_at TEXT NOT NULL
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS worker_certificates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            organization_id INTEGER NOT NULL,
            worker_name TEXT NOT NULL,
            worker_code TEXT NOT NULL,
            fire_fighting TEXT NOT NULL,
            fire_status TEXT NOT NULL DEFAULT 'valid',
            gas_handling TEXT NOT NULL,
            gas_status TEXT NOT NULL DEFAULT 'valid',
            first_aid TEXT NOT NULL,
            first_aid_status TEXT NOT NULL DEFAULT 'valid',
            confined_space TEXT NOT NULL,
            confined_status TEXT NOT NULL DEFAULT 'valid',
            zone_access TEXT NOT NULL DEFAULT 'All zones',
            alert_title TEXT DEFAULT '',
            alert_detail TEXT DEFAULT '',
            cert_file TEXT DEFAULT '',
            updated_at TEXT NOT NULL
        )
        """
    )
    try:
        cur.execute("ALTER TABLE worker_certificates ADD COLUMN cert_file TEXT DEFAULT ''")
    except Exception:
        pass
    conn.commit()


def seed_org_plant_data(conn, org_id):
    """No-op: dummy sample seeding disabled so only real user records appear."""
    return


def _seed_org_plant_data_disabled(conn, org_id):
    cur = conn.cursor()
    now = datetime.now()
    now_str = now.strftime("%Y-%m-%d %H:%M:%S")

    # 1. Evacuation session & roster
    row = cur.execute(
        "SELECT id FROM evacuation_sessions WHERE organization_id = ?", (org_id,)
    ).fetchone()
    if not row:
        started_dt = (now - timedelta(minutes=4, seconds=12)).strftime("%Y-%m-%d %H:%M:%S")
        cur.execute(
            """
            INSERT INTO evacuation_sessions (
                organization_id, active, title, started_at, started_by,
                inside_count, at_muster_count, visitors_total, visitors_muster,
                muster_a_name, muster_a_count, muster_a_cap,
                muster_b_name, muster_b_count, muster_b_cap,
                wind_note, updated_at
            ) VALUES (?, 1, ?, ?, 'Safety Officer', 42, 31, 2, 1,
                      'Muster Point A · Main gate', 18, 24,
                      'Muster Point B · North car park', 13, 18,
                      'Use the north gate route. Chlorine Bay is upwind of Point A.', ?)
            """,
            (org_id, "Chlorine Bay restricted-zone alarm", started_dt, now_str),
        )

    roster_cnt = cur.execute(
        "SELECT COUNT(*) AS c FROM evacuation_roster WHERE organization_id = ?", (org_id,)
    ).fetchone()["c"]
    if roster_cnt == 0:
        roster_seed = [
            ("Ravi Kumar", "CHM-104", "Reactor operator", "CAM-04", "Chlorine Bay", "14:31", "Muster Point A · Main gate", "missing", 0),
            ("Anita Desai", "CHM-117", "Lab technician", "CAM-02", "Acid Storage", "14:29", "Muster Point A · Main gate", "missing", 0),
            ("Imran Sheikh", "CON-023", "Contractor · welder", "CAM-03", "Solvent Store", "14:26", "Muster Point B · North car park", "missing", 1),
            ("Meera Joshi", "CHM-121", "Process operator", "CAM-01", "Reactor Bay", "14:30", "Muster Point A · Main gate", "missing", 0),
            ("Suresh Patil", "CHM-088", "Maintenance", "CAM-05", "Pump House", "14:24", "Muster Point B · North car park", "missing", 0),
            ("Karan Verma", "CHM-134", "Shift chemist", "CAM-02", "Acid Storage", "14:22", "Muster Point A · Main gate", "missing", 0),
            ("Deepak Nair", "CHM-142", "Instrument tech", "CAM-04", "Chlorine Bay", "14:21", "Muster Point B · North car park", "missing", 0),
            ("Pooja Kulkarni", "CHM-109", "Safety marshall", "CAM-01", "Reactor Bay", "14:20", "Muster Point A · Main gate", "missing", 0),
            ("Nitin Rao", "CHM-156", "Utility operator", "CAM-05", "Pump House", "14:19", "Muster Point B · North car park", "missing", 0),
        ]
        for w in roster_seed:
            cur.execute(
                """
                INSERT INTO evacuation_roster (
                    organization_id, worker_name, worker_code, role,
                    last_seen_cam, last_seen_area, last_seen_time,
                    muster_point, status, is_visitor
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (org_id, *w),
            )

    # 2. Work permits
    ptw_cnt = cur.execute(
        "SELECT COUNT(*) AS c FROM work_permits WHERE organization_id = ?", (org_id,)
    ).fetchone()["c"]
    if ptw_cnt == 0:
        confined_checklist = json.dumps([
            {"label": "Vessel isolated and drained", "done": True},
            {"label": "Atmosphere tested before entry", "done": True},
            {"label": "Standby person at the manhole", "done": True},
            {"label": "Rescue plan briefed", "done": True},
            {"label": "Re-test due at 13:30", "done": False},
        ])
        hotwork_checklist = json.dumps([
            {"label": "Flammables cleared within 11m", "done": True},
            {"label": "Fire watch assigned", "done": False},
            {"label": "LEL gas test < 0% LEL", "done": False},
        ])
        default_checklist = json.dumps([
            {"label": "LOTO tags verified", "done": True},
            {"label": "Area barricaded", "done": True},
            {"label": "Supervisor sign-off", "done": True},
        ])
        permits_seed = [
            ("PTW-0231", "Hot work", "Solvent Store", "16:00", "Pending approval", "Safety Officer", "13:45", 0, "", hotwork_checklist),
            ("PTW-0230", "Confined space entry", "Reactor R-2 tank", "15:30", "Active", "Safety Officer", "09:00", 2, "11:42", confined_checklist),
            ("PTW-0229", "Line breaking", "Acid transfer line", "17:00", "Active", "Plant Manager", "10:15", 2, "10:30", default_checklist),
            ("PTW-0228", "Work at height", "Cooling tower", "13:00", "Expired", "Safety Officer", "08:00", 0, "", default_checklist),
            ("PTW-0227", "Electrical isolation", "Pump House", "18:00", "Active", "Electrical Lead", "09:30", 1, "09:45", default_checklist),
            ("PTW-0226", "Hot work", "Workshop", "12:00", "Closed", "Safety Officer", "07:30", 0, "", default_checklist),
        ]
        for p in permits_seed:
            cur.execute(
                """
                INSERT INTO work_permits (
                    organization_id, permit_code, permit_type, zone, valid_until,
                    status, issued_by, issued_at, inside_count, entry_time,
                    checklist_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (org_id, *p, now_str),
            )

    # 3. Chemical inventory
    chem_cnt = cur.execute(
        "SELECT COUNT(*) AS c FROM chemical_inventory WHERE organization_id = ?", (org_id,)
    ).fetchone()["c"]
    if chem_cnt == 0:
        chems_seed = [
            (
                "Sulfuric acid 98%", "H₂SO₄", json.dumps(["Corrosive"]), "acid",
                "Bay B", "Bay B · Acid Storage", "4,200 L",
                "Remove contaminated clothing, rinse with plenty of water for at least 15 minutes, and call the plant medical team.",
                "Full face shield, chemical splash goggles, butyl/neoprene gloves, acid-resistant apron.",
                "Store in corrosion-resistant bunded bay away from bases, alkalis, and organics.",
                "Neutralize cautiously with soda ash or lime after containment; avoid direct water jet on concentrated acid.",
            ),
            (
                "Sodium hydroxide 50%", "NaOH", json.dumps(["Corrosive"]), "base",
                "Bay B", "Bay B · Acid Storage", "2,000 L",
                "Flush affected skin immediately with copious running water for 15–30 minutes while removing contaminated clothing. Seek urgent medical care.",
                "Chemical goggles, face shield, alkali-resistant nitrile/neoprene gloves, rubber boots.",
                "Store in dedicated alkali bay, strictly separated from strong acids (reacts violently).",
                "Dike spill, absorb with dry sand/vermiculite, neutralize only with dilute weak acid under supervision.",
            ),
            (
                "Chlorine", "Cl₂", json.dumps(["Toxic", "Oxidiser"]), "oxidiser",
                "Chlorine Bay", "Chlorine Bay", "12 cylinders",
                "Move person to fresh air immediately. If liquid chlorine contacts skin or eyes, flush with water for 15 minutes and summon medical team.",
                "SCBA or full-face chlorine respirator, chemical-resistant suit and gloves.",
                "Store upright with valve caps in dedicated ventilated Chlorine Bay away from flammables and reducers.",
                "Trigger Chlorine Bay evacuation alarm, isolate valve from upwind, deploy water fog curtain.",
            ),
            (
                "Toluene", "C₇H₈", json.dumps(["Flammable"]), "solvent",
                "Solvent Store", "Solvent Store", "3,500 L",
                "Wash affected skin thoroughly with soap and water. Remove soaked clothing away from ignition sources and seek medical advice if irritation persists.",
                "Viton/PVA chemical gloves, splash goggles, anti-static FR coveralls.",
                "Store in grounded flammable-liquid cabinet/store, away from oxidisers and hot-work areas.",
                "Eliminate all ignition sources, cover with alcohol-resistant foam, absorb with non-sparking tools.",
            ),
            (
                "Hydrochloric acid 33%", "HCl", json.dumps(["Corrosive"]), "acid",
                "Bay A", "Bay A", "1,800 L",
                "Irrigate skin with large amounts of water for at least 15 minutes. Do not apply neutralizing agents directly to skin.",
                "Acid gas respirator, chemical goggles, face shield, neoprene gloves.",
                "Keep in lined acid tanks in Bay A with scrubber vent; segregate from bases and oxidisers.",
                "Ventilate area, contain with dike, neutralize with sodium bicarbonate.",
            ),
            (
                "Ammonia solution", "NH₃ (aq)", json.dumps(["Toxic"]), "base",
                "Bay C", "Bay C", "900 L",
                "Flush skin and eyes with lukewarm water for at least 15 minutes; move to fresh air immediately if vapours were inhaled.",
                "Ammonia cartridge respirator, chemical splash goggles, butyl gloves.",
                "Store in cool shaded Bay C away from acids, chlorine, and halogens.",
                "Contain runoff, dilute cautiously with water spray from upwind, ventilate.",
            ),
        ]
        for c in chems_seed:
            cur.execute(
                """
                INSERT INTO chemical_inventory (
                    organization_id, name, formula, hazards_json, compat_class,
                    bay, location_label, quantity, sds_section4, sds_ppe,
                    sds_storage, sds_spill, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (org_id, *c, now_str),
            )

    # 4. Worker certificates
    cert_cnt = cur.execute(
        "SELECT COUNT(*) AS c FROM worker_certificates WHERE organization_id = ?", (org_id,)
    ).fetchone()["c"]
    if cert_cnt == 0:
        certs_seed = [
            ("Ravi Kumar", "CHM-104", "Mar 2027", "valid", "Aug 2027", "valid", "Jan 2027", "valid", "Nov 2027", "valid", "All zones", "", ""),
            ("Anita Desai", "CHM-117", "Jun 2027", "valid", "12 days left", "expiring", "Sep 2027", "valid", "Oct 2027", "valid", "All zones", "Anita Desai · gas handling", "Renewal due in 12 days · reminder sent to her manager"),
            ("Imran Sheikh", "CON-023", "Feb 2027", "valid", "Expired", "expired", "Dec 2027", "valid", "Jul 2027", "valid", "Blocked", "Imran Sheikh entered Solvent Store", "Gas-handling certificate expired 3 days ago"),
            ("Meera Joshi", "CHM-121", "21 days left", "expiring", "Apr 2027", "valid", "May 2027", "valid", "Mar 2027", "valid", "All zones", "", ""),
            ("Suresh Patil", "CHM-088", "Oct 2027", "valid", "Sep 2027", "valid", "Expired", "expired", "Aug 2027", "valid", "Limited", "", ""),
        ]
        for w in certs_seed:
            cur.execute(
                """
                INSERT INTO worker_certificates (
                    organization_id, worker_name, worker_code,
                    fire_fighting, fire_status, gas_handling, gas_status,
                    first_aid, first_aid_status, confined_space, confined_status,
                    zone_access, alert_title, alert_detail, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (org_id, *w, now_str),
            )

    conn.commit()


def _compute_bay_compatibility(chemicals):
    bay_order = ["Bay A", "Bay B", "Bay C", "Solvent Store", "Chlorine Bay"]
    by_bay = {b: [] for b in bay_order}
    for ch in chemicals:
        b = ch["bay"]
        if b not in by_bay:
            by_bay[b] = []
        by_bay[b].append(ch)

    conflicts = []
    bays = []
    for bay_name, items in by_bay.items():
        classes = {it["compat_class"] for it in items}
        formulas = [it["formula"] for it in items]
        incompatible_reason = None
        if "acid" in classes and "base" in classes:
            acids = [it["name"] for it in items if it["compat_class"] == "acid"]
            bases = [it["name"] for it in items if it["compat_class"] == "base"]
            incompatible_reason = (
                f"{acids[0]} is next to {bases[0]} in {bay_name}",
                "Acids and strong bases react violently. Move one of them to a separate bay.",
            )
        elif "oxidiser" in classes and "solvent" in classes:
            incompatible_reason = (
                f"Oxidiser stored with flammable solvent in {bay_name}",
                "Oxidisers and flammable solvents create severe fire/explosion risk.",
            )

        if incompatible_reason:
            conflicts.append(
                {
                    "bay": bay_name,
                    "title": incompatible_reason[0],
                    "detail": incompatible_reason[1],
                }
            )
        bays.append(
            {
                "bay": bay_name,
                "summary": " + ".join(formulas) if formulas else "Empty",
                "status": "incompatible" if incompatible_reason else "ok",
                "status_label": "Incompatible" if incompatible_reason else "Compatible",
            }
        )
    return bays, conflicts


def register_plant_operations_routes(app, require_auth, officer_roles, admin_roles, get_connection, log_audit):
    with get_connection() as conn:
        ensure_plant_tables(conn)

    # ---------------- PERMIT TO WORK ----------------
    @app.get("/api/permits")
    @require_auth(officer_roles | {"viewer", "worker"})
    def api_get_permits(ctx):
        org_id = ctx["org_id"]
        with get_connection() as conn:
            ensure_plant_tables(conn)
            seed_org_plant_data(conn, org_id)
            rows = conn.execute(
                "SELECT * FROM work_permits WHERE organization_id = ? ORDER BY id ASC",
                (org_id,),
            ).fetchall()

        permits = []
        for r in rows:
            d = dict(r)
            try:
                d["checklist"] = json.loads(d.get("checklist_json") or "[]")
            except Exception:
                d["checklist"] = []
            permits.append(d)

        active_cnt = sum(1 for p in permits if p["status"] == "Active")
        pending_cnt = sum(1 for p in permits if p["status"] == "Pending approval")
        expired_closed_cnt = sum(1 for p in permits if p["status"] in ("Expired", "Closed"))
        expiring_soon = sum(1 for p in permits if p["status"] == "Active" and p["valid_until"] <= "16:00")

        return jsonify(
            {
                "permits": permits,
                "kpis": {
                    "active": active_cnt,
                    "pending": pending_cnt,
                    "expiring_2h": expiring_soon,
                    "expired_closed": expired_closed_cnt,
                },
                "alert": None,
            }
        )

    @app.post("/api/permits")
    @require_auth(officer_roles)
    def api_create_permit(ctx):
        org_id = ctx["org_id"]
        data = request.get_json(silent=True) or {}
        permit_type = (data.get("permit_type") or "Hot work").strip()
        zone = (data.get("zone") or "Solvent Store").strip()
        valid_until = (data.get("valid_until") or "18:00").strip()
        status = (data.get("status") or "Active").strip()
        inside_count = int(data.get("inside_count") or 0)
        now_str = _now_iso()
        issued_at = datetime.now().strftime("%H:%M")

        checklist = [
            {"label": "Area gas & LEL check completed", "done": True},
            {"label": "Required PPE & fire watch verified", "done": True},
            {"label": "Supervisor authorization signed", "done": status == "Active"},
        ]

        with get_connection() as conn:
            ensure_plant_tables(conn)
            max_id = conn.execute(
                "SELECT COALESCE(MAX(id), 231) AS m FROM work_permits"
            ).fetchone()["m"]
            code = f"PTW-{231 + max_id:04d}"
            cur = conn.execute(
                """
                INSERT INTO work_permits (
                    organization_id, permit_code, permit_type, zone, valid_until,
                    status, issued_by, issued_at, inside_count, entry_time,
                    checklist_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    org_id,
                    code,
                    permit_type,
                    zone,
                    valid_until,
                    status,
                    ctx.get("name") or ctx["username"],
                    issued_at,
                    inside_count,
                    issued_at if inside_count > 0 else "",
                    json.dumps(checklist),
                    now_str,
                ),
            )
            conn.commit()
            log_audit(conn, ctx, "permit_created", f"{code} {permit_type} at {zone}")
        return jsonify({"ok": True, "permit_code": code})

    @app.post("/api/permits/<int:permit_id>/action")
    @require_auth(officer_roles)
    def api_permit_action(ctx, permit_id):
        org_id = ctx["org_id"]
        data = request.get_json(silent=True) or {}
        action = (data.get("action") or "").strip().lower()
        with get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM work_permits WHERE id = ? AND organization_id = ?",
                (permit_id, org_id),
            ).fetchone()
            if not row:
                return jsonify({"error": "Permit not found"}), 404

            new_status = row["status"]
            new_valid = row["valid_until"]
            if action == "approve":
                new_status = "Active"
            elif action == "close":
                new_status = "Closed"
            elif action == "extend":
                val = (row["valid_until"] or "").strip()
                if len(val) == 10 and val[4] == "-" and val[7] == "-":
                    try:
                        dt = datetime.strptime(val, "%Y-%m-%d") + timedelta(days=1)
                        new_valid = dt.strftime("%Y-%m-%d")
                    except Exception:
                        new_valid = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
                else:
                    try:
                        hh, mm = [int(x) for x in val.split(":")[:2]]
                        hh = (hh + 2) % 24
                        new_valid = f"{hh:02d}:{mm:02d}"
                    except Exception:
                        new_valid = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
                if new_status == "Expired":
                    new_status = "Active"
            else:
                return jsonify({"error": "Invalid action"}), 400

            conn.execute(
                "UPDATE work_permits SET status = ?, valid_until = ? WHERE id = ? AND organization_id = ?",
                (new_status, new_valid, permit_id, org_id),
            )
            conn.commit()
            log_audit(conn, ctx, f"permit_{action}", f"{row['permit_code']} -> {new_status} ({new_valid})")
        return jsonify({"ok": True, "status": new_status, "valid_until": new_valid})

    @app.delete("/api/permits/<int:permit_id>")
    @require_auth(officer_roles)
    def api_delete_permit(ctx, permit_id):
        org_id = ctx["org_id"]
        with get_connection() as conn:
            row = conn.execute(
                "SELECT permit_code, permit_type FROM work_permits WHERE id = ? AND organization_id = ?",
                (permit_id, org_id),
            ).fetchone()
            if not row:
                return jsonify({"error": "Permit not found"}), 404
            conn.execute(
                "DELETE FROM work_permits WHERE id = ? AND organization_id = ?",
                (permit_id, org_id),
            )
            conn.commit()
            log_audit(conn, ctx, "permit_deleted", f"{row['permit_code']} ({row['permit_type']})")
        return jsonify({"ok": True})

    # ---------------- CHEMICAL INVENTORY & SDS ----------------
    @app.get("/api/chemicals")
    @require_auth(officer_roles | {"viewer", "worker"})
    def api_get_chemicals(ctx):
        org_id = ctx["org_id"]
        with get_connection() as conn:
            ensure_plant_tables(conn)
            seed_org_plant_data(conn, org_id)
            rows = conn.execute(
                "SELECT * FROM chemical_inventory WHERE organization_id = ? ORDER BY id ASC",
                (org_id,),
            ).fetchall()

        chemicals = []
        for r in rows:
            d = dict(r)
            try:
                d["hazards"] = json.loads(d.get("hazards_json") or "[]")
            except Exception:
                d["hazards"] = []
            chemicals.append(d)

        bays, conflicts = _compute_bay_compatibility(chemicals)
        return jsonify({"chemicals": chemicals, "bays": bays, "conflicts": conflicts})

    @app.post("/api/chemicals")
    @require_auth(admin_roles)
    def api_add_chemical(ctx):
        org_id = ctx["org_id"]
        data = request.get_json(silent=True) or {}
        name = (data.get("name") or "").strip()
        if not name:
            return jsonify({"error": "Chemical name is required"}), 400
        formula = (data.get("formula") or "—").strip()
        hazards = data.get("hazards") or ["Corrosive"]
        if isinstance(hazards, str):
            hazards = [h.strip() for h in hazards.split(",") if h.strip()]
        compat_class = (data.get("compat_class") or "other").strip().lower()
        bay = (data.get("bay") or "Bay A").strip()
        quantity = (data.get("quantity") or "500 L").strip()
        sds_section4 = (data.get("sds_section4") or "Rinse affected skin with water for at least 15 minutes and contact the plant medical team.").strip()
        now_str = _now_iso()
        with get_connection() as conn:
            ensure_plant_tables(conn)
            cur = conn.execute(
                """
                INSERT INTO chemical_inventory (
                    organization_id, name, formula, hazards_json, compat_class,
                    bay, location_label, quantity, sds_section4, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (org_id, name, formula, json.dumps(hazards), compat_class, bay, bay, quantity, sds_section4, now_str),
            )
            conn.commit()
            log_audit(conn, ctx, "chemical_added", f"{name} in {bay}")
        return jsonify({"ok": True})

    @app.delete("/api/chemicals/<int:chem_id>")
    @require_auth(admin_roles)
    def api_delete_chemical(ctx, chem_id):
        org_id = ctx["org_id"]
        with get_connection() as conn:
            row = conn.execute(
                "SELECT name FROM chemical_inventory WHERE id = ? AND organization_id = ?",
                (chem_id, org_id),
            ).fetchone()
            if not row:
                return jsonify({"error": "Chemical not found"}), 404
            conn.execute(
                "DELETE FROM chemical_inventory WHERE id = ? AND organization_id = ?",
                (chem_id, org_id),
            )
            conn.commit()
            log_audit(conn, ctx, "chemical_deleted", row["name"])
        return jsonify({"ok": True})

    @app.post("/api/chemicals/ask_sds")
    @require_auth(officer_roles | {"viewer", "worker"})
    def api_ask_sds(ctx):
        org_id = ctx["org_id"]
        data = request.get_json(silent=True) or {}
        q = (data.get("question") or "").strip().lower()
        with get_connection() as conn:
            ensure_plant_tables(conn)
            seed_org_plant_data(conn, org_id)
            rows = conn.execute(
                "SELECT * FROM chemical_inventory WHERE organization_id = ?", (org_id,)
            ).fetchall()

        matched = None
        for r in rows:
            nm = r["name"].lower()
            base_nm = nm.split()[0]
            if nm in q or base_nm in q or r["formula"].lower() in q:
                matched = r
                break
        if not matched and rows:
            matched = rows[0]

        if "ppe" in q or "glove" in q or "goggle" in q:
            ans = matched["sds_ppe"]
            sec = "SDS section 8 · PPE requirements"
        elif "store" in q or "bay" in q or "compat" in q:
            ans = matched["sds_storage"]
            sec = "SDS section 7 · safe storage"
        elif "spill" in q or "leak" in q:
            ans = matched["sds_spill"]
            sec = "SDS section 6 · accidental release"
        else:
            ans = matched["sds_section4"]
            sec = "SDS section 4 · verified answer"

        return jsonify({"chemical": matched["name"], "answer": ans, "source": sec})

    # ---------------- TRAINING & CERTIFICATES ----------------
    @app.get("/api/training")
    @require_auth(officer_roles | {"viewer", "worker"})
    def api_get_training(ctx):
        org_id = ctx["org_id"]
        with get_connection() as conn:
            ensure_plant_tables(conn)
            seed_org_plant_data(conn, org_id)
            rows = conn.execute(
                "SELECT * FROM worker_certificates WHERE organization_id = ? ORDER BY id ASC",
                (org_id,),
            ).fetchall()

        workers = [dict(r) for r in rows]
        alerts = [
            {"worker": w["worker_name"], "title": w["alert_title"], "detail": w["alert_detail"]}
            for w in workers
            if w.get("alert_title")
        ]
        # Base plant-wide counts + live delta from expired/blocked rows
        expired_rows = sum(
            1 for w in workers
            for st in (w["fire_status"], w["gas_status"], w["first_aid_status"], w["confined_status"])
            if st == "expired"
        )
        expiring_rows = sum(
            1 for w in workers
            for st in (w["fire_status"], w["gas_status"], w["first_aid_status"], w["confined_status"])
            if st == "expiring"
        )
        valid_rows = sum(
            1 for w in workers
            for st in (w["fire_status"], w["gas_status"], w["first_aid_status"], w["confined_status"])
            if st == "valid"
        )
        blocked_cnt = sum(1 for w in workers if w["zone_access"] in ("Blocked", "Limited"))

        return jsonify(
            {
                "workers": workers,
                "alerts": alerts,
                "kpis": {
                    "valid": valid_rows,
                    "expiring_30d": expiring_rows,
                    "expired": expired_rows,
                    "blocked": blocked_cnt,
                },
            }
        )

    @app.post("/api/training/renew/<int:cert_id>")
    @require_auth(admin_roles)
    def api_renew_certificate(ctx, cert_id):
        org_id = ctx["org_id"]
        data = request.get_json(silent=True) or {}
        field = (data.get("field") or "all").strip()
        new_date = (data.get("valid_until") or "Dec 2027").strip()
        now_str = _now_iso()
        with get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM worker_certificates WHERE id = ? AND organization_id = ?",
                (cert_id, org_id),
            ).fetchone()
            if not row:
                return jsonify({"error": "Worker certificate record not found"}), 404

            updates = {}
            if field in ("fire_fighting", "all") and row["fire_status"] != "valid":
                updates["fire_fighting"] = new_date
                updates["fire_status"] = "valid"
            if field in ("gas_handling", "all") and row["gas_status"] != "valid":
                updates["gas_handling"] = new_date
                updates["gas_status"] = "valid"
            if field in ("first_aid", "all") and row["first_aid_status"] != "valid":
                updates["first_aid"] = new_date
                updates["first_aid_status"] = "valid"
            if field in ("confined_space", "all") and row["confined_status"] != "valid":
                updates["confined_space"] = new_date
                updates["confined_status"] = "valid"

            if not updates:
                updates["gas_handling"] = new_date
                updates["gas_status"] = "valid"

            set_clause = ", ".join(f"{k} = ?" for k in updates)
            vals = list(updates.values()) + ["All zones", "", "", now_str, cert_id, org_id]
            conn.execute(
                f"""
                UPDATE worker_certificates
                SET {set_clause}, zone_access = ?, alert_title = ?, alert_detail = ?, updated_at = ?
                WHERE id = ? AND organization_id = ?
                """,
                vals,
            )
            conn.commit()
            log_audit(conn, ctx, "certificate_renewed", f"{row['worker_name']} renewed to {new_date}")
        return jsonify({"ok": True})

    @app.post("/api/training/upload")
    @require_auth(admin_roles)
    def api_upload_certificate(ctx):
        org_id = ctx["org_id"]
        worker_name = (request.form.get("worker_name") or "").strip()
        worker_code = (request.form.get("worker_code") or "CHM-NEW").strip()
        cert_type = (request.form.get("cert_type") or "gas_handling").strip()
        valid_until = (request.form.get("valid_until") or "Dec 2027").strip()
        if not worker_name:
            return jsonify({"error": "Worker name is required"}), 400

        saved_name = ""
        up = request.files.get("file")
        if up and up.filename:
            clean = secure_filename(up.filename)
            ext = os.path.splitext(clean)[1].lower()
            if ext not in (".pdf", ".png", ".jpg", ".jpeg", ".webp"):
                return jsonify({"error": "Certificate file must be PDF, PNG, or JPG"}), 400
            saved_name = f"cert_{org_id}_{secrets.token_hex(4)}_{clean}"
            up.save(str(CERT_UPLOAD_DIR / saved_name))

        status_map = {
            "fire_fighting": "fire_status",
            "gas_handling": "gas_status",
            "first_aid": "first_aid_status",
            "confined_space": "confined_status",
        }
        if cert_type not in status_map:
            cert_type = "gas_handling"
        st_col = status_map[cert_type]
        now_str = _now_iso()

        with get_connection() as conn:
            ensure_plant_tables(conn)
            seed_org_plant_data(conn, org_id)
            existing = conn.execute(
                "SELECT * FROM worker_certificates WHERE organization_id = ? AND lower(worker_name) = lower(?)",
                (org_id, worker_name),
            ).fetchone()
            if existing:
                conn.execute(
                    f"""
                    UPDATE worker_certificates
                    SET {cert_type} = ?, {st_col} = 'valid', zone_access = 'All zones',
                        alert_title = '', alert_detail = '',
                        cert_file = CASE WHEN ? != '' THEN ? ELSE cert_file END,
                        updated_at = ?
                    WHERE id = ? AND organization_id = ?
                    """,
                    (valid_until, saved_name, saved_name, now_str, existing["id"], org_id),
                )
            else:
                vals = {
                    "fire_fighting": "Valid", "fire_status": "valid",
                    "gas_handling": "Valid", "gas_status": "valid",
                    "first_aid": "Valid", "first_aid_status": "valid",
                    "confined_space": "Valid", "confined_status": "valid",
                }
                vals[cert_type] = valid_until
                vals[st_col] = "valid"
                conn.execute(
                    """
                    INSERT INTO worker_certificates (
                        organization_id, worker_name, worker_code,
                        fire_fighting, fire_status, gas_handling, gas_status,
                        first_aid, first_aid_status, confined_space, confined_status,
                        zone_access, alert_title, alert_detail, cert_file, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'All zones', '', '', ?, ?)
                    """,
                    (
                        org_id, worker_name, worker_code,
                        vals["fire_fighting"], vals["fire_status"],
                        vals["gas_handling"], vals["gas_status"],
                        vals["first_aid"], vals["first_aid_status"],
                        vals["confined_space"], vals["confined_status"],
                        saved_name, now_str,
                    ),
                )
            conn.commit()
            log_audit(conn, ctx, "certificate_uploaded", f"{worker_name} ({cert_type} -> {valid_until})")
        return jsonify({"ok": True, "cert_file": saved_name})

    @app.get("/api/training/file/<path:filename>")
    @require_auth(officer_roles | {"viewer", "worker"})
    def api_get_certificate_file(ctx, filename):
        safe = secure_filename(filename)
        if not safe or not (CERT_UPLOAD_DIR / safe).exists():
            return jsonify({"error": "File not found"}), 404
        return send_from_directory(str(CERT_UPLOAD_DIR), safe)

    @app.delete("/api/training/<int:cert_id>")
    @require_auth(admin_roles)
    def api_delete_certificate(ctx, cert_id):
        org_id = ctx["org_id"]
        with get_connection() as conn:
            row = conn.execute(
                "SELECT worker_name, cert_file FROM worker_certificates WHERE id = ? AND organization_id = ?",
                (cert_id, org_id),
            ).fetchone()
            if not row:
                return jsonify({"error": "Certificate record not found"}), 404
            conn.execute(
                "DELETE FROM worker_certificates WHERE id = ? AND organization_id = ?",
                (cert_id, org_id),
            )
            conn.commit()
            if row["cert_file"]:
                try:
                    fp = CERT_UPLOAD_DIR / secure_filename(row["cert_file"])
                    if fp.exists():
                        fp.unlink()
                except Exception:
                    pass
            log_audit(conn, ctx, "certificate_deleted", row["worker_name"])
        return jsonify({"ok": True})
