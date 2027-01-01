"""Incident API module — acknowledgement, investigation assignment, notes, and closure approval."""

from datetime import datetime
from flask import jsonify, request


def ensure_incident_investigation_columns(conn):
    cols = {
        "worker_label": "TEXT DEFAULT 'Unassigned / Frame Worker'",
        "assigned_to": "TEXT DEFAULT ''",
        "acknowledged_by": "TEXT DEFAULT ''",
        "acknowledged_at": "TEXT DEFAULT ''",
        "investigation_notes": "TEXT DEFAULT ''",
        "closure_approved_by": "TEXT DEFAULT ''",
        "closure_approved_at": "TEXT DEFAULT ''",
    }
    existing = {r["name"] for r in conn.execute("PRAGMA table_info(incidents)").fetchall()}
    for col, ddl in cols.items():
        if col not in existing:
            try:
                conn.execute(f"ALTER TABLE incidents ADD COLUMN {col} {ddl}")
            except Exception:
                pass
    conn.commit()


def register_incident_module(app, require_auth, officer_roles, admin_roles, get_connection, log_audit, scope_clause):
    @app.post("/api/incidents/<int:incident_id>/acknowledge")
    @require_auth(officer_roles)
    def api_acknowledge_incident(ctx, incident_id):
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        actor = ctx.get("full_name") or ctx["username"]
        with get_connection() as conn:
            ensure_incident_investigation_columns(conn)
            where, params = scope_clause(ctx)
            cur = conn.execute(
                f"""
                UPDATE incidents
                SET acknowledged_by = ?, acknowledged_at = ?,
                    status = CASE WHEN status = 'open' THEN 'investigating' ELSE status END
                WHERE id = ? AND {where}
                """,
                (actor, now_str, incident_id, *params),
            )
            if cur.rowcount == 0:
                return jsonify({"error": "Incident not found"}), 404
            log_audit(conn, ctx, "INCIDENT_ACKNOWLEDGED", f"Incident #{incident_id} acknowledged by {actor}.")
            conn.commit()
        return jsonify({"success": True, "acknowledged_by": actor, "acknowledged_at": now_str})

    @app.post("/api/incidents/<int:incident_id>/investigate")
    @require_auth(officer_roles)
    def api_investigate_incident(ctx, incident_id):
        d = request.get_json(silent=True) or {}
        assigned_to = str(d.get("assigned_to") or "").strip()[:100]
        notes = str(d.get("investigation_notes") or "").strip()[:1000]
        worker_label = str(d.get("worker_label") or "").strip()[:100]
        with get_connection() as conn:
            ensure_incident_investigation_columns(conn)
            where, params = scope_clause(ctx)
            row = conn.execute(f"SELECT id FROM incidents WHERE id = ? AND {where}", (incident_id, *params)).fetchone()
            if not row:
                return jsonify({"error": "Incident not found"}), 404
            conn.execute(
                """
                UPDATE incidents
                SET assigned_to = COALESCE(NULLIF(?, ''), assigned_to),
                    investigation_notes = COALESCE(NULLIF(?, ''), investigation_notes),
                    worker_label = COALESCE(NULLIF(?, ''), worker_label),
                    status = CASE WHEN status = 'open' THEN 'investigating' ELSE status END
                WHERE id = ?
                """,
                (assigned_to, notes, worker_label, incident_id),
            )
            log_audit(
                conn,
                ctx,
                "INCIDENT_INVESTIGATION_UPDATED",
                f"Incident #{incident_id} assigned to '{assigned_to or 'unassigned'}'.",
            )
            conn.commit()
        return jsonify({"success": True, "assigned_to": assigned_to, "investigation_notes": notes})

    @app.post("/api/incidents/<int:incident_id>/approve_closure")
    @require_auth(admin_roles)
    def api_approve_closure(ctx, incident_id):
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        actor = ctx.get("full_name") or ctx["username"]
        with get_connection() as conn:
            ensure_incident_investigation_columns(conn)
            where, params = scope_clause(ctx)
            cur = conn.execute(
                f"""
                UPDATE incidents
                SET status = 'closed', closure_approved_by = ?, closure_approved_at = ?
                WHERE id = ? AND {where}
                """,
                (actor, now_str, incident_id, *params),
            )
            if cur.rowcount == 0:
                return jsonify({"error": "Incident not found"}), 404
            log_audit(conn, ctx, "INCIDENT_CLOSURE_APPROVED", f"Incident #{incident_id} closure approved by {actor}.")
            conn.commit()
        return jsonify({"success": True, "status": "closed", "closure_approved_by": actor})
