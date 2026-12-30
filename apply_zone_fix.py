"""Fixes the two bugs in app.py that created orphan zones and false zone alarms.
Run once from the folder that contains app.py, with the app stopped:

    python apply_zone_fix.py

  1. Deleting a camera now also deletes its zones (before, they stayed behind as "orphans").
  2. A camera with no zones of its own no longer borrows EVERY zone of the company (before, it did,
     which is how 'entered dangerous area' alerts appeared on cameras that had no such zone).
Saves app.py.before-zone-fix first. Nothing is written unless both edits can be applied.
"""
import ast
import shutil
import sys
from pathlib import Path

APP = Path(__file__).resolve().parent / "app.py"
MARK = "# zone fix: no borrowed zones"


def once(t, old, new, label):
    n = t.count(old)
    if n != 1:
        sys.exit(f"Could not patch ({label}): expected 1 match, found {n}. Nothing was changed. "
                 "Your app.py differs from the one this script expects: send it to me and I will adapt the script.")
    return t.replace(old, new, 1)


def main():
    if not APP.exists():
        sys.exit(f"Missing {APP}. Run this script from the project folder that contains app.py.")
    t = APP.read_text(encoding="utf-8")
    if MARK in t:
        print("Already applied, nothing to do.")
        return
    t = once(t, 'connection.execute("DELETE FROM cameras WHERE id = ?", (camera_id,))',
             'connection.execute("DELETE FROM zones WHERE camera_id = ?", (camera_id,))\n'
             '        connection.execute("DELETE FROM cameras WHERE id = ?", (camera_id,))', "delete camera zones")
    t = once(t, "        if rows:\n            return [dict(r) for r in rows]\n",
             "        return [dict(r) for r in rows]  " + MARK + " (a camera with no zones has no zone rules)\n", "borrowed zones")
    ast.parse(t)
    bak = APP.with_name(APP.name + ".before-zone-fix")
    if not bak.exists():
        shutil.copy2(APP, bak)
    APP.write_text(t, encoding="utf-8")
    print(f"app.py: patched (backup: {bak.name})")
    print("Now run: python fix_zones.py   to clean the zones already in your database.")


if __name__ == "__main__":
    main()