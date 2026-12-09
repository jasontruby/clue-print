"""Password-only local admin HTTP routes.

These routes do not change printer hardware configuration or send MQTT commands.
Authenticated admins may change the local admin password and track internal
printer Down/Active maintenance status in the local SQLite database.
Camera enablement still requires a valid admin session, a boolean requested
state, and a runtime compliance check that currently refuses hardware execution.
"""

from flask import jsonify, request

from app.admin_auth import (
    SESSION_TTL_SECONDS,
    AdminAuthError,
    authorize_service_request,
    change_password,
    login,
    logout,
    password_is_default,
    session_valid,
)
from app.status_serializer import sanitize_printer_status

COOKIE_NAME = "clue_admin"

_STATUS = {
    "credentials": 401,
    "lockout": 429,
    "permission": 401,
    "previous": 403,
    "compliance": 403,
    "store": 503,
    "state": 400,
    "same": 400,
    "invalid": 400,
}


def _error(error):
    status = _STATUS.get(error.code, 400)
    body = {"error": str(error)}
    if error.code == "compliance":
        body["permission"] = "granted"
        body["executed"] = False
    return jsonify(body), status


def _mutation_guard():
    if request.headers.get("X-Admin-Request") != "1":
        return jsonify({"error": "Admin request header is required"}), 400
    return None


def _token():
    header = request.headers.get("Authorization", "")
    if header[:7].lower() == "bearer ":
        return header[7:].strip()
    return request.cookies.get(COOKIE_NAME, "")


def _json_body():
    if not request.is_json:
        raise AdminAuthError("JSON body is required")
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise AdminAuthError("JSON body is required")
    return body


def _set_session_cookie(response, token):
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="Strict",
        secure=False,
        path="/api/admin",
    )
    return response


def _clear_session_cookie(response):
    response.delete_cookie(COOKIE_NAME, path="/api/admin")
    return response


def register_admin_routes(app, status_module=None):
    @app.get("/api/admin/session")
    def admin_session():
        token = _token()
        if not session_valid(token):
            return jsonify({"authenticated": False})
        try:
            using_default = password_is_default()
        except AdminAuthError as error:
            return _error(error)
        return jsonify({
            "authenticated": True,
            "password_is_default": using_default,
        })

    @app.post("/api/admin/session")
    def admin_login():
        denied = _mutation_guard()
        if denied:
            return denied
        try:
            body = _json_body()
            token = login(body.get("password"))
            using_default = password_is_default()
        except AdminAuthError as error:
            return _error(error)
        response = jsonify({
            "authenticated": True,
            "password_is_default": using_default,
        })
        return _set_session_cookie(response, token)

    @app.delete("/api/admin/session")
    def admin_logout():
        denied = _mutation_guard()
        if denied:
            return denied
        logout(_token())
        return _clear_session_cookie(jsonify({"authenticated": False}))

    @app.post("/api/admin/password")
    def admin_change_password():
        denied = _mutation_guard()
        if denied:
            return denied
        if not session_valid(_token()):
            return jsonify({"error": "Admin permission is required"}), 401
        try:
            body = _json_body()
            change_password(body.get("previous_password"), body.get("new_password"))
        except AdminAuthError as error:
            return _error(error)
        return _clear_session_cookie(jsonify({"changed": True, "authenticated": False}))

    @app.post("/api/admin/services/camera")
    def admin_camera_service():
        denied = _mutation_guard()
        if denied:
            return denied
        try:
            body = _json_body()
            authorize_service_request(_token(), "camera", body.get("enabled"))
        except AdminAuthError as error:
            return _error(error)
        return jsonify({"error": "Camera request was not executed", "executed": False}), 403

    @app.get("/api/admin/printers/maintenance")
    def admin_list_maintenance():
        if not session_valid(_token()):
            return jsonify({"error": "Admin permission is required"}), 401
        store = getattr(status_module, "maintenance_store", None)
        if store is None:
            return jsonify({"error": "Maintenance storage is unavailable"}), 503
        printers = getattr(status_module, "printer_configs", [])
        state_map = store.snapshot()
        items = []
        for printer in printers:
            safe = sanitize_printer_status(
                {"id": printer["id"], "name": printer["name"], "model": printer["model"]},
                secrets=(printer.get("access_code", ""), printer.get("serial", "")),
            )
            entry = state_map.get(printer["id"], {})
            items.append({
                "id": safe["id"],
                "name": safe["name"],
                "model": safe["model"],
                "is_down": bool(entry.get("is_down", False)),
                "reason": entry.get("reason", ""),
                "updated_at": entry.get("updated_at"),
                "updated_by": entry.get("updated_by"),
            })
        return jsonify({
            "printers": items,
            "log": store.recent_log(limit=25),
        })

    @app.post("/api/admin/printers/<int:printer_id>/maintenance")
    def admin_set_maintenance(printer_id):
        denied = _mutation_guard()
        if denied:
            return denied
        if not session_valid(_token()):
            return jsonify({"error": "Admin permission is required"}), 401
        store = getattr(status_module, "maintenance_store", None)
        if store is None:
            return jsonify({"error": "Maintenance storage is unavailable"}), 503
        printers = getattr(status_module, "printer_configs", [])
        printer = next((item for item in printers if item["id"] == printer_id), None)
        if printer is None:
            return jsonify({"error": "Printer not found"}), 404
        try:
            body = _json_body()
            is_down = body.get("is_down")
            reason = body.get("reason", "")
            record = store.set_status(
                printer_id, is_down, reason=reason, source="web_admin"
            )
        except AdminAuthError as error:
            return _error(error)
        except ValueError as error:
            return jsonify({"error": str(error)}), 400
        except OSError:
            return jsonify({"error": "Maintenance storage is unavailable"}), 503
        return jsonify(record)

    @app.get("/api/admin/printers/maintenance/log")
    def admin_maintenance_log():
        if not session_valid(_token()):
            return jsonify({"error": "Admin permission is required"}), 401
        store = getattr(status_module, "maintenance_store", None)
        if store is None:
            return jsonify({"error": "Maintenance storage is unavailable"}), 503
        raw_limit = request.args.get("limit", "50")
        raw_printer = request.args.get("printer_id")
        try:
            entries = store.recent_log(limit=raw_limit, printer_id=raw_printer)
        except ValueError as error:
            return jsonify({"error": str(error)}), 400
        return jsonify({"items": entries})
