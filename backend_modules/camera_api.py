"""Camera API module — camera health and live status endpoints."""

from flask import jsonify


def register_camera_module(app, require_auth, get_connection, scope_clause):
    @app.get("/api/modules/cameras_summary")
    @require_auth()
    def api_cameras_summary(ctx):
        where, params = scope_clause(ctx)
        with get_connection() as conn:
            rows = conn.execute(
                f"SELECT id, camera_code, name, area, stream_type, status, ai_enabled, monitor_24x7 FROM cameras WHERE {where}",
                params,
            ).fetchall()
        cams = [dict(r) for r in rows]
        return jsonify({
            "success": True,
            "total": len(cams),
            "online": sum(1 for c in cams if c["status"] == "online"),
            "ai_active": sum(1 for c in cams if c["ai_enabled"]),
            "monitors_24x7": sum(1 for c in cams if c["monitor_24x7"]),
            "cameras": cams,
        })
