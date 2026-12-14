"""
Phase 3: AI Codebase Onboarding Assistant API endpoints.
"""

from __future__ import annotations

import logging
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from src.core.auth import get_current_user_or_demo, require_repo_access
from src.dependencies import get_db, get_llm_service, get_vector_store
from src.models.database import User
from src.models.onboarding import (
    CompleteOnboardingChallengeRequest,
    CompleteOnboardingModuleRequest,
    OnboardingAskRequest,
    OnboardingAskResponse,
    OnboardingLessonResponse,
    OnboardingModule,
    OnboardingPathResponse,
    OnboardingProgressResponse,
    OnboardingQuizResponse,
    OnboardingQuizSubmitRequest,
    OnboardingQuizSubmitResponse,
    RepositoryOverview,
)
from src.services.onboarding_service import OnboardingService

router = APIRouter(tags=["onboarding"])
logger = logging.getLogger(__name__)


class GenerateOnboardingRequest(BaseModel):
    commit_sha: Optional[str] = None
    force_regenerate: bool = False


def get_onboarding_service(db: Session = Depends(get_db)) -> OnboardingService:
    llm = None
    vector_store = None
    try:
        llm = get_llm_service()
    except Exception as exc:
        logger.debug("LLM unavailable for onboarding service: %s", exc)
    try:
        vector_store = get_vector_store()
    except Exception as exc:
        logger.debug("Vector store unavailable for onboarding service: %s", exc)
    return OnboardingService(db=db, llm=llm, vector_store=vector_store)


