import sqlite3, sys, types
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_db = {}
def _conn():
    return _db["c"]
stub = types.ModuleType("database"); stub.get_connection = _conn
sys.modules["database"] = stub
sys.modules.setdefault("cv2", types.ModuleType("cv2"))
import attendance  # noqa: E402


def make():
    c = sqlite3.connect(":memory:"); c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE workers (id INTEGER PRIMARY KEY, organization_id INT, site_id INT DEFAULT 1, employee_code TEXT, full_name TEXT, department TEXT, checked_in INT DEFAULT 0)")
    c.executescript(attendance.SCHEMA)
    c.execute("INSERT INTO workers (id, organization_id, employee_code, full_name, department, checked_in) VALUES (1,1,'CHM-1','A','X',0)")
    _db["c"] = c
    return c


def age(c, minutes):
    c.execute("UPDATE worker_attendance SET last_seen = datetime('now', ?), check_in = datetime('now', ?)", (f"-{minutes} minutes",) * 2)


def test_qr_visit_expires():
    c = make()
    attendance.record_sighting(c, 1, 1, 1, 5, "qr"); age(c, 30)
    rows = attendance.register_rows(c, 1)
    assert rows[0]["inside_now"] is False


def test_manual_check_in_stays_on():
    c = make()
    attendance.record_sighting(c, 1, 1, 1, None, "manual")
    c.execute("UPDATE workers SET checked_in = 1"); age(c, 600)
    rows = attendance.register_rows(c, 1)
    assert rows[0]["inside_now"] is True and rows[0]["total_seconds"] >= 600 * 60 - 5


def test_manual_converts_open_qr_visit():
    c = make()
    attendance.record_sighting(c, 1, 1, 1, 5, "qr")
    attendance.record_sighting(c, 1, 1, 1, None, "manual")
    c.execute("UPDATE workers SET checked_in = 1"); age(c, 60)
    assert attendance.register_rows(c, 1)[0]["inside_now"] is True


def test_always_on_worker_survives_qr_expiry():
    c = make()
    attendance.record_sighting(c, 1, 1, 1, 5, "qr")
    c.execute("UPDATE workers SET checked_in = 1"); age(c, 90)
    assert attendance.register_rows(c, 1)[0]["inside_now"] is True


def test_check_out_ends_it():
    c = make()
    attendance.record_sighting(c, 1, 1, 1, None, "manual"); c.execute("UPDATE workers SET checked_in = 1")
    attendance.check_out(c, 1, 1); c.execute("UPDATE workers SET checked_in = 0")
    assert attendance.register_rows(c, 1)[0]["inside_now"] is False