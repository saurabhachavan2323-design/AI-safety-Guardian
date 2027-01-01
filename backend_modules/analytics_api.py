"""Analytics API module — aggregated incident and compliance summaries."""

from flask import jsonify


def register_analytics_module(app, require_auth, get_connection, scope_clause):
    @app.get("/api/modules/analytics_overview")
    @require_auth()
    def api_analytics_overview(ctx):
        where, params = scope_clause(ctx)
        with get_connection() as conn:
            total = conn.execute(f"SELECT COUNT(*) FROM incidents WHERE {where}", params).fetchone()[0]
            open_cnt = conn.execute(
                f"SELECT COUNT(*) FROM incidents WHERE {where} AND status NOT IN ('resolved','closed','false_alarm')",
                params,
            ).fetchone()[0]
            closed_cnt = conn.execute(
                f"SELECT COUNT(*) FROM incidents WHERE {where} AND status IN ('resolved','closed')",
                params,
            ).fetchone()[0]
        return jsonify({
            "success": True,
            "total_incidents": total,
            "open_incidents": open_cnt,
            "closed_incidents": closed_cnt,
        })
