from types import SimpleNamespace
from unittest.mock import MagicMock

from src.config import settings
from src.core.auth import create_access_token
from src.dependencies import get_db, get_gamification_service
from src.models.database import Repository, User
from src.services.gamification import LevelInfo, StreakInfo, UserStats, XPGain


class DummyGamificationService:
    def __init__(self):
        self.record_calls = []

    def record_challenge_complete(self, repo_id: str, used_hint: bool) -> XPGain:
        self.record_calls.append((repo_id, used_hint))
        if used_hint:
            return XPGain(amount=75, reason="challenge_complete")
        return XPGain(amount=150, reason="challenge_perfect")

    def get_user_stats(self, repo_id: str) -> UserStats:
        return UserStats(
            total_xp=225,
            level=LevelInfo(
                level=2,
                title="Explorer",
                icon="🔍",
                current_xp=225,
                xp_for_next_level=500,
                xp_progress=0.1,
            ),
            streak=StreakInfo(current=2, longest=3, active_today=True),
            lessons_completed=1,
            quizzes_passed=1,
            challenges_completed=2,
            perfect_quizzes=0,
        )


def _auth_setup(monkeypatch, owner_id: str = "user-1", req_user_id: str = "user-1"):
    monkeypatch.setattr(settings, "demo_mode", False)
    monkeypatch.setattr(settings, "auth_secret_key", "test-secret-key-at-least-32-chars-long!!")
    token, _ = create_access_token(SimpleNamespace(id=req_user_id, email=f"{req_user_id}@example.com"))
    headers = {"Authorization": f"Bearer {token}"}

    mock_db = MagicMock()
    user_obj = SimpleNamespace(id=req_user_id, email=f"{req_user_id}@example.com", is_active=True, is_admin=False)
    repo_obj = SimpleNamespace(id="repo-1", owner_id=owner_id) if req_user_id == owner_id else None

    user_q = MagicMock()
    user_q.filter.return_value.first.return_value = user_obj
    repo_q = MagicMock()
    repo_q.filter.return_value.first.return_value = repo_obj

    def query_side_effect(model):
        if model is User:
            return user_q
        if model is Repository:
            return repo_q
        return MagicMock()

    mock_db.query.side_effect = query_side_effect
    return mock_db, headers


def test_validate_bug_hunt_returns_backend_scoring_payload(client, monkeypatch):
    dummy_service = DummyGamificationService()
    mock_db, headers = _auth_setup(monkeypatch)

    app = client.app
    app.dependency_overrides[get_db] = lambda: mock_db
    app.dependency_overrides[get_gamification_service] = lambda: dummy_service

    payload = {
        "challenge": {
            "data": {
                "bug_line": 4,
                "bug_description": "Null check missing",
            }
        },
        "selected_line": 4,
        "used_hint": True,
    }

    try:
        response = client.post("/api/learning/repo-1/challenges/validate/bug_hunt", json=payload, headers=headers)

        assert response.status_code == 200
        data = response.json()
        assert data["correct"] is True
        assert data["xp_earned"] == 75
        assert data["xp_gained"]["amount"] == 75
        assert data["stats"]["total_xp"] == 225
        assert dummy_service.record_calls == [("repo-1", True)]
    finally:
        app.dependency_overrides.clear()


def test_validate_code_trace_incorrect_does_not_award_xp(client, monkeypatch):
    dummy_service = DummyGamificationService()
    mock_db, headers = _auth_setup(monkeypatch)

    app = client.app
    app.dependency_overrides[get_db] = lambda: mock_db
    app.dependency_overrides[get_gamification_service] = lambda: dummy_service

    payload = {
        "challenge": {
            "data": {
                "correct_index": 1,
                "options": ["A", "B", "C", "D"],
                "explanation": "B is correct",
            }
        },
        "selected_index": 0,
        "used_hint": False,
    }

    try:
        response = client.post("/api/learning/repo-2/challenges/validate/code_trace", json=payload, headers=headers)

        assert response.status_code == 200
        data = response.json()
        assert data["correct"] is False
        assert data["xp_earned"] == 0
        assert "xp_gained" not in data
        assert "stats" not in data
        assert dummy_service.record_calls == []
    finally:
        app.dependency_overrides.clear()


def test_challenges_reject_unauthenticated_and_cross_user_requests(client, monkeypatch):
    dummy_service = DummyGamificationService()
    mock_db, other_headers = _auth_setup(monkeypatch, owner_id="user-1", req_user_id="user-2")

    app = client.app
    app.dependency_overrides[get_db] = lambda: mock_db
    app.dependency_overrides[get_gamification_service] = lambda: dummy_service
    payload = {"challenge": {"data": {"bug_line": 1}}, "selected_line": 1, "used_hint": False}

    try:
        assert client.post("/api/learning/repo-1/challenges/validate/bug_hunt", json=payload).status_code == 401
        assert client.post("/api/learning/repo-1/challenges/validate/bug_hunt", json=payload, headers=other_headers).status_code == 404
    finally:
        app.dependency_overrides.clear()
