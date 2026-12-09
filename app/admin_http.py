"""Password-only local admin HTTP routes.

These routes do not change printer configuration or start hardware.
Camera enablement still requires a valid admin session, a boolean
requested state, and a runtime compliance check that currently refuses
the hardware operation.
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


def register_admin_routes(app):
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
