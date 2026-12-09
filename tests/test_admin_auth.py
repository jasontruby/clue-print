"""Local admin password, session permission, and camera compliance checks."""
from pathlib import Path

import pytest

from api import status_api
from app import admin_auth


@pytest.fixture
def admin_store(monkeypatch, tmp_path):
    monkeypatch.setenv("ADMIN_AUTH_PATH", str(tmp_path / "admin_password.json"))
    admin_auth.reset_runtime_state()
    yield tmp_path / "admin_password.json"
    admin_auth.reset_runtime_state()


def _client():
    return status_api.app.test_client()


def _login(client, password="password"):
    return client.post(
        "/api/admin/session",
        json={"password": password},
        headers={"X-Admin-Request": "1"},
    )


def test_missing_store_accepts_only_the_default_password(admin_store):
    assert admin_auth.verify_password("password") is True
    assert admin_auth.verify_password("secret") is False
    assert admin_auth.password_is_default() is True
    assert admin_store.exists() is False


def test_change_requires_previous_password_and_reset_restores_default(admin_store):
    with pytest.raises(admin_auth.AdminAuthError) as denied:
        admin_auth.change_password("wrong", "new-secret")
    assert denied.value.code == "previous"
    assert admin_store.exists() is False

    admin_auth.change_password("password", "new-secret")
    stored = admin_store.read_text(encoding="utf-8")
    assert "password" not in stored
    assert "new-secret" not in stored
    assert admin_auth.verify_password("password") is False
    assert admin_auth.verify_password("new-secret") is True
    assert admin_auth.password_is_default() is False

    with pytest.raises(admin_auth.AdminAuthError) as same:
        admin_auth.change_password("new-secret", "new-secret")
    assert same.value.code == "same"

    admin_auth.reset_password()
    assert admin_store.exists() is False
    assert admin_auth.verify_password("password") is True
    assert admin_auth.password_is_default() is True


def test_console_reset_and_change_commands(admin_store, capsys):
    assert admin_auth._run_cli(["change-password", "--previous", "password", "--new", "rotated"]) == 0
    assert admin_auth.verify_password("rotated") is True
    assert "rotated" not in capsys.readouterr().out

    assert admin_auth._run_cli(["reset-password"]) == 0
    assert "documented default" in capsys.readouterr().out
    assert admin_auth.verify_password("password") is True

    failed = admin_auth._run_cli(
        ["change-password", "--previous", "nope", "--new", "another"]
    )
    assert failed == 1
    assert "Previous password is incorrect" in capsys.readouterr().err
    assert admin_auth.verify_password("password") is True


def test_sign_in_lockout_and_session_generation(admin_store, monkeypatch):
    monkeypatch.setattr(admin_auth, "MAX_SIGN_IN_FAILURES", 2)
    with pytest.raises(admin_auth.AdminAuthError):
        admin_auth.login("nope")
    with pytest.raises(admin_auth.AdminAuthError):
        admin_auth.login("nope")
    with pytest.raises(admin_auth.AdminAuthError) as locked:
        admin_auth.login("password")
    assert locked.value.code == "lockout"

    admin_auth.reset_runtime_state()
    token = admin_auth.login("password")
    assert admin_auth.session_valid(token) is True
    admin_auth.change_password("password", "after-login")
    assert admin_auth.session_valid(token) is False
    admin_auth.reset_password()
    assert admin_auth.session_valid(token) is False


def test_admin_http_change_requires_session_and_previous_password(admin_store):
    client = _client()
    blocked = client.post(
        "/api/admin/password",
        json={"previous_password": "password", "new_password": "from-web"},
        headers={"X-Admin-Request": "1"},
    )
    assert blocked.status_code == 401

    signed_in = _login(client)
    assert signed_in.status_code == 200
    assert signed_in.get_json() == {
        "authenticated": True,
        "password_is_default": True,
    }
    assert "clue_admin=" in signed_in.headers["Set-Cookie"]
    assert "HttpOnly" in signed_in.headers["Set-Cookie"]

    missing_header = client.post(
        "/api/admin/password",
        json={"previous_password": "password", "new_password": "from-web"},
    )
    assert missing_header.status_code == 400

    wrong_previous = client.post(
        "/api/admin/password",
        json={"previous_password": "nope", "new_password": "from-web"},
        headers={"X-Admin-Request": "1"},
    )
    assert wrong_previous.status_code == 403
    assert admin_auth.verify_password("password") is True

    changed = client.post(
        "/api/admin/password",
        json={"previous_password": "password", "new_password": "from-web"},
        headers={"X-Admin-Request": "1"},
    )
    assert changed.status_code == 200
    assert changed.get_json()["changed"] is True
    assert client.get("/api/admin/session").get_json()["authenticated"] is False
    assert admin_auth.verify_password("from-web") is True


def test_camera_request_keeps_permission_and_compliance_checks(admin_store):
    client = _client()
    anonymous = client.post(
        "/api/admin/services/camera",
        json={"enabled": True},
        headers={"X-Admin-Request": "1"},
    )
    assert anonymous.status_code == 401
    assert anonymous.get_json()["error"] == "Admin permission is required"

    _login(client)
    invalid = client.post(
        "/api/admin/services/camera",
        json={"enabled": "yes"},
        headers={"X-Admin-Request": "1"},
    )
    assert invalid.status_code == 400

    refused = client.post(
        "/api/admin/services/camera",
        json={"enabled": True},
        headers={"X-Admin-Request": "1"},
    )
    body = refused.get_json()
    assert refused.status_code == 403
    assert body["permission"] == "granted"
    assert body["executed"] is False
    assert "compliance" in body["error"]
    assert admin_store.exists() is False


def test_status_mutation_routes_stay_closed(admin_store):
    client = _client()
    assert client.post("/api/status/reconnect").status_code == 404
    assert client.post("/api/config/printers").status_code == 404
    assert client.get("/settings.html").status_code == 404


def test_admin_dialog_asks_for_password_only():
    html = Path("www/index.html").read_text(encoding="utf-8")
    start = html.index('id="admin-dialog"')
    dialog = html[start:html.index("</dialog>", start)].lower()
    assert "username" not in dialog
    assert 'type="password"' in dialog
    assert "admin.js" in html
