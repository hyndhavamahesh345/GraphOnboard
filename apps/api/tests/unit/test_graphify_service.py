"""Unit and integration tests for GraphifyService (Phase 1)."""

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
    CodeDependency,
    GraphifyEdge,
    GraphifyNode,
    GraphifySnapshot,
    IndexingStatus,
    Repository,
)
from src.services.graphify_service import (
    GraphifyError,
    GraphifyService,
    parse_graphify_output,
    resolve_graphify_binary,
)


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
def api_client(db_session):
    def override_get_db():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        reg = client.post("/api/auth/register", json={"email": "graphify@example.com", "password": "Password123!"})
        assert reg.status_code == 200
        client.headers.update({"Authorization": f"Bearer {reg.json()['access_token']}"})
        client.test_user_id = reg.json()["user"]["id"]  # type: ignore[attr-defined]
        yield client
    app.dependency_overrides.clear()


def _create_repo(db_session, commit_sha: str = "abc1234", local_path: str = "/tmp/repo") -> Repository:
    repo = Repository(
        id=str(uuid.uuid4()),
        github_url=f"https://github.com/acme/{uuid.uuid4().hex[:8]}",
        github_owner="acme",
        github_name="sample-repo",
        default_branch="main",
        local_path=local_path,
        last_commit_sha=commit_sha,
        status=IndexingStatus.COMPLETED,
    )
    db_session.add(repo)
    db_session.commit()
    db_session.refresh(repo)
    return repo


def test_parse_graphify_output_preserves_extracted_inferred_communities_and_gods(tmp_path: Path):
    graph_json = {
        "directed": False,
        "multigraph": False,
        "graph": {"schema_version": 1, "graphify_version": "0.9.130"},
        "built_at_commit": "deadbeef",
        "nodes": [
            {
                "id": "mod_auth",
                "label": "authenticate()",
                "norm_label": "authenticate()",
                "file_type": "code",
                "source_file": "src/auth.py",
                "source_location": "L10",
                "community": 0,
                "_callable": True,
                "_origin": "ast",
            },
            {
                "id": "mod_db",
                "label": "get_user()",
                "norm_label": "get_user()",
                "file_type": "code",
                "source_file": "src/db.py",
                "source_location": "L25",
                "community": 1,
                "_callable": True,
                "_origin": "ast",
            },
            {
                "id": "doc_arch",
                "label": "Auth Flow",
                "file_type": "document",
                "source_file": "README.md",
                "community": 0,
                "_origin": "semantic",
            },
        ],
        "links": [
            {
                "source": "mod_auth",
                "target": "mod_db",
                "relation": "calls",
                "confidence": "EXTRACTED",
                "confidence_score": 1.0,
                "weight": 1.0,
                "context": "call",
                "source_file": "src/auth.py",
                "source_location": "L15",
                "_origin": "ast",
            },
            {
                "source": "doc_arch",
                "target": "mod_auth",
                "relation": "documents",
                "confidence": "INFERRED",
                "confidence_score": 0.78,
                "weight": 0.8,
                "source_file": "README.md",
                "_origin": "semantic",
            },
        ],
    }
    analysis_json = {
        "communities": {"0": ["mod_auth", "doc_arch"], "1": ["mod_db"]},
        "cohesion": {"0": 0.85, "1": 1.0},
        "gods": [{"id": "mod_auth", "label": "authenticate()", "degree": 2}],
        "surprises": [{"source": "authenticate()", "target": "get_user()", "confidence": "EXTRACTED"}],
    }

    graph_path = tmp_path / "graph.json"
    analysis_path = tmp_path / ".graphify_analysis.json"
    graph_path.write_text(json.dumps(graph_json), encoding="utf-8")
    analysis_path.write_text(json.dumps(analysis_json), encoding="utf-8")

    parsed = parse_graphify_output(graph_path, analysis_path)

    assert parsed.graphify_version == "0.9.130"
    assert parsed.schema_version == 1
    assert len(parsed.nodes) == 3
    assert len(parsed.edges) == 2
    assert parsed.extracted_edge_count == 1
    assert parsed.inferred_edge_count == 1
    assert [e["confidence"] for e in parsed.edges] == ["EXTRACTED", "INFERRED"]
    assert parsed.communities["0"]["cohesion"] == 0.85
    assert parsed.communities["0"]["node_count"] == 2
    assert len(parsed.god_nodes) == 1
    assert parsed.god_nodes[0]["id"] == "mod_auth"

    auth_node = next(n for n in parsed.nodes if n["node_id"] == "mod_auth")
    assert auth_node["is_god_node"] is True
    assert auth_node["degree"] == 2
    assert auth_node["is_callable"] is True


def test_parse_graphify_output_rejects_invalid_json(tmp_path: Path):
    bad_path = tmp_path / "graph.json"
    bad_path.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(GraphifyError):
        parse_graphify_output(bad_path)


