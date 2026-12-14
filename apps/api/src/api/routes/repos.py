"""
Repository management endpoints.
"""

import asyncio
import json
import logging

from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from src.core.auth import get_current_user_or_demo, require_repo_access, resolve_repo_github_token
from src.core.demo_mode import (
    assert_demo_repo_mutation_allowed,
    get_demo_repository,
    is_demo_mode,
)
from src.core.github.repo_manager import RepoManager
from src.dependencies import get_db, get_graph_store, get_session_factory, get_vector_store, resolve_dependency
from src.models.database import IndexingStatus, Repository, User
from src.models.schemas import RepoCreate, RepoListResponse, RepoResponse
from src.services.indexing_service import IndexingService

router = APIRouter()
logger = logging.getLogger(__name__)

# Ceiling on a single SSE progress subscription; clients reconnect if they still care.
_PROGRESS_STREAM_TIMEOUT_SECONDS = 15 * 60


def run_indexing_task(repo_id: str):
    """Run async indexing in a new event loop with fresh DB session."""
    async def _run():
        # Create fresh session for background task
        SessionLocal = get_session_factory()
        db = SessionLocal()
        try:
            service = IndexingService(db)
            await service.index_repository(repo_id)
        except Exception as e:
            logger.error(f"Background indexing failed: {e}", exc_info=True)
        finally:
            db.close()

    # Run in new event loop
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(_run())
    finally:
        loop.close()


@router.post("/", response_model=RepoResponse)
async def create_repository(
    repo: RepoCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user_or_demo),
):
    """
    Add a new repository for indexing.
    Returns immediately, indexing happens in background.
    """
    assert_demo_repo_mutation_allowed("import")

    # Parse and validate GitHub URL
    repo_manager = RepoManager()
    try:
        repo_manager.validate_github_url(str(repo.github_url))
        owner, name = repo_manager.parse_github_url(str(repo.github_url))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    owner_id = current_user.id if current_user else None

    # Check if already exists for this owner
    existing_q = db.query(Repository).filter(
        Repository.github_owner == owner,
        Repository.github_name == name,
    )
    if owner_id is not None:
        existing_q = existing_q.filter(Repository.owner_id == owner_id)
    else:
        existing_q = existing_q.filter(Repository.owner_id.is_(None))
    existing = existing_q.first()

    if existing:
        if existing.status in {IndexingStatus.FAILED, IndexingStatus.PARTIAL}:
            # Allow re-indexing failed or partially-indexed repos
            existing.status = IndexingStatus.PENDING
            existing.indexing_error = None
            db.commit()
            # Use proper sync wrapper for async task
            background_tasks.add_task(run_indexing_task, existing.id)
            return existing
        raise HTTPException(
            status_code=409,
            detail=f"Repository already exists with status: {existing.status}"
        )

    # Auto-detect default branch if not specified
    branch = repo.branch
    if not branch:
        user_token, allow_server = resolve_repo_github_token(db, owner_id)
        branch = await repo_manager.get_default_branch(
            str(repo.github_url),
            github_token=user_token,
            allow_server_token=allow_server,
        )
        logger.info(f"Auto-detected default branch: {branch}")

    # Create new repository record owned by the authenticated user
    db_repo = Repository(
        owner_id=owner_id,
        github_url=str(repo.github_url),
        github_owner=owner,
        github_name=name,
        default_branch=branch,
        status=IndexingStatus.PENDING,
    )
    db.add(db_repo)
    db.commit()
    db.refresh(db_repo)

    # Start indexing in background with sync wrapper
    background_tasks.add_task(run_indexing_task, db_repo.id)

    return db_repo


@router.get("/", response_model=RepoListResponse)
async def list_repositories(
    skip: int = 0,
    limit: int = 20,
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user_or_demo),
):
    """List repositories owned by the authenticated user (or featured repo in demo mode)."""
    if is_demo_mode():
        demo_repo = get_demo_repository(db)
        if demo_repo:
            return RepoListResponse(repositories=[demo_repo], total=1)
        return RepoListResponse(repositories=[], total=0)

    assert current_user is not None
    query = db.query(Repository).filter(Repository.owner_id == current_user.id)
    total = query.count()
    repos = query.offset(skip).limit(limit).all()

    return RepoListResponse(repositories=repos, total=total)


@router.get("/{repo_id}", response_model=RepoResponse)
async def get_repository(
    repo_id: str,
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user_or_demo),
):
    """Get repository details."""
    return require_repo_access(db, repo_id, current_user)


