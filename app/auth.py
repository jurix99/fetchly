"""Optional password for the whole app. Single user, off by default.

Set from Réglages → Accès, or with FETCHLY_PASSWORD, which wins over it. Kept apart
from config.json, in /config/auth.json: deleting that file and restarting removes a
forgotten password.

A session is a signed cookie, so there is nothing to store. The signing key depends
on the password: changing it logs every other browser out.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time

from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from .store import CONFIG_DIR

AUTH_FILE = CONFIG_DIR / "auth.json"
MIN_LENGTH = 8
SESSION_SECONDS = 30 * 24 * 3600

# Two names: a browser refuses to replace a cookie set over HTTPS from a plain HTTP
# page of the same host, which would make logging in over HTTP silently fail.
COOKIE = "fetchly_session"
COOKIE_HTTPS = "fetchly_session_https"

# Wrong passwords allowed per address before making it wait.
_MAX_FAILURES = 10
_WINDOW_SECONDS = 300
_failures: dict[str, list[float]] = {}

# {"secret": signing secret, "password": scrypt hash or ""}; None = not read yet.
_state: dict[str, str] | None = None


class WrongPassword(Exception):
    pass


class TooManyAttempts(Exception):
    pass


# --- storage ---------------------------------------------------------------
def load() -> dict[str, str]:
    """Read auth.json once. A damaged file stops the app rather than opening it."""
    global _state
    if _state is None:
        try:
            data = json.loads(AUTH_FILE.read_text(encoding="utf-8"))
            if not data["secret"]:
                raise ValueError("no secret")
            _state = {"secret": data["secret"], "password": data["password"]}
        except FileNotFoundError:
            _state = {"secret": "", "password": ""}
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise RuntimeError(
                f"{AUTH_FILE} can't be read ({exc!r}). Delete it to start without a password."
            ) from exc
    if _env_password() and not _state["secret"]:
        _state["secret"] = secrets.token_hex(32)
        try:
            _save(_state)
        except OSError as exc:  # sessions then end with the next restart
            print(f"[auth] can't write {AUTH_FILE}: {exc}", flush=True)
    return _state


def _save(state: dict[str, str]) -> None:
    AUTH_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = AUTH_FILE.with_suffix(".json.tmp")
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(state, f)
    tmp.replace(AUTH_FILE)


def _env_password() -> str:
    return os.environ.get("FETCHLY_PASSWORD", "")


def managed_by_env() -> bool:
    return bool(_env_password())


def enabled() -> bool:
    return managed_by_env() or bool(load()["password"])


# --- password --------------------------------------------------------------
def _scrypt(password: str, salt: bytes) -> bytes:
    # 16 MB and a few tenths of a second on a NAS (OWASP's low-memory setting).
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=5)


def _matches(password: str) -> bool:
    if managed_by_env():
        return hmac.compare_digest(password.encode(), _env_password().encode())
    salt, _, expected = load()["password"].partition("$")
    return hmac.compare_digest(_scrypt(password, bytes.fromhex(salt)).hex(), expected)


def check(password: str, address: str) -> None:
    """Raise unless `password` is right. Call it from one thread at a time."""
    now = time.monotonic()
    for key, times in list(_failures.items()):
        recent = [t for t in times if now - t < _WINDOW_SECONDS]
        if recent:
            _failures[key] = recent
        else:
            del _failures[key]
    if len(_failures.get(address, ())) >= _MAX_FAILURES:
        raise TooManyAttempts
    if not _matches(password):
        _failures.setdefault(address, []).append(now)
        raise WrongPassword
    _failures.pop(address, None)


def set_password(current: str, new: str, address: str) -> None:
    global _state
    if enabled():
        check(current, address)
    salt = secrets.token_bytes(16)
    state = {
        "secret": secrets.token_hex(32),
        "password": f"{salt.hex()}${_scrypt(new, salt).hex()}",
    }
    _save(state)
    _state = state


def remove_password(current: str, address: str) -> None:
    global _state
    if enabled():
        check(current, address)
    AUTH_FILE.unlink(missing_ok=True)
    _state = None


# --- sessions --------------------------------------------------------------
def _sign(expires: str) -> str:
    state = load()
    password = _env_password() or state["password"]
    key = hmac.digest(state["secret"].encode(), password.encode(), "sha256")
    return hmac.new(key, expires.encode(), "sha256").hexdigest()


def new_session() -> str:
    expires = str(int(time.time()) + SESSION_SECONDS)
    return f"{expires}.{_sign(expires)}"


def is_valid_session(token: str) -> bool:
    expires, _, signature = token.partition(".")
    # isascii + isdigit: compare_digest and int() both choke on exotic digits.
    if not (expires.isascii() and expires.isdigit() and signature.isascii()):
        return False
    return hmac.compare_digest(signature, _sign(expires)) and int(expires) > time.time()


def is_logged_in(conn: HTTPConnection) -> bool:
    return any(is_valid_session(conn.cookies.get(name, "")) for name in (COOKIE, COOKIE_HTTPS))


# --- the gate --------------------------------------------------------------
_PROTECTED = ("/api", "/media", "/docs", "/redoc", "/openapi.json")
_PUBLIC = {"/api/health", "/api/auth/status", "/api/auth/login", "/api/auth/logout"}
# Everything else is either the built interface, which holds no data, or a podcast
# feed: podcast apps can't log in, and feed links carry their own token.


def is_protected(path: str) -> bool:
    return path not in _PUBLIC and any(
        path == prefix or path.startswith(prefix + "/") for prefix in _PROTECTED
    )


class PasswordGate:
    """Refuses, before any route runs, whatever needs a session that isn't there."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and enabled():
            # Behind a proxy on a sub-path, the router ignores that prefix: so do we.
            path = scope["path"]
            inner = path.removeprefix(scope.get("root_path", ""))
            if (is_protected(path) or is_protected(inner)) and not is_logged_in(
                HTTPConnection(scope)
            ):
                response = JSONResponse({"error": "Connexion requise"}, status_code=401)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)
