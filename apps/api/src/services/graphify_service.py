"""
Graphify code intelligence integration service (Phase 1).

Runs the installed `graphify` CLI on a local repository checkout, validates and
parses `graphify-out/graph.json` and `graphify-out/.graphify_analysis.json`,
and persists nodes, edges (preserving EXTRACTED / INFERRED classifications),
communities, and god-node metadata separately from CodeDependency, keyed by
(repository_id, commit_sha).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import or_
from sqlalchemy.orm import Session

from src.config import settings
from src.models.database import (
    GraphifyEdge,
    GraphifyNode,
    GraphifySnapshot,
    Repository,
)

logger = logging.getLogger(__name__)

VALID_EDGE_CONFIDENCES = {"EXTRACTED", "INFERRED", "AMBIGUOUS"}


class GraphifyError(RuntimeError):
    """Raised when Graphify execution or output validation fails."""


@dataclass
class GraphifyParsedData:
    """Validated and normalized Graphify output."""

    graphify_version: Optional[str]
    schema_version: Optional[int]
    directed: bool
    built_at_commit: Optional[str]
    nodes: List[Dict[str, Any]]
    edges: List[Dict[str, Any]]
    communities: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    god_nodes: List[Dict[str, Any]] = field(default_factory=list)
    surprises: List[Dict[str, Any]] = field(default_factory=list)
    extracted_edge_count: int = 0
    inferred_edge_count: int = 0


def resolve_graphify_binary(configured_bin: Optional[str] = None) -> Optional[str]:
    """Locate the installed `graphify` CLI executable."""
    candidate = (configured_bin or settings.graphify_bin or "graphify").strip()
    if not candidate:
        candidate = "graphify"

    found = shutil.which(candidate)
    if found:
        return found

    if os.path.isabs(candidate) and Path(candidate).is_file():
        return candidate

    home = Path.home()
    for local_candidate in (
        home / ".local" / "bin" / "graphify.exe",
        home / ".local" / "bin" / "graphify",
    ):
        if local_candidate.is_file():
            return str(local_candidate)

    return None


def parse_graphify_output(
    graph_json_path: Path,
    analysis_json_path: Optional[Path] = None,
) -> GraphifyParsedData:
    """
    Read, validate, and normalize `graphify-out/graph.json` and optional
    `graphify-out/.graphify_analysis.json`.
    """
    if not graph_json_path.is_file():
        raise GraphifyError(f"Graphify output not found: {graph_json_path}")

    try:
        raw_graph = json.loads(graph_json_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise GraphifyError(f"Invalid JSON in {graph_json_path}: {exc}") from exc

    if not isinstance(raw_graph, dict):
        raise GraphifyError("graph.json root must be a JSON object")

    raw_nodes = raw_graph.get("nodes")
    raw_links = raw_graph.get("links")
    if not isinstance(raw_nodes, list) or not isinstance(raw_links, list):
        raise GraphifyError("graph.json must contain 'nodes' and 'links' arrays")

    graph_meta = raw_graph.get("graph") if isinstance(raw_graph.get("graph"), dict) else {}
    graphify_version = graph_meta.get("graphify_version")
    schema_version = graph_meta.get("schema_version")
    directed = bool(raw_graph.get("directed", False))
    built_at_commit = raw_graph.get("built_at_commit")

    degree_counter: Counter[str] = Counter()
    normalized_edges: List[Dict[str, Any]] = []
    extracted_count = 0
    inferred_count = 0

    for link in raw_links:
        if not isinstance(link, dict):
            continue
        source = str(link.get("source") or "").strip()
        target = str(link.get("target") or "").strip()
        if not source or not target:
            continue

        degree_counter[source] += 1
        degree_counter[target] += 1

        raw_conf = str(link.get("confidence") or "EXTRACTED").strip().upper()
        confidence = raw_conf if raw_conf in VALID_EDGE_CONFIDENCES else "EXTRACTED"
        if confidence == "EXTRACTED":
            extracted_count += 1
        elif confidence == "INFERRED":
            inferred_count += 1

        normalized_edges.append({
            "source_node_id": source,
            "target_node_id": target,
            "relation": str(link.get("relation") or "related_to"),
            "confidence": confidence,
            "confidence_score": float(link.get("confidence_score", 1.0) or 1.0),
            "weight": float(link.get("weight", 1.0) or 1.0),
            "context": str(link["context"]) if link.get("context") is not None else None,
            "source_file": str(link["source_file"]) if link.get("source_file") is not None else None,
            "source_location": str(link["source_location"]) if link.get("source_location") is not None else None,
            "origin": str(link["_origin"]) if link.get("_origin") is not None else None,
        })

    analysis_data: Dict[str, Any] = {}
    if analysis_json_path and analysis_json_path.is_file():
        try:
            loaded = json.loads(analysis_json_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                analysis_data = loaded
        except Exception as exc:
            logger.warning("Failed to parse %s: %s", analysis_json_path, exc)

    god_nodes_raw = analysis_data.get("gods") if isinstance(analysis_data.get("gods"), list) else []
    god_nodes: List[Dict[str, Any]] = []
    god_node_ids = set()
    for god in god_nodes_raw:
        if not isinstance(god, dict) or not god.get("id"):
            continue
        gid = str(god["id"])
        god_node_ids.add(gid)
        god_nodes.append({
            "id": gid,
            "label": str(god.get("label") or gid),
            "degree": int(god.get("degree") or degree_counter.get(gid, 0)),
        })

    raw_communities = analysis_data.get("communities") if isinstance(analysis_data.get("communities"), dict) else {}
    raw_cohesion = analysis_data.get("cohesion") if isinstance(analysis_data.get("cohesion"), dict) else {}
    communities: Dict[str, Dict[str, Any]] = {}
    for cid, member_ids in raw_communities.items():
        if not isinstance(member_ids, list):
            continue
        cid_str = str(cid)
        communities[cid_str] = {
            "cohesion": float(raw_cohesion.get(cid_str, 0.0) or 0.0),
            "node_count": len(member_ids),
            "node_ids": [str(nid) for nid in member_ids],
        }

    # If .graphify_analysis.json was absent, still derive community membership from node attributes.
    if not communities:
        grouped: Dict[str, List[str]] = {}
        for node in raw_nodes:
            if not isinstance(node, dict) or not node.get("id"):
                continue
            cid = node.get("community")
            if cid is not None:
                grouped.setdefault(str(cid), []).append(str(node["id"]))
        for cid_str, member_ids in grouped.items():
            communities[cid_str] = {
                "cohesion": 0.0,
                "node_count": len(member_ids),
                "node_ids": member_ids,
            }

    surprises = analysis_data.get("surprises") if isinstance(analysis_data.get("surprises"), list) else []

    normalized_nodes: List[Dict[str, Any]] = []
    for node in raw_nodes:
        if not isinstance(node, dict) or not node.get("id"):
            continue
        nid = str(node["id"])
        community_raw = node.get("community")
        community_id = int(community_raw) if isinstance(community_raw, (int, float)) else None
        extra_meta = {
            k: v
            for k, v in node.items()
            if k not in {
                "id", "label", "norm_label", "file_type", "type", "source_file",
                "source_location", "community", "_callable", "external", "_origin",
            }
        }
        normalized_nodes.append({
            "node_id": nid,
            "label": str(node.get("label") or nid),
            "norm_label": str(node["norm_label"]) if node.get("norm_label") is not None else None,
            "file_type": str(node["file_type"]) if node.get("file_type") is not None else None,
            "node_type": str(node["type"]) if node.get("type") is not None else None,
            "source_file": str(node["source_file"]) if node.get("source_file") is not None else None,
            "source_location": str(node["source_location"]) if node.get("source_location") is not None else None,
            "community_id": community_id,
            "is_callable": bool(node.get("_callable", False)),
            "is_external": bool(node.get("external", False)),
            "is_god_node": nid in god_node_ids,
            "degree": int(degree_counter.get(nid, 0)),
            "origin": str(node["_origin"]) if node.get("_origin") is not None else None,
            "metadata_json": extra_meta,
        })

    return GraphifyParsedData(
        graphify_version=str(graphify_version) if graphify_version is not None else None,
        schema_version=int(schema_version) if isinstance(schema_version, int) else None,
        directed=directed,
        built_at_commit=str(built_at_commit) if built_at_commit is not None else None,
        nodes=normalized_nodes,
        edges=normalized_edges,
        communities=communities,
        god_nodes=god_nodes,
        surprises=surprises,
        extracted_edge_count=extracted_count,
        inferred_edge_count=inferred_count,
    )


class GraphifyService:
    """Runs Graphify extraction and persists snapshots keyed by (repo_id, commit_sha)."""

    def __init__(self, db: Session):
        self._db = db

    async def run_extraction(
        self,
        repo_path: Path,
        out_dir: Path,
        code_only: Optional[bool] = None,
        timeout_seconds: Optional[int] = None,
    ) -> Path:
        """
        Execute `graphify extract <repo_path> [--code-only] --out <out_dir>`.

        Returns the path to `<out_dir>/graphify-out`.
        """
        binary = resolve_graphify_binary()
        if not binary:
            raise GraphifyError(
                "Graphify CLI executable not found. Install `graphifyy` or set GRAPHIFY_BIN."
            )

        out_dir.mkdir(parents=True, exist_ok=True)
        use_code_only = settings.graphify_code_only if code_only is None else code_only
        timeout = timeout_seconds or settings.graphify_timeout_seconds

        cmd = [binary, "extract", str(repo_path), "--out", str(out_dir)]
        if use_code_only:
            cmd.append("--code-only")

        logger.info("Running Graphify extraction: %s", " ".join(cmd))
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError as exc:
            proc.kill()
            await proc.wait()
            raise GraphifyError(f"Graphify extraction timed out after {timeout}s") from exc

        if proc.returncode != 0:
            err_text = (stderr or stdout or b"").decode("utf-8", errors="ignore").strip()
            raise GraphifyError(
                f"Graphify extraction failed (exit {proc.returncode}): {err_text[:500]}"
            )

        graphify_out = out_dir / "graphify-out"
        if not (graphify_out / "graph.json").is_file():
            raise GraphifyError(f"Graphify completed but {graphify_out / 'graph.json'} is missing")
        return graphify_out

    async def index_repository(
        self,
        repo: Repository,
        force: bool = False,
    ) -> Optional[GraphifySnapshot]:
        """
        Run Graphify on `repo.local_path` and store the parsed snapshot separately,
        keyed by `(repo.id, commit_sha)`. Never modifies `CodeDependency`.
        Skips extraction if a completed snapshot already exists for the same commit
        unless `force=True`.
        """
        if not settings.graphify_enabled:
            logger.info("Graphify indexing is disabled (GRAPHIFY_ENABLED=false)")
            return None

        commit_sha = (repo.last_commit_sha or "working_tree")[:40]

        if not force and commit_sha != "working_tree":
            existing = (
                self._db.query(GraphifySnapshot)
                .filter(
                    GraphifySnapshot.repository_id == repo.id,
                    GraphifySnapshot.commit_sha == commit_sha,
                    GraphifySnapshot.status == "completed",
                )
                .first()
            )
            if existing:
                logger.info(
                    "Skipping duplicate Graphify extraction for repo=%s commit=%s (snapshot=%s)",
                    repo.id, commit_sha, existing.id,
                )
                return existing

        if not repo.local_path or not Path(repo.local_path).is_dir():
            return self._record_failed_snapshot(
                repo_id=repo.id,
                commit_sha=commit_sha,
                artifact_dir=None,
                error_message=f"Repository local_path is missing or not a directory: {repo.local_path}",
            )

        target_out_root = Path(settings.graphify_out_dir) / repo.id / commit_sha

        try:
            graphify_out = await self.run_extraction(Path(repo.local_path), target_out_root)
            graph_json_path = graphify_out / "graph.json"
            analysis_json_path = graphify_out / ".graphify_analysis.json"
            parsed = parse_graphify_output(graph_json_path, analysis_json_path)

            return self.save_parsed_snapshot(
                repo_id=repo.id,
                commit_sha=commit_sha,
                parsed=parsed,
                artifact_dir=str(graphify_out),
                graph_json_path=str(graph_json_path),
            )
        except Exception as exc:
            logger.warning("Graphify indexing failed for repo=%s commit=%s: %s", repo.id, commit_sha, exc)
            return self._record_failed_snapshot(
                repo_id=repo.id,
                commit_sha=commit_sha,
                artifact_dir=str(target_out_root / "graphify-out"),
                error_message=str(exc),
            )

    def get_snapshot(
        self,
        repo_id: str,
        commit_sha: Optional[str] = None,
    ) -> Optional[GraphifySnapshot]:
        """Return a specific commit's snapshot, or the latest completed (else latest) snapshot."""
        query = self._db.query(GraphifySnapshot).filter(GraphifySnapshot.repository_id == repo_id)
        if commit_sha:
            return query.filter(GraphifySnapshot.commit_sha == commit_sha[:40]).first()

        completed = (
            query.filter(GraphifySnapshot.status == "completed")
            .order_by(GraphifySnapshot.created_at.desc())
            .first()
        )
        if completed:
            return completed
        return query.order_by(GraphifySnapshot.created_at.desc()).first()

    def list_snapshots(self, repo_id: str) -> List[GraphifySnapshot]:
        """List all Graphify snapshots for a repository, newest first."""
        return (
            self._db.query(GraphifySnapshot)
            .filter(GraphifySnapshot.repository_id == repo_id)
            .order_by(GraphifySnapshot.created_at.desc())
            .all()
        )

    def _build_node_query(
        self,
        snapshot_id: str,
        community_id: Optional[int] = None,
        search: Optional[str] = None,
    ):
        query = self._db.query(GraphifyNode).filter(GraphifyNode.snapshot_id == snapshot_id)
        if community_id is not None:
            query = query.filter(GraphifyNode.community_id == community_id)
        if search and search.strip():
            pattern = f"%{search.strip()}%"
            query = query.filter(
                or_(
                    GraphifyNode.label.ilike(pattern),
                    GraphifyNode.source_file.ilike(pattern),
                    GraphifyNode.node_id.ilike(pattern),
                )
            )
        return query

    def count_nodes(
        self,
        snapshot_id: str,
        community_id: Optional[int] = None,
        search: Optional[str] = None,
    ) -> int:
        return self._build_node_query(snapshot_id, community_id=community_id, search=search).count()

    def get_nodes(
        self,
        snapshot_id: str,
        limit: int = 500,
        offset: int = 0,
        community_id: Optional[int] = None,
        search: Optional[str] = None,
    ) -> List[GraphifyNode]:
        """Fetch paginated GraphifyNode rows for a snapshot with optional community/search filters."""
        return (
            self._build_node_query(snapshot_id, community_id=community_id, search=search)
            .order_by(GraphifyNode.degree.desc(), GraphifyNode.node_id.asc())
            .offset(offset)
            .limit(limit)
            .all()
        )

    def get_edges(
        self,
        snapshot_id: str,
        confidence: Optional[str] = None,
        limit: int = 1000,
        offset: int = 0,
        node_ids: Optional[List[str]] = None,
    ) -> List[GraphifyEdge]:
        """Fetch paginated GraphifyEdge rows for a snapshot, optionally filtered by confidence and node set."""
        query = self._db.query(GraphifyEdge).filter(GraphifyEdge.snapshot_id == snapshot_id)
        if confidence:
            query = query.filter(GraphifyEdge.confidence == confidence.upper())
        if node_ids is not None:
            if not node_ids:
                return []
            query = query.filter(
                GraphifyEdge.source_node_id.in_(node_ids),
                GraphifyEdge.target_node_id.in_(node_ids),
            )
        return (
            query.order_by(GraphifyEdge.confidence_score.desc(), GraphifyEdge.id.asc())
            .offset(offset)
            .limit(limit)
            .all()
        )

    def save_parsed_snapshot(
        self,
        repo_id: str,
        commit_sha: str,
        parsed: GraphifyParsedData,
        artifact_dir: Optional[str] = None,
        graph_json_path: Optional[str] = None,
    ) -> GraphifySnapshot:
        """Persist a validated GraphifyParsedData snapshot for (repo_id, commit_sha)."""
        commit_key = (commit_sha or "working_tree")[:40]

        # Replace any prior snapshot for this exact (repo_id, commit_sha)
        existing = (
            self._db.query(GraphifySnapshot)
            .filter(
                GraphifySnapshot.repository_id == repo_id,
                GraphifySnapshot.commit_sha == commit_key,
            )
            .first()
        )
        if existing:
            self._db.delete(existing)
            self._db.flush()

        snapshot = GraphifySnapshot(
            repository_id=repo_id,
            commit_sha=commit_key,
            status="completed",
            graphify_version=parsed.graphify_version,
            schema_version=parsed.schema_version,
            directed=1 if parsed.directed else 0,
            node_count=len(parsed.nodes),
            edge_count=len(parsed.edges),
            extracted_edge_count=parsed.extracted_edge_count,
            inferred_edge_count=parsed.inferred_edge_count,
            community_count=len(parsed.communities),
            god_node_count=len(parsed.god_nodes),
            artifact_dir=artifact_dir,
            graph_json_path=graph_json_path,
            god_nodes=parsed.god_nodes,
            communities=parsed.communities,
            surprises=parsed.surprises,
        )
        self._db.add(snapshot)
        self._db.flush()

        node_rows = [
            GraphifyNode(
                snapshot_id=snapshot.id,
                repository_id=repo_id,
                commit_sha=commit_key,
                node_id=n["node_id"],
                label=n["label"],
                norm_label=n["norm_label"],
                file_type=n["file_type"],
                node_type=n["node_type"],
                source_file=n["source_file"],
                source_location=n["source_location"],
                community_id=n["community_id"],
                is_callable=1 if n["is_callable"] else 0,
                is_external=1 if n["is_external"] else 0,
                is_god_node=1 if n["is_god_node"] else 0,
                degree=n["degree"],
                origin=n["origin"],
                metadata_json=n["metadata_json"],
            )
            for n in parsed.nodes
        ]

        edge_rows = [
            GraphifyEdge(
                snapshot_id=snapshot.id,
                repository_id=repo_id,
                commit_sha=commit_key,
                source_node_id=e["source_node_id"],
                target_node_id=e["target_node_id"],
                relation=e["relation"],
                confidence=e["confidence"],
                confidence_score=e["confidence_score"],
                weight=e["weight"],
                context=e["context"],
                source_file=e["source_file"],
                source_location=e["source_location"],
                origin=e["origin"],
            )
            for e in parsed.edges
        ]

        if node_rows:
            self._db.bulk_save_objects(node_rows)
        if edge_rows:
            self._db.bulk_save_objects(edge_rows)
        self._db.commit()
        self._db.refresh(snapshot)

        logger.info(
            "Saved Graphify snapshot for repo=%s commit=%s (%d nodes, %d edges: %d EXTRACTED, %d INFERRED, %d communities, %d god nodes)",
            repo_id,
            commit_key,
            snapshot.node_count,
            snapshot.edge_count,
            snapshot.extracted_edge_count,
            snapshot.inferred_edge_count,
            snapshot.community_count,
            snapshot.god_node_count,
        )
        return snapshot

    def _record_failed_snapshot(
        self,
        repo_id: str,
        commit_sha: str,
        artifact_dir: Optional[str],
        error_message: str,
    ) -> GraphifySnapshot:
        existing = (
            self._db.query(GraphifySnapshot)
            .filter(
                GraphifySnapshot.repository_id == repo_id,
                GraphifySnapshot.commit_sha == commit_sha,
            )
            .first()
        )
        if existing:
            self._db.delete(existing)
            self._db.flush()

        snapshot = GraphifySnapshot(
            repository_id=repo_id,
            commit_sha=commit_sha,
            status="failed",
            artifact_dir=artifact_dir,
            error_message=error_message[:2000],
        )
        self._db.add(snapshot)
        self._db.commit()
        self._db.refresh(snapshot)
        return snapshot
