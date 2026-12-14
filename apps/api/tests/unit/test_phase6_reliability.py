"""Phase 6 reliability tests: decoupled indexing, architecture BFS, path normalization, library onboarding, and full-graph filtering."""

import json
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.config import settings
from src.dependencies import get_db
from src.main import app
from src.models.database import (
    Base,
    CodeChunk,
    CodeDependency,
    CodeFile,
    GraphifySnapshot,
    IndexingStatus,
    Repository,
)
from src.services.graph_retrieval_service import GraphRetrievalService
from src.services.graphify_service import GraphifyService, parse_graphify_output, resolve_graphify_binary
from src.services.indexing_service import IndexingService
from src.services.onboarding_service import OnboardingService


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


@pytest.mark.asyncio
async def test_indexing_decoupled_from_embedding_failure_preserves_graphify(
    db_session, tmp_path: Path, monkeypatch
):
    if not resolve_graphify_binary():
        pytest.skip("graphify CLI not installed")

    checkout = tmp_path / "sample_checkout"
    checkout.mkdir()
    (checkout / "main.py").write_text("def run():\n    return helper()\n\ndef helper():\n    return 1\n", encoding="utf-8")

    repo = Repository(
        id=str(uuid.uuid4()),
        github_url="https://github.com/acme/decoupled-test",
        github_owner="acme",
        github_name="decoupled-test",
        default_branch="main",
        status=IndexingStatus.PENDING,
    )
    db_session.add(repo)
    db_session.commit()
    db_session.refresh(repo)

    service = IndexingService(db_session)

    async def fake_clone(*args, **kwargs):
        return checkout

    async def fake_commit(*args, **kwargs):
        return "decouple01"

    async def fail_embeddings(*args, **kwargs):
        raise RuntimeError("Missing OPENAI_API_KEY")

    monkeypatch.setattr(service._repo_manager, "clone_repository", fake_clone)
    monkeypatch.setattr(service._repo_manager, "get_current_commit", fake_commit)
    monkeypatch.setattr(service, "_embed_and_store", fail_embeddings)
    monkeypatch.setattr(settings, "graphify_enabled", True)
    monkeypatch.setattr(settings, "graphify_out_dir", str(tmp_path / "graphify_out"))
    monkeypatch.setattr(settings, "graphify_code_only", True)

    await service.index_repository(repo.id)
    db_session.refresh(repo)

    assert repo.status == IndexingStatus.PARTIAL
    assert "Embeddings unavailable" in (repo.indexing_error or "")
    assert db_session.query(CodeFile).filter_by(repository_id=repo.id).count() == 1
    assert db_session.query(CodeChunk).filter_by(repository_id=repo.id).count() >= 1
    snap = db_session.query(GraphifySnapshot).filter_by(repository_id=repo.id, commit_sha="decouple01").first()
    assert snap is not None and snap.status == "completed"

    # Retry on same commit must not duplicate GraphifySnapshot
    await service.index_repository(repo.id)
    assert db_session.query(GraphifySnapshot).filter_by(repository_id=repo.id, commit_sha="decouple01").count() == 1


def test_architecture_query_god_node_fallback_returns_connected_edges(db_session, tmp_path: Path):
    repo = Repository(
        id=str(uuid.uuid4()),
        github_url="https://github.com/acme/arch-bfs",
        github_owner="acme",
        github_name="arch-bfs",
        last_commit_sha="archsha1",
        status=IndexingStatus.COMPLETED,
    )
    db_session.add(repo)
    db_session.commit()

    g_path = tmp_path / "graph.json"
    a_path = tmp_path / "analysis.json"
    g_path.write_text(
        json.dumps({
            "directed": False,
            "graph": {"schema_version": 1, "graphify_version": "0.9.130"},
            "nodes": [
                {"id": "hub_core", "label": "CoreEngine", "source_file": "src/core.py", "community": 0},
                {"id": "leaf_db", "label": "save_record()", "source_file": "src/db.py", "community": 1},
            ],
            "links": [
                {"source": "hub_core", "target": "leaf_db", "relation": "calls", "confidence": "EXTRACTED"},
            ],
        }),
        encoding="utf-8",
    )
    a_path.write_text(
        json.dumps({
            "communities": {"0": ["hub_core"], "1": ["leaf_db"]},
            "cohesion": {"0": 1.0, "1": 1.0},
            "gods": [{"id": "hub_core", "label": "CoreEngine", "degree": 1}],
        }),
        encoding="utf-8",
    )
    parsed = parse_graphify_output(g_path, a_path)
    GraphifyService(db_session).save_parsed_snapshot(repo.id, "archsha1", parsed)

    res = GraphRetrievalService(db_session).retrieve_context(
        repo_id=repo.id,
        query="Explain the architecture of this repository.",
    )
    assert res.available is True
    assert len(res.nodes) == 2
    assert len(res.edges) == 1
    assert res.extracted_edge_count == 1


