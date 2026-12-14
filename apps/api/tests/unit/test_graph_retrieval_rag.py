"""Phase 2 tests: GraphRetrievalService and Graph-Aware RAGPipeline."""

import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.config import settings
from src.core.rag.pipeline import RAGPipeline, RetrievedChunk
from src.models.database import Base, IndexingStatus, Repository
from src.services.graph_retrieval_service import GraphRetrievalService
from src.services.graphify_service import GraphifyService, parse_graphify_output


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
    def __init__(self, reply: str = "Authenticated via `login()` in `src/auth.py:L10-L25`."):
        self.reply = reply
        self.last_messages: List[Dict[str, str]] = []

    async def generate(self, messages: List[Dict[str, str]], **kwargs) -> str:
        self.last_messages = messages
        return self.reply

    async def generate_stream(self, messages: List[Dict[str, str]], **kwargs):
        self.last_messages = messages
        yield self.reply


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


def _seed_repo_with_graph(
    db_session,
    tmp_path: Path,
    commit_sha: str = "sha_v1",
    repo_name: str = "payments-app",
    extra_nodes: int = 0,
) -> Repository:
    repo = Repository(
        id=str(uuid.uuid4()),
        github_url=f"https://github.com/acme/{repo_name}-{uuid.uuid4().hex[:6]}",
        github_owner="acme",
        github_name=repo_name,
        default_branch="main",
        last_commit_sha=commit_sha,
        status=IndexingStatus.COMPLETED,
    )
    db_session.add(repo)
    db_session.commit()
    db_session.refresh(repo)

    nodes = [
        {
            "id": "n_login",
            "label": "login()",
            "norm_label": "login()",
            "file_type": "code",
            "source_file": "src/auth.py",
            "source_location": "L10",
            "community": 0,
            "_callable": True,
            "_origin": "ast",
        },
        {
            "id": "n_verify_token",
            "label": "verify_token()",
            "norm_label": "verify_token()",
            "file_type": "code",
            "source_file": "src/jwt_utils.py",
            "source_location": "L5",
            "community": 0,
            "_callable": True,
            "_origin": "ast",
        },
        {
            "id": "n_charge",
            "label": "charge_card()",
            "norm_label": "charge_card()",
            "file_type": "code",
            "source_file": "src/payments.py",
            "source_location": "L40",
            "community": 1,
            "_callable": True,
            "_origin": "ast",
        },
        {
            "id": "n_audit_log",
            "label": "write_audit()",
            "norm_label": "write_audit()",
            "file_type": "code",
            "source_file": "src/audit.py",
            "source_location": "L12",
            "community": 2,
            "_callable": True,
            "_origin": "ast",
        },
    ]
    links = [
        {
            "source": "n_login",
            "target": "n_verify_token",
            "relation": "calls",
            "confidence": "EXTRACTED",
            "confidence_score": 1.0,
            "source_file": "src/auth.py",
            "source_location": "L14",
            "_origin": "ast",
        },
        {
            "source": "n_verify_token",
            "target": "n_audit_log",
            "relation": "calls",
            "confidence": "EXTRACTED",
            "confidence_score": 1.0,
            "source_file": "src/jwt_utils.py",
            "source_location": "L18",
            "_origin": "ast",
        },
        {
            "source": "n_charge",
            "target": "n_login",
            "relation": "semantically_depends_on",
            "confidence": "INFERRED",
            "confidence_score": 0.72,
            "source_file": "src/payments.py",
            "_origin": "semantic",
        },
    ]
    for i in range(extra_nodes):
        nid = f"n_extra_{i}"
        nodes.append({
            "id": nid,
            "label": f"helper_{i}()",
            "file_type": "code",
            "source_file": f"src/helpers/h_{i}.py",
            "source_location": "L1",
            "community": 3,
            "_callable": True,
            "_origin": "ast",
        })
        links.append({
            "source": "n_login",
            "target": nid,
            "relation": "calls",
            "confidence": "EXTRACTED",
            "confidence_score": 0.9,
            "source_file": "src/auth.py",
        })

    g_path = tmp_path / f"graph_{commit_sha}.json"
    a_path = tmp_path / f"analysis_{commit_sha}.json"
    g_path.write_text(
        json.dumps({
            "directed": False,
            "graph": {"schema_version": 1, "graphify_version": "0.9.130"},
            "nodes": nodes,
            "links": links,
        }),
        encoding="utf-8",
    )
    a_path.write_text(
        json.dumps({
            "communities": {
                "0": ["n_login", "n_verify_token"],
                "1": ["n_charge"],
                "2": ["n_audit_log"],
            },
            "cohesion": {"0": 0.9, "1": 1.0, "2": 1.0},
            "gods": [{"id": "n_login", "label": "login()", "degree": 3 + extra_nodes}],
            "surprises": [],
        }),
        encoding="utf-8",
    )
    parsed = parse_graphify_output(g_path, a_path)
    GraphifyService(db_session).save_parsed_snapshot(repo.id, commit_sha, parsed)
    return repo


