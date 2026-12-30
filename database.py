import os
import secrets
import sqlite3
from pathlib import Path
from werkzeug.security import check_password_hash, generate_password_hash

# Database location
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR") or BASE_DIR)
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = Path(os.environ.get("DB_PATH") or (DATA_DIR / "safety_guardian.db"))

# DEMO_MODE=1 keeps the old demo logins (guardian gate + sample accounts). Never use it in a plant.
DEMO_MODE = os.environ.get("DEMO_MODE", "0") == "1"

# Passwords that were shipped in earlier versions of this project; accounts still using them get disabled.
KNOWN_DEMO_PASSWORDS = ("admin123", "chem123", "apex123", "sac@1908")
_COMMON_PASSWORDS = {
    "password", "password123", "passw0rd123", "123456789", "1234567890", "qwerty123", "welcome123",
    "guard123", "guardian123", "letmein123", "admin12345", "changeme123",
} | set(KNOWN_DEMO_PASSWORDS)


def check_password_strength(password):
    """Return None if the password is acceptable, otherwise a message explaining why not."""
    if len(password) < 10:
        return "Password must be at least 10 characters."
    if len(password) > 256:
        return "Password is too long (max 256 characters)."
    if password.lower() in _COMMON_PASSWORDS:
        return "That password is too common."
    classes = sum([
        any(c.islower() for c in password),
        any(c.isupper() for c in password),
        any(c.isdigit() for c in password),
        any(not c.isalnum() for c in password),
    ])
    if classes < 3:
        return "Use at least 3 of: lowercase, uppercase, digits, symbols."
    return None
EVIDENCE_DIR = DATA_DIR / "evidence"
EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)

DEFAULT_ORGANIZATIONS = [
    ("ChemCore Petrochemicals Ltd.", "Chemical Industry"),
    ("Apex Polymer & Solvents Inc.", "Chemical Manufacturing"),
]

DEFAULT_ZONES = [
    ("PPE Inspection Zone", "safe", 15, 20, 625, 460, 1, 1),
    ("Dangerous Process Area", "dangerous", 15, 20, 625, 460, 1, 1),
    ("Restricted Hazard Zone", "restricted", 15, 20, 625, 460, 1, 1),
]

DEFAULT_ZONE_CAMERA_DEFS = [
    ("PPE Inspection Camera", "PPE Inspection Zone", "safe", 1, 1),
    ("Dangerous Zone Camera", "Dangerous Process Area", "dangerous", 1, 1),
    ("Restricted Zone Camera", "Restricted Hazard Zone", "restricted", 1, 1),
]

DEFAULT_FACILITY_SETTINGS = [
    ("industry_type", "Chemical Industry"),
    ("facility_name", "ChemCore Unit A — Reactor & Distillation"),
    ("total_workers", "50"),
    ("shift_name", "Day Shift (08:00 - 16:00)"),
    ("emergency_contact", "Plant Safety Control · Ext. 911"),
    ("ppe_enabled", "1"),
    ("required_ppe", "helmet,vest,gloves,mask"),
]

DEFAULT_WORKERS = [
    (
        "CHM-101",
        "Aarav Sharma",
        "Reactor Operations",
        "Dangerous Process Area",
        "Mild Asthma (Respiratory)",
        "Requires respirator & inhalers nearby; avoid high-vapor zones.",
        "restricted",
    ),
    (
        "CHM-102",
        "Priya Nair",
        "Safety & Compliance",
        "Entry / Safe Zone",
        "None",
        "Cleared for all facility inspections.",
        "fit",
    ),
    (
        "CHM-103",
        "Rohan Patil",
        "Hazardous Material Storage",
        "Restricted Hazard Zone",
        "Chemical Skin Sensitivity",
        "On temporary medical leave; avoid direct solvent handling.",
        "leave",
    ),
]