@pytest.mark.asyncio
async def test_path_normalization_and_library_onboarding(db_session):
    repo = Repository(
        id=str(uuid.uuid4()),
        github_url="https://github.com/pallets/itsdangerous",
        github_owner="pallets",
        github_name="itsdangerous",
        last_commit_sha="libsha01",
        languages=["python"],
        status=IndexingStatus.COMPLETED,
    )
    db_session.add(repo)
    db_session.flush()

    # Mix Windows-style and Unix-style paths including a duplicate
    db_session.add_all([
        CodeFile(repository_id=repo.id, path="src\\itsdangerous\\__init__.py", filename="__init__.py", language="python", line_count=20),
        CodeFile(repository_id=repo.id, path="src/itsdangerous/serializer.py", filename="serializer.py", language="python", line_count=200),
        CodeFile(repository_id=repo.id, path="tests\\test_itsdangerous\\test_serializer.py", filename="test_serializer.py", language="python", line_count=80),
        CodeFile(repository_id=repo.id, path="tests/test_itsdangerous/test_serializer.py", filename="test_serializer.py", language="python", line_count=80),
    ])
    db_session.commit()

    path = await OnboardingService(db_session).generate_onboarding_path(repo.id)
    assert "src/itsdangerous/__init__.py" in path.overview.entry_points
    # Normalized & deduplicated
    mod3 = next(m for m in path.modules if m.id == "entry-points")
    assert mod3.title == "Package & Public API Entry Points"
    assert "library/package" in mod3.explanation
    mod8 = next(m for m in path.modules if m.id == "first-code-change")
    assert len(mod8.relevant_files) == len(set(mod8.relevant_files))
    assert all("\\" not in p for p in mod8.relevant_files)


def test_backend_graph_filtering_finds_nodes_beyond_first_180(db_session, tmp_path: Path):
    repo = Repository(
        id=str(uuid.uuid4()),
        github_url="https://github.com/acme/large-graph",
        github_owner="acme",
        github_name="large-graph",
        last_commit_sha="bigsha01",
        status=IndexingStatus.COMPLETED,
    )
    db_session.add(repo)
    db_session.commit()

    nodes = []
    links = []
    for i in range(220):
        comm = 7 if i == 210 else 0
        label = "needle_target_fn()" if i == 210 else f"fn_{i:03d}()"
        nodes.append({
            "id": f"n_{i:03d}",
            "label": label,
            "source_file": f"src/mod_{i:03d}.py",
            "community": comm,
        })
        if i > 0:
            links.append({"source": f"n_{i-1:03d}", "target": f"n_{i:03d}", "relation": "calls", "confidence": "EXTRACTED"})

    g_path = tmp_path / "big.json"
    g_path.write_text(
        json.dumps({
            "directed": False,
            "graph": {"schema_version": 1, "graphify_version": "0.9.130"},
            "nodes": nodes,
            "links": links,
        }),
        encoding="utf-8",
    )
    parsed = parse_graphify_output(g_path)
    GraphifyService(db_session).save_parsed_snapshot(repo.id, "bigsha01", parsed)

    app.dependency_overrides[get_db] = lambda: db_session
    try:
        with TestClient(app) as client:
            reg = client.post(
                "/api/auth/register",
                json={"email": "phase6@example.com", "password": "Password123!"},
            )
            assert reg.status_code == 200
            headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
            repo.owner_id = reg.json()["user"]["id"]
            db_session.commit()

            # Page 1 without filter returns 180 nodes
            p1 = client.get(f"/api/repos/{repo.id}/graphify?node_limit=180&node_offset=0", headers=headers)
            assert p1.status_code == 200
            assert len(p1.json()["nodes"]) == 180
            assert p1.json()["pagination"]["filtered_node_count"] == 220

            # Search across entire 220-node graph finds n_210 even though it's beyond 180
            search_res = client.get(f"/api/repos/{repo.id}/graphify?search=needle_target_fn&node_limit=180", headers=headers)
            assert search_res.status_code == 200
            assert search_res.json()["pagination"]["filtered_node_count"] == 1
            assert search_res.json()["nodes"][0]["node_id"] == "n_210"

            # Community filter across entire graph finds community 7 node
            comm_res = client.get(f"/api/repos/{repo.id}/graphify?community_id=7&node_limit=180", headers=headers)
            assert comm_res.status_code == 200
            assert comm_res.json()["pagination"]["filtered_node_count"] == 1
            assert comm_res.json()["nodes"][0]["node_id"] == "n_210"
    finally:
        app.dependency_overrides.clear()
