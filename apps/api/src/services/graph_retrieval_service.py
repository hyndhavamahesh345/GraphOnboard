"""
Graph-aware retrieval service for CodebaseQA RAG (Phase 2).

Maps hybrid-search code chunks and query terms to persisted Graphify nodes,
performs bounded 1-2 hop traversal over GraphifyEdge rows, preserves
EXTRACTED / INFERRED / AMBIGUOUS confidence classifications, and formats
a size-bounded structural context block for RAGPipeline.
"""

from __future__ import annotations

import logging
import re
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy.orm import Session

from src.config import settings
from src.models.database import (
    GraphifyEdge,
    GraphifyNode,
    GraphifySnapshot,
    Repository,
)

logger = logging.getLogger(__name__)

_CONFIDENCE_RANK = {
    "EXTRACTED": 3,
    "INFERRED": 2,
    "AMBIGUOUS": 1,
}

_STOPWORDS = {
    "the", "and", "for", "with", "this", "that", "from", "what", "which",
    "where", "when", "how", "does", "work", "works", "file", "files",
    "code", "module", "function", "class", "method", "repo", "repository",
    "could", "would", "should", "into", "about", "there", "these", "those",
    "have", "has", "been", "being", "are", "was", "were", "can", "will",
}


@dataclass
class GraphRetrievalResult:
    """Result of graph-aware retrieval for a query."""

    available: bool = False
    snapshot_id: Optional[str] = None
    commit_sha: Optional[str] = None
    seed_node_ids: List[str] = field(default_factory=list)
    nodes: List[Dict[str, Any]] = field(default_factory=list)
    edges: List[Dict[str, Any]] = field(default_factory=list)
    communities: List[Dict[str, Any]] = field(default_factory=list)
    god_nodes: List[Dict[str, Any]] = field(default_factory=list)
    extracted_edge_count: int = 0
    inferred_edge_count: int = 0
    ambiguous_edge_count: int = 0
    retrieval_time_ms: float = 0.0
    formatted_context: str = ""
    error: Optional[str] = None