@router.get("/{repo_id}/progress")
async def get_indexing_progress(
    repo_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user_or_demo),
):
    """Stream indexing progress updates via SSE."""
    require_repo_access(db, repo_id, current_user)

    async def progress_stream():
        """
        SSE progress events.

        Bounded and disconnect-aware: the previous version looped forever with no client
        check and no ceiling, so a repository stuck mid-index held an open response (and
        its database session) indefinitely, once per browser tab.
        """
        indexing_service = IndexingService(db)
        deadline = asyncio.get_event_loop().time() + _PROGRESS_STREAM_TIMEOUT_SECONDS
        last_payload = None

        while True:
            if await request.is_disconnected():
                break

            progress = await indexing_service.get_progress(repo_id)

            # Only emit on change; a 1s poll of an unchanged value is pure noise.
            payload = json.dumps(progress, sort_keys=True)
            if payload != last_payload:
                last_payload = payload
                yield f"data: {payload}\n\n"

            if progress.get("status") in ("completed", "failed"):
                break

            if asyncio.get_event_loop().time() > deadline:
                yield (
                    'data: {"type": "timeout", "message": '
                    '"Progress stream timed out; reconnect to continue watching."}\n\n'
                )
                break

            await asyncio.sleep(1)

    return StreamingResponse(
        progress_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
        }
    )


@router.delete("/{repo_id}")
async def delete_repository(
    repo_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user_or_demo),
):
    """Delete a repository and all associated data."""
    assert_demo_repo_mutation_allowed("delete")
    repo = require_repo_access(db, repo_id, current_user)

    # Delete from vector store only after authorization; missing AI credentials
    # must not block an authorized user from deleting their repository.
    try:
        vector_store = resolve_dependency(request, get_vector_store)
        await vector_store.delete_collection(repo_id)
    except Exception as exc:
        logger.warning("Skipping vector store cleanup for %s: %s", repo_id, exc)

    # Remove the Neo4j projection before the SQL rows go, so a failure here leaves the
    # authoritative data intact and retryable rather than orphaning a subgraph.
    graph_store = get_graph_store()
    if graph_store is not None:
        try:
            await graph_store.delete_repository(repo_id)
        except Exception as exc:
            logger.warning("Failed to delete Neo4j subgraph for %s: %s", repo_id, exc)

    # Delete from database (cascades to files, chunks, dependencies and chat sessions)
    db.delete(repo)
    db.commit()

    # Clean up local files
    repo_manager = RepoManager()
    await repo_manager.cleanup_local_repo(repo.local_path)

    return {"status": "deleted", "repo_id": repo_id}


@router.get("/{repo_id}/files/content")
async def get_repo_file_content(
    repo_id: str,
    path: str,
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user_or_demo),
):
    """Get content of a specific file."""
    repo = require_repo_access(db, repo_id, current_user)

    repo_manager = RepoManager()
    try:
        content = await repo_manager.get_file_content(
            repo.github_owner,
            repo.github_name,
            path,
            tenant_id=repo.owner_id,
        )
        return {"content": content}
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="File not found")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to read file: {e}")
        raise HTTPException(status_code=500, detail="Failed to read file content")


@router.post("/demo/seed")
async def seed_demo_repository(
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """
    Seed a demo repository for immediate exploration.
    Returns the demo repo if it exists, or creates and indexes it.
    """
    if not is_demo_mode():
        raise HTTPException(status_code=403, detail="Demo seeding is only available in DEMO_MODE")

    from src.demo.seed_demo import DEMO_REPO

    # Check if already exists
    existing = db.query(Repository).filter(
        Repository.github_owner == DEMO_REPO["owner"],
        Repository.github_name == DEMO_REPO["name"]
    ).first()

    if existing:
        if existing.status == IndexingStatus.COMPLETED:
            return {"status": "ready", "repo_id": existing.id, "message": "Demo repository ready"}
        elif existing.status == IndexingStatus.FAILED:
            # Re-trigger indexing
            existing.status = IndexingStatus.PENDING
            existing.indexing_error = None
            db.commit()
            background_tasks.add_task(run_indexing_task, existing.id)
            return {"status": "indexing", "repo_id": existing.id, "message": "Re-indexing demo repository"}
        else:
            return {"status": existing.status, "repo_id": existing.id, "message": f"Demo repository {existing.status}"}

    # Create new demo repo
    repo = Repository(
        github_url=DEMO_REPO["github_url"],
        github_owner=DEMO_REPO["owner"],
        github_name=DEMO_REPO["name"],
        default_branch=DEMO_REPO.get("branch", "main"),
        description=DEMO_REPO["description"],
        status=IndexingStatus.PENDING,
    )
    db.add(repo)
    db.commit()
    db.refresh(repo)

    # Start indexing in background
    background_tasks.add_task(run_indexing_task, repo.id)

    return {"status": "indexing", "repo_id": repo.id, "message": "Demo repository created and indexing started"}
