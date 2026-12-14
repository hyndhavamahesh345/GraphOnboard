"""Phase 3 tests: Graphify-powered AI Codebase Onboarding Assistant."""

import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.api.routes.onboarding import get_onboarding_service
from src.config import settings
from src.dependencies import get_db
from src.main import app
from src.models.database import (
    Base,
    CodeChunk,
    CodeDependency,
    CodeFile,
    IndexingStatus,
    Repository,
)
from src.services.graphify_service import GraphifyService, resolve_graphify_binary
from src.services.onboarding_service import OnboardingService


@dataclass
class FakeSearchResult:
    id: str
    score: float
    content: str
    metadata: Dict[str, Any]


class FakeEmbeddingService:
    async def embed_query(self, query: str) -> List[float]:
        return [0.1, 0.2, 0.3]


class FakeVectorStore:
    def __init__(self, results: List[FakeSearchResult]):
        self._results = results
        self._embedding_service = FakeEmbeddingService()

    async def hybrid_search(self, **kwargs) -> List[FakeSearchResult]:
        return self._results


class FakeLLM:
    async def generate(self, messages: List[Dict[str, str]], **kwargs) -> str:
        return "The CLI entrypoint `cli()` in `codebaseqa/cli.py:L39-L45` dispatches subcommands via Click."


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


def _seed_cli_repo(db_session, commit_sha: str = "cli_sha_1") -> Repository:
    cli_dir = Path(__file__).resolve().parents[4] / "cli"
    repo = Repository(
        id=str(uuid.uuid4()),
        github_url=f"https://github.com/acme/cli-{uuid.uuid4().hex[:6]}",
        github_owner="acme",
        github_name="codebaseqa-cli",
        default_branch="main",
        local_path=str(cli_dir),
        last_commit_sha=commit_sha,
        languages=["python"],
        status=IndexingStatus.COMPLETED,
    )
    db_session.add(repo)
    db_session.flush()

    f_cli = CodeFile(
        repository_id=repo.id,
        path="codebaseqa/cli.py",
        filename="cli.py",
        extension=".py",
        language="python",
        line_count=345,
    )
    f_readme = CodeFile(
        repository_id=repo.id,
        path="README.md",
        filename="README.md",
        extension=".md",
        language="markdown",
        line_count=40,
    )
    f_test = CodeFile(
        repository_id=repo.id,
        path="tests/test_cli.py",
        filename="test_cli.py",
        extension=".py",
        language="python",
        line_count=50,
    )
    db_session.add_all([f_cli, f_readme, f_test])
    db_session.flush()

    db_session.add_all([
        CodeChunk(
            repository_id=repo.id,
            file_id=f_readme.id,
            chunk_type="raw_file",
            chunk_name="README.md",
            content="CodebaseQA CLI lets developers index and ask questions about GitHub repos from the terminal.",
            content_hash="h1",
            start_line=1,
            end_line=10,
        ),
        CodeChunk(
            repository_id=repo.id,
            file_id=f_cli.id,
            chunk_type="function",
            chunk_name="get_client",
            content="def get_client() -> httpx.Client:\n    return httpx.Client(base_url=API_URL)",
            content_hash="h2",
            start_line=24,
            end_line=27,
        ),
    ])
    db_session.commit()
    db_session.refresh(repo)
    return repo


@pytest.mark.asyncio
async def test_onboarding_generation_with_real_graphify_on_cli_repo(db_session, tmp_path: Path, monkeypatch):
    if not resolve_graphify_binary():
        pytest.skip("graphify CLI not installed")

    monkeypatch.setattr(settings, "graphify_enabled", True)
    monkeypatch.setattr(settings, "graphify_out_dir", str(tmp_path / "graphify_store"))
    monkeypatch.setattr(settings, "graphify_code_only", True)

    repo = _seed_cli_repo(db_session, commit_sha="realsha1")
    snap = await GraphifyService(db_session).index_repository(repo)
    assert snap is not None and snap.status == "completed"

    service = OnboardingService(db_session)
    path = await service.generate_onboarding_path(repo.id)

    assert path.graph_backed is True
    assert path.commit_sha == "realsha1"
    assert len(path.modules) == 8
    assert [m.order for m in path.modules] == list(range(1, 9))
    assert "codebaseqa/cli.py" in path.overview.entry_points
    assert len(path.overview.architectural_components) > 0
    assert len(path.overview.evidence) > 0

    lesson = await service.get_lesson(repo.id, "entry-points")
    assert lesson.module_id == "entry-points"
    assert len(lesson.code_references) >= 1
    assert "codebaseqa/cli.py" in lesson.content_markdown

    quiz = await service.get_or_generate_quiz(repo.id, "entry-points", include_answers=True)
    assert len(quiz.questions) >= 2
    assert quiz.modification_challenge is not None

    # Submit all correct answers
    correct_answers = [q.correct_option_index for q in quiz.questions]
    submission = await service.submit_quiz(repo.id, "entry-points", correct_answers, user_id="dev1")
    assert submission.score == 1.0
    assert submission.correct_count == len(quiz.questions)

    progress = service.complete_module(repo.id, "entry-points", user_id="dev1")
    assert "entry-points" in progress.completed_modules
    assert progress.quiz_scores["entry-points"]["score"] == 1.0

    progress2 = service.complete_challenge(repo.id, "entry-points_change", user_id="dev1")
    assert "entry-points_change" in progress2.completed_challenges


