"""Manage AI Safety Guardian accounts from the command line (works without the dashboard).

  python manage_users.py list
  python manage_users.py add --username rahul --role safety_officer --org "My Plant Ltd."
  python manage_users.py passwd --username rahul
  python manage_users.py disable --username rahul
  python manage_users.py enable  --username rahul

Roles: super_admin, company_admin, safety_officer, manager, operator
"""
import argparse
import getpass
import sys

from werkzeug.security import generate_password_hash

from database import check_password_strength, get_connection, initialize_database

ROLES = ("super_admin", "company_admin", "safety_officer", "manager", "operator")


def ask_password():
    while True:
        first = getpass.getpass("New password: ")
        if first != getpass.getpass("Repeat password: "):
            print("Passwords do not match.")
            continue
        problem = check_password_strength(first)
        if problem:
            print(problem)
            continue
        return first


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=("list", "add", "passwd", "disable", "enable"))
    ap.add_argument("--username")
    ap.add_argument("--role", choices=ROLES)
    ap.add_argument("--org", help="organization name or id (not needed for super_admin)")
    ap.add_argument("--full-name", default="")
    a = ap.parse_args()

    initialize_database()
    conn = get_connection()
    try:
        if a.command == "list":
            rows = conn.execute(
                "SELECT u.username, u.role, u.active, COALESCE(o.name, '-') AS org "
                "FROM users u LEFT JOIN organizations o ON o.id = u.organization_id ORDER BY u.id"
            ).fetchall()
            for r in rows:
                print(f"{r['username']:<20} {r['role']:<15} {'active' if r['active'] else 'DISABLED':<9} {r['org']}")
            return

        if not a.username:
            sys.exit("--username is required")
        user = conn.execute("SELECT id FROM users WHERE username = ?", (a.username,)).fetchone()

        if a.command == "add":
            if user:
                sys.exit("That username already exists.")
            if not a.role:
                sys.exit("--role is required")
            org_id = None
            if a.role != "super_admin":
                if not a.org:
                    sys.exit("--org is required for this role")
                org = conn.execute(
                    "SELECT id FROM organizations WHERE name = ? OR id = ?", (a.org, a.org if a.org.isdigit() else -1)
                ).fetchone()
                if not org:
                    sys.exit("Organization not found.")
                org_id = org["id"]
            conn.execute(
                "INSERT INTO users (username, password_hash, role, organization_id, full_name) VALUES (?, ?, ?, ?, ?)",
                (a.username, generate_password_hash(ask_password()), a.role, org_id, a.full_name or a.username),
            )
            print("User created.")
        else:
            if not user:
                sys.exit("User not found.")
            if a.command == "passwd":
                conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (generate_password_hash(ask_password()), user["id"]))
                print("Password updated.")
            else:
                conn.execute("UPDATE users SET active = ? WHERE id = ?", (1 if a.command == "enable" else 0, user["id"]))
                print("Account", "enabled." if a.command == "enable" else "disabled.")
        conn.commit()
    finally:
        conn.close()


if __name__ == "__main__":
    main()