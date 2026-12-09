"""Local admin password store.

There is no user name. The password is hashed at rest. A missing store
means the documented default password is still in effect. Console reset
deletes the store so the running API rejects older sign-in sessions.
"""

import argparse
import getpass
import hashlib
import hmac
import json
import os
import secrets
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock


DEFAULT_PASSWORD = "password"
DEFAULT_PATH = "/app/data/admin_password.json"
MAX_PASSWORD_LENGTH = 128
SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
HASH_LEN = 32
# Fixed salt for the documented default only. A changed password gets a
# random salt stored beside its hash.
DEFAULT_SALT = bytes.fromhex("63c1b0e7a4d25f1890ab34c6d7e8012f")
SESSION_TTL_SECONDS = 12 * 60 * 60
MAX_SIGN_IN_FAILURES = 5
SIGN_IN_LOCKOUT_SECONDS = 60

_lock = RLock()
_sessions = {}
_failures = {"count": 0, "locked_until": 0.0}


class AdminAuthError(Exception):
    def __init__(self, message, code="invalid"):
        super().__init__(message)
        self.code = code


def auth_path():
    return Path(os.environ.get("ADMIN_AUTH_PATH", DEFAULT_PATH))


def _hash_password(password, salt):
    return hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=HASH_LEN,
    )


def _default_record():
    return {
        "version": 1,
        "salt": DEFAULT_SALT.hex(),
        "hash": _hash_password(DEFAULT_PASSWORD, DEFAULT_SALT).hex(),
        "generation": 0,
    }


def _load_record():
    path = auth_path()
    if not path.is_file():
        return _default_record()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise AdminAuthError("Admin password store is unreadable", "store") from error
    if not isinstance(data, dict):
        raise AdminAuthError("Admin password store is invalid", "store")
    return data


def _record_secret(record):
    try:
        salt = bytes.fromhex(str(record.get("salt", "")))
        expected = bytes.fromhex(str(record.get("hash", "")))
    except (TypeError, ValueError) as error:
        raise AdminAuthError("Admin password store is invalid", "store") from error
    if len(salt) < 16 or len(expected) != HASH_LEN:
        raise AdminAuthError("Admin password store is invalid", "store")
    return salt, expected


def current_generation():
    path = auth_path()
    if not path.is_file():
        return 0
    record = _load_record()
    try:
        generation = int(record.get("generation", 1))
    except (TypeError, ValueError) as error:
        raise AdminAuthError("Admin password store is invalid", "store") from error
    if generation < 1:
        raise AdminAuthError("Admin password store is invalid", "store")
    return generation


