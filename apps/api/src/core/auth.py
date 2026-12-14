"""
Authentication, JWT token, refresh-token rotation, and multi-tenant authorization.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from src.config import settings
from src.core.demo_mode import assert_demo_repo_access, get_demo_repository, is_demo_mode
from src.dependencies import get_db
from src.models.database import RefreshToken, Repository, User

REFRESH_COOKIE_NAME = "devonboard_refresh_token"
_PBKDF2_ITERATIONS = 600_000
_EPHEMERAL_SECRET: Optional[str] = None


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def get_signing_secret() -> str:
    """
    Return the HMAC signing secret.
    Fails safely in production (debug=False, demo_mode=False) when AUTH_SECRET_KEY
    is missing or too short. Never falls back to a hardcoded static secret.
    """
    global _EPHEMERAL_SECRET
    configured = (settings.auth_secret_key or "").strip()
    if configured:
        if len(configured) < 32 and not settings.debug and "PYTEST_CURRENT_TEST" not in os.environ:
            raise RuntimeError("AUTH_SECRET_KEY must be at least 32 characters in production.")
        return configured

    if not settings.debug and not settings.demo_mode and "PYTEST_CURRENT_TEST" not in os.environ:
        raise RuntimeError(
            "AUTH_SECRET_KEY must be configured in production when DEMO_MODE=false."
        )

    if _EPHEMERAL_SECRET is None:
        _EPHEMERAL_SECRET = secrets.token_urlsafe(48)
    return _EPHEMERAL_SECRET


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${_PBKDF2_ITERATIONS}${_b64url_encode(salt)}${_b64url_encode(dk)}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, iter_str, salt_b64, dk_b64 = stored_hash.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
        salt = _b64url_decode(salt_b64)
        expected_dk = _b64url_decode(dk_b64)
        candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
        return hmac.compare_digest(candidate, expected_dk)
    except Exception:
        return False


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def create_access_token(
    user: User,
    expires_minutes: Optional[int] = None,
) -> Tuple[str, int]:
    now = int(time.time())
    ttl_minutes = expires_minutes if expires_minutes is not None else settings.auth_access_token_expire_minutes
    ttl_seconds = int(ttl_minutes * 60)
    exp = now + ttl_seconds

    header = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    payload = _b64url_encode(
        json.dumps(
            {
                "sub": user.id,
                "email": user.email,
                "type": "access",
                "iat": now,
                "exp": exp,
                "jti": secrets.token_hex(8),
            },
            separators=(",", ":"),
        ).encode()
    )
    signing_input = f"{header}.{payload}".encode("ascii")
    sig = hmac.new(get_signing_secret().encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64url_encode(sig)}", ttl_seconds


def decode_access_token(token: str) -> Dict[str, Any]:
    try:
        parts = token.split(".")
        if len(parts) != 3:
            raise ValueError("Invalid token format")
        header_b64, payload_b64, sig_b64 = parts
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        expected_sig = hmac.new(
            get_signing_secret().encode("utf-8"), signing_input, hashlib.sha256
        ).digest()
        if not hmac.compare_digest(_b64url_decode(sig_b64), expected_sig):
            raise ValueError("Invalid token signature")
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        if payload.get("type") != "access":
            raise ValueError("Invalid token type")
        exp = int(payload.get("exp", 0))
        if exp <= int(time.time()):
            raise ValueError("Token expired")
        if not payload.get("sub"):
            raise ValueError("Missing subject")
        return payload
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired access token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


def issue_refresh_token(db: Session, user: User) -> str:
    raw = secrets.token_urlsafe(48)
    expires_at = datetime.now(timezone.utc) + timedelta(days=max(1, settings.auth_refresh_token_expire_days))
    row = RefreshToken(
        user_id=user.id,
        token_hash=hash_token(raw),
        expires_at=expires_at,
    )
    db.add(row)
    db.commit()
    return raw


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def rotate_refresh_token(db: Session, raw_token: str) -> Tuple[User, str]:
    token_row = (
        db.query(RefreshToken)
        .filter(RefreshToken.token_hash == hash_token(raw_token))
        .first()
    )
    now = datetime.now(timezone.utc)
    if not token_row or token_row.revoked_at is not None or _as_utc(token_row.expires_at) <= now:
        raise HTTPException(status_code=401, detail="Invalid or revoked refresh token")

    user = db.query(User).filter(User.id == token_row.user_id, User.is_active == 1).first()
    if not user:
        raise HTTPException(status_code=401, detail="User account inactive or missing")

    token_row.revoked_at = now
    db.commit()
    new_raw = issue_refresh_token(db, user)
    return user, new_raw


def revoke_refresh_token(db: Session, raw_token: str) -> None:
    token_row = (
        db.query(RefreshToken)
        .filter(RefreshToken.token_hash == hash_token(raw_token))
        .first()
    )
    if token_row and token_row.revoked_at is None:
        token_row.revoked_at = datetime.now(timezone.utc)
        db.commit()


def _extract_bearer_token(request: Request) -> Optional[str]:
    auth_header = request.headers.get("Authorization") or ""
    if not auth_header:
        return None
    parts = auth_header.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise HTTPException(
            status_code=401,
            detail="Invalid Authorization header",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return parts[1].strip()


def get_optional_current_user(
    request: Request,
    db: Session = Depends(get_db),
) -> Optional[User]:
    token = _extract_bearer_token(request)
    if not token:
        return None
    payload = decode_access_token(token)
    user = db.query(User).filter(User.id == payload["sub"], User.is_active == 1).first()
    if not user:
        raise HTTPException(status_code=401, detail="User not found or inactive")
    return user


def get_current_user(
    user: Optional[User] = Depends(get_optional_current_user),
) -> User:
    if user is None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def get_current_user_or_demo(
    user: Optional[User] = Depends(get_optional_current_user),
) -> Optional[User]:
    if is_demo_mode():
        return user
    if user is None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def require_repo_access(
    db: Session,
    repo_id: str,
    user: Optional[User],
) -> Repository:
    """
    Enforce demo-mode and multi-tenant repository ownership.
    Returns 404 (not 403) when a repository does not exist or belongs to another user
    so private repository UUIDs cannot be enumerated.
    """
    assert_demo_repo_access(db, repo_id)

    if is_demo_mode():
        demo_repo = get_demo_repository(db)
        if not demo_repo or demo_repo.id != repo_id:
            raise HTTPException(status_code=404, detail="Repository not found")
        return demo_repo

    if user is None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    repo = (
        db.query(Repository)
        .filter(
            Repository.id == repo_id,
            Repository.owner_id == user.id,
        )
        .first()
    )
    if not repo:
        raise HTTPException(status_code=404, detail="Repository not found")
    return repo
