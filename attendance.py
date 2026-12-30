"""Worker register: who was captured, when they came in/left, and total time in the plant.

How workers are identified
--------------------------
YOLO only detects "a person", it cannot say who. Each worker therefore wears an ID badge with a
QR code that contains their employee code (e.g. CHM-101). When a camera frame contains a badge
whose code matches a registered worker, that worker is recorded as present.

Sessions
--------
* First sighting            -> opens a session (check_in)
* Every later sighting      -> refreshes last_seen
* Not seen for ABSENT_MINUTES -> session is closed at last_seen (check_out = last time seen)
* A worker can also be checked in/out manually from the Worker Register page.
Total time = sum of all closed sessions + the currently open one.
"""
import os
import threading
import time

import cv2

from badge_security import verify_payload
from database import get_connection

ABSENT_MINUTES = float(os.environ.get("ATTENDANCE_ABSENT_MINUTES", "10"))
SCAN_EVERY_SECONDS = float(os.environ.get("ATTENDANCE_SCAN_SECONDS", "1.0"))

_qr_local = threading.local()
_last_scan = {}
_last_scan_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS worker_attendance (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    organization_id INTEGER NOT NULL,
    site_id INTEGER NOT NULL DEFAULT 1,
    worker_id INTEGER NOT NULL,
    camera_id INTEGER,
    source TEXT NOT NULL DEFAULT 'qr',
    check_in TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_seen TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    check_out TIMESTAMP,
    FOREIGN KEY (worker_id) REFERENCES workers(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_attendance_worker ON worker_attendance (worker_id, check_in);
CREATE INDEX IF NOT EXISTS idx_attendance_open ON worker_attendance (organization_id, check_out);
CREATE TABLE IF NOT EXISTS worker_daily_visits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    organization_id INTEGER NOT NULL,
    worker_id INTEGER NOT NULL,
    visit_date TEXT NOT NULL,
    visits_count INTEGER NOT NULL DEFAULT 0,
    total_visits_till_day INTEGER NOT NULL DEFAULT 0,
    total_seconds INTEGER NOT NULL DEFAULT 0,
    first_in TIMESTAMP,
    last_out TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(worker_id, visit_date),
    FOREIGN KEY (worker_id) REFERENCES workers(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_daily_visits_org_date ON worker_daily_visits (organization_id, visit_date);
"""


def sync_daily_visit_totals(connection, org_id=None, tz_minutes=0):
    """Persist per-day worker visits and cumulative total visits happened till each day."""
    tz = f"{max(-840, min(840, int(tz_minutes or 0))):+d} minutes"
    where = "WHERE organization_id = ?" if org_id is not None else ""
    params = [tz, tz, tz] + ([org_id] if org_id is not None else [])
    rows = connection.execute(
        f"""
        SELECT organization_id,
               worker_id,
               date(check_in, ?) AS visit_date,
               COUNT(id) AS visits_count,
               MIN(check_in) AS first_in,
               MAX(COALESCE(check_out, CASE WHEN source = 'manual' THEN datetime('now') ELSE last_seen END)) AS last_out,
               COALESCE(SUM(
                   CAST(strftime('%s', COALESCE(check_out, CASE WHEN source = 'manual' THEN datetime('now') ELSE last_seen END)) AS INTEGER)
                 - CAST(strftime('%s', check_in) AS INTEGER)
               ), 0) AS total_seconds
        FROM worker_attendance
        {where}
        GROUP BY organization_id, worker_id, date(check_in, ?)
        ORDER BY worker_id ASC, visit_date ASC
        """,
        [tz] + ([org_id] if org_id is not None else []) + [tz],
    ).fetchall()

    running = {}
    for r in rows:
        wid = r["worker_id"]
        cnt = int(r["visits_count"] or 0)
        running[wid] = running.get(wid, 0) + cnt
        connection.execute(
            """
            INSERT INTO worker_daily_visits (
                organization_id, worker_id, visit_date, visits_count,
                total_visits_till_day, total_seconds, first_in, last_out, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(worker_id, visit_date) DO UPDATE SET
                visits_count = excluded.visits_count,
                total_visits_till_day = excluded.total_visits_till_day,
                total_seconds = excluded.total_seconds,
                first_in = excluded.first_in,
                last_out = excluded.last_out,
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                r["organization_id"],
                wid,
                r["visit_date"],
                cnt,
                running[wid],
                int(max(0, r["total_seconds"] or 0)),
                r["first_in"],
                r["last_out"],
            ),
        )


def init_attendance_tables(cursor):
    cursor.executescript(SCHEMA)
    cols = {row[1] for row in cursor.execute("PRAGMA table_info(workers)").fetchall()}
    if "total_visits_all_time" not in cols:
        cursor.execute("ALTER TABLE workers ADD COLUMN total_visits_all_time INTEGER NOT NULL DEFAULT 0")
    cursor.execute(
        """
        UPDATE workers
        SET total_visits_all_time = MAX(
            COALESCE(total_visits_all_time, 0),
            (SELECT COUNT(*) FROM worker_attendance a WHERE a.worker_id = workers.id)
        )
        """
    )
    sync_daily_visit_totals(cursor)


# ---------------------------------------------------------------- core logic
def record_sighting(connection, org_id, site_id, worker_id, camera_id=None, source="qr"):
    """Register that a worker was seen now. Returns 'check_in' or 'seen'."""
    gap = f"-{int(ABSENT_MINUTES * 60)} seconds"
    open_row = connection.execute(
        "SELECT id, last_seen, source FROM worker_attendance "
        "WHERE worker_id = ? AND organization_id = ? AND check_out IS NULL ORDER BY id DESC LIMIT 1",
        (worker_id, org_id),
    ).fetchone()
    if open_row:
        stale = connection.execute(
            "SELECT ? < datetime('now', ?)", (open_row["last_seen"], gap)
        ).fetchone()[0]
        if open_row["source"] == "manual":
            stale = 0  # a manual check-in stays on until someone checks the worker out
        elif source == "manual":
            stale = 0  # checking a worker in by hand turns their open visit into a stay-on session
            connection.execute("UPDATE worker_attendance SET source = 'manual' WHERE id = ?", (open_row["id"],))
        if not stale:
            connection.execute(
                "UPDATE worker_attendance SET last_seen = CURRENT_TIMESTAMP WHERE id = ?",
                (open_row["id"],),
            )
            return "seen"
        # They left earlier and were not scanned out: close at the last time we saw them.
        connection.execute(
            "UPDATE worker_attendance SET check_out = last_seen WHERE id = ?", (open_row["id"],)
        )
    connection.execute(
        "INSERT INTO worker_attendance (organization_id, site_id, worker_id, camera_id, source) "
        "VALUES (?, ?, ?, ?, ?)",
        (org_id, site_id, worker_id, camera_id, source),
    )
    connection.execute(
        """
        UPDATE workers
        SET total_visits_all_time = MAX(
            COALESCE(total_visits_all_time, 0) + 1,
            (SELECT COUNT(*) FROM worker_attendance a WHERE a.worker_id = workers.id)
        )
        WHERE id = ?
        """,
        (worker_id,),
    )
    return "check_in"


def close_stale_sessions(connection, org_id=None):
    """Close sessions of workers nobody has seen for ABSENT_MINUTES."""
    gap = f"-{int(ABSENT_MINUTES * 60)} seconds"
    sql = ("UPDATE worker_attendance SET check_out = last_seen "
           "WHERE check_out IS NULL AND source != 'manual' AND last_seen < datetime('now', ?)")
    params = [gap]
    if org_id is not None:
        sql += " AND organization_id = ?"
        params.append(org_id)
    connection.execute(sql, params)


def check_out(connection, org_id, worker_id):
    cur = connection.execute(
        "UPDATE worker_attendance SET check_out = CURRENT_TIMESTAMP, last_seen = CURRENT_TIMESTAMP "
        "WHERE worker_id = ? AND organization_id = ? AND check_out IS NULL",
        (worker_id, org_id),
    )
    return cur.rowcount

def sync_checked_in_workers(connection, org_id):
    """
    Synchronize workers marked as checked_in with attendance sessions.

    Checked-in workers get an open manual attendance session.
    Workers marked as checked out have their manual sessions closed.
    Existing QR attendance sessions are preserved.
    """

    workers = connection.execute(
        """
        SELECT id, site_id
        FROM workers
        WHERE organization_id = ?
          AND COALESCE(checked_in, 0) = 1
        """,
        (org_id,),
    ).fetchall()

    for worker in workers:
        existing = connection.execute(
            """
            SELECT id
            FROM worker_attendance
            WHERE worker_id = ?
              AND organization_id = ?
              AND check_out IS NULL
            LIMIT 1
            """,
            (worker["id"], org_id),
        ).fetchone()

        if existing:
            # a badge-scan visit of an always-on worker must not expire after 10 minutes
            connection.execute(
                "UPDATE worker_attendance SET source = 'manual' WHERE worker_id = ? AND organization_id = ? AND check_out IS NULL",
                (worker["id"], org_id),
            )
        if not existing:
            connection.execute(
                """
                INSERT INTO worker_attendance (
                    organization_id,
                    site_id,
                    worker_id,
                    camera_id,
                    source
                )
                VALUES (?, ?, ?, NULL, 'manual')
                """,
                (org_id, worker["site_id"], worker["id"]),
            )
            connection.execute(
                """
                UPDATE workers
                SET total_visits_all_time = MAX(
                    COALESCE(total_visits_all_time, 0) + 1,
                    (SELECT COUNT(*) FROM worker_attendance a WHERE a.worker_id = workers.id)
                )
                WHERE id = ?
                """,
                (worker["id"],),
            )

    # Close manual sessions for workers marked as checked out.
    connection.execute(
        """
        UPDATE worker_attendance
        SET check_out = CURRENT_TIMESTAMP,
            last_seen = CURRENT_TIMESTAMP
        WHERE organization_id = ?
          AND source = 'manual'
          AND check_out IS NULL
          AND worker_id IN (
              SELECT id
              FROM workers
              WHERE organization_id = ?
                AND COALESCE(checked_in, 0) = 0
          )
        """,
        (org_id, org_id),
    )



def _fmt(seconds):
    seconds = int(max(0, seconds or 0))
    return f"{seconds // 3600}h {seconds % 3600 // 60:02d}m"


def register_rows(connection, org_id, date_from=None, date_to=None, tz_minutes=0):
    """One row per worker with total seconds in the plant for the period (dates are YYYY-MM-DD)."""
    sync_checked_in_workers(connection, org_id)  # always-on workers are inside before stale visits are closed
    close_stale_sessions(connection, org_id)
    sync_daily_visit_totals(connection, org_id, tz_minutes)
    tz = f"{max(-840, min(840, int(tz_minutes or 0))):+d} minutes"  # browser's UTC offset, so "today" means the viewer's today
    params = []
    period = ""
    till_cond = ""
    till_params = []
    if date_from:
        period += " AND date(a.check_in, ?) >= date(?)"
        params += [tz, date_from]
    if date_to:
        period += " AND date(a.check_in, ?) <= date(?)"
        params += [tz, date_to]
        till_cond = " AND visit_date <= date(?)"
        till_params = [date_to]
    rows = connection.execute(
        f"""
        SELECT w.id, w.employee_code, w.full_name, w.department,
               COALESCE(w.checked_in, 0) AS checked_in,
               COUNT(a.id) AS visits,
               COUNT(DISTINCT CASE WHEN a.id IS NOT NULL THEN date(a.check_in, ?) END) AS visit_days,
               (SELECT COUNT(DISTINCT date(a_all.check_in, ?))
                FROM worker_attendance a_all
                WHERE a_all.worker_id = w.id) AS total_visit_days_all_time,
               COALESCE(
                   (SELECT d.total_visits_till_day
                    FROM worker_daily_visits d
                    WHERE d.worker_id = w.id {till_cond}
                    ORDER BY d.visit_date DESC
                    LIMIT 1),
                   CASE WHEN ? != '' THEN 0 ELSE MAX(COALESCE(w.total_visits_all_time, 0), (SELECT COUNT(*) FROM worker_attendance a_cnt WHERE a_cnt.worker_id = w.id)) END
               ) AS total_visits_till_date,
               MIN(a.check_in) AS first_in,
               MAX(COALESCE(a.check_out, CASE WHEN a.source = 'manual' THEN datetime('now') ELSE a.last_seen END)) AS last_out,
               SUM(CASE WHEN a.id IS NOT NULL AND a.check_out IS NULL THEN 1 ELSE 0 END) AS inside_now,
               COALESCE(SUM(
                   CAST(strftime('%s', COALESCE(a.check_out, CASE WHEN a.source = 'manual' THEN datetime('now') ELSE a.last_seen END)) AS INTEGER)
                 - CAST(strftime('%s', a.check_in) AS INTEGER)
               ), 0) AS total_seconds
        FROM workers w
        LEFT JOIN worker_attendance a ON a.worker_id = w.id {period}
        WHERE w.organization_id = ?
        GROUP BY w.id
        ORDER BY inside_now DESC, w.full_name
        """,
        [tz, tz] + till_params + [date_to or ""] + params + [org_id],
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["inside_now"] = bool(d["inside_now"])
        d["checked_in"] = bool(d["checked_in"])
        d["total_time"] = _fmt(d["total_seconds"])
        out.append(d)
    return out


def worker_sessions(connection, org_id, worker_id, limit=200):
    rows = connection.execute(
        """
        SELECT id, check_in, COALESCE(check_out, CASE WHEN source = 'manual' THEN datetime('now') ELSE last_seen END) AS check_out, check_out IS NULL AS inside_now,
               source, CAST(strftime('%s', COALESCE(check_out, CASE WHEN source = 'manual' THEN datetime('now') ELSE last_seen END)) AS INTEGER)
                     - CAST(strftime('%s', check_in) AS INTEGER) AS seconds
        FROM worker_attendance WHERE worker_id = ? AND organization_id = ?
        ORDER BY id DESC LIMIT ?
        """,
        (worker_id, org_id, limit),
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["duration"] = _fmt(d["seconds"])
        d["inside_now"] = bool(d["inside_now"])
        out.append(d)
    return out


# ---------------------------------------------------------------- QR capture
def _detector():
    if not hasattr(_qr_local, "det"):
        _qr_local.det = cv2.QRCodeDetector()
    return _qr_local.det


def decode_badges(frame):
    """Return the set of QR payload strings visible in a frame."""
    det = _detector()
    codes = set()
    try:
        ok, texts, _, _ = det.detectAndDecodeMulti(frame)
        if ok:
            codes.update(t.strip() for t in texts if t and t.strip())
    except cv2.error:
        pass
    if not codes:
        try:
            text, _, _ = det.detectAndDecode(frame)
            if text and text.strip():
                codes.add(text.strip())
        except cv2.error:
            pass
    return codes


def scan_frame(ctx, cam_row, frame):
    """Called for every processed camera frame. Cheap: scans at most once per SCAN_EVERY_SECONDS."""
    camera_id = cam_row["id"]
    now = time.monotonic()
    with _last_scan_lock:
        if now - _last_scan.get(camera_id, 0.0) < SCAN_EVERY_SECONDS:
            return []
        _last_scan[camera_id] = now

    codes = decode_badges(frame)
    if not codes:
        return []

    seen = []
    connection = get_connection()
    try:
        for raw_code in codes:
            code = verify_payload(raw_code)
            if not code:
                continue  # unsigned or forged badge
            w = connection.execute(
                "SELECT id, employee_code, full_name FROM workers "
                "WHERE organization_id = ? AND employee_code = ?",
                (ctx["org_id"], code),
            ).fetchone()
            if not w:
                continue
            event = record_sighting(
                connection, ctx["org_id"], cam_row["site_id"], w["id"], camera_id, "qr"
            )
            seen.append({"employee_code": w["employee_code"], "full_name": w["full_name"], "event": event})
        connection.commit()
    finally:
        connection.close()
    return seen


# ---------------------------------------------------------------- Flask routes
def register_attendance_routes(app, require_auth, officer_roles, admin_roles, log_audit):
    from flask import jsonify, request, Response
    import csv
    import io

    @app.route("/api/attendance/register", methods=["GET"])
    @require_auth(officer_roles)
    def attendance_register(ctx):
        conn = get_connection()
        try:
            date_from = request.args.get("from")
            date_to = request.args.get("to")
            tz_val = request.args.get("tz", 0, type=int)
            rows = register_rows(conn, ctx["org_id"], date_from, date_to, tz_val)
            tz = f"{max(-840, min(840, int(tz_val or 0))):+d} minutes"
            day_sql = "SELECT COUNT(DISTINCT date(check_in, ?)) FROM worker_attendance WHERE organization_id = ?"
            day_params = [tz, ctx["org_id"]]
            if date_from:
                day_sql += " AND date(check_in, ?) >= date(?)"
                day_params += [tz, date_from]
            if date_to:
                day_sql += " AND date(check_in, ?) <= date(?)"
                day_params += [tz, date_to]
            total_visit_days = conn.execute(day_sql, day_params).fetchone()[0]
            total_visits_till_date = sum(int(r.get("total_visits_till_date") or 0) for r in rows)
            daily_sql = """
                SELECT d.visit_date, d.visits_count, d.total_visits_till_day, d.total_seconds,
                       d.first_in, d.last_out, w.employee_code, w.full_name, w.department
                FROM worker_daily_visits d
                JOIN workers w ON w.id = d.worker_id
                WHERE d.organization_id = ?
            """
            daily_params = [ctx["org_id"]]
            if date_from:
                daily_sql += " AND d.visit_date >= date(?)"
                daily_params.append(date_from)
            if date_to:
                daily_sql += " AND d.visit_date <= date(?)"
                daily_params.append(date_to)
            daily_sql += " ORDER BY d.visit_date DESC, w.full_name ASC LIMIT 200"
            daily_rows = []
            for dr in conn.execute(daily_sql, daily_params).fetchall():
                item = dict(dr)
                item["total_time"] = _fmt(item["total_seconds"])
                daily_rows.append(item)
            conn.commit()
            return jsonify({
                "success": True,
                "workers": rows,
                "daily_visits": daily_rows,
                "inside_now": sum(1 for r in rows if r["inside_now"]),
                "total_visit_days": int(total_visit_days or 0),
                "total_visits_till_date": total_visits_till_date,
            })
        finally:
            conn.close()

    @app.route("/api/attendance/worker/<int:worker_id>", methods=["GET"])
    @require_auth(officer_roles)
    def attendance_worker(ctx, worker_id):
        conn = get_connection()
        try:
            if not conn.execute("SELECT 1 FROM workers WHERE id = ? AND organization_id = ?",
                                (worker_id, ctx["org_id"])).fetchone():
                return jsonify({"error": "Worker not found"}), 404
            sync_checked_in_workers(conn, ctx["org_id"])
            close_stale_sessions(conn, ctx["org_id"])
            sync_daily_visit_totals(conn, ctx["org_id"], request.args.get("tz", 0, type=int))
            daily_history = [
                {**dict(r), "total_time": _fmt(r["total_seconds"])}
                for r in conn.execute(
                    "SELECT visit_date, visits_count, total_visits_till_day, total_seconds, first_in, last_out "
                    "FROM worker_daily_visits WHERE worker_id = ? AND organization_id = ? ORDER BY visit_date DESC LIMIT 90",
                    (worker_id, ctx["org_id"]),
                ).fetchall()
            ]
            conn.commit()
            return jsonify({
                "success": True,
                "sessions": worker_sessions(conn, ctx["org_id"], worker_id),
                "daily_history": daily_history,
            })
        finally:
            conn.close()

    @app.route("/api/attendance/check_in", methods=["POST"])
    @require_auth(officer_roles)
    def attendance_check_in(ctx):
        wid = (request.get_json(silent=True) or {}).get("worker_id")
        conn = get_connection()
        try:
            w = conn.execute("SELECT id, site_id, employee_code, full_name FROM workers "
                             "WHERE id = ? AND organization_id = ?", (wid, ctx["org_id"])).fetchone()
            if not w:
                return jsonify({"error": "Worker not found"}), 404
            event = record_sighting(conn, ctx["org_id"], w["site_id"], w["id"], None, "manual")
            conn.execute("UPDATE workers SET checked_in = 1 WHERE id = ?", (w["id"],))  # stays on until checked out
            log_audit(conn, ctx, "ATTENDANCE_CHECK_IN", f"Manual check-in {w['employee_code']} ({w['full_name']}).")
            conn.commit()
            return jsonify({"success": True, "event": event})
        finally:
            conn.close()

    @app.route("/api/attendance/check_out", methods=["POST"])
    @require_auth(officer_roles)
    def attendance_check_out(ctx):
        wid = (request.get_json(silent=True) or {}).get("worker_id")
        conn = get_connection()
        try:
            if not conn.execute("SELECT 1 FROM workers WHERE id = ? AND organization_id = ?",
                                (wid, ctx["org_id"])).fetchone():
                return jsonify({"error": "Worker not found"}), 404
            n = check_out(conn, ctx["org_id"], wid)
            conn.execute("UPDATE workers SET checked_in = 0 WHERE id = ?", (wid,))
            log_audit(conn, ctx, "ATTENDANCE_CHECK_OUT", f"Manual check-out worker #{wid}.")
            conn.commit()
            return jsonify({"success": True, "closed": n})
        finally:
            conn.close()

    @app.route("/api/attendance/export", methods=["GET"])
    @require_auth(officer_roles)
    def attendance_export(ctx):
        conn = get_connection()
        try:
            rows = register_rows(conn, ctx["org_id"], request.args.get("from"), request.args.get("to"), request.args.get("tz", 0, type=int))
            conn.commit()
        finally:
            conn.close()
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["Worker No.", "Name", "Department", "Visits (Period)", "Visit Days", "Total Visits Till Date",
                    "First in", "Last seen/out", "Inside now", "Total time", "Total seconds"])
        for r in rows:
            # prefix risky leading characters so Excel never treats a name as a formula
            def safe(v):
                v = "" if v is None else str(v)
                return "'" + v if v[:1] in ("=", "+", "-", "@") else v
            w.writerow([safe(r["employee_code"]), safe(r["full_name"]), safe(r["department"]),
                        r["visits"], r["visit_days"], r["total_visits_till_date"],
                        r["first_in"] or "", r["last_out"] or "",
                        "yes" if r["inside_now"] else "no", r["total_time"], r["total_seconds"]])
        return Response(buf.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": "attachment; filename=worker_register.csv"})