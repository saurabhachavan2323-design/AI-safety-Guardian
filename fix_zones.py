"""One-time clean-up of the safety zones in your database.

    python fix_zones.py            (shows what it will do, asks before changing zone types)
    python fix_zones.py --dry-run  (only shows; changes nothing)
    python fix_zones.py --yes      (also applies the zone-type fixes without asking)

  1. deletes zones that belong to a camera that no longer exists ("orphans")
  2. deletes duplicate zones (same camera, same type, same box)
  3. offers to fix zones whose NAME says danger/restricted but whose TYPE is 'safe'
A copy of the database is saved first (safety_guardian.db.before-zone-fix-<time>).
Run it with the app stopped, from the folder that contains app.py.
"""
import argparse
import shutil
import sys
import time

from database import DB_PATH, get_connection


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--yes", action="store_true", help="apply zone-type fixes without asking")
    a = ap.parse_args()

    conn = get_connection()
    try:
        orphans = conn.execute(
            "SELECT z.id, z.camera_id, z.name, z.zone_type FROM zones z "
            "LEFT JOIN cameras c ON c.id = z.camera_id WHERE c.id IS NULL ORDER BY z.id").fetchall()
        dupes = conn.execute(
            "SELECT z.id, z.camera_id, z.name, z.zone_type FROM zones z WHERE z.id NOT IN ("
            "  SELECT MIN(id) FROM zones GROUP BY camera_id, zone_type, x1, y1, x2, y2) "
            "AND z.camera_id IN (SELECT id FROM cameras) ORDER BY z.id").fetchall()
        mismatch = conn.execute(
            "SELECT z.id, z.name, z.zone_type, CASE WHEN lower(z.name) LIKE '%restrict%' THEN 'restricted' ELSE 'dangerous' END AS wanted, "
            "COALESCE(c.camera_code, '?') AS cam FROM zones z LEFT JOIN cameras c ON c.id = z.camera_id "
            "WHERE (lower(z.name) LIKE '%danger%' AND z.zone_type != 'dangerous' AND lower(z.name) NOT LIKE '%restrict%') "
            "   OR (lower(z.name) LIKE '%restrict%' AND z.zone_type != 'restricted')").fetchall()

        print(f"Database: {DB_PATH}\n")
        print(f"Orphan zones (their camera was deleted): {len(orphans)}")
        for r in orphans:
            print(f"   zone #{r['id']} '{r['name']}' ({r['zone_type']}) -> missing camera #{r['camera_id']}")
        print(f"Duplicate zones: {len(dupes)}")
        for r in dupes:
            print(f"   zone #{r['id']} '{r['name']}' ({r['zone_type']}) on camera #{r['camera_id']}")
        print(f"Name / type mismatches: {len(mismatch)}")
        for r in mismatch:
            print(f"   zone #{r['id']} '{r['name']}' on {r['cam']}: type is '{r['zone_type']}', name suggests '{r['wanted']}'")

        if a.dry_run:
            print("\nDry run: nothing changed.")
            return
        if not (orphans or dupes or mismatch):
            print("\nNothing to fix.")
            return

        backup = DB_PATH.with_name(f"{DB_PATH.name}.before-zone-fix-{time.strftime('%Y%m%d-%H%M%S')}")
        shutil.copy2(DB_PATH, backup)
        print(f"\nBackup saved: {backup.name}")

        for r in list(orphans) + list(dupes):
            conn.execute("DELETE FROM zones WHERE id = ?", (r["id"],))
        print(f"Deleted {len(orphans)} orphan and {len(dupes)} duplicate zone(s).")

        fixed = 0
        if mismatch:
            ok = a.yes or input(f"\nChange the type of these {len(mismatch)} zone(s) to match their name? [y/N] ").strip().lower() == "y"
            if ok:
                for r in mismatch:
                    conn.execute("UPDATE zones SET zone_type = ? WHERE id = ?", (r["wanted"], r["id"]))
                    fixed += 1
                print(f"Fixed {fixed} zone type(s).")
            else:
                print("Zone types left as they are.")
        conn.commit()

        print("\nZones now, per camera:")
        for c in conn.execute("SELECT id, camera_code FROM cameras ORDER BY id"):
            zs = conn.execute("SELECT name, zone_type FROM zones WHERE camera_id = ? ORDER BY id", (c["id"],)).fetchall()
            print(f"   {c['camera_code']}: " + (", ".join(f"{z['name']} ({z['zone_type']})" for z in zs) or "NO ZONES (no zone alerts for this camera)"))
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())