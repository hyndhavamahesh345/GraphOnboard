"""Authentication endpoints: register, login, refresh, logout, profile, and per-user GitHub token."""

from __future__ import annotations

import re
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from src.config import settings
from src.core.auth import (
    REFRESH_COOKIE_NAME,
    create_access_token,
    encrypt_secret,
    enforce_auth_rate_limit,
    enforce_cookie_csrf,
    get_current_user,
    hash_password,
    issue_refresh_token,
    revoke_refresh_token,
    rotate_refresh_token,
    validate_password_policy,
    verify_password_constant_time,
)
from src.dependencies import get_db
from src.models.database import User

router = APIRouter(tags=["auth"])
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class RegisterRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=8, max_length=128)
    name: Optional[str] = Field(None, max_length=120)

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not _EMAIL_RE.match(cleaned):
            raise ValueError("Invalid email address")
        return cleaned

    @field_validator("password")
    @classmethod
    def _validate_password(cls, value: str) -> str:
        validate_password_policy(value)
        return value


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not _EMAIL_RE.match(cleaned):
            raise ValueError("Invalid email address")
        return cleaned


class RefreshRequest(BaseModel):
    refresh_token: Optional[str] = None


class GitHubTokenRequest(BaseModel):
    token: str = Field(..., min_length=10, max_length=255)


class UserResponse(BaseModel):
    id: str
    email: str
    name: Optional[str] = None
    is_admin: bool = False
    has_github_token: bool = False


class AuthTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserResponse


def _is_cookie_secure(request: Optional[Request] = None) -> bool:
    """Set Secure flag when configured, in HTTPS production, or on HTTPS requests."""
    import os

    if settings.auth_cookie_secure:
        return True
    if request is not None:
        forwarded_proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
        if forwarded_proto == "https" or request.url.scheme == "https":
            return True
        if not settings.enforce_https_in_production:
            return False
    if "PYTEST_CURRENT_TEST" in os.environ:
        return False
    return bool(not settings.debug and not settings.demo_mode and settings.enforce_https_in_production)


def _set_refresh_cookie(response: Response, raw_token: str, request: Optional[Request] = None) -> None:
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=raw_token,
        httponly=True,
        samesite="lax",
        secure=_is_cookie_secure(request),
        max_age=max(1, settings.auth_refresh_token_expire_days) * 86400,
        path="/api/auth",
    )


def _to_user_response(user: User) -> UserResponse:
    return UserResponse(
        id=user.id,
        email=user.email,
        name=user.name,
        is_admin=bool(user.is_admin),
        has_github_token=bool(user.github_token_encrypted),
    )


@router.post("/register", response_model=AuthTokenResponse)
async def register(
    data: RegisterRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    enforce_auth_rate_limit(request, "register", data.email)
    normalized_email = data.email.strip().lower()
    existing = db.query(User).filter(User.email == normalized_email).first()
    if existing:
        # Timing equalization + generic message to prevent account enumeration
        hash_password(data.password)
        raise HTTPException(
            status_code=400,
            detail="Unable to register with the provided credentials.",
        )

    user = User(
        email=normalized_email,
        name=(data.name or normalized_email.split("@")[0]).strip(),
        password_hash=hash_password(data.password),
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    access_token, expires_in = create_access_token(user)
    refresh_raw = issue_refresh_token(db, user)
    _set_refresh_cookie(response, refresh_raw, request=request)

    return AuthTokenResponse(
        access_token=access_token,
        expires_in=expires_in,
        user=_to_user_response(user),
    )


@router.post("/login", response_model=AuthTokenResponse)
async def login(
    data: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    enforce_auth_rate_limit(request, "login", data.email)
    normalized_email = data.email.strip().lower()
    user = db.query(User).filter(User.email == normalized_email, User.is_active == 1).first()
    if not verify_password_constant_time(data.password, user.password_hash if user else None):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    assert user is not None
    access_token, expires_in = create_access_token(user)
    refresh_raw = issue_refresh_token(db, user)
    _set_refresh_cookie(response, refresh_raw, request=request)

    return AuthTokenResponse(
        access_token=access_token,
        expires_in=expires_in,
        user=_to_user_response(user),
    )


@router.post("/refresh", response_model=AuthTokenResponse)
async def refresh(
    request: Request,
    response: Response,
    body: Optional[RefreshRequest] = None,
    db: Session = Depends(get_db),
):
    enforce_auth_rate_limit(request, "refresh")
    enforce_cookie_csrf(request)
    raw_token = (body.refresh_token if body else None) or request.cookies.get(REFRESH_COOKIE_NAME)
    if not raw_token:
        raise HTTPException(status_code=401, detail="Refresh token missing")

    user, new_refresh = rotate_refresh_token(db, raw_token)
    access_token, expires_in = create_access_token(user)
    _set_refresh_cookie(response, new_refresh, request=request)

    return AuthTokenResponse(
        access_token=access_token,
        expires_in=expires_in,
        user=_to_user_response(user),
    )


@router.post("/logout")
async def logout(
    request: Request,
    response: Response,
    body: Optional[RefreshRequest] = None,
    db: Session = Depends(get_db),
):
    enforce_cookie_csrf(request)
    raw_token = (body.refresh_token if body else None) or request.cookies.get(REFRESH_COOKIE_NAME)
    if raw_token:
        revoke_refresh_token(db, raw_token)
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        path="/api/auth",
        httponly=True,
        samesite="lax",
        secure=_is_cookie_secure(request),
    )
    return {"status": "logged_out"}


@router.get("/me", response_model=UserResponse)
async def get_me(user: User = Depends(get_current_user)):
    return _to_user_response(user)


@router.post("/github-token", response_model=UserResponse)
async def set_github_token(
    data: GitHubTokenRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Store an encrypted per-user GitHub token; never returns the token."""
    user.github_token_encrypted = encrypt_secret(data.token.strip())
    db.commit()
    db.refresh(user)
    return _to_user_response(user)


@router.delete("/github-token", response_model=UserResponse)
async def clear_github_token(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Remove the user's stored GitHub token."""
    user.github_token_encrypted = None
    db.commit()
    db.refresh(user)
    return _to_user_response(user)