class GraphRetrievalService:
    """Retrieves bounded Graphify structural context for RAG queries."""

    def __init__(self, db: Optional[Session]):
        self._db = db

    def retrieve_context(
        self,
        repo_id: str,
        query: str,
        retrieved_chunks: Optional[List[Any]] = None,
        commit_sha: Optional[str] = None,
        max_hops: Optional[int] = None,
        max_nodes: Optional[int] = None,
        max_edges: Optional[int] = None,
        max_chars: Optional[int] = None,
    ) -> GraphRetrievalResult:
        """
        Retrieve graph context for `query` scoped strictly to `(repo_id, commit_sha)`.
        Never raises: returns `GraphRetrievalResult(available=False)` on any failure.
        """
        started = time.perf_counter()
        if (
            self._db is None
            or not settings.graphify_enabled
            or not settings.chat_graph_retrieval_enabled
        ):
            return GraphRetrievalResult(available=False)

        try:
            snap = self._resolve_snapshot(repo_id=repo_id, commit_sha=commit_sha)
            if snap is None or (snap.node_count or 0) == 0:
                return GraphRetrievalResult(available=False)

            hops = max(1, min(2, int(max_hops or settings.chat_graph_max_hops)))
            node_budget = max(1, int(max_nodes or settings.chat_graph_max_nodes))
            edge_budget = max(1, int(max_edges or settings.chat_graph_max_edges))
            char_budget = max(400, int(max_chars or settings.chat_graph_max_chars))

            all_nodes = (
                self._db.query(GraphifyNode)
                .filter(
                    GraphifyNode.snapshot_id == snap.id,
                    GraphifyNode.repository_id == repo_id,
                    GraphifyNode.commit_sha == snap.commit_sha,
                )
                .all()
            )
            if not all_nodes:
                return GraphRetrievalResult(available=False)

            node_by_id: Dict[str, GraphifyNode] = {n.node_id: n for n in all_nodes}
            seed_scores = self._map_seeds(
                all_nodes=all_nodes,
                query=query,
                retrieved_chunks=retrieved_chunks or [],
            )

            all_edges = (
                self._db.query(GraphifyEdge)
                .filter(
                    GraphifyEdge.snapshot_id == snap.id,
                    GraphifyEdge.repository_id == repo_id,
                    GraphifyEdge.commit_sha == snap.commit_sha,
                )
                .all()
            )

            # Fallback for architectural/overview queries when no direct symbol/file matched:
            # seed from god nodes and run bounded BFS so connected edges are also returned.
            if not seed_scores and self._is_architecture_query(query):
                for god in (snap.god_nodes or [])[: min(5, node_budget)]:
                    gid = str(god.get("id") or "")
                    if gid in node_by_id:
                        seed_scores[gid] = 2.0

            selected_node_ids, selected_edges = self._traverse_bounded(
                seed_scores=seed_scores,
                node_by_id=node_by_id,
                all_edges=all_edges,
                max_hops=hops,
                max_nodes=node_budget,
                max_edges=edge_budget,
                query=query,
            )

            if not selected_node_ids and not selected_edges:
                return GraphRetrievalResult(
                    available=True,
                    snapshot_id=snap.id,
                    commit_sha=snap.commit_sha,
                    retrieval_time_ms=(time.perf_counter() - started) * 1000,
                )

            selected_nodes_dicts = [
                self._serialize_node(node_by_id[nid], is_seed=(nid in seed_scores))
                for nid in selected_node_ids
                if nid in node_by_id
            ]
            selected_nodes_dicts.sort(
                key=lambda n: (
                    1 if n["is_seed"] else 0,
                    1 if n["is_god_node"] else 0,
                    n["degree"],
                ),
                reverse=True,
            )
            selected_nodes_dicts = selected_nodes_dicts[:node_budget]

            selected_edges_dicts = [self._serialize_edge(e) for e in selected_edges]
            extracted_count = sum(1 for e in selected_edges_dicts if e["confidence"] == "EXTRACTED")
            inferred_count = sum(1 for e in selected_edges_dicts if e["confidence"] == "INFERRED")
            ambiguous_count = sum(1 for e in selected_edges_dicts if e["confidence"] == "AMBIGUOUS")

            communities = self._select_communities(snap, selected_nodes_dicts)
            god_nodes = self._select_god_nodes(snap, selected_node_ids, query)

            result = GraphRetrievalResult(
                available=True,
                snapshot_id=snap.id,
                commit_sha=snap.commit_sha,
                seed_node_ids=sorted(seed_scores.keys(), key=lambda k: seed_scores[k], reverse=True),
                nodes=selected_nodes_dicts,
                edges=selected_edges_dicts,
                communities=communities,
                god_nodes=god_nodes,
                extracted_edge_count=extracted_count,
                inferred_edge_count=inferred_count,
                ambiguous_edge_count=ambiguous_count,
                retrieval_time_ms=(time.perf_counter() - started) * 1000,
            )
            result.formatted_context = self._format_context(result, max_chars=char_budget)
            return result
        except Exception as exc:
            logger.warning("Graph retrieval failed for repo=%s: %s", repo_id, exc)
            return GraphRetrievalResult(
                available=False,
                retrieval_time_ms=(time.perf_counter() - started) * 1000,
                error=str(exc),
            )

    def _resolve_snapshot(
        self,
        repo_id: str,
        commit_sha: Optional[str] = None,
    ) -> Optional[GraphifySnapshot]:
        assert self._db is not None
        effective_sha = commit_sha
        if not effective_sha:
            repo = self._db.query(Repository).filter(Repository.id == repo_id).first()
            if repo and repo.last_commit_sha:
                effective_sha = repo.last_commit_sha

        base_q = self._db.query(GraphifySnapshot).filter(
            GraphifySnapshot.repository_id == repo_id,
            GraphifySnapshot.status == "completed",
        )
        if effective_sha:
            exact = base_q.filter(GraphifySnapshot.commit_sha == effective_sha[:40]).first()
            if exact:
                return exact
            # If caller explicitly pinned a commit SHA that doesn't exist, do not leak another commit
            if commit_sha:
                return None

        return base_q.order_by(GraphifySnapshot.created_at.desc()).first()

    def _normalize_path(self, path: Optional[str]) -> str:
        return (path or "").replace("\\", "/").lstrip("./").lower()

    def _extract_query_terms(self, query: str) -> List[str]:
        tokens = re.findall(r"[a-zA-Z0-9_./-]+", query.lower())
        return [t for t in tokens if len(t) >= 3 and t not in _STOPWORDS]

    def _is_architecture_query(self, query: str) -> bool:
        q = query.lower()
        return any(
            term in q
            for term in (
                "interconnected", "architecture", "overview", "hub", "god node",
                "core component", "module", "structure", "entry point",
            )
        )

    def _map_seeds(
        self,
        all_nodes: List[GraphifyNode],
        query: str,
        retrieved_chunks: List[Any],
    ) -> Dict[str, float]:
        chunk_files: Dict[str, float] = {}
        chunk_symbols: Dict[str, float] = {}

        for idx, chunk in enumerate(retrieved_chunks):
            rank_weight = max(0.3, 1.0 - (idx * 0.1))
            fpath = self._normalize_path(getattr(chunk, "file_path", ""))
            if fpath:
                chunk_files[fpath] = max(chunk_files.get(fpath, 0.0), rank_weight)
            cname = (getattr(chunk, "chunk_name", "") or "").strip().lower()
            if cname and cname not in {"unnamed", "module"}:
                chunk_symbols[cname] = max(chunk_symbols.get(cname, 0.0), rank_weight)

        query_terms = self._extract_query_terms(query)
        seeds: Dict[str, float] = {}

        for node in all_nodes:
            score = 0.0
            node_file = self._normalize_path(node.source_file)
            node_label = (node.norm_label or node.label or "").strip().lower()
            bare_label = node_label.rstrip("()")

            if node_file:
                for cfile, weight in chunk_files.items():
                    if node_file == cfile or cfile.endswith("/" + node_file) or node_file.endswith("/" + cfile):
                        score += 3.0 * weight
                        break

            if bare_label and bare_label in chunk_symbols:
                score += 2.5 * chunk_symbols[bare_label]

            for term in query_terms:
                if term == bare_label or term == node_label:
                    score += 3.0
                elif len(term) >= 4 and (term in bare_label or (node_file and term in node_file)):
                    score += 1.2

            if score > 0.0:
                seeds[node.node_id] = score

        # Keep top 8 highest-scoring seeds to avoid overly broad BFS
        if len(seeds) > 8:
            top_items = sorted(seeds.items(), key=lambda kv: kv[1], reverse=True)[:8]
            return dict(top_items)
        return seeds

    def _traverse_bounded(
        self,
        seed_scores: Dict[str, float],
        node_by_id: Dict[str, GraphifyNode],
        all_edges: List[GraphifyEdge],
        max_hops: int,
        max_nodes: int,
        max_edges: int,
        query: str,
    ) -> Tuple[Set[str], List[GraphifyEdge]]:
        if not seed_scores:
            return set(), []

        adj: Dict[str, List[Tuple[str, GraphifyEdge]]] = {}
        for edge in all_edges:
            adj.setdefault(edge.source_node_id, []).append((edge.target_node_id, edge))
            adj.setdefault(edge.target_node_id, []).append((edge.source_node_id, edge))

        def edge_rank_key(edge: GraphifyEdge) -> Tuple[int, float, float]:
            return (
                _CONFIDENCE_RANK.get(edge.confidence, 0),
                float(edge.confidence_score or 0.0),
                float(edge.weight or 0.0),
            )

        visited: Set[str] = set(seed_scores.keys())
        queue: deque[Tuple[str, int]] = deque(
            (nid, 0) for nid in sorted(seed_scores.keys(), key=lambda k: seed_scores[k], reverse=True)
        )
        collected_edges: Dict[str, GraphifyEdge] = {}

        while queue and len(visited) < max_nodes and len(collected_edges) < max_edges:
            current_id, depth = queue.popleft()
            neighbors = adj.get(current_id, [])
            neighbors_sorted = sorted(neighbors, key=lambda item: edge_rank_key(item[1]), reverse=True)

            for neighbor_id, edge in neighbors_sorted:
                if len(collected_edges) >= max_edges:
                    break
                if neighbor_id not in node_by_id:
                    continue

                if depth < max_hops and (neighbor_id in visited or len(visited) < max_nodes):
                    collected_edges[edge.id] = edge
                    if neighbor_id not in visited:
                        visited.add(neighbor_id)
                        if depth + 1 < max_hops:
                            queue.append((neighbor_id, depth + 1))

        # Also include high-confidence edges strictly between already-visited nodes
        if len(collected_edges) < max_edges:
            internal_candidates = [
                e for e in all_edges
                if e.id not in collected_edges
                and e.source_node_id in visited
                and e.target_node_id in visited
            ]
            internal_candidates.sort(key=edge_rank_key, reverse=True)
            for edge in internal_candidates[: max_edges - len(collected_edges)]:
                collected_edges[edge.id] = edge

        ranked_edges = sorted(collected_edges.values(), key=edge_rank_key, reverse=True)[:max_edges]
        return visited, ranked_edges

    def _serialize_node(self, node: GraphifyNode, is_seed: bool = False) -> Dict[str, Any]:
        return {
            "node_id": node.node_id,
            "label": node.label,
            "file_type": node.file_type,
            "source_file": node.source_file,
            "source_location": node.source_location,
            "community_id": node.community_id,
            "is_callable": bool(node.is_callable),
            "is_god_node": bool(node.is_god_node),
            "degree": node.degree or 0,
            "origin": node.origin,
            "is_seed": is_seed,
        }

    def _serialize_edge(self, edge: GraphifyEdge) -> Dict[str, Any]:
        return {
            "source": edge.source_node_id,
            "target": edge.target_node_id,
            "relation": edge.relation,
            "confidence": edge.confidence,
            "confidence_score": edge.confidence_score if edge.confidence_score is not None else 1.0,
            "weight": edge.weight if edge.weight is not None else 1.0,
            "source_file": edge.source_file,
            "source_location": edge.source_location,
        }

    def _select_communities(
        self,
        snap: GraphifySnapshot,
        selected_nodes: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        raw = snap.communities or {}
        cids = {
            str(n["community_id"])
            for n in selected_nodes
            if n.get("community_id") is not None
        }
        items: List[Dict[str, Any]] = []
        for cid in sorted(cids, key=lambda c: int(c) if c.isdigit() else c):
            info = raw.get(cid)
            if not isinstance(info, dict):
                continue
            items.append({
                "community_id": cid,
                "cohesion": float(info.get("cohesion", 0.0)),
                "node_count": int(info.get("node_count", len(info.get("node_ids", [])))),
            })
        return items[:6]

    def _select_god_nodes(
        self,
        snap: GraphifySnapshot,
        selected_node_ids: Set[str],
        query: str,
    ) -> List[Dict[str, Any]]:
        raw_gods = snap.god_nodes or []
        matching = [
            g for g in raw_gods
            if isinstance(g, dict) and str(g.get("id")) in selected_node_ids
        ]
        if not matching and self._is_architecture_query(query):
            matching = [g for g in raw_gods if isinstance(g, dict)][:5]
        return matching[:5]

    def _format_context(self, result: GraphRetrievalResult, max_chars: int) -> str:
        if not result.available or (not result.nodes and not result.edges):
            return ""

        node_labels = {n["node_id"]: n for n in result.nodes}
        lines: List[str] = [
            f"## Graphify Structural Context (commit `{result.commit_sha}`)",
            "Note: Graphify reflects static AST/semantic extraction and may not capture all runtime/dynamic relationships.",
            "",
        ]

        if result.nodes:
            lines.append("### Matched & Connected Symbols/Files")
            for n in result.nodes[:15]:
                loc = f"{n['source_file']}:{n['source_location']}" if n.get("source_file") and n.get("source_location") else (n.get("source_file") or "external/concept")
                tags = []
                if n.get("is_seed"):
                    tags.append("seed")
                if n.get("is_god_node"):
                    tags.append("god-node")
                if n.get("community_id") is not None:
                    tags.append(f"community:{n['community_id']}")
                tag_str = f" [{', '.join(tags)}]" if tags else ""
                lines.append(f"- `{n['label']}` (`{loc}`, degree={n['degree']}){tag_str}")
            lines.append("")

        extracted = [e for e in result.edges if e["confidence"] == "EXTRACTED"]
        inferred = [e for e in result.edges if e["confidence"] in {"INFERRED", "AMBIGUOUS"}]

        def fmt_edge(e: Dict[str, Any]) -> str:
            src = node_labels.get(e["source"], {}).get("label", e["source"])
            tgt = node_labels.get(e["target"], {}).get("label", e["target"])
            loc = ""
            if e.get("source_file"):
                loc = f" ({e['source_file']}:{e['source_location']})" if e.get("source_location") else f" ({e['source_file']})"
            return f"- `{src}` --[{e['relation']}]--> `{tgt}` [{e['confidence']} score={e['confidence_score']:.2f}]{loc}"

        if extracted:
            lines.append("### Verified Static Relationships (EXTRACTED)")
            for e in extracted[:15]:
                lines.append(fmt_edge(e))
            lines.append("")

        if inferred:
            lines.append("### Inferred / Semantic Relationships (INFERRED or AMBIGUOUS - treat as hypotheses, not verified facts)")
            for e in inferred[:10]:
                lines.append(fmt_edge(e))
            lines.append("")

        if result.communities:
            comm_str = ", ".join(
                f"Community {c['community_id']} (nodes={c['node_count']}, cohesion={c['cohesion']:.2f})"
                for c in result.communities
            )
            lines.append(f"### Relevant Communities: {comm_str}")

        if result.god_nodes:
            god_str = ", ".join(
                f"`{g.get('label', g.get('id'))}` (degree={g.get('degree', 0)})"
                for g in result.god_nodes
            )
            lines.append(f"### Architectural Hubs (God Nodes): {god_str}")

        text = "\n".join(lines).strip()
        if len(text) > max_chars:
            text = text[: max_chars - 32].rstrip() + "\n... [graph context truncated]"
        return text
