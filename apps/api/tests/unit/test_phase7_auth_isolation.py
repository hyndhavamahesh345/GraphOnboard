"""Phase 7 security tests: authentication, token rotation/revocation, multi-tenant isolation, and demo mode."""

import json
import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.config import settings
from src.core.auth import create_access_token, get_signing_secret
from src.dependencies import get_db, get_llm_service, get_vector_store
from src.main import app
from src.models.database import (
    Base,
    ChatSession,
    CodeFile,
    IndexingStatus,
    Repository,
    User,
)
from src.services.graphify_service import GraphifyService, parse_graphify_output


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
    class _DummyVectorStore:
        async def delete_collection(self, name: str):
            return None

    monkeypatch.setattr(settings, "demo_mode", False)
    monkeypatch.setattr(settings, "auth_secret_key", "test-secret-key-at-least-32-chars-long!!")
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_vector_store] = lambda: _DummyVectorStore()
    app.dependency_overrides[get_llm_service] = lambda: object()
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _register_and_headers(client: TestClient, email: str, password: str = "StrongPass123!") -> tuple[dict, str]:
    res = client.post("/api/auth/register", json={"email": email, "password": password, "name": email.split("@")[0]})
    assert res.status_code == 200
    data = res.json()
    return {"Authorization": f"Bearer {data['access_token']}"}, data["user"]["id"]


def _seed_user_repo(db_session, owner_id: str, name: str, tmp_path: Path) -> Repository:
    repo = Repository(
        id=str(uuid.uuid4()),
        owner_id=owner_id,
        github_url=f"https://github.com/acme/{name}",
        github_owner="acme",
        github_name=name,
        last_commit_sha=f"sha_{name}",
        status=IndexingStatus.COMPLETED,
    )
    db_session.add(repo)
    db_session.flush()
    db_session.add(CodeFile(repository_id=repo.id, path="main.py", filename="main.py", language="python", line_count=10))
    db_session.add(ChatSession(id=f"sess_{name}", repository_id=repo.id, title="Test session"))
    db_session.commit()

    g_path = tmp_path / f"{name}.json"
    g_path.write_text(
        json.dumps({
            "directed": False,
            "graph": {"schema_version": 1, "graphify_version": "0.9.130"},
            "nodes": [{"id": f"n_{name}", "label": "run()", "source_file": "main.py", "community": 0}],
            "links": [],
        }),
        encoding="utf-8",
    )
    parsed = parse_graphify_output(g_path)
    GraphifyService(db_session).save_parsed_snapshot(repo.id, f"sha_{name}", parsed)
    return repo


def test_unauthenticated_invalid_and_expired_tokens_rejected(client: TestClient, db_session):
    assert client.get("/api/repos/").status_code == 401
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/repos/", headers={"Authorization": "Bearer invalid.jwt.token"}).status_code == 401

    headers, user_id = _register_and_headers(client, "expired@example.com")
    user = db_session.query(User).filter_by(id=user_id).first()
    # Create an already-expired token
    expired_token, _ = create_access_token(user, expires_minutes=-1)
    assert client.get("/api/repos/", headers={"Authorization": f"Bearer {expired_token}"}).status_code == 401
    assert client.get("/api/repos/", headers=headers).status_code == 200


def test_refresh_token_rotation_and_revocation(client: TestClient):
    _register_and_headers(client, "refresh@example.com")
    # Cookie was set on register -> refresh should succeed and rotate
    r1 = client.post("/api/auth/refresh")
    assert r1.status_code == 200
    assert "access_token" in r1.json()

    # Logout revokes refresh token
    out = client.post("/api/auth/logout")
    assert out.status_code == 200

    # Refresh after logout must fail
    r2 = client.post("/api/auth/refresh")
    assert r2.status_code == 401


