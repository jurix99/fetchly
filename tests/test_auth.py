"""The optional password: nothing leaks without a session, nothing changes when no
password is set, and a session ends when it should."""

from __future__ import annotations

import json
import re

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from starlette.routing import Mount

from app import auth, main

PASSWORD = "correct horse"
# What a visitor without a session may reach. Adding a line here is a decision.
PUBLIC = {
    "/api/health", "/api/auth/status", "/api/auth/login", "/api/auth/logout",
    "/feeds/{feed_id}.xml", "/feeds/media/{content_id}.{ext}",  # gated by their own token
}


@pytest.fixture(autouse=True)
def fresh(monkeypatch, tmp_path):
    monkeypatch.setattr(auth, "AUTH_FILE", tmp_path / "auth.json")
    monkeypatch.setattr(auth, "_state", None)
    monkeypatch.setattr(auth, "_failures", {})
    monkeypatch.setattr(auth, "_scrypt", lambda password, salt: salt + password.encode())
    monkeypatch.delenv("FETCHLY_PASSWORD", raising=False)


def browser(**kwargs) -> TestClient:
    return TestClient(main.app, **kwargs)  # not entered: startup would launch the workers


def protect() -> TestClient:
    """Set the password, and return the browser that did it."""
    client = browser()
    assert client.post("/api/auth/password", json={"new": PASSWORD}).status_code == 200
    return client


def restart():
    auth._state = None


def login(client, password=PASSWORD):
    return client.post("/api/auth/login", json={"password": password})


# --- the gate ---------------------------------------------------------------
def every_route():
    for route in main.app.routes:
        if isinstance(route, APIRoute):
            for method in route.methods:
                yield method, route.path
        elif isinstance(route, Mount):
            if route.name != "spa":
                yield "GET", route.path + "/some/file.mp4"
        else:  # /docs, /redoc, /openapi.json
            yield "GET", route.path


def test_every_route_needs_a_session():
    protect()
    visitor = browser()
    seen = set()
    for method, path in every_route():
        if path in PUBLIC:
            continue
        url = re.sub(r"{[^}]+}", "x", path)
        assert visitor.request(method, url).status_code == 401, (method, path)
        seen.add(path)
    assert len(seen) > 60  # the loop did run


def test_public_routes_stay_reachable():
    protect()
    visitor = browser()
    assert visitor.get("/api/health").json() == {"ok": True}
    assert visitor.get("/api/auth/status").json()["authenticated"] is False
    feed = visitor.get("/feeds/all.xml?token=wrong")
    assert feed.json()["error"] == "Jeton invalide"  # its own check, not ours


@pytest.mark.parametrize("path", [
    "//api/settings", "/./api/settings", "/%61pi/settings", "/api%2Fsettings",
    "/API/settings", "/x/../api/settings", "//media/a.mp4", "/media/../api/settings",
])
def test_spelling_the_address_differently_does_not_help(path):
    protect()
    response = browser().get(path)
    assert response.status_code in (401, 404), path
    assert "default_quality" not in response.text


def test_gate_holds_behind_a_proxy_on_a_sub_path():
    protect()
    visitor = browser(root_path="/fetchly")
    for path in ("/api/settings", "/fetchly/api/settings", "/fetchly/media/a.mp4"):
        assert visitor.get(path).status_code == 401, path
    # A prefix that happens to be the start of ours.
    assert browser(root_path="/a").get("/api/settings").status_code == 401


def test_without_a_password_nothing_changes():
    visitor = browser()
    assert visitor.get("/api/settings").status_code == 200
    assert visitor.get("/api/auth/status").json()["enabled"] is False
    assert not auth.AUTH_FILE.exists()


# --- logging in -------------------------------------------------------------
def test_login_then_logout():
    protect()
    client = browser()
    assert login(client, "wrong password").status_code == 403
    assert client.get("/api/settings").status_code == 401
    assert login(client).status_code == 200
    assert client.get("/api/settings").status_code == 200
    client.post("/api/auth/logout")
    assert client.get("/api/settings").status_code == 401


def test_the_cookie_is_out_of_reach_of_scripts_and_other_sites():
    client = protect()
    cookie = login(client).headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Secure" not in cookie
    over_https = client.post(
        "/api/auth/login", json={"password": PASSWORD}, headers={"X-Forwarded-Proto": "https"}
    ).headers["set-cookie"]
    assert "Secure" in over_https
    assert over_https.split("=")[0] != cookie.split("=")[0]


def test_a_session_opened_over_https_works():
    protect()
    client = browser(base_url="https://testserver")
    assert login(client).status_code == 200
    assert auth.COOKIE_HTTPS in client.cookies
    assert client.get("/api/settings").status_code == 200