@pytest.mark.asyncio
async def test_commit_sha_isolation_and_empty_graph_fallback(db_session):
    repo = _seed_cli_repo(db_session, commit_sha="sha_old")
    db_session.add(CodeDependency(
        repository_id=repo.id,
        source_path="codebaseqa/cli.py",
        target_path="tests/test_cli.py",
        relation="imports",
        weight=1,
        confidence=0.9,
    ))
    db_session.commit()

    service = OnboardingService(db_session)
    # Empty Graphify snapshot -> still builds 8 modules using CodeFile + CodeDependency
    path_old = await service.generate_onboarding_path(repo.id, commit_sha="sha_old")
    assert path_old.graph_backed is False
    assert len(path_old.modules) == 8

    # Advance commit SHA and generate separate path without mixing progress
    path_new = await service.generate_onboarding_path(repo.id, commit_sha="sha_new")
    assert path_new.id != path_old.id
    assert path_new.commit_sha == "sha_new"

    service.complete_module(repo.id, "project-fundamentals", commit_sha="sha_old", user_id="u1")
    prog_old = service.get_progress(repo.id, commit_sha="sha_old", user_id="u1")
    prog_new = service.get_progress(repo.id, commit_sha="sha_new", user_id="u1")
    assert "project-fundamentals" in prog_old.completed_modules
    assert prog_new.completed_modules == []


@pytest.mark.asyncio
async def test_interactive_ask_and_graph_failure_fallback(db_session, monkeypatch):
    monkeypatch.setattr(settings, "chat_content_rerank_enabled", False)
    monkeypatch.setattr(settings, "chat_intent_llm_tiebreak_enabled", False)

    repo = _seed_cli_repo(db_session, commit_sha="asksha1")
    vector_store = FakeVectorStore([
        FakeSearchResult(
            id="c1",
            score=0.95,
            content="def cli(): pass",
            metadata={
                "file_path": "codebaseqa/cli.py",
                "start_line": 39,
                "end_line": 45,
                "chunk_type": "function",
                "chunk_name": "cli",
            },
        )
    ])
    service = OnboardingService(db_session, llm=FakeLLM(), vector_store=vector_store)

    # Simulate GraphRetrievalService failure -> ask_question & get_lesson must still succeed
    def broken_graph(*args, **kwargs):
        raise RuntimeError("Graph failure")

    monkeypatch.setattr(service._graph_retriever, "retrieve_context", broken_graph)

    ans = await service.ask_question(repo.id, "Why does codebaseqa/cli.py exist?", module_id="entry-points")
    assert "codebaseqa/cli.py" in ans.answer
    assert len(ans.sources) == 1

    lesson = await service.get_lesson(repo.id, "entry-points")
    assert lesson.module_id == "entry-points"


def test_onboarding_api_endpoints(db_session):
    repo = _seed_cli_repo(db_session, commit_sha="apisha1")
    service = OnboardingService(db_session)

    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_onboarding_service] = lambda: service
    try:
        with TestClient(app) as client:
            reg = client.post("/api/auth/register", json={"email": "onboard@example.com", "password": "Password123!"})
            assert reg.status_code == 200
            headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
            repo.owner_id = reg.json()["user"]["id"]
            db_session.commit()

            gen_res = client.post(f"/api/repos/{repo.id}/onboarding/generate", headers=headers, json={})
            assert gen_res.status_code == 200
            assert len(gen_res.json()["modules"]) == 8

            ov_res = client.get(f"/api/repos/{repo.id}/onboarding/overview", headers=headers)
            assert ov_res.status_code == 200
            assert "codebaseqa/cli.py" in ov_res.json()["entry_points"]

            mods_res = client.get(f"/api/repos/{repo.id}/onboarding/modules", headers=headers)
            assert mods_res.status_code == 200
            assert len(mods_res.json()) == 8

            lesson_res = client.get(f"/api/repos/{repo.id}/onboarding/modules/project-fundamentals", headers=headers)
            assert lesson_res.status_code == 200
            assert lesson_res.json()["module_id"] == "project-fundamentals"

            quiz_res = client.get(f"/api/repos/{repo.id}/onboarding/modules/project-fundamentals/quiz", headers=headers)
            assert quiz_res.status_code == 200
            assert len(quiz_res.json()["questions"]) >= 2
            # Answers must be hidden on GET quiz
            assert quiz_res.json()["questions"][0]["correct_option_index"] is None

            submit_res = client.post(
                f"/api/repos/{repo.id}/onboarding/modules/project-fundamentals/quiz/submit",
                headers=headers,
                json={"answers": [0, 1]},
            )
            assert submit_res.status_code == 200
            assert submit_res.json()["score"] == 1.0

            comp_res = client.post(
                f"/api/repos/{repo.id}/onboarding/modules/project-fundamentals/complete",
                headers=headers,
                json={},
            )
            assert comp_res.status_code == 200
            assert "project-fundamentals" in comp_res.json()["completed_modules"]

            prog_res = client.get(f"/api/repos/{repo.id}/onboarding/progress", headers=headers)
            assert prog_res.status_code == 200
            assert "project-fundamentals" in prog_res.json()["completed_modules"]
    finally:
        app.dependency_overrides.clear()
