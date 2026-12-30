"""Account management from the website: create logins, choose roles, reset passwords, switch accounts on/off.

Register from app.py (two lines, after the other routes):

    from user_admin import register_user_admin_routes
    register_user_admin_routes(app, require_auth, get_connection)

Then open  /admin/users  while signed in as a super admin, company admin or admin.
Accounts are never deleted here, only switched off, so the audit trail keeps its names.
"""
import re
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# higher number = more power. A person can only manage accounts at or below their own level.
LEVEL = {
    "super_admin": 100,
    "company_admin": 80,
    "manager": 70,
    "safety_officer": 50,
    "operator": 30,
    "worker": 10,
}
MANAGER_ROLES = {"super_admin", "company_admin", "manager"}
DESCRIPTIONS = {
    "super_admin": "Platform owner. Sees and manages every company.",
    "company_admin": "Full control of one company, including its user accounts (max 1 per company).",
    "manager": "Full control of cameras, zones, workers and settings, and can manage user accounts.",
    "safety_officer": "Manages cameras, zones, workers and incidents, and can teach the Guardian assistant.",
    "operator": "Runs live monitoring and handles incidents and alerts.",
    "worker": "Read-only. Can look at dashboards and safety status.",
}
USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,39}$")


def _strength_problem(password):
    try:
        from database import check_password_strength
        return check_password_strength(password)
    except Exception:
        return None if len(password) >= 10 else "Password must be at least 10 characters."


def assignable_roles(role):
    """Roles that someone with `role` may give to others."""
    if role not in MANAGER_ROLES:
        return []
    own = LEVEL.get(role, 0)
    return [r for r, lv in sorted(LEVEL.items(), key=lambda kv: -kv[1]) if lv <= own and (r != "super_admin" or role == "super_admin")]


