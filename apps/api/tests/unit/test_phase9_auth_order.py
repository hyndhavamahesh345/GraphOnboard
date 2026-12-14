"""Phase 9.1 regression tests: authorization checks must run before optional AI service init."""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.config import settings
from src.dependencies import get_db, get_llm_service, get_vector_store
from src.main import app
from src.models.database import Base, ChatSession, IndexingStatus, Repository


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


def _register(client: TestClient, email: str) -> tuple[dict, str]:
    res = client.post(
        "/api/auth/register",
        json={"email": email, "password": "StrongPass123!", "name": email.split("@")[0]},
    )
    assert res.status_code == 200
    body = res.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body["user"]["id"]


def _seed_repo_and_chat(db_session, owner_id: str, name: str) -> tuple[str, str]:
    repo_id = str(uuid.uuid4())
    sess_id = str(uuid.uuid4())
    db_session.add(
        Repository(
            id=repo_id,
            owner_id=owner_id,
            github_url=f"https://github.com/example/{name}-{repo_id[:6]}",
            github_owner="example",
            github_name=name,
            status=IndexingStatus.PARTIAL,
            total_files=5,
            total_chunks=10,
        )
    )
    db_session.add(ChatSession(id=sess_id, repository_id=repo_id, user_id=owner_id, title="test"))
    db_session.commit()
    return repo_id, sess_id


def test_auth_checked_before_unavailable_ai_services(db_session, monkeypatch):
    def _raise_missing_creds():
        raise RuntimeError("Missing credentials: OPENAI_API_KEY not set")

    monkeypatch.setattr(settings, "demo_mode", False)
    monkeypatch.setattr(settings, "auth_secret_key", "test-secret-key-at-least-32-chars-long!!")
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_vector_store] = _raise_missing_creds
    app.dependency_overrides[get_llm_service] = _raise_missing_creds

    try:
        with TestClient(app) as client:
            hdr_a, uid_a = _register(client, "p91_alice@example.com")
            hdr_b, uid_b = _register(client, "p91_bob@example.com")
            repo_a, sess_a = _seed_repo_and_chat(db_session, uid_a, "alpha")
            repo_b, sess_b = _seed_repo_and_chat(db_session, uid_b, "beta")

            # Unauthenticated delete -> 401
            assert client.delete(f"/api/repos/{repo_b}").status_code == 401

            # Cross-user delete & read -> 404 (not 500)
            assert client.delete(f"/api/repos/{repo_b}", headers=hdr_a).status_code == 404
            assert client.get(f"/api/repos/{repo_b}", headers=hdr_a).status_code == 404

            # Cross-user search & chat send -> 404 (not 503/500)
            assert client.post("/api/search/", json={"repo_id": repo_b, "query": "main"}, headers=hdr_a).status_code == 404
            assert client.post(f"/api/chat/sessions/{sess_b}/messages", json={"content": "hi"}, headers=hdr_a).status_code == 404

            # Authorized access to AI-dependent endpoints -> 503 (not disguised as 404)
            assert client.post("/api/search/", json={"repo_id": repo_a, "query": "main"}, headers=hdr_a).status_code == 503
            assert client.post(f"/api/chat/sessions/{sess_a}/messages", json={"content": "hi"}, headers=hdr_a).status_code == 503

            # Authorized owner delete -> 200 even when vector store credentials are absent
            del_own = client.delete(f"/api/repos/{repo_a}", headers=hdr_a)
            assert del_own.status_code == 200
            assert del_own.json()["status"] == "deleted"
            assert client.get(f"/api/repos/{repo_a}", headers=hdr_a).status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_configured_vector_store_delete_path(db_session, monkeypatch):
    deleted_collections = []

    class _ConfiguredVectorStore:
        async def delete_collection(self, name: str):
            deleted_collections.append(name)

    monkeypatch.setattr(settings, "demo_mode", False)
    monkeypatch.setattr(settings, "auth_secret_key", "test-secret-key-at-least-32-chars-long!!")
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_vector_store] = lambda: _ConfiguredVectorStore()
    app.dependency_overrides[get_llm_service] = lambda: object()

    try:
        with TestClient(app) as client:
            hdr_a, uid_a = _register(client, "p91_cfg_a@example.com")
            hdr_b, uid_b = _register(client, "p91_cfg_b@example.com")
            repo_a, _ = _seed_repo_and_chat(db_session, uid_a, "cfg-alpha")
            repo_b, _ = _seed_repo_and_chat(db_session, uid_b, "cfg-beta")

            # Cross-user delete -> 404 and does NOT call delete_collection
            assert client.delete(f"/api/repos/{repo_b}", headers=hdr_a).status_code == 404
            assert deleted_collections == []

            # Owner delete -> 200 and calls delete_collection(repo_a)
            assert client.delete(f"/api/repos/{repo_a}", headers=hdr_a).status_code == 200
            assert deleted_collections == [repo_a]
    finally:
        app.dependency_overrides.clear()


def test_refresh_cookie_secure_flag_respects_https_and_production(db_session, monkeypatch):
    monkeypatch.setattr(settings, "demo_mode", False)
    monkeypatch.setattr(settings, "debug", False)
    monkeypatch.setattr(settings, "auth_secret_key", "test-secret-key-at-least-32-chars-long!!")
    monkeypatch.setattr(settings, "auth_cookie_secure", False)
    monkeypatch.setattr(settings, "enforce_https_in_production", False)
    app.dependency_overrides[get_db] = lambda: db_session

    try:
        with TestClient(app) as client:
            r_http = client.post(
                "/api/auth/register",
                json={"email": "cookie_http@example.com", "password": "StrongPass123!", "name": "Cookie HTTP"},
            )
            assert r_http.status_code == 200
            cookie_http = r_http.headers.get("set-cookie", "")
            assert "httponly" in cookie_http.lower()
            assert "; secure" not in cookie_http.lower()

            r_fwd_https = client.post(
                "/api/auth/login",
                json={"email": "cookie_http@example.com", "password": "StrongPass123!"},
                headers={"X-Forwarded-Proto": "https"},
            )
            assert r_fwd_https.status_code == 200
            assert "; secure" in r_fwd_https.headers.get("set-cookie", "").lower()

            monkeypatch.setattr(settings, "enforce_https_in_production", True)
            monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
            r_prod_http = client.post(
                "/api/auth/login",
                json={"email": "cookie_http@example.com", "password": "StrongPass123!"},
            )
            assert r_prod_http.status_code == 403
            r_prod_https = client.post(
                "/api/auth/login",
                json={"email": "cookie_http@example.com", "password": "StrongPass123!"},
                headers={"X-Forwarded-Proto": "https"},
            )
            assert r_prod_https.status_code == 200
            assert "; secure" in r_prod_https.headers.get("set-cookie", "").lower()
    finally:
        app.dependency_overrides.clear()