def get_connection():
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def _ensure_column(cursor, table, column, definition):
    cols = {row[1] for row in cursor.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        cursor.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def cleanup_orphan_and_duplicate_zones(cursor):
    """Remove orphaned zones (for deleted cameras) and duplicate zones per camera/type."""
    cursor.execute("DELETE FROM zones WHERE camera_id IS NULL OR camera_id NOT IN (SELECT id FROM cameras)")
    cursor.execute(
        """
        DELETE FROM zones
        WHERE id NOT IN (
            SELECT MIN(id)
            FROM zones
            GROUP BY organization_id, camera_id, LOWER(TRIM(zone_type))
        )
        """
    )


def seed_default_zones(cursor, org_id=1, site_id=1, camera_id=1, zone_type=None, zone_name=None, force_reset=False):
    if force_reset:
        cursor.execute(
            "DELETE FROM zones WHERE organization_id = ? AND (camera_id = ? OR camera_id IS NULL)",
            (org_id, camera_id),
        )
        existing = 0
    else:
        cleanup_orphan_and_duplicate_zones(cursor)
        existing = cursor.execute(
            "SELECT COUNT(*) FROM zones WHERE organization_id = ? AND camera_id = ?",
            (org_id, camera_id),
        ).fetchone()[0]

    if existing == 0:
        if zone_type in ("safe", "dangerous", "restricted"):
            z_name = zone_name or {
                "safe": "PPE Inspection Zone",
                "dangerous": "Dangerous Process Area",
                "restricted": "Restricted Hazard Zone",
            }[zone_type]
            cursor.execute(
                """
                INSERT INTO zones (
                    organization_id, site_id, camera_id, name, zone_type,
                    x1, y1, x2, y2, enabled, require_ppe
                ) VALUES (?, ?, ?, ?, ?, 15, 20, 625, 460, 1, 1)
                """,
                (org_id, site_id, camera_id, z_name, zone_type),
            )
        else:
            cursor.executemany(
                """
                INSERT INTO zones (
                    organization_id, site_id, camera_id, name, zone_type,
                    x1, y1, x2, y2, enabled, require_ppe
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [(org_id, site_id, camera_id, *z) for z in DEFAULT_ZONES],
            )
    cleanup_orphan_and_duplicate_zones(cursor)


def _ensure_one_camera_per_zone(cursor, org_id, site_id, prefix):
    """Ensure the organization has 3 dedicated cameras: 1 PPE check, 1 Dangerous, 1 Restricted."""
    specs = [
        (f"{prefix}-PPE", "Worker PPE Inspection Camera", "PPE Inspection Zone", "safe"),
        (f"{prefix}-DANGER", "Dangerous Zone Camera", "Dangerous Process Area", "dangerous"),
        (f"{prefix}-RESTRICT", "Restricted Zone Camera", "Restricted Hazard Zone", "restricted"),
    ]
    for code, name, area, ztype in specs:
        row = cursor.execute(
            "SELECT id FROM cameras WHERE organization_id = ? AND camera_code = ?",
            (org_id, code),
        ).fetchone()
        if not row:
            cur = cursor.execute(
                """
                INSERT INTO cameras (
                    organization_id, site_id, camera_code, name, area,
                    stream_type, stream_url, status, ai_enabled, monitor_24x7
                ) VALUES (?, ?, ?, ?, ?, 'browser', '', 'online', 1, 0)
                """,
                (org_id, site_id, code, name, area),
            )
            cam_id = cur.lastrowid
        else:
            cam_id = row["id"]

        zcount = cursor.execute(
            "SELECT COUNT(*) FROM zones WHERE organization_id = ? AND camera_id = ?",
            (org_id, cam_id),
        ).fetchone()[0]
        if zcount == 0:
            seed_default_zones(
                cursor,
                org_id=org_id,
                site_id=site_id,
                camera_id=cam_id,
                zone_type=ztype,
                zone_name=area,
            )


def _lock_down_demo_accounts(cursor):
    """Disable any account that still uses a password from the demo versions of this project."""
    rows = cursor.execute("SELECT id, username, password_hash FROM users WHERE active = 1").fetchall()
    for r in rows:
        if any(check_password_hash(r["password_hash"], pw) for pw in KNOWN_DEMO_PASSWORDS):
            cursor.execute("UPDATE users SET active = 0 WHERE id = ?", (r["id"],))
            print(f"SECURITY: disabled account '{r['username']}' because it uses a known demo password.")


def _ensure_initial_admin(cursor):
    """If nobody can log in, create one super admin (password from ADMIN_PASSWORD or generated once)."""
    if cursor.execute("SELECT COUNT(*) FROM users WHERE active = 1").fetchone()[0] > 0:
        return
    username = (os.environ.get("ADMIN_USERNAME") or "admin").strip() or "admin"
    password = os.environ.get("ADMIN_PASSWORD", "")
    generated = False
    if password and check_password_strength(password):
        print("SECURITY: ADMIN_PASSWORD is too weak, generating a random one instead.")
        password = ""
    if not password:
        password = secrets.token_urlsafe(14)
        generated = True
    pw_hash = generate_password_hash(password)
    existing = cursor.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
    if existing:
        cursor.execute("UPDATE users SET password_hash = ?, active = 1, role = 'super_admin' WHERE id = ?", (pw_hash, existing["id"]))
    else:
        cursor.execute(
            "INSERT INTO users (username, password_hash, role, organization_id, site_id, full_name) "
            "VALUES (?, ?, 'super_admin', NULL, NULL, 'Platform Administrator')",
            (username, pw_hash),
        )
    if generated:
        note = BASE_DIR / "initial_admin_password.txt"
        note.write_text(f"username: {username}\npassword: {password}\n", encoding="utf-8")
        print(f"SECURITY: created admin '{username}'. Its one-time password is in {note.name}. "
              "Sign in, change it, then delete that file.")
    else:
        print(f"SECURITY: created admin '{username}' using ADMIN_PASSWORD.")


def _seed_initial_data(cursor):
    # Remove Vanguard Hazmat Logistics and retired demo accounts if migrating from an older DB
    van_row = cursor.execute(
        "SELECT id FROM organizations WHERE name = 'Vanguard Hazmat Logistics'"
    ).fetchone()
    if van_row:
        vid = van_row["id"]
        for tbl in ("users", "zones", "cameras", "sites", "detections", "incidents", "alerts", "ppe_logs", "workers", "facility_settings", "audit_logs", "incident_evidence", "corrective_actions"):
            cursor.execute(f"DELETE FROM {tbl} WHERE organization_id = ?", (vid,))
        cursor.execute("DELETE FROM organizations WHERE id = ?", (vid,))

    cursor.execute("DELETE FROM users WHERE username IN ('chem_admin', 'van_viewer')")

    # 1. Organizations (Only 2 industries)
    for org_name, industry in DEFAULT_ORGANIZATIONS:
        cursor.execute(
            "INSERT OR IGNORE INTO organizations (name, industry) VALUES (?, ?)",
            (org_name, industry),
        )

    orgs = cursor.execute("SELECT id, name FROM organizations ORDER BY id ASC").fetchall()
    org_ids = {r["name"]: r["id"] for r in orgs}
    chem_org_id = org_ids.get("ChemCore Petrochemicals Ltd.", orgs[0]["id"])
    apex_org_id = org_ids.get("Apex Polymer & Solvents Inc.", orgs[-1]["id"])

    # 2. Sites
    if cursor.execute("SELECT COUNT(*) FROM sites").fetchone()[0] == 0:
        cursor.executemany(
            "INSERT INTO sites (organization_id, name, location) VALUES (?, ?, ?)",
            [
                (chem_org_id, "Unit A — Reactor & Distillation", "Zone North, Chemical Corridor"),
                (chem_org_id, "Unit B — Acid Tank Farm", "Zone East, Containment Sector"),
                (apex_org_id, "Polymer Extrusion Plant", "Industrial Estate Plot 14"),
            ],
        )

    sites_by_org = {}
    for s in cursor.execute("SELECT id, organization_id, name FROM sites ORDER BY id ASC").fetchall():
        sites_by_org.setdefault(s["organization_id"], []).append(s)

    # 3. Ensure 1 dedicated camera per zone (PPE Check, Dangerous, Restricted) for each industry
    # Migrate legacy single-camera names if untouched so each zone has its own dedicated camera
    cursor.execute(
        """
        UPDATE cameras
        SET camera_code = 'CAM-CHEM-PPE', name = 'Worker PPE Inspection Camera', area = 'PPE Inspection Zone', ai_enabled = 1
        WHERE camera_code = 'CAM-CHEM-01' AND organization_id = ?
        """,
        (chem_org_id,),
    )
    cursor.execute(
        """
        UPDATE cameras
        SET camera_code = 'CAM-APEX-PPE', name = 'Worker PPE Inspection Camera', area = 'PPE Inspection Zone', ai_enabled = 1
        WHERE camera_code = 'CAM-APEX-01' AND organization_id = ?
        """,
        (apex_org_id,),
    )
    cursor.execute(
        """
        DELETE FROM zones
        WHERE organization_id = ?
          AND camera_id IN (SELECT id FROM cameras WHERE camera_code IN ('CAM-CHEM-PPE', 'CAM-APEX-PPE'))
          AND zone_type IN ('dangerous', 'restricted')
        """,
        (chem_org_id,),
    )

    _ensure_one_camera_per_zone(cursor, chem_org_id, sites_by_org[chem_org_id][0]["id"], "CAM-CHEM")
    _ensure_one_camera_per_zone(cursor, apex_org_id, sites_by_org[apex_org_id][0]["id"], "CAM-APEX")

    # 4. Demo users (only when DEMO_MODE=1; real deployments get one generated admin, see _ensure_initial_admin)
    seed_users = [] if not DEMO_MODE else [
        ("superadmin", generate_password_hash("admin123"), "super_admin", None, None, "Platform Administrator"),
        ("chem_officer", generate_password_hash("chem123"), "safety_officer", chem_org_id, sites_by_org[chem_org_id][0]["id"], "ChemCore Safety Officer"),
        ("chem_manager", generate_password_hash("chem123"), "manager", chem_org_id, sites_by_org[chem_org_id][0]["id"], "ChemCore Site Manager"),
        ("apex_officer", generate_password_hash("apex123"), "safety_officer", apex_org_id, sites_by_org[apex_org_id][0]["id"], "Apex Safety Officer"),
    ]
    for uname, pw_hash, role, oid, sid, fname in seed_users:
        cursor.execute(
            """
            INSERT OR IGNORE INTO users (username, password_hash, role, organization_id, site_id, full_name)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (uname, pw_hash, role, oid, sid, fname),
        )

    # 5. Facility settings (only 2 industries)
    cursor.executemany(
        "INSERT OR IGNORE INTO facility_settings (organization_id, key, value) VALUES (?, ?, ?)",
        [(chem_org_id, k, v) for k, v in DEFAULT_FACILITY_SETTINGS]
        + [
            (apex_org_id, "industry_type", "Chemical Manufacturing"),
            (apex_org_id, "facility_name", "Apex Polymer & Solvents Plant"),
            (apex_org_id, "total_workers", "38"),
            (apex_org_id, "shift_name", "Day Shift (07:00 - 15:00)"),
            (apex_org_id, "emergency_contact", "Apex EHS Desk · Ext. 204"),
            (apex_org_id, "ppe_enabled", "1"),
            (apex_org_id, "required_ppe", "helmet,vest,gloves,mask"),
        ],
    )

    # 7. Seed chemical industry workers
    if DEMO_MODE and cursor.execute("SELECT COUNT(*) FROM workers").fetchone()[0] == 0:
        cursor.executemany(
            """
            INSERT INTO workers (
                organization_id, site_id, employee_code, full_name, department,
                assigned_zone, illness, medical_notes, fitness_status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [(chem_org_id, sites_by_org[chem_org_id][0]["id"], *w) for w in DEFAULT_WORKERS]
            + [
                (
                    apex_org_id,
                    sites_by_org[apex_org_id][0]["id"],
                    "APX-201",
                    "Vikram Deshmukh",
                    "Polymer Extrusion",
                    "Dangerous Process Area",
                    "None",
                    "Fit for chemical handling.",
                    "fit",
                ),
            ],
        )


def initialize_database():
    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS organizations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            industry TEXT NOT NULL DEFAULT 'Chemical Industry',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS sites (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            organization_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            location TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS cameras (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            organization_id INTEGER NOT NULL,
            site_id INTEGER NOT NULL,
            camera_code TEXT NOT NULL,
            name TEXT NOT NULL,
            area TEXT NOT NULL,
            stream_type TEXT NOT NULL DEFAULT 'browser' CHECK(stream_type IN ('browser', 'rtsp')),
            stream_url TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'online' CHECK(status IN ('online', 'offline')),
            ai_enabled INTEGER NOT NULL DEFAULT 1,
            monitor_24x7 INTEGER NOT NULL DEFAULT 0,
            last_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    _ensure_column(cursor, "cameras", "monitor_24x7", "INTEGER NOT NULL DEFAULT 0")

    # Users table (migrate legacy CHECK(role IN ('admin', 'operator')) if present)
    users_sql_row = cursor.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='users'"
    ).fetchone()
    if users_sql_row and "'admin', 'operator'" in (users_sql_row[0] or ""):
        cursor.execute("ALTER TABLE users RENAME TO users_legacy")
        cursor.execute("""
            CREATE TABLE users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL,
                organization_id INTEGER,
                site_id INTEGER,
                full_name TEXT DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        legacy_cols = {r[1] for r in cursor.execute("PRAGMA table_info(users_legacy)").fetchall()}
        org_expr = "organization_id" if "organization_id" in legacy_cols else "1"
        site_expr = "site_id" if "site_id" in legacy_cols else "NULL"
        name_expr = "full_name" if "full_name" in legacy_cols else "username"
        cursor.execute(
            f"""
            INSERT INTO users (id, username, password_hash, role, organization_id, site_id, full_name, created_at)
            SELECT id, username, password_hash, role, {org_expr}, {site_expr}, {name_expr}, created_at
            FROM users_legacy
            """
        )
        cursor.execute("DROP TABLE users_legacy")
    else:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL,
                organization_id INTEGER,
                site_id INTEGER,
                full_name TEXT DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
    _ensure_column(cursor, "users", "organization_id", "INTEGER")
    _ensure_column(cursor, "users", "site_id", "INTEGER")
    _ensure_column(cursor, "users", "full_name", "TEXT DEFAULT ''")
    _ensure_column(cursor, "users", "active", "INTEGER NOT NULL DEFAULT 1")

    # Detections
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS detections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            organization_id INTEGER NOT NULL DEFAULT 1,
            site_id INTEGER NOT NULL DEFAULT 1,
            camera_id INTEGER NOT NULL DEFAULT 1,
            object_name TEXT NOT NULL,
            confidence REAL NOT NULL,
            detected_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    _ensure_column(cursor, "detections", "organization_id", "INTEGER NOT NULL DEFAULT 1")
    _ensure_column(cursor, "detections", "site_id", "INTEGER NOT NULL DEFAULT 1")
    _ensure_column(cursor, "detections", "camera_id", "INTEGER NOT NULL DEFAULT 1")

    # Safety incidents
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS incidents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            organization_id INTEGER NOT NULL DEFAULT 1,
            site_id INTEGER NOT NULL DEFAULT 1,
            camera_id INTEGER NOT NULL DEFAULT 1,
            incident_code TEXT DEFAULT '',
            area TEXT DEFAULT 'Production Floor',
            violation_type TEXT DEFAULT 'safety_rule',
            title TEXT NOT NULL,
            description TEXT,
            severity TEXT NOT NULL,
            status TEXT DEFAULT 'open',
            confidence REAL DEFAULT 0.0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    _ensure_column(cursor, "incidents", "organization_id", "INTEGER NOT NULL DEFAULT 1")
    _ensure_column(cursor, "incidents", "site_id", "INTEGER NOT NULL DEFAULT 1")
    _ensure_column(cursor, "incidents", "camera_id", "INTEGER NOT NULL DEFAULT 1")
    _ensure_column(cursor, "incidents", "incident_code", "TEXT DEFAULT ''")
    _ensure_column(cursor, "incidents", "area", "TEXT DEFAULT 'Production Floor'")
    _ensure_column(cursor, "incidents", "violation_type", "TEXT DEFAULT 'safety_rule'")
    _ensure_column(cursor, "incidents", "confidence", "REAL DEFAULT 0.0")

    # Incident evidence screenshots
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS incident_evidence (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            incident_id INTEGER NOT NULL,
            organization_id INTEGER NOT NULL DEFAULT 1,
            raw_image_path TEXT DEFAULT '',
            annotated_image_path TEXT DEFAULT '',
            confidence REAL DEFAULT 0.0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Corrective actions
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS corrective_actions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            incident_id INTEGER NOT NULL,
            organization_id INTEGER NOT NULL DEFAULT 1,
            action_description TEXT NOT NULL,
            responsible_person TEXT NOT NULL,
            assigned_date TEXT DEFAULT '',
            completion_date TEXT DEFAULT '',
            remarks TEXT DEFAULT '',
            verification_status TEXT NOT NULL DEFAULT 'pending' CHECK(verification_status IN ('pending', 'verified')),
            created_by TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Alerts
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            organization_id INTEGER NOT NULL DEFAULT 1,
            site_id INTEGER NOT NULL DEFAULT 1,
            camera_id INTEGER NOT NULL DEFAULT 1,
            incident_id INTEGER,
            message TEXT NOT NULL,
            alert_type TEXT NOT NULL,
            severity TEXT NOT NULL DEFAULT 'high',
            status TEXT DEFAULT 'active',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    _ensure_column(cursor, "alerts", "organization_id", "INTEGER NOT NULL DEFAULT 1")
    _ensure_column(cursor, "alerts", "site_id", "INTEGER NOT NULL DEFAULT 1")
    _ensure_column(cursor, "alerts", "camera_id", "INTEGER NOT NULL DEFAULT 1")
    _ensure_column(cursor, "alerts", "incident_id", "INTEGER")
    _ensure_column(cursor, "alerts", "severity", "TEXT NOT NULL DEFAULT 'high'")

    # Configurable safety zones
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS zones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            organization_id INTEGER NOT NULL DEFAULT 1,
            site_id INTEGER NOT NULL DEFAULT 1,
            camera_id INTEGER NOT NULL DEFAULT 1,
            name TEXT NOT NULL,
            zone_type TEXT NOT NULL CHECK(zone_type IN ('safe', 'dangerous', 'restricted')),
            x1 INTEGER NOT NULL,
            y1 INTEGER NOT NULL,
            x2 INTEGER NOT NULL,
            y2 INTEGER NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            require_ppe INTEGER NOT NULL DEFAULT 1
        )
    """)
    _ensure_column(cursor, "zones", "organization_id", "INTEGER NOT NULL DEFAULT 1")
    _ensure_column(cursor, "zones", "site_id", "INTEGER NOT NULL DEFAULT 1")
    _ensure_column(cursor, "zones", "camera_id", "INTEGER NOT NULL DEFAULT 1")

    # PPE compliance telemetry
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS ppe_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            organization_id INTEGER NOT NULL DEFAULT 1,
            site_id INTEGER NOT NULL DEFAULT 1,
            camera_id INTEGER NOT NULL DEFAULT 1,
            person_count INTEGER NOT NULL,
            helmet_ok INTEGER NOT NULL,
            vest_ok INTEGER NOT NULL,
            gloves_ok INTEGER NOT NULL DEFAULT 0,
            mask_ok INTEGER NOT NULL DEFAULT 0,
            compliant_count INTEGER NOT NULL,
            checked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    _ensure_column(cursor, "ppe_logs", "organization_id", "INTEGER NOT NULL DEFAULT 1")
    _ensure_column(cursor, "ppe_logs", "site_id", "INTEGER NOT NULL DEFAULT 1")
    _ensure_column(cursor, "ppe_logs", "camera_id", "INTEGER NOT NULL DEFAULT 1")
    _ensure_column(cursor, "ppe_logs", "gloves_ok", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(cursor, "ppe_logs", "mask_ok", "INTEGER NOT NULL DEFAULT 0")

    # Facility settings (per organization; migrate legacy single-org table if needed)
    fs_cols = {row[1] for row in cursor.execute("PRAGMA table_info(facility_settings)").fetchall()}
    if fs_cols and "organization_id" not in fs_cols:
        cursor.execute("ALTER TABLE facility_settings RENAME TO facility_settings_legacy")
        cursor.execute("""
            CREATE TABLE facility_settings (
                organization_id INTEGER NOT NULL DEFAULT 1,
                key TEXT NOT NULL,
                value TEXT NOT NULL,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (organization_id, key)
            )
        """)
        cursor.execute("""
            INSERT OR IGNORE INTO facility_settings (organization_id, key, value, updated_at)
            SELECT 1, key, value, updated_at FROM facility_settings_legacy
        """)
        cursor.execute("DROP TABLE facility_settings_legacy")
    else:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS facility_settings (
                organization_id INTEGER NOT NULL DEFAULT 1,
                key TEXT NOT NULL,
                value TEXT NOT NULL,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (organization_id, key)
            )
        """)

    # Worker profiles & illness registry
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS workers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            organization_id INTEGER NOT NULL DEFAULT 1,
            site_id INTEGER NOT NULL DEFAULT 1,
            employee_code TEXT UNIQUE NOT NULL,
            full_name TEXT NOT NULL,
            department TEXT NOT NULL,
            assigned_zone TEXT NOT NULL DEFAULT 'Entry / Safe Zone',
            illness TEXT NOT NULL DEFAULT 'None',
            medical_notes TEXT DEFAULT '',
            fitness_status TEXT NOT NULL DEFAULT 'fit' CHECK(fitness_status IN ('fit', 'restricted', 'leave')),
            checked_in INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    _ensure_column(cursor, "workers", "organization_id", "INTEGER NOT NULL DEFAULT 1")
    _ensure_column(cursor, "workers", "site_id", "INTEGER NOT NULL DEFAULT 1")
    _ensure_column(cursor, "workers", "checked_in", "INTEGER NOT NULL DEFAULT 0")

    # Persistent UI & operator preferences (survive browser close and server restarts)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS user_preferences (
            user_id INTEGER NOT NULL,
            key TEXT NOT NULL,
            value TEXT NOT NULL DEFAULT '',
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (user_id, key)
        )
    """)

    # Worker register (check-in / check-out sessions)
    from attendance import init_attendance_tables  # imported here to avoid a circular import
    init_attendance_tables(cursor)

    # Audit logs
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            organization_id INTEGER,
            user_id INTEGER,
            username TEXT NOT NULL,
            action TEXT NOT NULL,
            details TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    _seed_initial_data(cursor)
    cursor.execute("UPDATE users SET role = 'manager' WHERE role = 'admin'")
    cursor.execute("UPDATE users SET role = 'worker' WHERE role = 'viewer'")
    cursor.execute("UPDATE users SET full_name = 'Apex Safety Manager', role = 'manager' WHERE username = 'apex456'")
    cursor.execute("UPDATE users SET full_name = 'ChemCore Manager', role = 'manager' WHERE username = 'chem123'")
    cleanup_orphan_and_duplicate_zones(cursor)
    if not DEMO_MODE:
        _lock_down_demo_accounts(cursor)
        _ensure_initial_admin(cursor)

    connection.commit()
    connection.close()
    print("Database initialized successfully!")


if __name__ == "__main__":
    initialize_database()