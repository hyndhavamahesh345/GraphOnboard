"""
Phase 3: AI Codebase Onboarding Assistant service.

Reuses Graphify snapshots, GraphRetrievalService, RAGPipeline, LearningService,
ChallengeService, and GamificationService to generate commit-isolated
onboarding paths, lessons, interactive Q&A, quizzes, and progress tracking.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from src.core.rag.pipeline import RAGPipeline
from src.models.database import (
    CodeChunk,
    CodeDependency,
    CodeFile,
    GraphifyEdge,
    GraphifyNode,
    GraphifySnapshot,
    OnboardingPath,
    OnboardingProgress,
    Repository,
)
from src.models.onboarding import (
    OnboardingAskResponse,
    OnboardingEvidence,
    OnboardingLessonResponse,
    OnboardingModule,
    OnboardingPathResponse,
    OnboardingProgressResponse,
    OnboardingQuizQuestion,
    OnboardingQuizResponse,
    OnboardingQuizSubmitResponse,
    RepositoryOverview,
)
from src.services.gamification import GamificationService
from src.services.graph_retrieval_service import GraphRetrievalService
from src.services.learning_service import LearningService

logger = logging.getLogger(__name__)

_APP_ENTRYPOINT_NAMES = {
    "main.py", "app.py", "server.py", "cli.py", "__main__.py",
    "index.ts", "index.js", "main.ts", "main.js", "app.tsx", "app.ts", "server.ts",
    "main.go", "cmd.go", "main.rs",
}

_LIBRARY_ENTRYPOINT_NAMES = {
    "__init__.py", "lib.rs", "mod.rs",
}


def _normalize_path(path: Optional[str]) -> str:
    return (path or "").replace("\\", "/").lstrip("./")


def _dedupe_paths(paths: List[Optional[str]]) -> List[str]:
    seen = set()
    result: List[str] = []
    for raw in paths:
        norm = _normalize_path(raw)
        if norm and norm not in seen:
            seen.add(norm)
            result.append(norm)
    return result


class OnboardingService:
    """Graphify-powered onboarding assistant built on CodebaseQA services."""

    def __init__(self, db: Session, llm: Any = None, vector_store: Any = None):
        self._db = db
        self._llm = llm
        self._vector_store = vector_store
        self._learning = LearningService(db, llm=llm, vector_store=vector_store)
        self._graph_retriever = GraphRetrievalService(db)
        self._gamification = GamificationService(db)

    def _resolve_repo_and_commit(
        self,
        repo_id: str,
        commit_sha: Optional[str] = None,
    ) -> Tuple[Repository, str]:
        repo = self._db.query(Repository).filter(Repository.id == repo_id).first()
        if not repo:
            raise ValueError(f"Repository {repo_id} not found")
        sha = (commit_sha or repo.last_commit_sha or "working_tree")[:40]
        return repo, sha

    def _get_graphify_snapshot(self, repo_id: str, commit_sha: str) -> Optional[GraphifySnapshot]:
        snap = (
            self._db.query(GraphifySnapshot)
            .filter(
                GraphifySnapshot.repository_id == repo_id,
                GraphifySnapshot.commit_sha == commit_sha,
                GraphifySnapshot.status == "completed",
            )
            .first()
        )
        return snap

    def _load_repo_facts(self, repo: Repository, commit_sha: str) -> Dict[str, Any]:
        files = (
            self._db.query(CodeFile)
            .filter(CodeFile.repository_id == repo.id)
            .order_by(CodeFile.line_count.desc(), CodeFile.path.asc())
            .all()
        )
        file_paths = _dedupe_paths([f.path for f in files if f.path])
        languages = sorted({f.language for f in files if f.language})

        readme_chunks = (
            self._db.query(CodeChunk, CodeFile.path)
            .join(CodeFile, CodeChunk.file_id == CodeFile.id)
            .filter(CodeChunk.repository_id == repo.id)
            .filter(CodeFile.filename.ilike("readme%"))
            .limit(4)
            .all()
        )
        readme_text = "\n".join(c.content[:800] for c, _ in readme_chunks if c.content)

        snap = self._get_graphify_snapshot(repo.id, commit_sha)
        nodes: List[GraphifyNode] = []
        edges: List[GraphifyEdge] = []
        if snap and (snap.node_count or 0) > 0:
            nodes = (
                self._db.query(GraphifyNode)
                .filter(GraphifyNode.snapshot_id == snap.id)
                .order_by(GraphifyNode.degree.desc())
                .limit(300)
                .all()
            )
            edges = (
                self._db.query(GraphifyEdge)
                .filter(GraphifyEdge.snapshot_id == snap.id)
                .order_by(GraphifyEdge.confidence_score.desc())
                .limit(400)
                .all()
            )

        # Fallback dependency edges from SQL if Graphify snapshot is absent/empty
        sql_deps: List[CodeDependency] = []
        if not edges:
            sql_deps = (
                self._db.query(CodeDependency)
                .filter(CodeDependency.repository_id == repo.id)
                .limit(200)
                .all()
            )

        app_entry_points = [
            p for p in file_paths
            if Path(p).name.lower() in _APP_ENTRYPOINT_NAMES or p.lower().startswith(("cli/", "cmd/"))
        ]
        library_entry_points = [
            p for p in file_paths
            if Path(p).name.lower() in _LIBRARY_ENTRYPOINT_NAMES
            and not any(part in {"test", "tests", "spec", "specs"} for part in Path(p).parts[:-1])
        ]
        if app_entry_points and library_entry_points:
            entrypoint_kind = "mixed"
        elif app_entry_points:
            entrypoint_kind = "application"
        elif library_entry_points:
            entrypoint_kind = "library"
        else:
            entrypoint_kind = "unknown"

        entry_points = _dedupe_paths(app_entry_points + library_entry_points)[:8]

        test_files = [
            p for p in file_paths
            if "test" in p.lower() or "spec" in p.lower()
        ][:12]

        model_files = [
            p for p in file_paths
            if any(k in p.lower() for k in ("model", "schema", "database", "store", "db"))
        ][:10]

        god_nodes = (snap.god_nodes or [])[:8] if snap else []
        communities = (snap.communities or {}) if snap else {}

        return {
            "repo": repo,
            "commit_sha": commit_sha,
            "files": files,
            "file_paths": file_paths,
            "languages": languages,
            "readme_text": readme_text,
            "snapshot": snap,
            "nodes": nodes,
            "edges": edges,
            "sql_deps": sql_deps,
            "entry_points": entry_points,
            "app_entry_points": _dedupe_paths(app_entry_points)[:8],
            "library_entry_points": _dedupe_paths(library_entry_points)[:8],
            "entrypoint_kind": entrypoint_kind,
            "test_files": test_files,
            "model_files": model_files,
            "god_nodes": god_nodes,
            "communities": communities,
            "graph_backed": bool(snap and nodes),
        }

    def _build_overview(self, facts: Dict[str, Any]) -> RepositoryOverview:
        repo: Repository = facts["repo"]
        file_paths: List[str] = facts["file_paths"]
        nodes: List[GraphifyNode] = facts["nodes"]
        edges: List[GraphifyEdge] = facts["edges"]
        god_nodes: List[Dict[str, Any]] = facts["god_nodes"]
        communities: Dict[str, Any] = facts["communities"]

        readme_summary = ""
        if facts["readme_text"]:
            first_para = [line.strip() for line in facts["readme_text"].splitlines() if line.strip() and not line.strip().startswith("#")]
            if first_para:
                readme_summary = " ".join(first_para[:3])[:450]

        summary = readme_summary or (
            repo.description
            or f"Repository `{repo.github_owner}/{repo.github_name}` containing {len(file_paths)} indexed files"
            + (f" and {len(nodes)} Graphify code entities." if nodes else ".")
        )

        # Architectural components from Graphify communities (or directory groups fallback)
        node_by_id = {n.node_id: n for n in nodes}
        components: List[Dict[str, Any]] = []
        if communities:
            for cid, info in sorted(
                communities.items(),
                key=lambda kv: int((kv[1] or {}).get("node_count", 0)),
                reverse=True,
            )[:8]:
                member_ids = (info or {}).get("node_ids", [])
                files_in_comm = sorted({
                    node_by_id[nid].source_file
                    for nid in member_ids
                    if nid in node_by_id and node_by_id[nid].source_file
                })[:6]
                symbols_in_comm = [
                    node_by_id[nid].label
                    for nid in member_ids
                    if nid in node_by_id and node_by_id[nid].is_callable
                ][:6]
                components.append({
                    "community_id": str(cid),
                    "cohesion": float((info or {}).get("cohesion", 0.0)),
                    "node_count": int((info or {}).get("node_count", len(member_ids))),
                    "files": files_in_comm,
                    "symbols": symbols_in_comm,
                })
        else:
            groups: Dict[str, List[str]] = {}
            for p in file_paths:
                top = p.split("/", 1)[0] if "/" in p else "root"
                groups.setdefault(top, []).append(p)
            for grp, paths in sorted(groups.items(), key=lambda kv: len(kv[1]), reverse=True)[:8]:
                components.append({
                    "community_id": grp,
                    "cohesion": 0.0,
                    "node_count": len(paths),
                    "files": paths[:6],
                    "symbols": [],
                })

        important_files: List[str] = []
        for g in god_nodes:
            gid = str(g.get("id") or "")
            if gid in node_by_id and node_by_id[gid].source_file:
                sf = _normalize_path(node_by_id[gid].source_file)
                if sf and sf not in important_files:
                    important_files.append(sf)
        important_files = _dedupe_paths(important_files + facts["entry_points"] + file_paths[:10])[:12]

        reading_order: List[str] = []
        for p in file_paths:
            if Path(p).name.lower().startswith("readme"):
                reading_order.append(p)
                break
        for p in facts["entry_points"][:4] + important_files[:6] + facts["test_files"][:2]:
            if p not in reading_order:
                reading_order.append(p)

        evidence: List[OnboardingEvidence] = []
        for g in god_nodes[:5]:
            gid = str(g.get("id") or "")
            node = node_by_id.get(gid)
            if node and node.source_file:
                evidence.append(OnboardingEvidence(
                    file_path=node.source_file,
                    symbol=node.label,
                    source_location=node.source_location,
                ))
        for e in edges[:6]:
            if e.source_file:
                evidence.append(OnboardingEvidence(
                    file_path=e.source_file,
                    source_location=e.source_location,
                    relation=e.relation,
                    confidence=e.confidence,
                ))

        return RepositoryOverview(
            summary=summary,
            technologies=facts["languages"] or list(repo.languages or []),
            architectural_components=components,
            entry_points=facts["entry_points"],
            important_files=important_files,
            reading_order=reading_order[:10],
            evidence=evidence[:12],
        )

    def _edge_dicts(self, facts: Dict[str, Any], limit: int = 12) -> List[Dict[str, Any]]:
        nodes_map = {n.node_id: n for n in facts["nodes"]}
        out: List[Dict[str, Any]] = []
        for e in facts["edges"][:limit]:
            out.append({
                "source": nodes_map[e.source_node_id].label if e.source_node_id in nodes_map else e.source_node_id,
                "target": nodes_map[e.target_node_id].label if e.target_node_id in nodes_map else e.target_node_id,
                "relation": e.relation,
                "confidence": e.confidence,
                "source_file": e.source_file,
                "source_location": e.source_location,
            })
        if not out:
            for d in facts["sql_deps"][:limit]:
                out.append({
                    "source": d.source_path,
                    "target": d.target_path,
                    "relation": d.relation,
                    "confidence": "EXTRACTED",
                    "source_file": d.source_path,
                    "source_location": None,
                })
        return out

    def _build_modules(self, facts: Dict[str, Any], overview: RepositoryOverview) -> List[OnboardingModule]:
        file_paths: List[str] = facts["file_paths"]
        nodes: List[GraphifyNode] = facts["nodes"]
        god_labels = [str(g.get("label") or g.get("id")) for g in facts["god_nodes"][:6]]
        all_edges = self._edge_dicts(facts, limit=25)
        call_edges = [e for e in all_edges if e["relation"] in {"calls", "references", "imports", "imports_from"}] or all_edges
        callable_nodes = [n for n in nodes if n.is_callable]
        top_symbols = [n.label for n in callable_nodes[:10]]

        readme_files = [p for p in file_paths if Path(p).name.lower().startswith("readme") or p.lower().endswith((".json", ".toml", ".yaml", ".yml"))][:6]
        entry_files = facts["entry_points"] or overview.important_files[:4]
        core_files = overview.important_files[:6] or file_paths[:6]
        data_files = facts["model_files"] or core_files[:4]
        test_files = facts["test_files"] or file_paths[:3]

        is_library_only = facts.get("entrypoint_kind") == "library"
        entry_title = "Package & Public API Entry Points" if is_library_only else "Application Entry Points"
        entry_objectives = (
            [
                "Locate the package root and public API exports",
                "Understand how internal modules are exposed to consumers",
            ]
            if is_library_only
            else [
                "Locate where execution or request handling begins",
                "Trace initial startup wiring",
            ]
        )
        entry_explanation = (
            "This repository is structured as a library/package rather than a standalone server or CLI. "
            "Entry points below represent public package exports (such as `__init__.py`)."
            if is_library_only
            else "Entry-point candidates identified from repository filenames and graph hub connectivity."
        )
        entry_exercise = (
            f"Inspect public exports in `{entry_files[0]}` to see what symbols consumers import."
            if is_library_only and entry_files
            else (
                f"Trace startup flow starting from `{entry_files[0]}`."
                if entry_files
                else "Identify the main entry file in the root directory."
            )
        )

        entry_set = set(entry_files)
        data_set = set(data_files)
        test_set = set(test_files)

        return [
            OnboardingModule(
                id="project-fundamentals",
                order=1,
                title="Project Fundamentals",
                learning_objectives=[
                    "Understand the repository purpose and primary languages",
                    "Locate project manifests and documentation",
                ],
                explanation=f"{overview.summary} Primary languages detected: {', '.join(overview.technologies) or 'unspecified'}.",
                relevant_files=readme_files or file_paths[:5],
                symbols=god_labels[:4],
                graph_relationships=all_edges[:4],
                practical_exercises=[
                    f"Open `{p}` and identify the core dependencies or setup commands."
                    for p in (readme_files or file_paths[:2])[:2]
                ],
                estimated_minutes=10,
            ),
            OnboardingModule(
                id="architecture-and-modules",
                order=2,
                title="Architecture and Module Relationships",
                learning_objectives=[
                    "Identify major architectural communities/clusters",
                    "Recognize central hub components (god nodes)",
                ],
                explanation=(
                    f"Graphify grouped this repository into {len(facts['communities'])} communities"
                    if facts["graph_backed"]
                    else f"Organized into {len(overview.architectural_components)} top-level component groups"
                ) + ". Static edges show structural links; runtime bindings may exist outside static analysis.",
                relevant_files=overview.important_files[:6],
                symbols=god_labels[:6],
                graph_relationships=all_edges[:8],
                practical_exercises=[
                    "Inspect the largest community and trace how its files connect to neighboring modules."
                ],
                estimated_minutes=15,
            ),
            OnboardingModule(
                id="entry-points",
                order=3,
                title=entry_title,
                learning_objectives=entry_objectives,
                explanation=entry_explanation,
                relevant_files=_dedupe_paths(entry_files)[:6],
                symbols=[n.label for n in callable_nodes if _normalize_path(n.source_file) in entry_set][:6] or top_symbols[:4],
                graph_relationships=[e for e in call_edges if _normalize_path(e.get("source_file")) in entry_set][:6] or call_edges[:4],
                practical_exercises=[entry_exercise],
                estimated_minutes=15,
            ),
            OnboardingModule(
                id="core-execution-flow",
                order=4,
                title="Core Execution Flow",
                learning_objectives=[
                    "Follow static call chains between core functions",
                    "Distinguish EXTRACTED static calls from INFERRED semantic links",
                ],
                explanation="Walks through key call and import relationships across the repository's highest-degree symbols.",
                relevant_files=core_files[:6],
                symbols=top_symbols[:8],
                graph_relationships=call_edges[:8],
                practical_exercises=[
                    "Follow an EXTRACTED call edge from an entry function to a downstream helper."
                ],
                estimated_minutes=20,
            ),
            OnboardingModule(
                id="functions-and-dependencies",
                order=5,
                title="Important Functions and Dependencies",
                learning_objectives=[
                    "Understand high-degree hub functions (god nodes)",
                    "Assess coupling before refactoring",
                ],
                explanation="Highlights the most connected symbols in the Graphify graph and their immediate static callers/callees.",
                relevant_files=core_files[:6],
                symbols=god_labels or top_symbols[:6],
                graph_relationships=call_edges[:8],
                practical_exercises=[
                    f"Check all callers of `{god_labels[0]}` before proposing changes." if god_labels else "Inspect the most connected function in the graph."
                ],
                estimated_minutes=15,
            ),
            OnboardingModule(
                id="data-flow",
                order=6,
                title="Data Flow",
                learning_objectives=[
                    "Locate data models, schemas, and persistence layers",
                    "Understand how data moves between handlers and storage",
                ],
                explanation="Focuses on schema, model, and storage files identified in the repository.",
                relevant_files=data_files[:6],
                symbols=[n.label for n in callable_nodes if n.source_file in set(data_files)][:6],
                graph_relationships=[e for e in all_edges if e.get("source_file") in set(data_files)][:6] or all_edges[:4],
                practical_exercises=[
                    f"Read `{data_files[0]}` to see how records are modeled and persisted." if data_files else "Locate the primary data structures."
                ],
                estimated_minutes=15,
            ),
            OnboardingModule(
                id="testing-and-debugging",
                order=7,
                title="Testing and Debugging",
                learning_objectives=[
                    "Locate unit and integration test suites",
                    "Understand how core modules are verified",
                ],
                explanation="Covers test files and verification entrypoints discovered in the codebase.",
                relevant_files=test_files[:6],
                symbols=[n.label for n in callable_nodes if n.source_file in set(test_files)][:6],
                graph_relationships=[e for e in all_edges if e.get("source_file") in set(test_files)][:5],
                practical_exercises=[
                    f"Run or inspect `{test_files[0]}` to see how assertions are structured." if test_files else "Locate the test runner configuration."
                ],
                estimated_minutes=15,
            ),
            OnboardingModule(
                id="first-code-change",
                order=8,
                title="Making Your First Code Change",
                learning_objectives=[
                    "Pick a low-risk module for a first contribution",
                    "Verify callers and tests affected by a change",
                ],
                explanation="Guides you through selecting a well-scoped file, checking its static dependents, and running tests.",
                relevant_files=_dedupe_paths(test_files[:2] + entry_files[:2] + core_files[:2])[:6],
                symbols=top_symbols[:4],
                graph_relationships=call_edges[:4],
                practical_exercises=[
                    "Select a leaf function with low degree, add a unit test, and verify existing tests pass."
                ],
                estimated_minutes=20,
            ),
        ]

    async def generate_onboarding_path(
        self,
        repo_id: str,
        commit_sha: Optional[str] = None,
        force_regenerate: bool = False,
    ) -> OnboardingPathResponse:
        repo, sha = self._resolve_repo_and_commit(repo_id, commit_sha)

        existing = (
            self._db.query(OnboardingPath)
            .filter(
                OnboardingPath.repository_id == repo.id,
                OnboardingPath.commit_sha == sha,
            )
            .first()
        )
        if existing and not force_regenerate:
            return OnboardingPathResponse(
                id=existing.id,
                repository_id=existing.repository_id,
                commit_sha=existing.commit_sha,
                graph_backed=bool(existing.graph_backed),
                overview=RepositoryOverview(**(existing.overview_json or {})),
                modules=[OnboardingModule(**m) for m in (existing.modules_json or [])],
                created_at=existing.created_at,
            )

        facts = self._load_repo_facts(repo, sha)
        overview = self._build_overview(facts)
        modules = self._build_modules(facts, overview)

        if existing:
            self._db.delete(existing)
            self._db.flush()

        row = OnboardingPath(
            repository_id=repo.id,
            commit_sha=sha,
            snapshot_id=facts["snapshot"].id if facts["snapshot"] else None,
            overview_json=overview.model_dump(),
            modules_json=[m.model_dump() for m in modules],
            lessons_json={},
            quizzes_json={},
            graph_backed=1 if facts["graph_backed"] else 0,
        )
        self._db.add(row)
        self._db.commit()
        self._db.refresh(row)

        return OnboardingPathResponse(
            id=row.id,
            repository_id=row.repository_id,
            commit_sha=row.commit_sha,
            graph_backed=bool(row.graph_backed),
            overview=overview,
            modules=modules,
            created_at=row.created_at,
        )

    async def _ensure_path_row(self, repo_id: str, commit_sha: Optional[str] = None) -> OnboardingPath:
        repo, sha = self._resolve_repo_and_commit(repo_id, commit_sha)
        row = (
            self._db.query(OnboardingPath)
            .filter(
                OnboardingPath.repository_id == repo.id,
                OnboardingPath.commit_sha == sha,
            )
            .first()
        )
        if not row:
            await self.generate_onboarding_path(repo.id, commit_sha=sha)
            row = (
                self._db.query(OnboardingPath)
                .filter(
                    OnboardingPath.repository_id == repo.id,
                    OnboardingPath.commit_sha == sha,
                )
                .first()
            )
        assert row is not None
        return row

    async def get_lesson(
        self,
        repo_id: str,
        module_id: str,
        commit_sha: Optional[str] = None,
    ) -> OnboardingLessonResponse:
        row = await self._ensure_path_row(repo_id, commit_sha)
        cached_lessons = dict(row.lessons_json or {})
        if module_id in cached_lessons:
            return OnboardingLessonResponse(**cached_lessons[module_id])

        modules = [OnboardingModule(**m) for m in (row.modules_json or [])]
        mod = next((m for m in modules if m.id == module_id), None)
        if not mod:
            raise ValueError(f"Onboarding module '{module_id}' not found")

        # Fetch code references from CodeChunk rows for the module's actual files
        code_refs: List[Dict[str, Any]] = []
        if mod.relevant_files:
            chunk_rows = (
                self._db.query(CodeChunk, CodeFile.path)
                .join(CodeFile, CodeChunk.file_id == CodeFile.id)
                .filter(
                    CodeChunk.repository_id == repo_id,
                    CodeFile.path.in_(mod.relevant_files),
                )
                .limit(6)
                .all()
            )
            for chunk, fpath in chunk_rows:
                code_refs.append({
                    "file_path": fpath,
                    "start_line": chunk.start_line,
                    "end_line": chunk.end_line,
                    "symbol": chunk.chunk_name,
                    "description": f"{chunk.chunk_type} {chunk.chunk_name or ''}".strip(),
                })

        # Enrich with GraphRetrievalService (graceful fallback if unavailable)
        from src.services.graph_retrieval_service import GraphRetrievalResult

        try:
            graph_res = self._graph_retriever.retrieve_context(
                repo_id=repo_id,
                query=f"{mod.title} {' '.join(mod.relevant_files[:3])}",
                commit_sha=row.commit_sha,
                max_nodes=12,
                max_edges=15,
            )
        except Exception as exc:
            logger.warning("Graph retrieval failed in get_lesson for %s/%s: %s", repo_id, module_id, exc)
            graph_res = GraphRetrievalResult(available=False)

        rel_lines = []
        for edge in (mod.graph_relationships or [])[:8]:
            rel_lines.append(
                f"- `{edge.get('source')}` --[{edge.get('relation')}]--> `{edge.get('target')}` "
                f"[{edge.get('confidence', 'EXTRACTED')}]"
                + (f" (`{edge.get('source_file')}`)" if edge.get("source_file") else "")
            )

        md_parts = [
            f"# {mod.title}",
            "",
            mod.explanation,
            "",
            "## Learning Objectives",
            *[f"- {obj}" for obj in mod.learning_objectives],
            "",
            "## Relevant Files",
            *[f"- `{f}`" for f in mod.relevant_files],
            "",
        ]
        if rel_lines:
            md_parts.extend(["## Graph Relationships", *rel_lines, ""])
        if graph_res.available and graph_res.formatted_context:
            md_parts.extend([graph_res.formatted_context, ""])
        if mod.practical_exercises:
            md_parts.extend(["## Practical Exercises", *[f"- {ex}" for ex in mod.practical_exercises]])

        lesson = OnboardingLessonResponse(
            module_id=mod.id,
            title=mod.title,
            commit_sha=row.commit_sha,
            content_markdown="\n".join(md_parts).strip(),
            code_references=code_refs,
            graph_relationships=mod.graph_relationships,
            practical_exercises=mod.practical_exercises,
            estimated_minutes=mod.estimated_minutes,
        )

        cached_lessons[module_id] = lesson.model_dump()
        row.lessons_json = cached_lessons
        self._db.commit()
        return lesson

    async def ask_question(
        self,
        repo_id: str,
        question: str,
        module_id: Optional[str] = None,
        commit_sha: Optional[str] = None,
    ) -> OnboardingAskResponse:
        repo, sha = self._resolve_repo_and_commit(repo_id, commit_sha)
        context_files: Optional[List[str]] = None
        if module_id:
            row = await self._ensure_path_row(repo.id, sha)
            mod = next((m for m in (row.modules_json or []) if m.get("id") == module_id), None)
            if mod and mod.get("relevant_files"):
                context_files = list(mod["relevant_files"])

        if self._vector_store is not None and self._llm is not None:
            rag = RAGPipeline(
                vector_store=self._vector_store,
                llm_service=self._llm,
                repo_id=repo.id,
                graph_retriever=self._graph_retriever,
                commit_sha=sha,
            )
            retrieval = await rag.retrieve(query=question, context_files=context_files)
            answer = await rag.generate(query=question, context=retrieval)
            sources = [
                {
                    "file": c.file_path,
                    "start_line": c.start_line,
                    "end_line": c.end_line,
                    "score": c.score,
                }
                for c in retrieval.chunks
            ]
            graph_meta = {
                "available": retrieval.diagnostics.graph_available,
                "nodes": retrieval.diagnostics.graph_nodes_count,
                "edges": retrieval.diagnostics.graph_edges_count,
                "extracted_edges": retrieval.diagnostics.graph_extracted_edges,
                "inferred_edges": retrieval.diagnostics.graph_inferred_edges,
            }
            return OnboardingAskResponse(
                question=question,
                answer=answer,
                intent=retrieval.intent,
                commit_sha=sha,
                sources=sources,
                graph_context=graph_meta,
            )

        # Fallback if vector_store/llm not supplied (e.g. graph-only query)
        from src.services.graph_retrieval_service import GraphRetrievalResult

        try:
            graph_res = self._graph_retriever.retrieve_context(
                repo_id=repo.id,
                query=question,
                commit_sha=sha,
            )
        except Exception as exc:
            logger.warning("Graph retrieval failed in ask_question for %s: %s", repo.id, exc)
            graph_res = GraphRetrievalResult(available=False)
        answer = (
            graph_res.formatted_context
            if graph_res.available and graph_res.formatted_context
            else "Graph and vector context did not contain enough information to answer this question."
        )
        return OnboardingAskResponse(
            question=question,
            answer=answer,
            intent="implementation",
            commit_sha=sha,
            sources=[],
            graph_context={
                "available": graph_res.available,
                "nodes": len(graph_res.nodes),
                "edges": len(graph_res.edges),
                "extracted_edges": graph_res.extracted_edge_count,
                "inferred_edges": graph_res.inferred_edge_count,
            },
        )

    async def get_or_generate_quiz(
        self,
        repo_id: str,
        module_id: str,
        commit_sha: Optional[str] = None,
        include_answers: bool = False,
    ) -> OnboardingQuizResponse:
        row = await self._ensure_path_row(repo_id, commit_sha)
        quizzes = dict(row.quizzes_json or {})

        if module_id not in quizzes:
            modules = [OnboardingModule(**m) for m in (row.modules_json or [])]
            mod = next((m for m in modules if m.id == module_id), None)
            if not mod:
                raise ValueError(f"Onboarding module '{module_id}' not found")

            questions = self._build_grounded_questions(mod)
            mod_challenge = {
                "id": f"{module_id}_change",
                "title": f"Small Change Challenge: {mod.title}",
                "target_file": mod.relevant_files[0] if mod.relevant_files else None,
                "prompt": (
                    mod.practical_exercises[0]
                    if mod.practical_exercises
                    else "Add a small unit test or docstring improvement and verify existing tests."
                ),
            }
            quizzes[module_id] = {
                "questions": [q.model_dump() for q in questions],
                "modification_challenge": mod_challenge,
            }
            row.quizzes_json = quizzes
            self._db.commit()

        stored = quizzes[module_id]
        q_models = []
        for q in stored.get("questions", []):
            item = OnboardingQuizQuestion(**q)
            if not include_answers:
                item.correct_option_index = None
                item.explanation = None
            q_models.append(item)

        return OnboardingQuizResponse(
            repository_id=repo_id,
            commit_sha=row.commit_sha,
            module_id=module_id,
            questions=q_models,
            modification_challenge=stored.get("modification_challenge"),
        )

    def _build_grounded_questions(self, mod: OnboardingModule) -> List[OnboardingQuizQuestion]:
        files = mod.relevant_files or ["README.md"]
        symbols = mod.symbols or []
        rels = mod.graph_relationships or []

        questions: List[OnboardingQuizQuestion] = [
            OnboardingQuizQuestion(
                id=f"{mod.id}_q1_nav",
                category="code_navigation",
                question=f"Which of these files is directly covered in the '{mod.title}' module?",
                options=[files[0], "nonexistent/placeholder_a.xyz", "nonexistent/placeholder_b.xyz", "nonexistent/placeholder_c.xyz"],
                related_files=[files[0]],
                correct_option_index=0,
                explanation=f"`{files[0]}` was identified in the repository index for `{mod.title}`.",
            ),
            OnboardingQuizQuestion(
                id=f"{mod.id}_q2_arch",
                category="architecture",
                question=f"What is a primary learning objective of '{mod.title}'?",
                options=[
                    "Configure unrelated external billing webhooks",
                    mod.learning_objectives[0] if mod.learning_objectives else mod.title,
                    "Replace the database engine with raw CSV files",
                    "Disable all automated tests",
                ],
                related_files=files[:2],
                correct_option_index=1,
                explanation=f"The module focuses on: {mod.learning_objectives[0] if mod.learning_objectives else mod.title}.",
            ),
        ]

        if rels:
            r0 = rels[0]
            questions.append(
                OnboardingQuizQuestion(
                    id=f"{mod.id}_q3_rel",
                    category="function_relationship",
                    question=(
                        f"According to the stored graph ({r0.get('confidence', 'EXTRACTED')}), "
                        f"what relationship connects `{r0.get('source')}` to `{r0.get('target')}`?"
                    ),
                    options=[
                        str(r0.get("relation", "calls")),
                        "deletes_table",
                        "deploys_kubernetes_pod",
                        "bypasses_auth",
                    ],
                    related_files=[r0["source_file"]] if r0.get("source_file") else files[:1],
                    correct_option_index=0,
                    explanation=(
                        f"`{r0.get('source')}` --[{r0.get('relation')}]--> `{r0.get('target')}` "
                        f"with confidence `{r0.get('confidence', 'EXTRACTED')}`."
                    ),
                )
            )
        elif symbols:
            questions.append(
                OnboardingQuizQuestion(
                    id=f"{mod.id}_q3_sym",
                    category="multiple_choice",
                    question=f"Which symbol is part of '{mod.title}' in this repository?",
                    options=[symbols[0], "fake_symbol_alpha()", "fake_symbol_beta()", "fake_symbol_gamma()"],
                    related_files=files[:1],
                    correct_option_index=0,
                    explanation=f"`{symbols[0]}` was extracted from the repository for this module.",
                )
            )

        return questions

    async def submit_quiz(
        self,
        repo_id: str,
        module_id: str,
        answers: List[int],
        commit_sha: Optional[str] = None,
        user_id: str = "default",
    ) -> OnboardingQuizSubmitResponse:
        row = await self._ensure_path_row(repo_id, commit_sha)
        quiz = await self.get_or_generate_quiz(repo_id, module_id, commit_sha=row.commit_sha, include_answers=True)
        total = len(quiz.questions)
        if total == 0:
            raise ValueError("Quiz has no questions")

        correct = 0
        feedback: List[Dict[str, Any]] = []
        for idx, q in enumerate(quiz.questions):
            chosen = answers[idx] if idx < len(answers) else -1
            is_correct = chosen == q.correct_option_index
            if is_correct:
                correct += 1
            feedback.append({
                "question_id": q.id,
                "chosen_index": chosen,
                "correct_option_index": q.correct_option_index,
                "is_correct": is_correct,
                "explanation": q.explanation,
            })

        score = round(correct / total, 4)
        progress = self._get_or_create_progress(repo_id, row.commit_sha, user_id)
        scores = dict(progress.quiz_scores or {})
        scores[module_id] = {
            "score": score,
            "correct": correct,
            "total": total,
            "answers": answers,
        }
        progress.quiz_scores = scores
        self._db.commit()

        # Reuse GamificationService
        try:
            self._gamification.record_quiz_complete(repo_id, module_id, score)
        except Exception as exc:
            logger.warning("Gamification quiz record skipped: %s", exc)

        return OnboardingQuizSubmitResponse(
            module_id=module_id,
            commit_sha=row.commit_sha,
            score=score,
            correct_count=correct,
            total_questions=total,
            feedback=feedback,
        )

    def _get_or_create_progress(
        self,
        repo_id: str,
        commit_sha: str,
        user_id: str = "default",
    ) -> OnboardingProgress:
        row = (
            self._db.query(OnboardingProgress)
            .filter(
                OnboardingProgress.repository_id == repo_id,
                OnboardingProgress.commit_sha == commit_sha,
                OnboardingProgress.user_id == user_id,
            )
            .first()
        )
        if not row:
            row = OnboardingProgress(
                repository_id=repo_id,
                commit_sha=commit_sha,
                user_id=user_id,
                completed_modules=[],
                quiz_scores={},
                completed_challenges=[],
            )
            self._db.add(row)
            self._db.commit()
            self._db.refresh(row)
        return row

    def get_progress(
        self,
        repo_id: str,
        commit_sha: Optional[str] = None,
        user_id: str = "default",
    ) -> OnboardingProgressResponse:
        _, sha = self._resolve_repo_and_commit(repo_id, commit_sha)
        row = self._get_or_create_progress(repo_id, sha, user_id)
        return OnboardingProgressResponse(
            repository_id=repo_id,
            commit_sha=sha,
            user_id=user_id,
            completed_modules=list(row.completed_modules or []),
            quiz_scores=dict(row.quiz_scores or {}),
            completed_challenges=list(row.completed_challenges or []),
        )

    def complete_module(
        self,
        repo_id: str,
        module_id: str,
        commit_sha: Optional[str] = None,
        user_id: str = "default",
        time_spent_seconds: int = 0,
    ) -> OnboardingProgressResponse:
        _, sha = self._resolve_repo_and_commit(repo_id, commit_sha)
        row = self._get_or_create_progress(repo_id, sha, user_id)
        completed = list(row.completed_modules or [])
        if module_id not in completed:
            completed.append(module_id)
            row.completed_modules = completed
            self._db.commit()
            try:
                self._gamification.record_lesson_complete(
                    repo_id=repo_id,
                    lesson_id=module_id,
                    time_spent_seconds=time_spent_seconds,
                    persona="new_hire",
                    module_id=module_id,
                )
            except Exception as exc:
                logger.warning("Gamification lesson record skipped: %s", exc)
        return self.get_progress(repo_id, commit_sha=sha, user_id=user_id)

    def complete_challenge(
        self,
        repo_id: str,
        challenge_id: str,
        commit_sha: Optional[str] = None,
        user_id: str = "default",
        used_hint: bool = False,
    ) -> OnboardingProgressResponse:
        _, sha = self._resolve_repo_and_commit(repo_id, commit_sha)
        row = self._get_or_create_progress(repo_id, sha, user_id)
        completed = list(row.completed_challenges or [])
        if challenge_id not in completed:
            completed.append(challenge_id)
            row.completed_challenges = completed
            self._db.commit()
            try:
                self._gamification.record_challenge_complete(repo_id=repo_id, used_hint=used_hint)
            except Exception as exc:
                logger.warning("Gamification challenge record skipped: %s", exc)
        return self.get_progress(repo_id, commit_sha=sha, user_id=user_id)