@router.post("/{repo_id}/onboarding/generate", response_model=OnboardingPathResponse)
async def generate_onboarding_path(
    repo_id: str,
    request: GenerateOnboardingRequest = GenerateOnboardingRequest(),
    db: Session = Depends(get_db),
    service: OnboardingService = Depends(get_onboarding_service),
    current_user: Optional[User] = Depends(get_current_user_or_demo),
):
    """Generate (or return cached) commit-isolated Graphify onboarding path."""
    require_repo_access(db, repo_id, current_user)
    try:
        return await service.generate_onboarding_path(
            repo_id=repo_id,
            commit_sha=request.commit_sha,
            force_regenerate=request.force_regenerate,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/{repo_id}/onboarding/overview", response_model=RepositoryOverview)
async def get_onboarding_overview(
    repo_id: str,
    commit_sha: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    service: OnboardingService = Depends(get_onboarding_service),
    current_user: Optional[User] = Depends(get_current_user_or_demo),
):
    """Retrieve repository overview with file and Graphify evidence."""
    require_repo_access(db, repo_id, current_user)
    try:
        path = await service.generate_onboarding_path(repo_id=repo_id, commit_sha=commit_sha)
        return path.overview
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/{repo_id}/onboarding/modules", response_model=List[OnboardingModule])
async def get_onboarding_modules(
    repo_id: str,
    commit_sha: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    service: OnboardingService = Depends(get_onboarding_service),
    current_user: Optional[User] = Depends(get_current_user_or_demo),
):
    """Retrieve the 8 structured onboarding modules for the repository."""
    require_repo_access(db, repo_id, current_user)
    try:
        path = await service.generate_onboarding_path(repo_id=repo_id, commit_sha=commit_sha)
        return path.modules
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/{repo_id}/onboarding/modules/{module_id}", response_model=OnboardingLessonResponse)
async def get_onboarding_lesson(
    repo_id: str,
    module_id: str,
    commit_sha: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    service: OnboardingService = Depends(get_onboarding_service),
    current_user: Optional[User] = Depends(get_current_user_or_demo),
):
    """Retrieve detailed lesson content, code references, and graph relationships for a module."""
    require_repo_access(db, repo_id, current_user)
    try:
        return await service.get_lesson(repo_id=repo_id, module_id=module_id, commit_sha=commit_sha)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{repo_id}/onboarding/ask", response_model=OnboardingAskResponse)
async def ask_onboarding_question(
    repo_id: str,
    request: OnboardingAskRequest,
    db: Session = Depends(get_db),
    service: OnboardingService = Depends(get_onboarding_service),
    current_user: Optional[User] = Depends(get_current_user_or_demo),
):
    """Interactive code exploration using Graphify + RAG."""
    require_repo_access(db, repo_id, current_user)
    try:
        return await service.ask_question(
            repo_id=repo_id,
            question=request.question,
            module_id=request.module_id,
            commit_sha=request.commit_sha,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/{repo_id}/onboarding/modules/{module_id}/quiz", response_model=OnboardingQuizResponse)
async def get_onboarding_quiz(
    repo_id: str,
    module_id: str,
    commit_sha: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    service: OnboardingService = Depends(get_onboarding_service),
    current_user: Optional[User] = Depends(get_current_user_or_demo),
):
    """Retrieve repository-grounded quiz questions and modification challenge for a module."""
    require_repo_access(db, repo_id, current_user)
    try:
        return await service.get_or_generate_quiz(
            repo_id=repo_id,
            module_id=module_id,
            commit_sha=commit_sha,
            include_answers=False,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{repo_id}/onboarding/modules/{module_id}/quiz/submit", response_model=OnboardingQuizSubmitResponse)
async def submit_onboarding_quiz(
    repo_id: str,
    module_id: str,
    request: OnboardingQuizSubmitRequest,
    db: Session = Depends(get_db),
    service: OnboardingService = Depends(get_onboarding_service),
    current_user: Optional[User] = Depends(get_current_user_or_demo),
):
    """Evaluate quiz answers, persist score for the authenticated user, and award XP."""
    require_repo_access(db, repo_id, current_user)
    effective_user_id = current_user.id if current_user else "demo"
    try:
        return await service.submit_quiz(
            repo_id=repo_id,
            module_id=module_id,
            answers=request.answers,
            commit_sha=request.commit_sha,
            user_id=effective_user_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/{repo_id}/onboarding/progress", response_model=OnboardingProgressResponse)
async def get_onboarding_progress(
    repo_id: str,
    commit_sha: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    service: OnboardingService = Depends(get_onboarding_service),
    current_user: Optional[User] = Depends(get_current_user_or_demo),
):
    """Retrieve persisted onboarding progress for the authenticated user and commit SHA."""
    require_repo_access(db, repo_id, current_user)
    effective_user_id = current_user.id if current_user else "demo"
    try:
        return service.get_progress(repo_id=repo_id, commit_sha=commit_sha, user_id=effective_user_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{repo_id}/onboarding/modules/{module_id}/complete", response_model=OnboardingProgressResponse)
async def complete_onboarding_module(
    repo_id: str,
    module_id: str,
    request: CompleteOnboardingModuleRequest = CompleteOnboardingModuleRequest(),
    db: Session = Depends(get_db),
    service: OnboardingService = Depends(get_onboarding_service),
    current_user: Optional[User] = Depends(get_current_user_or_demo),
):
    """Mark an onboarding module complete for the authenticated user and award XP."""
    require_repo_access(db, repo_id, current_user)
    effective_user_id = current_user.id if current_user else "demo"
    try:
        return service.complete_module(
            repo_id=repo_id,
            module_id=module_id,
            commit_sha=request.commit_sha,
            user_id=effective_user_id,
            time_spent_seconds=request.time_spent_seconds,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{repo_id}/onboarding/challenges/{challenge_id}/complete", response_model=OnboardingProgressResponse)
async def complete_onboarding_challenge(
    repo_id: str,
    challenge_id: str,
    request: CompleteOnboardingChallengeRequest = CompleteOnboardingChallengeRequest(),
    db: Session = Depends(get_db),
    service: OnboardingService = Depends(get_onboarding_service),
    current_user: Optional[User] = Depends(get_current_user_or_demo),
):
    """Mark an onboarding challenge complete for the authenticated user and award XP."""
    require_repo_access(db, repo_id, current_user)
    effective_user_id = current_user.id if current_user else "demo"
    try:
        return service.complete_challenge(
            repo_id=repo_id,
            challenge_id=challenge_id,
            commit_sha=request.commit_sha,
            user_id=effective_user_id,
            used_hint=request.used_hint,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
