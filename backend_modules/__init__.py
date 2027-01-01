"""Modular backend package for AI Safety Guardian."""

from .camera_api import register_camera_module
from .incident_api import ensure_incident_investigation_columns, register_incident_module
from .analytics_api import register_analytics_module


def register_modular_backend(app, require_auth, officer_roles, admin_roles, get_connection, log_audit, scope_clause):
    with get_connection() as conn:
        ensure_incident_investigation_columns(conn)
    register_camera_module(app, require_auth, get_connection, scope_clause)
    register_incident_module(app, require_auth, officer_roles, admin_roles, get_connection, log_audit, scope_clause)
    register_analytics_module(app, require_auth, get_connection, scope_clause)