def test_graph_retrieval_nodes_traversal_communities_gods_and_confidence(db_session, tmp_path: Path):
    repo = _seed_repo_with_graph(db_session, tmp_path)
    retriever = GraphRetrievalService(db_session)

    chunks = [
        RetrievedChunk(
            id="c1",
            content="def login(user): return verify_token(user)",
            file_path="src/auth.py",
            start_line=10,
            end_line=20,
            chunk_type="function",
            chunk_name="login",
            score=0.92,
        )
    ]

    result = retriever.retrieve_context(
        repo_id=repo.id,
        query="How does authentication work and what calls verify_token?",
        retrieved_chunks=chunks,
        max_hops=2,
    )

    assert result.available is True
    assert result.commit_sha == "sha_v1"
    node_ids = {n["node_id"] for n in result.nodes}
    assert "n_login" in node_ids
    assert "n_verify_token" in node_ids
    # 2-hop neighbor reached via n_login -> n_verify_token -> n_audit_log
    assert "n_audit_log" in node_ids
    assert result.extracted_edge_count >= 2
    assert result.inferred_edge_count >= 1
    assert any(c["community_id"] == "0" for c in result.communities)
    assert any(g["id"] == "n_login" for g in result.god_nodes)
    assert "Verified Static Relationships (EXTRACTED)" in result.formatted_context
    assert "Inferred / Semantic Relationships (INFERRED or AMBIGUOUS" in result.formatted_context


def test_graph_retrieval_repository_and_commit_isolation(db_session, tmp_path: Path):
    repo_a = _seed_repo_with_graph(db_session, tmp_path, commit_sha="sha_a1", repo_name="repo-a")
    repo_b = _seed_repo_with_graph(db_session, tmp_path, commit_sha="sha_b1", repo_name="repo-b")

    # Add a second commit snapshot on repo_a with a distinct symbol
    g2 = tmp_path / "g2.json"
    g2.write_text(
        json.dumps({
            "directed": False,
            "graph": {"schema_version": 1, "graphify_version": "0.9.130"},
            "nodes": [{"id": "n_v2_only", "label": "v2_handler()", "source_file": "src/v2.py", "community": 0}],
            "links": [],
        }),
        encoding="utf-8",
    )
    parsed_v2 = parse_graphify_output(g2)
    GraphifyService(db_session).save_parsed_snapshot(repo_a.id, "sha_a2", parsed_v2)

    retriever = GraphRetrievalService(db_session)

    # Querying repo_a pinned to sha_a1 must NOT return sha_a2 nodes
    res_a1 = retriever.retrieve_context(repo_id=repo_a.id, query="v2_handler", commit_sha="sha_a1")
    assert res_a1.commit_sha == "sha_a1"
    assert all(n["node_id"] != "n_v2_only" for n in res_a1.nodes)

    # Querying repo_a pinned to sha_a2 must return n_v2_only and NOT sha_a1 nodes
    res_a2 = retriever.retrieve_context(repo_id=repo_a.id, query="v2_handler", commit_sha="sha_a2")
    assert res_a2.commit_sha == "sha_a2"
    assert [n["node_id"] for n in res_a2.nodes] == ["n_v2_only"]

    # Querying repo_b must never return repo_a's sha_a2 snapshot
    res_b = retriever.retrieve_context(repo_id=repo_b.id, query="v2_handler")
    assert res_b.commit_sha == "sha_b1"
    assert all(n["node_id"] != "n_v2_only" for n in res_b.nodes)


