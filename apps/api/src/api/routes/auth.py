"""Authentication endpoints: register, login, refresh, logout, and current user."""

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
    get_current_user,
    hash_password,
    issue_refresh_token,
    revoke_refresh_token,
    rotate_refresh_token,
    verify_password,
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


class UserResponse(BaseModel):
    id: str
    email: str
    name: Optional[str] = None


class AuthTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserResponse


def _set_refresh_cookie(response: Response, raw_token: str) -> None:
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=raw_token,
        httponly=True,
        samesite="lax",
        secure=bool(settings.auth_cookie_secure),
        max_age=max(1, settings.auth_refresh_token_expire_days) * 86400,
        path="/api/auth",
    )


@router.post("/register", response_model=AuthTokenResponse)
async def register(
    data: RegisterRequest,
    response: Response,
    db: Session = Depends(get_db),
):
    normalized_email = data.email.strip().lower()
    existing = db.query(User).filter(User.email == normalized_email).first()
    if existing:
        raise HTTPException(status_code=409, detail="Email is already registered")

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
    _set_refresh_cookie(response, refresh_raw)

    return AuthTokenResponse(
        access_token=access_token,
        expires_in=expires_in,
        user=UserResponse(id=user.id, email=user.email, name=user.name),
    )


@router.post("/login", response_model=AuthTokenResponse)
async def login(
    data: LoginRequest,
    response: Response,
    db: Session = Depends(get_db),
):
    normalized_email = data.email.strip().lower()
    user = db.query(User).filter(User.email == normalized_email, User.is_active == 1).first()
    if not user or not verify_password(data.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    access_token, expires_in = create_access_token(user)
    refresh_raw = issue_refresh_token(db, user)
    _set_refresh_cookie(response, refresh_raw)

    return AuthTokenResponse(
        access_token=access_token,
        expires_in=expires_in,
        user=UserResponse(id=user.id, email=user.email, name=user.name),
    )


@router.post("/refresh", response_model=AuthTokenResponse)
async def refresh(
    request: Request,
    response: Response,
    body: Optional[RefreshRequest] = None,
    db: Session = Depends(get_db),
):
    raw_token = (body.refresh_token if body else None) or request.cookies.get(REFRESH_COOKIE_NAME)
    if not raw_token:
        raise HTTPException(status_code=401, detail="Refresh token missing")

    user, new_refresh = rotate_refresh_token(db, raw_token)
    access_token, expires_in = create_access_token(user)
    _set_refresh_cookie(response, new_refresh)

    return AuthTokenResponse(
        access_token=access_token,
        expires_in=expires_in,
        user=UserResponse(id=user.id, email=user.email, name=user.name),
    )


@router.post("/logout")
async def logout(
    request: Request,
    response: Response,
    body: Optional[RefreshRequest] = None,
    db: Session = Depends(get_db),
):
    raw_token = (body.refresh_token if body else None) or request.cookies.get(REFRESH_COOKIE_NAME)
    if raw_token:
        revoke_refresh_token(db, raw_token)
    response.delete_cookie(key=REFRESH_COOKIE_NAME, path="/api/auth")
    return {"status": "logged_out"}


@router.get("/me", response_model=UserResponse)
async def get_me(user: User = Depends(get_current_user)):
    return UserResponse(id=user.id, email=user.email, name=user.name)