def test_save_parsed_snapshot_keyed_by_repo_and_commit_without_touching_code_dependencies(
    db_session, tmp_path: Path
):
    repo = _create_repo(db_session, commit_sha="1111111")
    # Existing CodeDependency row must remain untouched
    dep = CodeDependency(
        repository_id=repo.id,
        source_path="a.py",
        target_path="b.py",
        relation="imports",
        weight=1,
        confidence=0.92,
    )
    db_session.add(dep)
    db_session.commit()

    graph_path = tmp_path / "graph.json"
    graph_path.write_text(
        json.dumps({
            "directed": False,
            "graph": {"schema_version": 1, "graphify_version": "0.9.130"},
            "nodes": [{"id": "n1", "label": "fn()", "community": 0, "source_file": "a.py"}],
            "links": [{"source": "n1", "target": "n1", "relation": "calls", "confidence": "EXTRACTED"}],
        }),
        encoding="utf-8",
    )
    parsed = parse_graphify_output(graph_path)
    service = GraphifyService(db_session)

    snap1 = service.save_parsed_snapshot(repo.id, "1111111", parsed)
    snap2 = service.save_parsed_snapshot(repo.id, "2222222", parsed)

    assert snap1.id != snap2.id
    assert db_session.query(GraphifySnapshot).filter_by(repository_id=repo.id).count() == 2
    assert db_session.query(GraphifyNode).filter_by(repository_id=repo.id).count() == 2
    assert db_session.query(GraphifyEdge).filter_by(repository_id=repo.id).count() == 2
    # Re-saving same commit replaces only that commit's snapshot
    snap1_updated = service.save_parsed_snapshot(repo.id, "1111111", parsed)
    assert snap1_updated.id != snap1.id
    assert db_session.query(GraphifySnapshot).filter_by(repository_id=repo.id).count() == 2
    # Existing dependency graph untouched
    assert db_session.query(CodeDependency).filter_by(repository_id=repo.id).count() == 1


@pytest.mark.asyncio
async def test_graphify_real_cli_extraction_on_cli_package(db_session, tmp_path: Path, monkeypatch):
    if not resolve_graphify_binary():
        pytest.skip("graphify CLI not installed in environment")

    cli_repo_dir = Path(__file__).resolve().parents[4] / "cli"
    if not cli_repo_dir.is_dir():
        pytest.skip("cli directory not found")

    monkeypatch.setattr(settings, "graphify_enabled", True)
    monkeypatch.setattr(settings, "graphify_out_dir", str(tmp_path / "graphify_store"))
    monkeypatch.setattr(settings, "graphify_code_only", True)

    repo = _create_repo(db_session, commit_sha="testsha01", local_path=str(cli_repo_dir))
    service = GraphifyService(db_session)
    snapshot = await service.index_repository(repo)

    assert snapshot is not None
    assert snapshot.status == "completed"
    assert snapshot.node_count > 0
    assert snapshot.edge_count > 0
    assert snapshot.extracted_edge_count > 0
    assert snapshot.community_count > 0
    assert snapshot.god_node_count > 0
    assert Path(snapshot.graph_json_path).is_file()

    # Verify cascade delete cleans up Graphify rows
    db_session.delete(repo)
    db_session.commit()
    assert db_session.query(GraphifySnapshot).count() == 0
    assert db_session.query(GraphifyNode).count() == 0
    assert db_session.query(GraphifyEdge).count() == 0


@pytest.mark.asyncio
async def test_repeated_indexing_skips_duplicate_commit(db_session, tmp_path: Path, monkeypatch):
    if not resolve_graphify_binary():
        pytest.skip("graphify CLI not installed in environment")

    cli_repo_dir = Path(__file__).resolve().parents[4] / "cli"
    if not cli_repo_dir.is_dir():
        pytest.skip("cli directory not found")

    monkeypatch.setattr(settings, "graphify_enabled", True)
    monkeypatch.setattr(settings, "graphify_out_dir", str(tmp_path / "graphify_store"))
    monkeypatch.setattr(settings, "graphify_code_only", True)

    repo = _create_repo(db_session, commit_sha="dedupsha1", local_path=str(cli_repo_dir))
    service = GraphifyService(db_session)

    first = await service.index_repository(repo)
    assert first is not None and first.status == "completed"

    # Second run on the same commit must not invoke run_extraction again
    async def fail_if_called(*args, **kwargs):
        raise AssertionError("run_extraction should not be called for already-indexed commit")

    monkeypatch.setattr(service, "run_extraction", fail_if_called)
    second = await service.index_repository(repo)
    assert second is not None
    assert second.id == first.id