def test_multi_tenant_isolation_across_repos_graphify_onboarding_and_chat(
    client: TestClient, db_session, tmp_path: Path
):
    headers_a, user_a = _register_and_headers(client, "alice@example.com")
    headers_b, user_b = _register_and_headers(client, "bob@example.com")

    repo_a = _seed_user_repo(db_session, user_a, "alice-repo", tmp_path)
    repo_b = _seed_user_repo(db_session, user_b, "bob-repo", tmp_path)

    # List repos returns only caller's own repo
    list_a = client.get("/api/repos/", headers=headers_a).json()
    assert [r["id"] for r in list_a["repositories"]] == [repo_a.id]

    # User A cannot read or delete User B's repository (returns 404 without leaking existence)
    assert client.get(f"/api/repos/{repo_b.id}", headers=headers_a).status_code == 404
    assert client.delete(f"/api/repos/{repo_b.id}", headers=headers_a).status_code == 404
    assert db_session.query(Repository).filter_by(id=repo_b.id).first() is not None

    # User A cannot access User B's Graphify endpoints
    assert client.get(f"/api/repos/{repo_b.id}/graphify", headers=headers_a).status_code == 404
    assert client.get(f"/api/repos/{repo_b.id}/graphify/status", headers=headers_a).status_code == 404
    assert client.get(f"/api/repos/{repo_b.id}/graphify/communities", headers=headers_a).status_code == 404
    assert client.get(f"/api/repos/{repo_b.id}/graphify/god-nodes", headers=headers_a).status_code == 404
    assert client.get(f"/api/repos/{repo_a.id}/graphify", headers=headers_a).status_code == 200

    # User A cannot read or modify User B's onboarding or progress
    assert client.post(f"/api/repos/{repo_b.id}/onboarding/generate", headers=headers_a, json={}).status_code == 404
    assert client.get(f"/api/repos/{repo_b.id}/onboarding/progress", headers=headers_a).status_code == 404
    assert client.post(
        f"/api/repos/{repo_b.id}/onboarding/modules/project-fundamentals/complete",
        headers=headers_a,
        json={},
    ).status_code == 404

    # Server ignores client-supplied user_id and binds progress to authenticated User A
    prog_a = client.post(
        f"/api/repos/{repo_a.id}/onboarding/modules/project-fundamentals/complete",
        headers=headers_a,
        json={"user_id": user_b},
    )
    assert prog_a.status_code == 200
    assert prog_a.json()["user_id"] == user_a

    # User A cannot access User B's chat session or send messages
    assert client.get("/api/chat/sessions/sess_bob-repo", headers=headers_a).status_code == 404
    assert client.post(
        "/api/chat/sessions/sess_bob-repo/messages",
        headers=headers_a,
        json={"content": "leak?"},
    ).status_code == 404
    assert client.get("/api/chat/sessions/sess_alice-repo", headers=headers_a).status_code == 200

    # User A cannot access User B's learning/graph endpoints
    assert client.get(f"/api/learning/{repo_b.id}/stats", headers=headers_a).status_code == 404
    assert client.get(f"/api/learning/{repo_b.id}/graph", headers=headers_a).status_code == 404


def test_demo_mode_remains_isolated(client: TestClient, db_session, tmp_path: Path, monkeypatch):
    _, user_b = _register_and_headers(client, "private@example.com")
    private_repo = _seed_user_repo(db_session, user_b, "private-repo", tmp_path)

    demo_repo = Repository(
        id=str(uuid.uuid4()),
        github_url=settings.demo_repo_url,
        github_owner=settings.demo_repo_owner,
        github_name=settings.demo_repo_name,
        status=IndexingStatus.COMPLETED,
    )
    db_session.add(demo_repo)
    db_session.commit()

    monkeypatch.setattr(settings, "demo_mode", True)

    # Unauthenticated user in demo mode can read the demo repo
    assert client.get(f"/api/repos/{demo_repo.id}").status_code == 200
    # Demo mode cannot access private user's repo
    assert client.get(f"/api/repos/{private_repo.id}").status_code == 404
    # Demo mode blocks import/delete mutations
    assert client.post("/api/repos/", json={"github_url": "https://github.com/acme/new"}).status_code == 403
    assert client.delete(f"/api/repos/{demo_repo.id}").status_code == 403


def test_production_fails_safely_without_auth_secret(monkeypatch):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(settings, "debug", False)
    monkeypatch.setattr(settings, "demo_mode", False)
    monkeypatch.setattr(settings, "auth_secret_key", None)

    with pytest.raises(RuntimeError, match="AUTH_SECRET_KEY"):
        get_signing_secret()
