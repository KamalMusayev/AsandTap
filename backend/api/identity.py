"""IDENTITY BOUNDARY. The role is ALWAYS resolved on the backend:
  * normal mode: from a server-side session (HttpOnly cookie) -> users table (role and active flag read per request);
  * test-only mode (settings.ALLOW_DEMO_ROLE_HEADER=true): the legacy X-Demo-Role header / body role is accepted.
Browser-supplied role headers or bodies are never trusted in normal mode."""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import HTTPException, Request

from backend.accounts.service import AuthService, Session

COOKIE = "asandtap_session"
SAFE = {"GET", "HEAD", "OPTIONS"}


@dataclass(frozen=True)
class Principal:
    role: str
    username: str
    display_name: str
    via: str                       # "session" | "demo"
    user_id: int | None = None
    session: Session | None = None


def _deny(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def resolve(request: Request, auth: AuthService, known_roles: list[str], *, allow_demo: bool, allowed_origins: set[str],
            body_role: str | None = None, enforce_csrf: bool = True, required: bool = True) -> Principal | None:
    token = request.cookies.get(COOKIE)
    sess = auth.resolve_session(token)
    unsafe = request.method not in SAFE
    if sess:
        if unsafe and enforce_csrf:
            origin = request.headers.get("origin")
            if origin and origin not in allowed_origins:
                raise _deny(403, "bad_origin", "Sorğunun mənşəyi icazəli deyil")
            if not auth.csrf_ok(sess, request.headers.get("x-csrf-token")):
                raise _deny(403, "csrf", "CSRF yoxlaması uğursuz oldu")
        u = sess.user
        return Principal(u.role, u.username, u.display_name, "session", u.id, sess)
    if allow_demo:
        role = (request.headers.get("x-demo-role") or body_role or "").strip()
        if role:
            if role not in known_roles:
                raise _deny(403, "forbidden", "Naməlum və ya icazəsiz rol")
            return Principal(role, f"demo:{role}", role, "demo")
    if required:
        raise _deny(401, "unauthenticated", "Daxil olmaq lazımdır")
    return None
