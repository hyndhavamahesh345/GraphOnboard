import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from src.config import settings
from src.core.auth import create_access_token
from src.dependencies import get_db
from src.models.database import Repository, User


def _auth_headers(monkeypatch, user_id: str = "user-1", email: str = "api-test@example.com") -> dict:
    monkeypatch.setattr(settings, "demo_mode", False)
    monkeypatch.setattr(settings, "auth_secret_key", "test-secret-key-at-least-32-chars-long!!")
    token, _ = create_access_token(SimpleNamespace(id=user_id, email=email))
    return {"Authorization": f"Bearer {token}"}


def test_list_repos_empty(client, monkeypatch):
    """Test listing repositories when DB is empty."""
    headers = _auth_headers(monkeypatch)
    mock_user = SimpleNamespace(
        id="user-1",
        email="api-test@example.com",
        is_active=True,
        is_admin=False,
        github_token_encrypted=None,
    )

    mock_db = MagicMock()
    user_query = MagicMock()
    user_query.filter.return_value.first.return_value = mock_user
    repo_query = MagicMock()
    repo_query.filter.return_value.all.return_value = []
    repo_query.filter.return_value.count.return_value = 0
    repo_query.all.return_value = []
    repo_query.count.return_value = 0

    def query_side_effect(model):
        if model is User:
            return user_query
        if model is Repository:
            return repo_query
        return MagicMock()

    mock_db.query.side_effect = query_side_effect

    app_client = client
    app_client.app.dependency_overrides[get_db] = lambda: mock_db
    try:
        response = app_client.get("/api/repos", headers=headers)
        assert response.status_code == 200
        assert response.json() == {"repositories": [], "total": 0}
    finally:
        app_client.app.dependency_overrides.clear()


def test_create_repo(client, monkeypatch):
    """Test creating a new repository."""
    repo_data = {"github_url": "https://github.com/fastapi/fastapi"}
    headers = _auth_headers(monkeypatch)
    mock_user = SimpleNamespace(
        id="user-1",
        email="api-test@example.com",
        is_active=True,
        is_admin=False,
        github_token_encrypted=None,
    )

    with patch("src.api.routes.repos.IndexingService") as MockIndexingService:
        mock_db = MagicMock()
        user_query = MagicMock()
        user_query.filter.return_value.first.return_value = mock_user
        repo_query = MagicMock()
        repo_query.filter.return_value = repo_query
        repo_query.first.return_value = None

        def query_side_effect(model):
            if model is User:
                return user_query
            if model is Repository:
                return repo_query
            return MagicMock()

        mock_db.query.side_effect = query_side_effect

        def refresh_side_effect(x):
            setattr(x, "id", "new-repo-id")
            setattr(x, "created_at", datetime.datetime.now())
            setattr(x, "total_files", 0)
            setattr(x, "total_chunks", 0)
            setattr(x, "languages", [])
            setattr(x, "status", "pending")

        mock_db.refresh.side_effect = refresh_side_effect
        mock_service = MockIndexingService.return_value
        mock_service.index_repository = MagicMock()

        app_client = client
        app_client.app.dependency_overrides[get_db] = lambda: mock_db
        try:
            response = app_client.post("/api/repos", json=repo_data, headers=headers)
            assert response.status_code == 200
            data = response.json()
            assert data["github_url"] == repo_data["github_url"]
        finally:
            app_client.app.dependency_overrides.clear()


def test_repos_rejects_unauthenticated_requests(client, monkeypatch):
    monkeypatch.setattr(settings, "demo_mode", False)
    monkeypatch.setattr(settings, "auth_secret_key", "test-secret-key-at-least-32-chars-long!!")
    assert client.get("/api/repos").status_code == 401
    assert client.post("/api/repos", json={"github_url": "https://github.com/fastapi/fastapi"}).status_code == 401
