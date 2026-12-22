"""Login, and setting the optional password (see app/auth.py).

A wrong password answers 403, not 401: the interface takes a 401 for a lost session
and goes back to the login screen.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .. import auth
from ..schemas import LoginRequest, PasswordChangeRequest

router = APIRouter()

# Checking a password is slow on purpose. One at a time, in a thread of its own: a
# flood of attempts can then use neither all the memory nor the threads of the app.
_one_at_a_time = ThreadPoolExecutor(max_workers=1, thread_name_prefix="auth")


async def _attempt(func, *args) -> JSONResponse | None:
    """Run a password check aside. Returns the error to answer with, if any."""
    try:
        await asyncio.get_running_loop().run_in_executor(_one_at_a_time, func, *args)
    except auth.WrongPassword:
        return JSONResponse({"error": "Mot de passe incorrect."}, status_code=403)
    except auth.TooManyAttempts:
        return JSONResponse(
            {"error": "Trop d'essais. Réessayez dans quelques minutes."}, status_code=429
        )
    except OSError as exc:
        print(f"[auth] can't write {auth.AUTH_FILE}: {exc}", flush=True)
        return JSONResponse(
            {"error": "Impossible d'écrire dans le dossier de configuration."}, status_code=500
        )
    return None


def _address(request: Request) -> str:
    return request.client.host if request.client else ""


def _status(logged_in: bool) -> dict:
    return {
        "enabled": auth.enabled(),
        "authenticated": logged_in,
        "managed_by_env": auth.managed_by_env(),
        "min_length": auth.MIN_LENGTH,
    }


def _logged_in(request: Request) -> JSONResponse:
    """Answer with a fresh session cookie."""
    response = JSONResponse(_status(True))
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    https = proto.split(",")[0].strip().lower() == "https"
    response.set_cookie(
        auth.COOKIE_HTTPS if https else auth.COOKIE,
        auth.new_session(),
        max_age=auth.SESSION_SECONDS,
        httponly=True,
        samesite="lax",
        secure=https,
    )
    return response


@router.get("/api/auth/status")
async def status(request: Request) -> JSONResponse:
    return JSONResponse(_status(auth.enabled() and auth.is_logged_in(request)))


@router.post("/api/auth/login")
async def login(req: LoginRequest, request: Request) -> JSONResponse:
    if not auth.enabled():
        return JSONResponse(_status(False))
    error = await _attempt(auth.check, req.password, _address(request))
    return error or _logged_in(request)


@router.post("/api/auth/logout")
async def logout() -> JSONResponse:
    response = JSONResponse({"ok": True})
    response.delete_cookie(auth.COOKIE, httponly=True, samesite="lax")
    response.delete_cookie(auth.COOKIE_HTTPS, httponly=True, samesite="lax", secure=True)
    return response


def _env_wins() -> JSONResponse | None:
    if not auth.managed_by_env():
        return None
    return JSONResponse(
        {"error": "Le mot de passe est défini par FETCHLY_PASSWORD."}, status_code=409
    )


@router.post("/api/auth/password")
async def set_password(req: PasswordChangeRequest, request: Request) -> JSONResponse:
    if len(req.new) < auth.MIN_LENGTH:
        return JSONResponse(
            {"error": f"{auth.MIN_LENGTH} caractères au minimum."}, status_code=400
        )
    error = _env_wins() or await _attempt(
        auth.set_password, req.current, req.new, _address(request)
    )
    return error or _logged_in(request)


@router.post("/api/auth/password/remove")
async def remove_password(req: LoginRequest, request: Request) -> JSONResponse:
    error = _env_wins() or await _attempt(auth.remove_password, req.password, _address(request))
    return error or JSONResponse(_status(False))
