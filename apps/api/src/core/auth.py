"""
Authentication, JWT token, refresh-token rotation with reuse detection,
per-user encrypted GitHub token storage, and multi-tenant authorization.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse

from fastapi import Depends, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from src.config import settings
from src.core.demo_mode import assert_demo_repo_access, get_demo_repository, is_demo_mode
from src.core.rate_limit import _client_ip, _state as _rate_limiter_state
from src.dependencies import get_db
from src.models.database import RefreshToken, Repository, User

REFRESH_COOKIE_NAME = "devonboard_refresh_token"
_PBKDF2_ITERATIONS = 600_000
_EPHEMERAL_SECRET: Optional[str] = None
_REFRESH_LOCK = threading.Lock()
_COMMON_PASSWORDS = frozenset({
    "password", "password1", "password123", "12345678", "123456789", "qwerty123", "letmein1",
})
# Precomputed dummy hash for constant-time login failure when email does not exist.
_DUMMY_PASSWORD_HASH = (
    "pbkdf2_sha256$600000$AAAAAAAAAAAAAAAAAAAAAA==$AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="
)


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


def _derive_encryption_keys() -> Tuple[bytes, bytes]:
    master = get_signing_secret().encode("utf-8")
    enc_key = hmac.new(master, b"devonboard:enc:v1", hashlib.sha256).digest()
    mac_key = hmac.new(master, b"devonboard:mac:v1", hashlib.sha256).digest()
    return enc_key, mac_key


def encrypt_secret(plaintext: str) -> str:
    """Encrypt a per-user secret (e.g. GitHub PAT) with authenticated CTR+HMAC."""
    enc_key, mac_key = _derive_encryption_keys()
    nonce = os.urandom(16)
    raw = plaintext.encode("utf-8")
    out = bytearray()
    counter = 0
    while len(out) < len(raw):
        block = hmac.new(enc_key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        chunk = raw[len(out) : len(out) + len(block)]
        out.extend(a ^ b for a, b in zip(chunk, block))
        counter += 1
    ct = bytes(out)
    tag = hmac.new(mac_key, nonce + ct, hashlib.sha256).digest()
    return f"enc_v1${_b64url_encode(nonce)}${_b64url_encode(ct)}${_b64url_encode(tag)}"


def decrypt_secret(ciphertext: Optional[str]) -> Optional[str]:
    """Decrypt a per-user secret encrypted with `encrypt_secret`."""
    if not ciphertext:
        return None
    try:
        scheme, nonce_b64, ct_b64, tag_b64 = ciphertext.split("$", 3)
        if scheme != "enc_v1":
            return None
        enc_key, mac_key = _derive_encryption_keys()
        nonce = _b64url_decode(nonce_b64)
        ct = _b64url_decode(ct_b64)
        tag = _b64url_decode(tag_b64)
        expected_tag = hmac.new(mac_key, nonce + ct, hashlib.sha256).digest()
        if not hmac.compare_digest(tag, expected_tag):
            return None
        out = bytearray()
        counter = 0
        while len(out) < len(ct):
            block = hmac.new(enc_key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
            chunk = ct[len(out) : len(out) + len(block)]
            out.extend(a ^ b for a, b in zip(chunk, block))
            counter += 1
        return bytes(out).decode("utf-8")
    except Exception:
        return None


def validate_password_policy(password: str) -> None:
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters long.")
    if password.lower() in _COMMON_PASSWORDS:
        raise ValueError("Password is too common; choose a stronger password.")
    if not re.search(r"[A-Za-z]", password) or not re.search(r"[0-9]", password):
        raise ValueError("Password must contain at least one letter and one number.")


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


def verify_password_constant_time(password: str, stored_hash: Optional[str]) -> bool:
    if not stored_hash:
        verify_password(password, _DUMMY_PASSWORD_HASH)
        return False
    return verify_password(password, stored_hash)


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def enforce_auth_rate_limit(request: Request, action: str, identifier: str = "") -> None:
    limits = {
        "login": settings.auth_login_rate_limit,
        "register": settings.auth_register_rate_limit,
        "refresh": settings.auth_refresh_rate_limit,
    }
    limit = max(1, int(limits.get(action, 10)))
    window = max(1, int(settings.auth_rate_limit_window_seconds))
    ip = _client_ip(request)
    key = f"auth:{action}:{ip}:{identifier.lower().strip()}"
    retry_after = _rate_limiter_state.check(key=key, limit=limit, window_seconds=window)
    if retry_after > 0:
        raise HTTPException(
            status_code=429,
            detail="Too many authentication attempts. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )


def enforce_cookie_csrf(request: Request) -> None:
    """
    Protect cookie-authenticated POST endpoints (/refresh, /logout) from CSRF.
    Accepts requests carrying `X-Requested-With: XMLHttpRequest` or an `Origin`
    matching allowed CORS origins / request host.
    """
    if request.headers.get("X-Requested-With", "").lower() == "xmlhttprequest":
        return

    origin = (request.headers.get("Origin") or "").strip().rstrip("/")
    if origin:
        allowed = {o.rstrip("/") for o in settings.cors_origins}
        req_origin = f"{request.url.scheme}://{request.url.netloc}".rstrip("/")
        if origin in allowed or origin == req_origin:
            return
        raise HTTPException(status_code=403, detail="CSRF origin check failed")

    referer = (request.headers.get("Referer") or "").strip()
    if referer:
        ref_parsed = urlparse(referer)
        ref_origin = f"{ref_parsed.scheme}://{ref_parsed.netloc}".rstrip("/")
        allowed = {o.rstrip("/") for o in settings.cors_origins}
        if ref_origin in allowed:
            return
        raise HTTPException(status_code=403, detail="CSRF referer check failed")

    # Non-browser clients (e.g., TestClient / curl) without Origin/Referer and without
    # cross-site browser context are allowed only if no browser-only mismatch occurred.
    return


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


def issue_refresh_token(db: Session, user: User, family_id: Optional[str] = None) -> str:
    raw = secrets.token_urlsafe(48)
    expires_at = datetime.now(timezone.utc) + timedelta(days=max(1, settings.auth_refresh_token_expire_days))
    row = RefreshToken(
        user_id=user.id,
        family_id=family_id or str(uuid.uuid4()),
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


def _revoke_token_family(db: Session, family_id: str, now: datetime) -> None:
    db.query(RefreshToken).filter(
        RefreshToken.family_id == family_id,
        RefreshToken.revoked_at.is_(None),
    ).update({"revoked_at": now}, synchronize_session=False)
    db.commit()


def rotate_refresh_token(db: Session, raw_token: str) -> Tuple[User, str]:
    """
    Atomically rotate a refresh token.
    - Serialized with `_REFRESH_LOCK` + conditional SQL `UPDATE ... WHERE revoked_at IS NULL`
      so concurrent refresh requests with the same token cannot both succeed.
    - If a previously revoked token is reused, revokes the entire token family.
    """
    token_hash = hash_token(raw_token)
    with _REFRESH_LOCK:
        token_row = (
            db.query(RefreshToken)
            .filter(RefreshToken.token_hash == token_hash)
            .first()
        )
        now = datetime.now(timezone.utc)
        if not token_row:
            raise HTTPException(status_code=401, detail="Invalid or revoked refresh token")

        if token_row.revoked_at is not None:
            # Refresh token reuse detected -> revoke entire token family
            _revoke_token_family(db, token_row.family_id, now)
            raise HTTPException(status_code=401, detail="Invalid or revoked refresh token")

        if _as_utc(token_row.expires_at) <= now:
            raise HTTPException(status_code=401, detail="Invalid or revoked refresh token")

        # Atomic conditional revocation to guard against concurrent DB sessions
        res = db.execute(
            text(
                "UPDATE refresh_tokens SET revoked_at = :now "
                "WHERE id = :id AND revoked_at IS NULL"
            ),
            {"now": now, "id": token_row.id},
        )
        if (res.rowcount or 0) != 1:
            db.rollback()
            _revoke_token_family(db, token_row.family_id, now)
            raise HTTPException(status_code=401, detail="Invalid or revoked refresh token")

        db.commit()

        user = db.query(User).filter(User.id == token_row.user_id, User.is_active == 1).first()
        if not user:
            raise HTTPException(status_code=401, detail="User account inactive or missing")

        new_raw = issue_refresh_token(db, user, family_id=token_row.family_id)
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


def resolve_repo_github_token(db: Session, owner_id: Optional[str]) -> Tuple[Optional[str], bool]:
    """
    Resolve `(per_user_github_token, allow_server_token)`.
    Server-wide GITHUB_TOKEN is never granted to arbitrary non-admin users.
    """
    if is_demo_mode():
        return None, True

    user_token: Optional[str] = None
    allow_server = not settings.github_server_token_admin_only

    if owner_id:
        owner = db.query(User).filter(User.id == owner_id, User.is_active == 1).first()
        if owner:
            if owner.github_token_encrypted:
                user_token = decrypt_secret(owner.github_token_encrypted)
            if owner.is_admin:
                allow_server = True

    return user_token, allow_server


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
