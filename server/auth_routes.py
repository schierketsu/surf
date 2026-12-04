"""Demo administrator session endpoints."""

import hashlib
import hmac
import time

from fastapi import APIRouter, HTTPException, Request, Response

from core import ADMIN_PASSWORD, COOKIE_SECURE, SESSION_COOKIE, SESSION_LIFETIME, SESSION_SECRET, AdminLogin, is_admin, profile_name
from runtime import app

router = APIRouter()

@router.get("/api/auth/me")
async def auth_me(request: Request):
    admin = is_admin(request.cookies.get(SESSION_COOKIE))
    return {"authenticated": admin, "name": profile_name(request.state.guest_id),
            "role": "admin" if admin else "guest", "demoAdminPasswordRequired": bool(ADMIN_PASSWORD)}


@router.post("/api/auth/login")
async def auth_login(request: Request, response: Response, body: AdminLogin | None = None):
    if ADMIN_PASSWORD and not hmac.compare_digest(body.password if body else "", ADMIN_PASSWORD):
        raise HTTPException(401, "Неверный пароль")
    expiry = int(time.time()) + SESSION_LIFETIME
    signature = hmac.new(SESSION_SECRET.encode(), f"admin:v2:{expiry}".encode(), hashlib.sha256).hexdigest()
    response.set_cookie(SESSION_COOKIE, f"{expiry}.{signature}", max_age=SESSION_LIFETIME,
                        httponly=True, secure=COOKIE_SECURE, samesite="strict")
    return {"authenticated": True, "name": profile_name(request.state.guest_id), "role": "admin"}


@router.post("/api/auth/logout")
async def auth_logout(request: Request, response: Response):
    response.delete_cookie(SESSION_COOKIE, samesite="strict", secure=COOKIE_SECURE)
    profile_id = f"guest:{request.state.guest_id}"
    for room in list((getattr(app.state, "rooms", None) or {}).values()):
        for socket, member in list(room.items()):
            if member["profileId"] == profile_id and member["role"] == "admin":
                try:
                    await socket.close(code=1008)
                except (RuntimeError, OSError):
                    pass
    return {"authenticated": False, "name": profile_name(request.state.guest_id), "role": "guest"}