def test_guessing_is_slowed_down(monkeypatch):
    protect()
    clock = [1000.0]
    monkeypatch.setattr(auth.time, "monotonic", lambda: clock[0])
    client = browser()
    for _ in range(auth._MAX_FAILURES):
        assert login(client, "nope").status_code == 403
    assert login(client).status_code == 429  # even with the right one
    auth.check(PASSWORD, "10.0.0.9")  # someone else isn't locked out
    clock[0] += auth._WINDOW_SECONDS
    assert login(client).status_code == 200
    assert auth._failures == {}


# --- sessions ---------------------------------------------------------------
def test_a_session_expires(monkeypatch):
    protect()
    now, token = auth.time.time(), auth.new_session()
    monkeypatch.setattr(auth.time, "time", lambda: now + auth.SESSION_SECONDS - 60)
    assert auth.is_valid_session(token)
    monkeypatch.setattr(auth.time, "time", lambda: now + auth.SESSION_SECONDS + 60)
    assert not auth.is_valid_session(token)


@pytest.mark.parametrize("token", [
    "", ".", "9999999999", "9999999999.", "9999999999.00", "x.y", "²²².ab", "9" * 5000 + ".ab",
    "9999999999.é",
])
def test_forged_sessions_are_refused(token):
    protect()
    assert auth.is_valid_session(token) is False


def test_moving_the_expiry_date_breaks_the_signature():
    protect()
    expires, signature = auth.new_session().split(".")
    assert auth.is_valid_session(f"{expires}.{signature}")
    assert not auth.is_valid_session(f"{int(expires) + 1}.{signature}")


def test_sessions_survive_a_restart():
    client = protect()
    restart()
    assert client.get("/api/settings").status_code == 200


# --- changing it ------------------------------------------------------------
def test_changing_the_password_logs_the_others_out():
    owner, other = protect(), browser()
    login(other)
    change = {"current": "not it", "new": "another password"}
    assert owner.post("/api/auth/password", json=change).status_code == 403
    assert other.get("/api/settings").status_code == 200
    change["current"] = PASSWORD
    assert owner.post("/api/auth/password", json=change).status_code == 200
    assert owner.get("/api/settings").status_code == 200
    assert other.get("/api/settings").status_code == 401
    assert login(other).status_code == 403
    assert login(other, "another password").status_code == 200


def test_removing_it_takes_the_current_one():
    owner = protect()
    remove = "/api/auth/password/remove"
    assert owner.post(remove, json={"password": "not it"}).status_code == 403
    assert browser().get("/api/settings").status_code == 401
    assert owner.post(remove, json={"password": PASSWORD}).status_code == 200
    assert browser().get("/api/settings").status_code == 200
    restart()
    assert browser().get("/api/settings").status_code == 200


def test_a_short_password_is_refused():
    client = browser()
    assert client.post("/api/auth/password", json={"new": "1234567"}).status_code == 400
    assert auth.enabled() is False


# --- FETCHLY_PASSWORD --------------------------------------------------------
def test_the_environment_wins(monkeypatch):
    owner = protect()
    monkeypatch.setenv("FETCHLY_PASSWORD", "from compose")
    restart()
    assert owner.get("/api/settings").status_code == 401
    assert login(owner).status_code == 403
    assert login(owner, "from compose").json()["managed_by_env"] is True
    change = {"current": "from compose", "new": "another password"}
    assert owner.post("/api/auth/password", json=change).status_code == 409
    restart()
    assert owner.get("/api/settings").status_code == 200


def test_the_environment_alone_is_enough(monkeypatch):
    monkeypatch.setenv("FETCHLY_PASSWORD", "mot de passe à moi")
    client = browser()
    assert client.get("/api/settings").status_code == 401
    assert login(client, "mot de passe à moi").status_code == 200
    restart()
    assert client.get("/api/settings").status_code == 200  # the signing secret was kept


# --- auth.json ---------------------------------------------------------------
def test_the_password_is_not_stored(monkeypatch):
    monkeypatch.undo()  # the real scrypt; AUTH_FILE is back to the test config dir
    try:
        protect()
        assert PASSWORD not in auth.AUTH_FILE.read_text()
        assert auth.AUTH_FILE.stat().st_mode & 0o077 == 0
        assert login(browser()).status_code == 200
        assert login(browser(), PASSWORD + "!").status_code == 403
    finally:
        auth.AUTH_FILE.unlink(missing_ok=True)
        auth._state = None
        auth._failures.clear()


@pytest.mark.parametrize("content", ["", "{", "[]", "{}", '{"secret": "", "password": "a$b"}'])
def test_a_damaged_file_does_not_open_the_app(content):
    auth.AUTH_FILE.write_text(content)
    with pytest.raises(RuntimeError, match="Delete it"):
        auth.load()
    with pytest.raises(RuntimeError):  # and again: the failure isn't remembered as "none"
        auth.enabled()


def test_deleting_the_file_removes_a_forgotten_password():
    protect()
    assert json.loads(auth.AUTH_FILE.read_text())["password"]
    auth.AUTH_FILE.unlink()
    restart()
    assert browser().get("/api/settings").status_code == 200