def _write_record(record):
    path = auth_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(record, indent=2) + "\n"
        descriptor, temp_name = tempfile.mkstemp(
            dir=path.parent,
            prefix=".admin-password-",
            suffix=".tmp",
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.chmod(temp_name, 0o600)
            except OSError:
                pass
            os.replace(temp_name, path)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        except Exception:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            raise
    except AdminAuthError:
        raise
    except OSError as error:
        raise AdminAuthError("Admin password store could not be saved", "store") from error


def validate_password_text(password, field="password"):
    if not isinstance(password, str) or "\x00" in password:
        raise AdminAuthError(f"{field} is invalid")
    if password == "" or len(password) > MAX_PASSWORD_LENGTH:
        raise AdminAuthError(
            f"{field} must be 1 to {MAX_PASSWORD_LENGTH} characters"
        )


def verify_password(password):
    validate_password_text(password)
    salt, expected = _record_secret(_load_record())
    actual = _hash_password(password, salt)
    return hmac.compare_digest(actual, expected)


def password_is_default():
    path = auth_path()
    if not path.is_file():
        return True
    salt, expected = _record_secret(_load_record())
    default_salt, default_hash = _record_secret(_default_record())
    return hmac.compare_digest(salt, default_salt) and hmac.compare_digest(
        expected, default_hash
    )


def invalidate_sessions():
    with _lock:
        _sessions.clear()


def reset_runtime_state():
    """Clear in-memory sign-in sessions and the failure lockout."""
    with _lock:
        _sessions.clear()
        _failures["count"] = 0
        _failures["locked_until"] = 0.0


def _token_digest(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def session_valid(token):
    if not isinstance(token, str) or not token:
        return False
    digest = _token_digest(token)
    with _lock:
        entry = _sessions.get(digest)
        if not entry:
            return False
        if entry["expires"] <= time.time():
            _sessions.pop(digest, None)
            return False
        issued_generation = entry["generation"]
    try:
        generation = current_generation()
    except AdminAuthError:
        return False
    if issued_generation != generation:
        with _lock:
            _sessions.pop(digest, None)
        return False
    return True


def logout(token):
    if not isinstance(token, str) or not token:
        return
    with _lock:
        _sessions.pop(_token_digest(token), None)


def login(password):
    with _lock:
        now = time.monotonic()
        if _failures["locked_until"] > now:
            raise AdminAuthError(
                "Too many sign-in attempts. Try again shortly.",
                "lockout",
            )
    try:
        matched = verify_password(password)
    except AdminAuthError:
        raise
    with _lock:
        now = time.monotonic()
        if _failures["locked_until"] > now:
            raise AdminAuthError(
                "Too many sign-in attempts. Try again shortly.",
                "lockout",
            )
        if not matched:
            _failures["count"] += 1
            if _failures["count"] >= MAX_SIGN_IN_FAILURES:
                _failures["locked_until"] = now + SIGN_IN_LOCKOUT_SECONDS
                _failures["count"] = 0
            raise AdminAuthError("Sign-in failed", "credentials")
        _failures["count"] = 0
        _failures["locked_until"] = 0.0
        token = secrets.token_urlsafe(32)
        _sessions[_token_digest(token)] = {
            "expires": time.time() + SESSION_TTL_SECONDS,
            "generation": current_generation(),
        }
        return token


def change_password(previous, new):
    validate_password_text(previous, "previous_password")
    validate_password_text(new, "new_password")
    if not verify_password(previous):
        raise AdminAuthError("Previous password is incorrect", "previous")
    if len(previous) == len(new) and hmac.compare_digest(previous, new):
        raise AdminAuthError("New password must be different", "same")
    generation = current_generation() + 1
    salt = secrets.token_bytes(16)
    _write_record({
        "version": 1,
        "salt": salt.hex(),
        "hash": _hash_password(new, salt).hex(),
        "generation": generation,
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    })
    invalidate_sessions()


def reset_password():
    """Restore the documented default password. Does not print the password."""
    path = auth_path()
    try:
        if path.is_file() or path.is_symlink():
            path.unlink()
        elif path.exists():
            raise AdminAuthError("Admin password store is invalid", "store")
        path.parent.mkdir(parents=True, exist_ok=True)
    except AdminAuthError:
        raise
    except OSError as error:
        raise AdminAuthError("Admin password could not be reset", "store") from error
    invalidate_sessions()


def authorize_service_request(token, service, enabled):
    """Check admin permission and requested state before any hardware action.

    Camera hardware stays refused. A valid sign-in is not enough to remove
    the runtime compliance check.
    """
    if not session_valid(token):
        raise AdminAuthError("Admin permission is required", "permission")
    if service != "camera" or not isinstance(enabled, bool):
        raise AdminAuthError("Requested service state is invalid", "state")
    raise AdminAuthError(
        "Camera hardware is blocked until runtime compliance checks pass",
        "compliance",
    )


def _prompt_change_passwords():
    if not sys.stdin.isatty():
        raise AdminAuthError(
            "Run change-password in a terminal, or pass --previous and --new"
        )
    previous = getpass.getpass("Previous password: ")
    new = getpass.getpass("New password: ")
    confirm = getpass.getpass("Confirm new password: ")
    if new != confirm:
        raise AdminAuthError("New password entries did not match")
    return previous, new


def _run_cli(argv=None):
    parser = argparse.ArgumentParser(description="Manage the local admin password")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser(
        "reset-password",
        help="Reset the admin password to the documented default",
    )
    change_parser = subparsers.add_parser(
        "change-password",
        help="Change the admin password; the previous password is required",
    )
    change_parser.add_argument("--previous", help="Previous password")
    change_parser.add_argument("--new", help="New password")
    args = parser.parse_args(argv)
    try:
        if args.command == "reset-password":
            reset_password()
            print("Admin password reset to the documented default.")
            return 0
        if args.previous or args.new:
            if not args.previous or not args.new:
                raise AdminAuthError("Both --previous and --new are required")
            previous, new = args.previous, args.new
        else:
            previous, new = _prompt_change_passwords()
        change_password(previous, new)
    except AdminAuthError as error:
        print(f"Admin password command failed: {error}", file=sys.stderr)
        return 1
    print("Admin password changed.")
    return 0


def main():
    raise SystemExit(_run_cli())


if __name__ == "__main__":
    main()
