"""Application security primitives: PBKDF2 password hashing, revocable HMAC
session tokens, RBAC dependencies, sliding-window rate limiting, HTTP security
headers, and strict input validators.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Deque, Dict, Iterable, Optional, Tuple
from urllib.parse import urlparse

from fastapi import Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from starlette.middleware.base import BaseHTTPMiddleware

from backend.app import config
from backend.app.database import get_db

logger = logging.getLogger("finintel.security")

SESSION_COOKIE_NAME = "finintel_session"
PBKDF2_ITERATIONS = 600_000
VALID_ROLES = ("viewer", "analyst", "admin")
TICKER_RE = re.compile(r"^[A-Z0-9._-]{1,20}$")
USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]{3,64}$")


def utcnow_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def is_safe_http_url(url: Optional[str]) -> bool:
    """Allow only absolute http:// or https:// URLs with a valid network host."""
    if not url or not isinstance(url, str):
        return False
    cleaned = url.strip()
    if len(cleaned) > 2048 or any(ch in cleaned for ch in ("\r", "\n", "\x00")):
        return False
    try:
        parsed = urlparse(cleaned)
    except Exception:
        return False
    return parsed.scheme.lower() in {"http", "https"} and bool(parsed.netloc)


def normalize_ticker(ticker: Optional[str]) -> str:
    cleaned = (ticker or "").strip().upper()
    if not TICKER_RE.fullmatch(cleaned):
        raise ValueError(
            f"Invalid ticker symbol '{ticker}'. Must be 1-20 characters from A-Z, 0-9, '.', '_', '-'."
        )
    return cleaned


def validate_password_strength(password: str) -> None:
    if not isinstance(password, str) or len(password) < 8 or len(password) > 128:
        raise ValueError("Password must be between 8 and 128 characters.")
    if len(password) >= 12:
        return
    has_upper = any(c.isupper() for c in password)
    has_lower = any(c.islower() for c in password)
    has_digit_or_sym = any(c.isdigit() or not c.isalnum() for c in password)
    if not (has_upper and has_lower and has_digit_or_sym):
        raise ValueError(
            "Password under 12 characters must include uppercase, lowercase, and a digit or symbol."
        )


