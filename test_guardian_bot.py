"""Guardian assistant: knowledge base answers, privacy, tenant isolation, feedback, teaching, roles. No Gemini needed."""
import os
import sqlite3
import sys
from functools import wraps
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.pop("GEMINI_API_KEY", None)

flask = pytest.importorskip("flask")
import guardian_bot as gb  # noqa: E402
import guardian_knowledge as kb  # noqa: E402

OFFICER = {"safety_officer", "admin", "owner"}
ADMIN = {"admin", "owner"}

SCHEMA = """
CREATE TABLE organizations(id INTEGER PRIMARY KEY, name TEXT, industry TEXT);
CREATE TABLE cameras(id INTEGER PRIMARY KEY, organization_id INT, site_id INT, camera_code TEXT, name TEXT, area TEXT,
  stream_type TEXT, status TEXT, ai_enabled INT, monitor_24x7 INT);
CREATE TABLE zones(id INTEGER PRIMARY KEY, organization_id INT, site_id INT, camera_id INT, name TEXT, zone_type TEXT, enabled INT, require_ppe INT);
CREATE TABLE incidents(id INTEGER PRIMARY KEY, organization_id INT, site_id INT, camera_id INT, title TEXT, violation_type TEXT,
  severity TEXT, status TEXT, area TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE alerts(id INTEGER PRIMARY KEY, organization_id INT, site_id INT, status TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE facility_settings(organization_id INT, key TEXT, value TEXT);
CREATE TABLE workers(id INTEGER PRIMARY KEY, organization_id INT, site_id INT, full_name TEXT, employee_code TEXT, department TEXT,
  assigned_zone TEXT, checked_in INT DEFAULT 0);
CREATE TABLE worker_attendance(id INTEGER PRIMARY KEY, organization_id INT, worker_id INT, check_in TIMESTAMP, check_out TIMESTAMP,
  last_seen TIMESTAMP, source TEXT);
CREATE TABLE audit_logs(id INTEGER PRIMARY KEY, organization_id INT, user_id INT, username TEXT, action TEXT, details TEXT,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
INSERT INTO organizations VALUES (1,'Apex Chem','Chemical'),(2,'Other Co','Steel');
"""

USERS = {
    "admin1": {"org_id": 1, "site_id": None, "role": "admin", "user_id": 10, "username": "admin1"},
    "worker1": {"org_id": 1, "site_id": None, "role": "viewer", "user_id": 11, "username": "worker1"},
    "admin2": {"org_id": 2, "site_id": None, "role": "admin", "user_id": 20, "username": "admin2"},
}


@pytest.fixture()
def client(tmp_path):
    db = tmp_path / "t.db"
    c = sqlite3.connect(db)
    c.executescript(SCHEMA)
    c.commit()
    c.close()

    def get_connection():
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        return conn

    def require_auth(allowed=None):
        def deco(fn):
            @wraps(fn)
            def wrapper(*a, **k):
                who = flask.request.headers.get("X-User")
                if who not in USERS:
                    return flask.jsonify({"error": "auth"}), 401
                ctx = USERS[who]
                if allowed is not None and ctx["role"] not in allowed:
                    return flask.jsonify({"error": "forbidden"}), 403
                return fn(ctx, *a, **k)
            return wrapper
        return deco

    kb._seed_sig["sig"] = None
    gb._RATE_HITS.clear()
    app = flask.Flask(__name__)
    gb.register_guardian_routes(app, require_auth, OFFICER, ADMIN, get_connection)
    cl = app.test_client()
    cl.get_conn = get_connection
    return cl


def chat(cl, who, text, **extra):
    return cl.post("/api/guardian/chat", json={"message": text, **extra}, headers={"X-User": who})


def test_requires_login(client):
    assert client.post("/api/guardian/chat", json={"message": "hi"}).status_code == 401


def test_builtin_answer_is_verbatim_and_verified(client):
    r = chat(client, "worker1", "Why do I need to wear a helmet?").get_json()
    assert r["source"] == "knowledge" and r["verified"] is True
    assert "helmet" in r["reply"].lower()
    assert "###" not in r["reply"]


def test_offline_unknown_question_is_flagged_for_review(client):
    r = chat(client, "worker1", "xyzzy blorple qwerty").get_json()
    assert r["reply"]
    conn = client.get_conn()
    row = conn.execute("SELECT review_state FROM guardian_chat_logs WHERE id = ?", (r["log_id"],)).fetchone()
    assert row["review_state"] == "needs"


def test_medical_question_about_workers_gets_privacy_reply(client):
    conn = client.get_conn()
    conn.execute("INSERT INTO workers(organization_id,full_name,employee_code) VALUES (1,'Ravi','E1')")
    conn.commit()
    r = chat(client, "admin1", "What illness does worker Ravi have?").get_json()
    assert "asthma" not in r["reply"].lower()
    assert "privacy" in r["reply"].lower()


def test_long_message_is_capped(client):
    r = chat(client, "worker1", "helmet " * 400)
    assert r.status_code == 200


def test_empty_message_rejected(client):
    assert chat(client, "worker1", "   ").status_code == 400


def test_rate_limit(client):
    codes = [chat(client, "worker1", "helmet").status_code for _ in range(gb._RATE_LIMIT + 2)]
    assert codes[-1] == 429


def test_feedback_down_queues_review_and_only_own_log(client):
    r = chat(client, "worker1", "helmet").get_json()
    lid = r["log_id"]
    assert client.post("/api/guardian/feedback", json={"log_id": lid, "value": -1}, headers={"X-User": "admin2"}).status_code == 404
    assert client.post("/api/guardian/feedback", json={"log_id": lid, "value": 7}, headers={"X-User": "worker1"}).status_code == 400
    assert client.post("/api/guardian/feedback", json={"log_id": lid, "value": -1}, headers={"X-User": "worker1"}).status_code == 200
    items = client.get("/api/guardian/review", headers={"X-User": "admin1"}).get_json()["items"]
    assert any(i["id"] == lid and i["feedback"] == -1 for i in items)