def test_graph_retrieval_context_size_limits(db_session, tmp_path: Path):
    repo = _seed_repo_with_graph(db_session, tmp_path, extra_nodes=35)
    retriever = GraphRetrievalService(db_session)

    res = retriever.retrieve_context(
        repo_id=repo.id,
        query="login",
        max_nodes=8,
        max_edges=10,
        max_chars=600,
    )

    assert res.available is True
    assert len(res.nodes) <= 8
    assert len(res.edges) <= 10
    assert len(res.formatted_context) <= 600


def test_empty_graph_and_failure_fallback(db_session, tmp_path: Path, monkeypatch):
    repo_empty = Repository(
        id=str(uuid.uuid4()),
        github_url="https://github.com/acme/empty",
        github_owner="acme",
        github_name="empty",
        status=IndexingStatus.COMPLETED,
    )
    db_session.add(repo_empty)
    db_session.commit()

    retriever = GraphRetrievalService(db_session)
    empty_res = retriever.retrieve_context(repo_id=repo_empty.id, query="anything")
    assert empty_res.available is False

    # Force internal error -> must still return available=False without raising
    def explode(*args, **kwargs):
        raise RuntimeError("DB failure")

    monkeypatch.setattr(retriever, "_resolve_snapshot", explode)
    err_res = retriever.retrieve_context(repo_id=repo_empty.id, query="anything")
    assert err_res.available is False
    assert "DB failure" in (err_res.error or "")


@pytest.mark.asyncio
async def test_rag_pipeline_end_to_end_with_graph_and_fallback(db_session, tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "chat_content_rerank_enabled", False)
    monkeypatch.setattr(settings, "chat_intent_llm_tiebreak_enabled", False)

    repo = _seed_repo_with_graph(db_session, tmp_path)
    vector_store = FakeVectorStore([
        FakeSearchResult(
            id="chunk-1",
            score=0.95,
            content="def login(user):\n    return verify_token(user)",
            metadata={
                "file_path": "src/auth.py",
                "start_line": 10,
                "end_line": 12,
                "chunk_type": "function",
                "chunk_name": "login",
            },
        )
    ])
    llm = FakeLLM()
    rag = RAGPipeline(
        vector_store=vector_store,
        llm_service=llm,
        repo_id=repo.id,
        graph_retriever=GraphRetrievalService(db_session),
    )

    retrieval = await rag.retrieve("How does authentication work in this repository?")
    assert retrieval.diagnostics.graph_available is True
    assert retrieval.diagnostics.graph_nodes_count >= 2
    assert retrieval.diagnostics.graph_edges_count >= 1
    assert len(retrieval.chunks) == 1

    answer = await rag.generate("How does authentication work in this repository?", retrieval)
    assert "src/auth.py:L10-L25" in answer
    system_prompt = llm.last_messages[0]["content"]
    assert "### src/auth.py" in system_prompt
    assert "## Graphify Structural Context" in system_prompt
    assert "Verified Static Relationships (EXTRACTED)" in system_prompt
    assert "Graph Evidence Instructions:" in system_prompt

    # Verify normal RAG still works when GraphRetrievalService fails
    class BrokenGraphRetriever:
        def retrieve_context(self, **kwargs):
            raise RuntimeError("Graph unavailable")

    rag_fallback = RAGPipeline(
        vector_store=vector_store,
        llm_service=llm,
        repo_id=repo.id,
        graph_retriever=BrokenGraphRetriever(),
    )
    fallback_retrieval = await rag_fallback.retrieve("How does authentication work?")
    assert fallback_retrieval.diagnostics.graph_available is False
    assert len(fallback_retrieval.chunks) == 1
    fallback_answer = await rag_fallback.generate("How does authentication work?", fallback_retrieval)
    assert "src/auth.py:L10-L25" in fallback_answer
