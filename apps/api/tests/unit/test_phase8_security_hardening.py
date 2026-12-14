"""Phase 8 security hardening tests: GitHub token isolation, URL/path validation, rate limiting, CSRF, reuse detection, and password policy."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.api.routes.auth import _is_cookie_secure
from src.config import settings
from src.core.auth import (
    REFRESH_COOKIE_NAME,
    decrypt_secret,
    encrypt_secret,
    resolve_repo_github_token,
)
from src.core.github.repo_manager import RepoManager
from src.core.rate_limit import _state as _rate_limiter_state
from src.dependencies import get_db
from src.main import app
from src.models.database import Base, RefreshToken, User


@pytest.fixture
def db_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)


@pytest.fixture
def client(db_session, monkeypatch):
    _rate_limiter_state._events.clear()
    monkeypatch.setattr(settings, "demo_mode", False)
    monkeypatch.setattr(settings, "auth_secret_key", "phase8-test-secret-key-at-least-32-chars!!")
    app.dependency_overrides[get_db] = lambda: db_session
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_per_user_github_token_encryption_and_server_token_isolation(client: TestClient, db_session, monkeypatch):
    monkeypatch.setattr(settings, "github_token", "ghp_server_secret_do_not_leak_12345")
    monkeypatch.setattr(settings, "github_server_token_admin_only", True)

    reg = client.post("/api/auth/register", json={"email": "ghuser@example.com", "password": "Password123!"})
    assert reg.status_code == 200
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    user_id = reg.json()["user"]["id"]

    # Non-admin user must NOT be granted the server-wide GITHUB_TOKEN
    user_tok, allow_server = resolve_repo_github_token(db_session, user_id)
    assert user_tok is None
    assert allow_server is False

    # Store per-user token; response must never return the plaintext token
    set_res = client.post("/api/auth/github-token", headers=headers, json={"token": "ghp_user_personal_token_999"})
    assert set_res.status_code == 200
    assert set_res.json()["has_github_token"] is True
    assert "ghp_user_personal_token_999" not in set_res.text

    user_tok2, allow_server2 = resolve_repo_github_token(db_session, user_id)
    assert user_tok2 == "ghp_user_personal_token_999"
    assert allow_server2 is False

    # Tampered ciphertext fails decryption safely
    assert decrypt_secret(encrypt_secret("secret123")[:-4] + "XXXX") is None

    # Admin user can use server token when configured
    user = db_session.query(User).filter_by(id=user_id).first()
    user.is_admin = 1
    db_session.commit()
    _, allow_server_admin = resolve_repo_github_token(db_session, user_id)
    assert allow_server_admin is True


def test_repo_manager_url_path_and_redaction_security(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "repos_dir", str(tmp_path))
    monkeypatch.setattr(settings, "github_token", "ghp_server_secret_xyz")
    rm = RepoManager()

    # Reject non-HTTPS or non-GitHub hosts
    for bad in ("http://github.com/a/b", "file:///etc/passwd", "https://github.com.evil.com/a/b", "ssh://git@github.com/a/b"):
        with pytest.raises(ValueError):
            rm.validate_github_url(bad)

    rm.validate_github_url("https://github.com/pallets/itsdangerous")

    # Tenant-isolated checkout path
    p_a = rm.get_local_path("acme", "repo", tenant_id="user_a")
    p_b = rm.get_local_path("acme", "repo", tenant_id="user_b")
    assert p_a != p_b
    assert p_a.is_relative_to(tmp_path.resolve())

    # Never inject server token when allow_server_token=False
    assert "ghp_server_secret_xyz" not in rm._authenticated_url("https://github.com/acme/repo", allow_server_token=False)
    assert "ghp_server_secret_xyz" in rm._authenticated_url("https://github.com/acme/repo", allow_server_token=True)
    assert "***" in rm._redact("fatal: https://ghp_server_secret_xyz@github.com/a/b not found")


def test_password_policy_and_account_enumeration_protection(client: TestClient):
    # Weak passwords rejected
    assert client.post("/api/auth/register", json={"email": "w1@example.com", "password": "password"}).status_code == 422
    assert client.post("/api/auth/register", json={"email": "w2@example.com", "password": "onlyletters"}).status_code == 422
    assert client.post("/api/auth/register", json={"email": "w3@example.com", "password": "12345678"}).status_code == 422

    # Register user
    r1 = client.post("/api/auth/register", json={"email": "enum@example.com", "password": "Password123!"})
    assert r1.status_code == 200

    # Duplicate email returns generic error without confirming account existence
    r2 = client.post("/api/auth/register", json={"email": "enum@example.com", "password": "Password123!"})
    assert r2.status_code == 400
    assert "already" not in r2.json()["detail"].lower()


def test_auth_rate_limiting(client: TestClient, monkeypatch):
    monkeypatch.setattr(settings, "auth_login_rate_limit", 2)
    monkeypatch.setattr(settings, "auth_rate_limit_window_seconds", 60)

    assert client.post("/api/auth/login", json={"email": "rl@example.com", "password": "Wrong123!"}).status_code == 401
    assert client.post("/api/auth/login", json={"email": "rl@example.com", "password": "Wrong123!"}).status_code == 401
    limited = client.post("/api/auth/login", json={"email": "rl@example.com", "password": "Wrong123!"})
    assert limited.status_code == 429
    assert "Retry-After" in limited.headers


def test_refresh_token_reuse_detection_and_concurrent_refresh(client: TestClient, db_session):
    reg = client.post("/api/auth/register", json={"email": "reuse@example.com", "password": "Password123!"})
    assert reg.status_code == 200
    initial_cookie = reg.cookies.get(REFRESH_COOKIE_NAME)
    assert initial_cookie

    # First refresh succeeds and rotates cookie
    r1 = client.post("/api/auth/refresh", cookies={REFRESH_COOKIE_NAME: initial_cookie}, headers={"X-Requested-With": "XMLHttpRequest"})
    assert r1.status_code == 200
    rotated_cookie = r1.cookies.get(REFRESH_COOKIE_NAME)
    assert rotated_cookie and rotated_cookie != initial_cookie

    # Reuse of initial_cookie must fail AND revoke the entire family (including rotated_cookie)
    reused = client.post("/api/auth/refresh", cookies={REFRESH_COOKIE_NAME: initial_cookie}, headers={"X-Requested-With": "XMLHttpRequest"})
    assert reused.status_code == 401

    after_revoke = client.post("/api/auth/refresh", cookies={REFRESH_COOKIE_NAME: rotated_cookie}, headers={"X-Requested-With": "XMLHttpRequest"})
    assert after_revoke.status_code == 401

    # Concurrent refresh test on a fresh login token
    login = client.post("/api/auth/login", json={"email": "reuse@example.com", "password": "Password123!"})
    assert login.status_code == 200
    fresh_cookie = login.cookies.get(REFRESH_COOKIE_NAME)

    def do_refresh():
        return client.post("/api/auth/refresh", cookies={REFRESH_COOKIE_NAME: fresh_cookie}, headers={"X-Requested-With": "XMLHttpRequest"}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = sorted(list(pool.map(lambda _: do_refresh(), range(2))))
    assert statuses == [200, 401]


def test_csrf_protection_and_production_cookie_secure(client: TestClient, monkeypatch):
    client.post("/api/auth/register", json={"email": "csrf@example.com", "password": "Password123!"})

    # Cross-origin browser request without X-Requested-With must be rejected
    bad_origin = client.post("/api/auth/refresh", headers={"Origin": "https://attacker.example"})
    assert bad_origin.status_code == 403

    # Production cookie secure flag
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(settings, "debug", False)
    monkeypatch.setattr(settings, "demo_mode", False)
    monkeypatch.setattr(settings, "auth_cookie_secure", False)
    assert _is_cookie_secure() is True