def test_review_and_knowledge_are_admin_only(client):
    for url in ("/api/guardian/review", "/api/guardian/knowledge"):
        assert client.get(url, headers={"X-User": "worker1"}).status_code == 403
    assert client.post("/api/guardian/knowledge", json={"question": "q?", "answer": "aaa"}, headers={"X-User": "worker1"}).status_code == 403


def test_teach_from_review_then_answer_wins(client):
    q = "Where is the assembly point for Block B?"
    r = chat(client, "worker1", q).get_json()
    t = client.post(f"/api/guardian/review/{r['log_id']}/teach", json={"answer": "Assembly point B is the **north car park**."},
                    headers={"X-User": "admin1"})
    assert t.status_code == 200
    r2 = chat(client, "worker1", q).get_json()
    assert "north car park" in r2["reply"]
    items = client.get("/api/guardian/review", headers={"X-User": "admin1"}).get_json()["items"]
    assert not any(i["id"] == r["log_id"] for i in items)
    acts = [x["action"] for x in client.get_conn().execute("SELECT action FROM audit_logs").fetchall()]
    assert "GUARDIAN_TAUGHT" in acts


def test_taught_answers_are_private_to_their_company(client):
    q = "Where is the assembly point for Block B?"
    client.post("/api/guardian/knowledge", json={"question": q, "answer": "North car park."}, headers={"X-User": "admin1"})
    r = chat(client, "admin2", q).get_json()
    assert "north car park" not in r["reply"].lower()
    mine2 = client.get("/api/guardian/knowledge", headers={"X-User": "admin2"}).get_json()["entries"]
    assert mine2 == []


def test_kb_crud(client):
    h = {"X-User": "admin1"}
    assert client.post("/api/guardian/knowledge", json={"question": "a", "answer": "b"}, headers=h).status_code == 400
    eid = client.post("/api/guardian/knowledge", json={"question": "Who is fire warden?", "answer": "Mr Rao is the fire warden."}, headers=h).get_json()["id"]
    assert client.put(f"/api/guardian/knowledge/{eid}", json={"answer": "Ms Iyer is the fire warden."}, headers=h).status_code == 200
    assert "Iyer" in client.get("/api/guardian/knowledge", headers=h).get_json()["entries"][0]["answer"]
    client.put(f"/api/guardian/knowledge/{eid}", json={"active": False}, headers=h)
    r = chat(client, "worker1", "Who is fire warden?").get_json()
    assert "iyer" not in r["reply"].lower()
    assert client.delete(f"/api/guardian/knowledge/{eid}", headers=h).status_code == 200
    assert client.delete(f"/api/guardian/knowledge/{eid}", headers=h).status_code == 404
    # another company cannot touch it
    eid2 = client.post("/api/guardian/knowledge", json={"question": "Secret one?", "answer": "Secret answer."}, headers=h).get_json()["id"]
    assert client.delete(f"/api/guardian/knowledge/{eid2}", headers={"X-User": "admin2"}).status_code == 404


def test_builtin_answers_listed_but_not_editable(client):
    h = {"X-User": "admin1"}
    built = client.get("/api/guardian/knowledge?scope=builtin", headers=h).get_json()["entries"]
    assert len(built) >= 50
    assert client.put(f"/api/guardian/knowledge/{built[0]['id']}", json={"answer": "hacked"}, headers=h).status_code == 404
    assert client.delete(f"/api/guardian/knowledge/{built[0]['id']}", headers=h).status_code == 404


def test_test_endpoint_returns_scored_matches(client):
    r = client.post("/api/guardian/knowledge/test", json={"question": "what should I do in a gas leak"}, headers={"X-User": "admin1"}).get_json()
    assert r["matches"] and all("verdict" in m for m in r["matches"])


def test_snapshot_hides_workers_unless_asked(client):
    conn = client.get_conn()
    conn.execute("INSERT INTO workers(organization_id,full_name,employee_code) VALUES (1,'Ravi Kumar','E1')")
    conn.commit()
    ctx = USERS["admin1"]
    snap = gb.build_system_snapshot(conn, ctx, OFFICER, ADMIN, include_workers=False)
    assert "Ravi Kumar" not in str(snap)
    snap2 = gb.build_system_snapshot(conn, ctx, OFFICER, ADMIN, include_workers=True)
    assert "Ravi Kumar" in str(snap2)


def test_tidy_converts_headings_and_stars():
    out = gb._tidy("### Title\n* one\n* two")
    assert "###" not in out and "* one" not in out and "- one" in out


def test_teach_page_served(client):
    r = client.get("/guardian/teach")
    assert r.status_code == 200 and b"Teach Guardian" in r.data


def test_gemini_quota_error_falls_back_instead_of_failing(client, monkeypatch):
    class Boom:
        class models:
            @staticmethod
            def generate_content(**kw):
                raise RuntimeError("429 RESOURCE_EXHAUSTED")
    monkeypatch.setattr(gb, "_get_gemini_client", lambda: (Boom, "x"))
    r = chat(client, "worker1", "tell me a fun fact about the moon")
    assert r.status_code == 200 and r.get_json()["reply"]
    r2 = chat(client, "worker1", "What do the alarm sounds mean?").get_json()
    assert r2["verified"] is True


def test_stats_keep_daily_activity(client):
    r = chat(client, "worker1", "helmet").get_json()
    assert len(r["stats"]["daily_activity"]) == 7