@pytest.mark.asyncio
async def test_failed_graphify_execution_records_failed_snapshot(db_session, tmp_path: Path, monkeypatch):
    repo_dir = tmp_path / "empty_repo"
    repo_dir.mkdir()
    monkeypatch.setattr(settings, "graphify_enabled", True)
    monkeypatch.setattr(settings, "graphify_out_dir", str(tmp_path / "graphify_store"))

    repo = _create_repo(db_session, commit_sha="failsha01", local_path=str(repo_dir))
    service = GraphifyService(db_session)

    async def boom(*args, **kwargs):
        raise GraphifyError("simulated CLI failure")

    monkeypatch.setattr(service, "run_extraction", boom)
    snapshot = await service.index_repository(repo)

    assert snapshot is not None
    assert snapshot.status == "failed"
    assert "simulated CLI failure" in (snapshot.error_message or "")


def test_graphify_api_endpoints_and_failure_status(api_client, db_session, tmp_path: Path):
    repo = _create_repo(db_session, commit_sha="apisha01")
    repo.owner_id = api_client.test_user_id
    db_session.commit()
    graph_path = tmp_path / "graph.json"
    analysis_path = tmp_path / ".graphify_analysis.json"
    graph_path.write_text(
        json.dumps({
            "directed": False,
            "graph": {"schema_version": 1, "graphify_version": "0.9.130"},
            "nodes": [
                {
                    "id": "n_auth",
                    "label": "auth()",
                    "file_type": "code",
                    "source_file": "auth.py",
                    "source_location": "L1",
                    "community": 0,
                    "_callable": True,
                    "_origin": "ast",
                },
                {
                    "id": "n_db",
                    "label": "query()",
                    "file_type": "code",
                    "source_file": "db.py",
                    "source_location": "L5",
                    "community": 1,
                    "_callable": True,
                    "_origin": "ast",
                },
            ],
            "links": [
                {
                    "source": "n_auth",
                    "target": "n_db",
                    "relation": "calls",
                    "confidence": "EXTRACTED",
                    "confidence_score": 1.0,
                },
                {
                    "source": "n_db",
                    "target": "n_auth",
                    "relation": "conceptually_related_to",
                    "confidence": "INFERRED",
                    "confidence_score": 0.75,
                },
            ],
        }),
        encoding="utf-8",
    )
    analysis_path.write_text(
        json.dumps({
            "communities": {"0": ["n_auth"], "1": ["n_db"]},
            "cohesion": {"0": 1.0, "1": 0.9},
            "gods": [{"id": "n_auth", "label": "auth()", "degree": 2}],
            "surprises": [],
        }),
        encoding="utf-8",
    )
    parsed = parse_graphify_output(graph_path, analysis_path)
    GraphifyService(db_session).save_parsed_snapshot(repo.id, "apisha01", parsed)

    # 1. Status endpoint
    status_res = api_client.get(f"/api/repos/{repo.id}/graphify/status")
    assert status_res.status_code == 200
    status_data = status_res.json()
    assert status_data["has_snapshot"] is True
    assert status_data["latest"]["commit_sha"] == "apisha01"
    assert status_data["latest"]["extracted_edge_count"] == 1
    assert status_data["latest"]["inferred_edge_count"] == 1

    # 2. Full graph + confidence filtering
    graph_res = api_client.get(f"/api/repos/{repo.id}/graphify")
    assert graph_res.status_code == 200
    graph_data = graph_res.json()
    assert len(graph_data["nodes"]) == 2
    assert len(graph_data["edges"]) == 2

    inferred_res = api_client.get(f"/api/repos/{repo.id}/graphify?confidence=INFERRED")
    assert inferred_res.status_code == 200
    assert len(inferred_res.json()["edges"]) == 1
    assert inferred_res.json()["edges"][0]["confidence"] == "INFERRED"

    # 3. Communities endpoint
    comm_res = api_client.get(f"/api/repos/{repo.id}/graphify/communities")
    assert comm_res.status_code == 200
    assert comm_res.json()["total"] == 2

    # 4. God-nodes endpoint
    god_res = api_client.get(f"/api/repos/{repo.id}/graphify/god-nodes")
    assert god_res.status_code == 200
    god_data = god_res.json()
    assert god_data["total"] == 1
    assert god_data["god_nodes"][0]["id"] == "n_auth"
    assert god_data["god_nodes"][0]["source_file"] == "auth.py"

    # 5. Failed snapshot status behavior
    failed_repo = _create_repo(db_session, commit_sha="badsha01")
    failed_repo.owner_id = api_client.test_user_id
    db_session.commit()
    GraphifyService(db_session)._record_failed_snapshot(failed_repo.id, "badsha01", None, "CLI error")
    failed_status = api_client.get(f"/api/repos/{failed_repo.id}/graphify/status")
    assert failed_status.status_code == 200
    assert failed_status.json()["latest"]["status"] == "failed"
    assert api_client.get(f"/api/repos/{failed_repo.id}/graphify").status_code == 409