def register_user_admin_routes(app, require_auth, get_connection):
    from flask import jsonify, request, send_file
    from werkzeug.security import generate_password_hash

    def audit(conn, ctx, action, details):
        conn.execute(
            "INSERT INTO audit_logs (organization_id, user_id, username, action, details) VALUES (?, ?, ?, ?, ?)",
            (ctx["org_id"], ctx["user_id"], ctx["username"], action, details[:300]),
        )

    def can_touch(ctx, target):
        """May this manager change this target account?"""
        if ctx["role"] == "super_admin":
            return True
        if target["organization_id"] != ctx["org_id"]:
            return False
        return LEVEL.get(target["role"], 0) <= LEVEL.get(ctx["role"], 0) and target["role"] != "super_admin"

    def row_out(r, me_id):
        return {
            "id": r["id"], "username": r["username"], "full_name": r["full_name"] or "", "role": r["role"],
            "org_id": r["organization_id"], "org_name": r["org_name"] or "All companies",
            "site_id": r["site_id"], "site_name": r["site_name"] or "",
            "active": bool(r["active"]), "created_at": r["created_at"], "is_self": r["id"] == me_id,
        }

    def load(conn, uid):
        return conn.execute(
            "SELECT u.id, u.username, u.full_name, u.role, u.organization_id, u.site_id, u.active, u.created_at, "
            "o.name AS org_name, s.name AS site_name "
            "FROM users u LEFT JOIN organizations o ON o.id = u.organization_id LEFT JOIN sites s ON s.id = u.site_id "
            "WHERE u.id = ?", (uid,)).fetchone()

    @app.route("/api/users/meta", methods=["GET"])
    @require_auth(MANAGER_ROLES)
    def users_meta(ctx):
        conn = get_connection()
        try:
            if ctx["role"] == "super_admin":
                orgs = [dict(r) for r in conn.execute("SELECT id, name FROM organizations ORDER BY name").fetchall()]
                sites = [dict(r) for r in conn.execute("SELECT id, organization_id, name FROM sites ORDER BY name").fetchall()]
            else:
                orgs = [dict(r) for r in conn.execute("SELECT id, name FROM organizations WHERE id = ?", (ctx["org_id"],)).fetchall()]
                sites = [dict(r) for r in conn.execute("SELECT id, organization_id, name FROM sites WHERE organization_id = ? ORDER BY name", (ctx["org_id"],)).fetchall()]
        finally:
            conn.close()
        roles = assignable_roles(ctx["role"])
        return jsonify({
            "success": True, "me": {"username": ctx["username"], "role": ctx["role"], "org_id": ctx["org_id"]},
            "roles": [{"role": r, "description": DESCRIPTIONS.get(r, "")} for r in roles],
            "organizations": orgs, "sites": sites,
        })

    @app.route("/api/users", methods=["GET"])
    @require_auth(MANAGER_ROLES)
    def users_list(ctx):
        conn = get_connection()
        try:
            sql = ("SELECT u.id, u.username, u.full_name, u.role, u.organization_id, u.site_id, u.active, u.created_at, "
                   "o.name AS org_name, s.name AS site_name FROM users u "
                   "LEFT JOIN organizations o ON o.id = u.organization_id LEFT JOIN sites s ON s.id = u.site_id ")
            if ctx["role"] == "super_admin":
                rows = conn.execute(sql + "ORDER BY u.active DESC, o.name, u.username").fetchall()
            else:
                rows = conn.execute(sql + "WHERE u.organization_id = ? AND u.role != 'super_admin' ORDER BY u.active DESC, u.username",
                                    (ctx["org_id"],)).fetchall()
        finally:
            conn.close()
        return jsonify({"success": True, "users": [row_out(r, ctx["user_id"]) for r in rows]})

    @app.route("/api/users", methods=["POST"])
    @require_auth(MANAGER_ROLES)
    def users_create(ctx):
        d = request.get_json(silent=True) or {}
        username = str(d.get("username", "")).strip()
        password = str(d.get("password", ""))
        confirm_password = d.get("confirm_password")
        role = str(d.get("role", "")).strip()
        full_name = str(d.get("full_name", "")).strip()[:100]
        if not USERNAME_RE.match(username):
            return jsonify({"error": "Username must be 3 to 40 characters: letters, numbers, dot, dash or underscore."}), 400
        if role not in assignable_roles(ctx["role"]):
            return jsonify({"error": "You cannot give that role."}), 403
        if confirm_password is not None and password != str(confirm_password):
            return jsonify({"error": "Password and confirm password do not match."}), 400
        problem = _strength_problem(password)
        if problem:
            return jsonify({"error": problem}), 400
        org_id, site_id = None, None
        conn = get_connection()
        try:
            if role != "super_admin":
                org_id = int(d.get("org_id") or 0) if ctx["role"] == "super_admin" else ctx["org_id"]
                if not conn.execute("SELECT 1 FROM organizations WHERE id = ?", (org_id,)).fetchone():
                    return jsonify({"error": "Choose a company."}), 400
                if role == "company_admin":
                    existing_ca = conn.execute(
                        "SELECT id, username FROM users WHERE organization_id = ? AND role = 'company_admin' AND active = 1",
                        (org_id,),
                    ).fetchone()
                    if existing_ca:
                        return jsonify({
                            "error": f"This company already has a Company Admin ('{existing_ca['username']}'). Only 1 Company Admin is allowed per company."
                        }), 409
                if d.get("site_id") not in (None, "", 0, "0"):
                    s = conn.execute("SELECT id FROM sites WHERE id = ? AND organization_id = ?", (int(d["site_id"]), org_id)).fetchone()
                    if not s:
                        return jsonify({"error": "That site does not belong to the company."}), 400
                    site_id = s["id"]
            if conn.execute("SELECT 1 FROM users WHERE lower(username) = lower(?)", (username,)).fetchone():
                return jsonify({"error": "That username is already taken."}), 409
            cur = conn.execute(
                "INSERT INTO users (username, password_hash, role, organization_id, site_id, full_name, active) VALUES (?, ?, ?, ?, ?, ?, 1)",
                (username, generate_password_hash(password), role, org_id, site_id, full_name or username))
            audit(conn, ctx, "USER_CREATED", f"Created {role} account '{username}'")
            conn.commit()
            out = row_out(load(conn, cur.lastrowid), ctx["user_id"])
        finally:
            conn.close()
        return jsonify({"success": True, "user": out}), 201

    @app.route("/api/users/<int:uid>", methods=["PUT"])
    @require_auth(MANAGER_ROLES)
    def users_update(ctx, uid):
        d = request.get_json(silent=True) or {}
        conn = get_connection()
        try:
            target = conn.execute("SELECT id, username, role, organization_id, site_id, active FROM users WHERE id = ?", (uid,)).fetchone()
            if not target or not can_touch(ctx, target):
                return jsonify({"error": "User not found."}), 404
            sets, params, notes = [], [], []
            if "full_name" in d:
                sets.append("full_name = ?"); params.append(str(d["full_name"]).strip()[:100])
            if "role" in d and d["role"] != target["role"]:
                if target["id"] == ctx["user_id"]:
                    return jsonify({"error": "You cannot change your own role."}), 400
                if d["role"] not in assignable_roles(ctx["role"]) or d["role"] == "super_admin":
                    return jsonify({"error": "You cannot give that role."}), 403
                if d["role"] == "company_admin" and target["organization_id"] is not None:
                    existing_ca = conn.execute(
                        "SELECT username FROM users WHERE organization_id = ? AND role = 'company_admin' AND active = 1 AND id != ?",
                        (target["organization_id"], uid),
                    ).fetchone()
                    if existing_ca:
                        return jsonify({
                            "error": f"This company already has a Company Admin ('{existing_ca['username']}'). Only 1 Company Admin is allowed per company."
                        }), 409
                sets.append("role = ?"); params.append(d["role"]); notes.append(f"role {target['role']} -> {d['role']}")
            if "site_id" in d:
                sid = d["site_id"]
                if sid in (None, "", 0, "0"):
                    sets.append("site_id = NULL")
                else:
                    if not conn.execute("SELECT 1 FROM sites WHERE id = ? AND organization_id = ?", (int(sid), target["organization_id"])).fetchone():
                        return jsonify({"error": "That site does not belong to the company."}), 400
                    sets.append("site_id = ?"); params.append(int(sid))
            if "active" in d and bool(d["active"]) != bool(target["active"]):
                if target["id"] == ctx["user_id"]:
                    return jsonify({"error": "You cannot switch off your own account."}), 400
                if bool(d["active"]) and (d.get("role", target["role"]) == "company_admin") and target["organization_id"] is not None:
                    existing_ca = conn.execute(
                        "SELECT username FROM users WHERE organization_id = ? AND role = 'company_admin' AND active = 1 AND id != ?",
                        (target["organization_id"], uid),
                    ).fetchone()
                    if existing_ca:
                        return jsonify({
                            "error": f"This company already has an active Company Admin ('{existing_ca['username']}')."
                        }), 409
                sets.append("active = ?"); params.append(1 if d["active"] else 0)
                notes.append("enabled" if d["active"] else "disabled")
            if not sets:
                return jsonify({"success": True, "user": row_out(load(conn, uid), ctx["user_id"])})
            conn.execute(f"UPDATE users SET {', '.join(sets)} WHERE id = ?", (*params, uid))
            action = "USER_DISABLED" if "disabled" in notes else "USER_ENABLED" if "enabled" in notes else "USER_UPDATED"
            audit(conn, ctx, action, f"Account '{target['username']}': " + (", ".join(notes) or "details edited"))
            conn.commit()
            out = row_out(load(conn, uid), ctx["user_id"])
        finally:
            conn.close()
        return jsonify({"success": True, "user": out})

    @app.route("/api/users/<int:uid>/password", methods=["POST"])
    @require_auth(MANAGER_ROLES)
    def users_password(ctx, uid):
        d = request.get_json(silent=True) or {}
        password = str(d.get("password", ""))
        problem = _strength_problem(password)
        if problem:
            return jsonify({"error": problem}), 400
        conn = get_connection()
        try:
            target = conn.execute("SELECT id, username, role, organization_id FROM users WHERE id = ?", (uid,)).fetchone()
            if not target or not can_touch(ctx, target):
                return jsonify({"error": "User not found."}), 404
            if target["id"] == ctx["user_id"]:
                return jsonify({"error": "Use the change-password option for your own account."}), 400
            conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (generate_password_hash(password), uid))
            audit(conn, ctx, "USER_PASSWORD_RESET", f"Password reset for '{target['username']}'")
            conn.commit()
        finally:
            conn.close()
        return jsonify({"success": True})

    @app.route("/api/users/<int:uid>", methods=["DELETE"])
    @require_auth(MANAGER_ROLES)
    def users_delete(ctx, uid):
        conn = get_connection()
        try:
            target = conn.execute(
                "SELECT id, username, role, organization_id, active FROM users WHERE id = ?",
                (uid,),
            ).fetchone()
            if not target or not can_touch(ctx, target):
                return jsonify({"error": "User not found."}), 404
            if target["id"] == ctx["user_id"]:
                return jsonify({"error": "You cannot delete your own account."}), 400
            if target["active"]:
                return jsonify({"error": "Disable the account first before deleting it."}), 400
            for tbl in ("audit_logs", "ui_settings", "worker_checkins"):
                try:
                    conn.execute(f"UPDATE {tbl} SET user_id = NULL WHERE user_id = ?", (uid,))
                except Exception:
                    pass
            conn.execute("DELETE FROM users WHERE id = ?", (uid,))
            audit(conn, ctx, "USER_DELETED", f"Deleted disabled {target['role']} account '{target['username']}'")
            conn.commit()
        finally:
            conn.close()
        return jsonify({"success": True})

    @app.route("/admin/users")
    def users_admin_page():
        page = BASE_DIR / "users_admin.html"
        if not page.exists():
            return "users_admin.html is missing from the project folder.", 404
        return send_file(page, mimetype="text/html")
