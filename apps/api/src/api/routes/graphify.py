"""
Graphify knowledge-graph API endpoints (Phase 1).
Exposes stored Graphify snapshots, nodes, edges (EXTRACTED/INFERRED),
communities, god-nodes, and indexing status per repository.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from src.config import settings
from src.core.auth import get_current_user_or_demo, require_repo_access
from src.dependencies import get_db
from src.models.database import GraphifySnapshot, Repository, User
from src.services.graphify_service import GraphifyService

router = APIRouter(tags=["graphify"])


class GraphifyNodeResponse(BaseModel):
    node_id: str
    label: str
    norm_label: Optional[str] = None
    file_type: Optional[str] = None
    node_type: Optional[str] = None
    source_file: Optional[str] = None
    source_location: Optional[str] = None
    community_id: Optional[int] = None
    is_callable: bool = False
    is_external: bool = False
    is_god_node: bool = False
    degree: int = 0
    origin: Optional[str] = None


class GraphifyEdgeResponse(BaseModel):
    source: str
    target: str
    relation: str
    confidence: str
    confidence_score: float = 1.0
    weight: float = 1.0
    context: Optional[str] = None
    source_file: Optional[str] = None
    source_location: Optional[str] = None
    origin: Optional[str] = None


class GraphifySnapshotSummary(BaseModel):
    snapshot_id: str
    repository_id: str
    commit_sha: str
    status: str
    graphify_version: Optional[str] = None
    schema_version: Optional[int] = None
    directed: bool = False
    node_count: int = 0
    edge_count: int = 0
    extracted_edge_count: int = 0
    inferred_edge_count: int = 0
    community_count: int = 0
    god_node_count: int = 0
    error_message: Optional[str] = None
    created_at: Optional[datetime] = None


class GraphifyStatusResponse(BaseModel):
    repository_id: str
    graphify_enabled: bool
    has_snapshot: bool
    latest: Optional[GraphifySnapshotSummary] = None
    snapshots: List[GraphifySnapshotSummary] = Field(default_factory=list)


class GraphifyCommunityItem(BaseModel):
    community_id: str
    cohesion: float = 0.0
    node_count: int = 0
    node_ids: List[str] = Field(default_factory=list)


class GraphifyCommunitiesResponse(BaseModel):
    repository_id: str
    commit_sha: str
    total: int
    communities: List[GraphifyCommunityItem] = Field(default_factory=list)


class GraphifyGodNodeItem(BaseModel):
    id: str
    label: str
    degree: int
    source_file: Optional[str] = None
    source_location: Optional[str] = None
    community_id: Optional[int] = None


class GraphifyGodNodesResponse(BaseModel):
    repository_id: str
    commit_sha: str
    total: int
    god_nodes: List[GraphifyGodNodeItem] = Field(default_factory=list)


class GraphifyGraphResponse(BaseModel):
    meta: GraphifySnapshotSummary
    nodes: List[GraphifyNodeResponse] = Field(default_factory=list)
    edges: List[GraphifyEdgeResponse] = Field(default_factory=list)
    communities: Dict[str, Any] = Field(default_factory=dict)
    god_nodes: List[Dict[str, Any]] = Field(default_factory=list)
    surprises: List[Dict[str, Any]] = Field(default_factory=list)
    pagination: Dict[str, int] = Field(default_factory=dict)


def _get_repo_or_404(db: Session, repo_id: str, user: Optional[User]) -> Repository:
    return require_repo_access(db, repo_id, user)


def _to_summary(snap: GraphifySnapshot) -> GraphifySnapshotSummary:
    return GraphifySnapshotSummary(
        snapshot_id=snap.id,
        repository_id=snap.repository_id,
        commit_sha=snap.commit_sha,
        status=snap.status,
        graphify_version=snap.graphify_version,
        schema_version=snap.schema_version,
        directed=bool(snap.directed),
        node_count=snap.node_count or 0,
        edge_count=snap.edge_count or 0,
        extracted_edge_count=snap.extracted_edge_count or 0,
        inferred_edge_count=snap.inferred_edge_count or 0,
        community_count=snap.community_count or 0,
        god_node_count=snap.god_node_count or 0,
        error_message=snap.error_message,
        created_at=snap.created_at,
    )


def _require_completed_snapshot(
    service: GraphifyService,
    repo_id: str,
    commit_sha: Optional[str],
) -> GraphifySnapshot:
    snap = service.get_snapshot(repo_id, commit_sha=commit_sha)
    if not snap:
        raise HTTPException(status_code=404, detail="No Graphify snapshot found for this repository")
    if snap.status != "completed":
        raise HTTPException(
            status_code=409,
            detail=f"Graphify snapshot status is '{snap.status}': {snap.error_message or 'no details'}",
        )
    return snap


@router.get("/{repo_id}/graphify/status", response_model=GraphifyStatusResponse)
async def get_graphify_status(
    repo_id: str,
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user_or_demo),
):
    """Retrieve Graphify metadata and indexing status for a repository."""
    _get_repo_or_404(db, repo_id, current_user)
    service = GraphifyService(db)
    snapshots = service.list_snapshots(repo_id)
    summaries = [_to_summary(s) for s in snapshots]
    return GraphifyStatusResponse(
        repository_id=repo_id,
        graphify_enabled=settings.graphify_enabled,
        has_snapshot=bool(summaries),
        latest=summaries[0] if summaries else None,
        snapshots=summaries,
    )


@router.get("/{repo_id}/graphify/communities", response_model=GraphifyCommunitiesResponse)
async def get_graphify_communities(
    repo_id: str,
    commit_sha: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user_or_demo),
):
    """Retrieve Graphify communities and cohesion metrics for a repository."""
    _get_repo_or_404(db, repo_id, current_user)
    service = GraphifyService(db)
    snap = _require_completed_snapshot(service, repo_id, commit_sha)

    raw_communities = snap.communities or {}
    items = [
        GraphifyCommunityItem(
            community_id=str(cid),
            cohesion=float((info or {}).get("cohesion", 0.0)),
            node_count=int((info or {}).get("node_count", len((info or {}).get("node_ids", [])))),
            node_ids=list((info or {}).get("node_ids", [])),
        )
        for cid, info in sorted(
            raw_communities.items(),
            key=lambda kv: int(kv[0]) if str(kv[0]).isdigit() else str(kv[0]),
        )
    ]
    return GraphifyCommunitiesResponse(
        repository_id=repo_id,
        commit_sha=snap.commit_sha,
        total=len(items),
        communities=items,
    )


@router.get("/{repo_id}/graphify/god-nodes", response_model=GraphifyGodNodesResponse)
async def get_graphify_god_nodes(
    repo_id: str,
    commit_sha: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user_or_demo),
):
    """Retrieve Graphify god-node (architectural hub) information."""
    _get_repo_or_404(db, repo_id, current_user)
    service = GraphifyService(db)
    snap = _require_completed_snapshot(service, repo_id, commit_sha)

    raw_gods = snap.god_nodes or []
    god_ids = [str(g.get("id")) for g in raw_gods if isinstance(g, dict) and g.get("id")]
    node_lookup = {}
    if god_ids:
        from src.models.database import GraphifyNode

        rows = (
            db.query(GraphifyNode)
            .filter(
                GraphifyNode.snapshot_id == snap.id,
                GraphifyNode.node_id.in_(god_ids),
            )
            .all()
        )
        node_lookup = {r.node_id: r for r in rows}

    items: List[GraphifyGodNodeItem] = []
    for g in raw_gods:
        if not isinstance(g, dict) or not g.get("id"):
            continue
        gid = str(g["id"])
        node_row = node_lookup.get(gid)
        items.append(
            GraphifyGodNodeItem(
                id=gid,
                label=str(g.get("label") or gid),
                degree=int(g.get("degree") or 0),
                source_file=node_row.source_file if node_row else None,
                source_location=node_row.source_location if node_row else None,
                community_id=node_row.community_id if node_row else None,
            )
        )

    return GraphifyGodNodesResponse(
        repository_id=repo_id,
        commit_sha=snap.commit_sha,
        total=len(items),
        god_nodes=items,
    )


@router.get("/{repo_id}/graphify", response_model=GraphifyGraphResponse)
async def get_graphify_graph(
    repo_id: str,
    commit_sha: Optional[str] = Query(None),
    confidence: Optional[str] = Query(None, pattern="^(EXTRACTED|INFERRED|AMBIGUOUS)$"),
    community_id: Optional[int] = Query(None),
    search: Optional[str] = Query(None),
    node_limit: int = Query(500, ge=1, le=5000),
    node_offset: int = Query(0, ge=0),
    edge_limit: int = Query(1000, ge=1, le=10000),
    edge_offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user_or_demo),
):
    """Retrieve stored Graphify graph data (nodes, edges, communities, god-nodes)."""
    _get_repo_or_404(db, repo_id, current_user)
    service = GraphifyService(db)
    snap = _require_completed_snapshot(service, repo_id, commit_sha)

    filtered_total = service.count_nodes(snap.id, community_id=community_id, search=search)
    node_rows = service.get_nodes(
        snap.id,
        limit=node_limit,
        offset=node_offset,
        community_id=community_id,
        search=search,
    )
    node_id_filter = [n.node_id for n in node_rows] if (community_id is not None or (search and search.strip())) else None
    edge_rows = service.get_edges(
        snap.id,
        confidence=confidence,
        limit=edge_limit,
        offset=edge_offset,
        node_ids=node_id_filter,
    )

    return GraphifyGraphResponse(
        meta=_to_summary(snap),
        nodes=[
            GraphifyNodeResponse(
                node_id=n.node_id,
                label=n.label,
                norm_label=n.norm_label,
                file_type=n.file_type,
                node_type=n.node_type,
                source_file=n.source_file,
                source_location=n.source_location,
                community_id=n.community_id,
                is_callable=bool(n.is_callable),
                is_external=bool(n.is_external),
                is_god_node=bool(n.is_god_node),
                degree=n.degree or 0,
                origin=n.origin,
            )
            for n in node_rows
        ],
        edges=[
            GraphifyEdgeResponse(
                source=e.source_node_id,
                target=e.target_node_id,
                relation=e.relation,
                confidence=e.confidence,
                confidence_score=e.confidence_score if e.confidence_score is not None else 1.0,
                weight=e.weight if e.weight is not None else 1.0,
                context=e.context,
                source_file=e.source_file,
                source_location=e.source_location,
                origin=e.origin,
            )
            for e in edge_rows
        ],
        communities=snap.communities or {},
        god_nodes=snap.god_nodes or [],
        surprises=snap.surprises or [],
        pagination={
            "node_limit": node_limit,
            "node_offset": node_offset,
            "edge_limit": edge_limit,
            "edge_offset": edge_offset,
            "filtered_node_count": filtered_total,
        },
    )