def hash_password(password: str) -> str:
    """Hash password with PBKDF2-HMAC-SHA256 and a random 16-byte salt."""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS
    )
    salt_b64 = base64.urlsafe_b64encode(salt).decode("ascii")
    hash_b64 = base64.urlsafe_b64encode(digest).decode("ascii")
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt_b64}${hash_b64}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Constant-time PBKDF2-HMAC-SHA256 password verification."""
    try:
        scheme, iter_s, salt_b64, hash_b64 = stored_hash.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iter_s)
        salt = base64.urlsafe_b64decode(salt_b64.encode("ascii"))
        expected = base64.urlsafe_b64decode(hash_b64.encode("ascii"))
        candidate = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt, iterations
        )
        return hmac.compare_digest(candidate, expected)
    except Exception:
        return False


def _sign_payload(payload: str) -> str:
    secret = config.SESSION_SECRET.encode("utf-8")
    return hmac.new(secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()[:32]


def _token_sha256(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_user_session(db: Session, user) -> Tuple[str, object]:
    """Create a revocable session record and return (raw_token, UserSession)."""
    from backend.app.models.user import UserSession

    nonce = secrets.token_urlsafe(32)
    payload = f"{user.id}.{nonce}"
    sig = _sign_payload(payload)
    raw_token = f"{payload}.{sig}"
    now = utcnow_naive()
    expires = now + timedelta(minutes=config.SESSION_TTL_MINUTES)

    session_row = UserSession(
        user_id=user.id,
        token_hash=_token_sha256(raw_token),
        expires_at=expires,
        revoked=False,
        created_at=now,
    )
    db.add(session_row)
    user.last_login_at = now
    db.commit()
    db.refresh(session_row)
    return raw_token, session_row


def verify_session_token(db: Session, token: str):
    """Verify HMAC signature, active DB session, expiry, and active user."""
    from backend.app.models.user import User, UserSession

    if not token or not isinstance(token, str):
        return None
    parts = token.strip().split(".")
    if len(parts) != 3:
        return None
    user_id_str, nonce, provided_sig = parts
    if not user_id_str.isdigit() or not nonce:
        return None
    expected_sig = _sign_payload(f"{user_id_str}.{nonce}")
    if not hmac.compare_digest(provided_sig, expected_sig):
        return None

    token_hash = _token_sha256(token.strip())
    session_row = (
        db.query(UserSession)
        .filter(
            UserSession.token_hash == token_hash,
            UserSession.revoked == False,  # noqa: E712
        )
        .first()
    )
    if not session_row or session_row.expires_at <= utcnow_naive():
        return None

    user = (
        db.query(User)
        .filter(User.id == session_row.user_id, User.is_active == True)  # noqa: E712
        .first()
    )
    return user


def revoke_session_token(db: Session, token: str) -> bool:
    from backend.app.models.user import UserSession

    if not token:
        return False
    session_row = (
        db.query(UserSession)
        .filter(UserSession.token_hash == _token_sha256(token.strip()))
        .first()
    )
    if not session_row:
        return False
    session_row.revoked = True
    db.commit()
    return True


@dataclass
class Principal:
    username: str
    role: str
    user_id: Optional[int] = None
    authenticated: bool = False
    auth_method: str = "none"


def extract_token_from_request(request: Request) -> Optional[str]:
    auth_header = request.headers.get("authorization") or ""
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        if token:
            return token
    cookie_token = request.cookies.get(SESSION_COOKIE_NAME)
    if cookie_token:
        return cookie_token.strip()
    return None


def get_optional_principal(
    request: Request,
    db: Session = Depends(get_db),
) -> Optional[Principal]:
    """Authenticate Bearer/cookie session or X-API-Key when provided."""
    api_key = request.headers.get("x-api-key")
    if api_key and config.API_KEY and hmac.compare_digest(api_key, config.API_KEY):
        return Principal(
            username="service-api-key",
            role="admin",
            authenticated=True,
            auth_method="api_key",
        )

    token = extract_token_from_request(request)
    if token:
        user = verify_session_token(db, token)
        if user is not None:
            return Principal(
                username=user.username,
                role=user.role,
                user_id=user.id,
                authenticated=True,
                auth_method="session",
            )
    return None


def require_auth(
    request: Request,
    principal: Optional[Principal] = Depends(get_optional_principal),
) -> Principal:
    if principal is not None:
        return principal
    if not config.AUTH_REQUIRED:
        return Principal(
            username="local-dev",
            role="admin",
            authenticated=False,
            auth_method="auth_disabled",
        )
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required. Sign in at /api/auth/login or provide an X-API-Key header.",
        headers={"WWW-Authenticate": "Bearer"},
    )


def require_role(*allowed_roles: str) -> Callable[..., Principal]:
    allowed = {r.lower() for r in allowed_roles}

    def _dependency(principal: Principal = Depends(require_auth)) -> Principal:
        if principal.role.lower() not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Insufficient permissions: requires role in {sorted(allowed)}.",
            )
        return principal

    return _dependency


# ---------------------------------------------------------------------------
# Sliding-Window Rate Limiter & Security Headers Middleware
# ---------------------------------------------------------------------------

_EXPENSIVE_PATH_PREFIXES = (
    "/api/auth/login",
    "/api/auth/register",
    "/api/documents/upload",
    "/api/rag/repair",
    "/api/rag/index",
    "/api/crewai/run",
    "/api/orchestration/run",
    "/api/predictions/retrain",
    "/api/companies/ingest-historical",
)


class SlidingWindowRateLimiter:
    """Thread-safe in-memory per-IP sliding window rate limiter."""

    def __init__(self, window_seconds: int = 60):
        self.window_seconds = window_seconds
        self._buckets: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str, limit: int) -> Tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            dq = self._buckets[key]
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= limit:
                retry_after = max(1, int(self.window_seconds - (now - dq[0])) + 1)
                return False, retry_after
            dq.append(now)
            # Prune idle keys occasionally to prevent unbounded memory growth
            if len(self._buckets) > 4096:
                stale = [k for k, v in self._buckets.items() if not v or v[-1] <= cutoff]
                for k in stale:
                    del self._buckets[k]
            return True, 0


_rate_limiter = SlidingWindowRateLimiter(window_seconds=60)


class RateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if not path.startswith("/api") or path in {"/api/health", "/api/ready"}:
            return await call_next(request)

        client_ip = request.client.host if request.client else "unknown"
        is_expensive = any(path.startswith(prefix) for prefix in _EXPENSIVE_PATH_PREFIXES)
        limit = (
            config.EXPENSIVE_RATE_LIMIT_PER_MIN
            if is_expensive
            else config.RATE_LIMIT_PER_MIN
        )
        bucket_key = f"{client_ip}:{'exp' if is_expensive else 'std'}"
        allowed, retry_after = _rate_limiter.allow(bucket_key, limit)
        if not allowed:
            return JSONResponse(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                content={"detail": "Rate limit exceeded. Please retry later."},
                headers={"Retry-After": str(retry_after)},
            )
        return await call_next(request)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Permissions-Policy", "camera=(), geolocation=(), microphone=(self)"
        )
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com data:; "
            "img-src 'self' data: blob:; "
            "connect-src 'self'; "
            "frame-ancestors 'none'; "
            "base-uri 'self'; "
            "form-action 'self'",
        )
        if request.url.path.startswith("/api/auth"):
            response.headers["Cache-Control"] = "no-store"
        return response
