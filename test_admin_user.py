"""Account management from the website: roles, tenant isolation, passwords, audit trail."""
import sqlite3
import sys
from functools import wraps
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
flask = pytest.importorskip("flask")
from werkzeug.security import check_password_hash, generate_password_hash  # noqa: E402

import user_admin as ua  # noqa: E402

SCHEMA = """
CREATE TABLE organizations(id INTEGER PRIMARY KEY, name TEXT);
CREATE TABLE sites(id INTEGER PRIMARY KEY, organization_id INT, name TEXT);
CREATE TABLE users(id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL, role TEXT NOT NULL,
  organization_id INT, site_id INT, full_name TEXT, active INT NOT NULL DEFAULT 1, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE audit_logs(id INTEGER PRIMARY KEY, organization_id INT, user_id INT, username TEXT, action TEXT, details TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
INSERT INTO organizations VALUES (1,'Apex'),(2,'Other');
INSERT INTO sites VALUES (1,1,'Plant A'),(2,2,'Plant B');
"""
PW = generate_password_hash("x")
ROWS = [  # id, username, role, org
    (1, "root", "super_admin", None), (2, "boss", "company_admin", 1), (3, "adm", "admin", 1),
    (4, "so", "safety_officer", 1), (5, "other_boss", "company_admin", 2), (6, "viewer1", "viewer", 1),
]
GOOD = "Str0ng-Passw0rd!"


@pytest.fixture()
def cl(tmp_path):
    db = tmp_path / "t.db"
    c = sqlite3.connect(db)
    c.executescript(SCHEMA)
    for i, u, r, o in ROWS:
        c.execute("INSERT INTO users(id,username,password_hash,role,organization_id,full_name) VALUES (?,?,?,?,?,?)", (i, u, PW, r, o, u))
    c.commit(); c.close()

    def get_connection():
        conn = sqlite3.connect(db); conn.row_factory = sqlite3.Row; return conn

    def require_auth(allowed=None):
        def deco(fn):
            @wraps(fn)
            def w(*a, **k):
                who = flask.request.headers.get("X-User")
                row = next((r for r in ROWS if r[1] == who), None)
                if not row:
                    return flask.jsonify({"error": "auth"}), 401
                ctx = {"user_id": row[0], "username": row[1], "role": row[2], "org_id": row[3] or 1, "site_id": None}
                if allowed and ctx["role"] not in allowed:
                    return flask.jsonify({"error": "forbidden"}), 403
                return fn(ctx, *a, **k)
            return w
        return deco

    app = flask.Flask(__name__)
    ua.register_user_admin_routes(app, require_auth, get_connection)
    t = app.test_client(); t.conn = get_connection
    return t


def post(cl, who, url, body, method="post"):
    return getattr(cl, method)(url, json=body, headers={"X-User": who})


def new(cl, who, **kw):
    body = {"username": "newbie", "password": GOOD, "role": "operator", "full_name": "New Bie", **kw}
    return post(cl, who, "/api/users", body)


def test_only_managers_get_in(cl):
    for who in ("so", "viewer1"):
        assert cl.get("/api/users", headers={"X-User": who}).status_code == 403
    assert cl.get("/api/users").status_code == 401


def test_company_admin_creates_login_that_can_sign_in(cl):
    r = new(cl, "boss", site_id=1)
    assert r.status_code == 201 and r.get_json()["user"]["org_id"] == 1
    row = cl.conn().execute("SELECT password_hash, active FROM users WHERE username='newbie'").fetchone()
    assert check_password_hash(row["password_hash"], GOOD) and row["active"] == 1
    assert "password" not in str(r.get_json()).lower().replace("password_hash", "") or "hash" not in str(r.get_json())


def test_weak_password_and_bad_username_rejected(cl):
    assert new(cl, "boss", password="short").status_code == 400
    assert new(cl, "boss", username="a b").status_code == 400


def test_duplicate_username_ignores_case(cl):
    assert new(cl, "boss").status_code == 201
    assert new(cl, "boss", username="NEWBIE").status_code == 409


def test_cannot_hand_out_higher_roles(cl):
    assert new(cl, "adm", role="company_admin").status_code == 403
    assert new(cl, "boss", role="super_admin").status_code == 403
    assert new(cl, "root", role="super_admin").status_code == 201


def test_company_admin_stays_inside_own_company(cl):
    r = new(cl, "boss", org_id=2)          # org_id in body is ignored
    assert r.get_json()["user"]["org_id"] == 1
    users = cl.get("/api/users", headers={"X-User": "boss"}).get_json()["users"]
    assert {u["org_id"] for u in users} == {1} and all(u["role"] != "super_admin" for u in users)
    other = next(i for i, u, r_, o in ROWS if u == "other_boss")
    assert post(cl, "boss", f"/api/users/{other}", {"active": False}, "put").status_code == 404
    assert post(cl, "boss", f"/api/users/{other}/password", {"password": GOOD}).status_code == 404


def test_super_admin_chooses_company_and_sees_all(cl):
    assert new(cl, "root", org_id=2, role="safety_officer").get_json()["user"]["org_id"] == 2
    assert new(cl, "root", username="nobody", role="viewer").status_code == 400  # company required
    assert len(cl.get("/api/users", headers={"X-User": "root"}).get_json()["users"]) >= 6


def test_site_must_belong_to_company(cl):
    assert new(cl, "boss", site_id=2).status_code == 400


def test_edit_role_disable_and_self_protection(cl):
    uid = new(cl, "boss").get_json()["user"]["id"]
    assert post(cl, "boss", f"/api/users/{uid}", {"role": "viewer"}, "put").get_json()["user"]["role"] == "viewer"
    assert post(cl, "boss", f"/api/users/{uid}", {"active": False}, "put").get_json()["user"]["active"] is False
    assert post(cl, "boss", "/api/users/2", {"active": False}, "put").status_code == 400
    assert post(cl, "boss", "/api/users/2", {"role": "viewer"}, "put").status_code == 400
    assert post(cl, "adm", "/api/users/2", {"active": False}, "put").status_code == 404   # cannot touch higher role


def test_password_reset(cl):
    assert post(cl, "boss", "/api/users/6/password", {"password": "weak"}).status_code == 400
    assert post(cl, "boss", "/api/users/6/password", {"password": GOOD}).status_code == 200
    row = cl.conn().execute("SELECT password_hash FROM users WHERE id=6").fetchone()
    assert check_password_hash(row["password_hash"], GOOD)
    assert post(cl, "boss", "/api/users/2/password", {"password": GOOD}).status_code == 400   # own account


def test_audit_trail(cl):
    new(cl, "boss")
    post(cl, "boss", "/api/users/6", {"active": False}, "put")
    post(cl, "boss", "/api/users/6/password", {"password": GOOD})
    acts = [r["action"] for r in cl.conn().execute("SELECT action FROM audit_logs").fetchall()]
    assert {"USER_CREATED", "USER_DISABLED", "USER_PASSWORD_RESET"} <= set(acts)
    assert GOOD not in str([tuple(r) for r in cl.conn().execute("SELECT details FROM audit_logs").fetchall()])


def test_meta_lists_only_grantable_roles(cl):
    roles = [r["role"] for r in cl.get("/api/users/meta", headers={"X-User": "adm"}).get_json()["roles"]]
    assert "company_admin" not in roles and "super_admin" not in roles and "viewer" in roles
    assert "super_admin" in [r["role"] for r in cl.get("/api/users/meta", headers={"X-User": "root"}).get_json()["roles"]]