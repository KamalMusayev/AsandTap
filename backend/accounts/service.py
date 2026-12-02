"""Authentication service: Argon2 password hashing, server-side sessions (HttpOnly cookie), lockout, user admin."""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import threading
import time
from dataclasses import dataclass

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from backend.accounts.db import AppDB
from backend.analytics.policy import KNOWN_ROLES

_ph = PasswordHasher()   # Argon2id with library defaults
_USERNAME = re.compile(r"^[A-Za-z0-9._@-]{3,64}$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# a fixed hash so unknown usernames cost the same time as wrong passwords
_DUMMY = _ph.hash("not-a-real-password-" + secrets.token_hex(4))


class AuthError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code, self.status = code, status


@dataclass(frozen=True)
class User:
    id: int
    username: str
    email: str | None
    display_name: str
    role: str
    active: bool


@dataclass(frozen=True)
class Session:
    user: User
    csrf_token: str
    expires_at: float


def _user(r) -> User:
    return User(r["id"], r["username"], r["email"], r["display_name"], r["role"], bool(r["active"]))


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class AuthService:
    def __init__(self, db: AppDB, *, ttl_hours: float = 12, idle_minutes: float = 180, max_failures: int = 5,
                 lockout_minutes: float = 10, min_password: int = 10):
        self.db, self.ttl, self.idle = db, ttl_hours * 3600, idle_minutes * 60
        self.max_failures, self.lockout, self.min_password = max_failures, lockout_minutes * 60, min_password
        self._fails: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ users
    def validate_password(self, pw: str) -> None:
        if len(pw) < self.min_password:
            raise AuthError("weak_password", f"Parol ən azı {self.min_password} simvol olmalıdır", 422)
        if pw.lower() == pw or pw.upper() == pw or not re.search(r"\d", pw):
            raise AuthError("weak_password", "Parol həm böyük hərf, həm kiçik hərf, həm də rəqəm ehtiva etməlidir", 422)

    def create_user(self, username: str, role: str, password: str, email: str | None = None, display_name: str = "") -> User:
        if not _USERNAME.match(username or ""):
            raise AuthError("invalid_username", "İstifadəçi adı 3–64 simvol (hərf, rəqəm, . _ @ -) olmalıdır", 422)
        if email and not _EMAIL.match(email):
            raise AuthError("invalid_email", "E-poçt formatı yanlışdır", 422)
        if role not in KNOWN_ROLES:
            raise AuthError("invalid_role", "Naməlum rol", 422)
        self.validate_password(password)
        now = time.time()
        with self.db.conn() as c:
            try:
                cur = c.execute("INSERT INTO users(username,email,display_name,password_hash,role,active,created_at,password_changed_at)"
                                " VALUES(?,?,?,?,?,1,?,?)", (username, email or None, display_name or username, _ph.hash(password), role, now, now))
            except Exception as e:
                if "UNIQUE" in str(e):
                    raise AuthError("user_exists", "Bu istifadəçi adı və ya e-poçt artıq mövcuddur", 409) from e
                raise
            return _user(c.execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone())

    def count_users(self) -> int:
        with self.db.conn() as c:
            return c.execute("SELECT COUNT(*) FROM users").fetchone()[0]

    def get_user(self, user_id: int) -> User | None:
        with self.db.conn() as c:
            r = c.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            return _user(r) if r else None

    def list_users(self) -> list[User]:
        with self.db.conn() as c:
            return [_user(r) for r in c.execute("SELECT * FROM users ORDER BY username")]

    def _active_admins(self, c) -> int:
        return c.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND active=1").fetchone()[0]

    def update_user(self, user_id: int, *, role: str | None = None, active: bool | None = None, display_name: str | None = None) -> User:
        with self.db.conn() as c:
            r = c.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            if not r:
                raise AuthError("not_found", "İstifadəçi tapılmadı", 404)
            if role is not None and role not in KNOWN_ROLES:
                raise AuthError("invalid_role", "Naməlum rol", 422)
            demoting = r["role"] == "admin" and r["active"] and ((role is not None and role != "admin") or active is False)
            if demoting and self._active_admins(c) <= 1:
                raise AuthError("last_admin", "Sonuncu aktiv administratorun rolu və ya statusu dəyişdirilə bilməz", 409)
            c.execute("UPDATE users SET role=COALESCE(?,role), active=COALESCE(?,active), display_name=COALESCE(?,display_name) WHERE id=?",
                      (role, None if active is None else int(active), display_name, user_id))
            if (role is not None and role != r["role"]) or active is False:
                c.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))   # privileges changed: force re-login
            return _user(c.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone())

    def set_password(self, user_id: int, new_password: str) -> None:
        self.validate_password(new_password)
        with self.db.conn() as c:
            if not c.execute("SELECT 1 FROM users WHERE id=?", (user_id,)).fetchone():
                raise AuthError("not_found", "İstifadəçi tapılmadı", 404)
            c.execute("UPDATE users SET password_hash=?, password_changed_at=? WHERE id=?", (_ph.hash(new_password), time.time(), user_id))
            c.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))

    @staticmethod
    def generate_password() -> str:
        # guaranteed to satisfy the policy: upper + lower + digit
        return "Ax" + secrets.token_urlsafe(12).replace("_", "k").replace("-", "m") + "7"

    # ------------------------------------------------------------------ login / sessions
    def _locked(self, key: str) -> bool:
        now = time.time()
        with self._lock:
            fails = [t for t in self._fails.get(key, []) if now - t < self.lockout]
            self._fails[key] = fails
            return len(fails) >= self.max_failures

    def authenticate(self, login: str, password: str) -> User:
        key = (login or "").strip().lower()
        if self._locked(key):
            raise AuthError("locked", "Çox sayda uğursuz cəhd. Bir az sonra yenidən cəhd edin.", 429)
        with self.db.conn() as c:
            r = c.execute("SELECT * FROM users WHERE username=? OR email=?", (login.strip(), login.strip())).fetchone()
        ok = False
        try:
            _ph.verify(r["password_hash"] if r else _DUMMY, password or "")
            ok = r is not None
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            ok = False
        if not ok or not r["active"]:
            with self._lock:
                self._fails.setdefault(key, []).append(time.time())
            raise AuthError("invalid_credentials", "İstifadəçi adı və ya parol yanlışdır", 401)   # same message for every failure
        with self._lock:
            self._fails.pop(key, None)
        if _ph.check_needs_rehash(r["password_hash"]):
            with self.db.conn() as c:
                c.execute("UPDATE users SET password_hash=? WHERE id=?", (_ph.hash(password), r["id"]))
        return _user(r)

    def create_session(self, user: User) -> tuple[str, Session]:
        token, csrf, now = secrets.token_urlsafe(32), secrets.token_urlsafe(24), time.time()
        with self.db.conn() as c:
            c.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
            c.execute("INSERT INTO sessions VALUES(?,?,?,?,?,?)", (token_hash(token), user.id, csrf, now, now, now + self.ttl))
        return token, Session(user, csrf, now + self.ttl)

    def resolve_session(self, token: str | None) -> Session | None:
        """Identity (and CURRENT role / active flag) always comes from the DB, never from the client."""
        if not token:
            return None
        now = time.time()
        with self.db.conn() as c:
            r = c.execute("SELECT s.*, u.id AS uid FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=?", (token_hash(token),)).fetchone()
            if not r:
                return None
            if r["expires_at"] < now or now - r["last_seen"] > self.idle:
                c.execute("DELETE FROM sessions WHERE token_hash=?", (r["token_hash"],))
                return None
            u = c.execute("SELECT * FROM users WHERE id=?", (r["user_id"],)).fetchone()
            if not u["active"]:
                c.execute("DELETE FROM sessions WHERE user_id=?", (u["id"],))
                return None
            c.execute("UPDATE sessions SET last_seen=? WHERE token_hash=?", (now, r["token_hash"]))
            return Session(_user(u), r["csrf_token"], r["expires_at"])

    def logout(self, token: str | None) -> None:
        if token:
            with self.db.conn() as c:
                c.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash(token),))

    @staticmethod
    def csrf_ok(session: Session, presented: str | None) -> bool:
        return bool(presented) and hmac.compare_digest(session.csrf_token, presented)
