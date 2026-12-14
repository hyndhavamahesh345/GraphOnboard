"""Pydantic schemas for Phase 3 AI Codebase Onboarding Assistant."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class OnboardingEvidence(BaseModel):
    file_path: str
    symbol: Optional[str] = None
    source_location: Optional[str] = None
    relation: Optional[str] = None
    confidence: Optional[str] = None


class RepositoryOverview(BaseModel):
    summary: str
    technologies: List[str] = Field(default_factory=list)
    architectural_components: List[Dict[str, Any]] = Field(default_factory=list)
    entry_points: List[str] = Field(default_factory=list)
    important_files: List[str] = Field(default_factory=list)
    reading_order: List[str] = Field(default_factory=list)
    evidence: List[OnboardingEvidence] = Field(default_factory=list)


class OnboardingModule(BaseModel):
    id: str
    order: int
    title: str
    learning_objectives: List[str] = Field(default_factory=list)
    explanation: str
    relevant_files: List[str] = Field(default_factory=list)
    symbols: List[str] = Field(default_factory=list)
    graph_relationships: List[Dict[str, Any]] = Field(default_factory=list)
    practical_exercises: List[str] = Field(default_factory=list)
    estimated_minutes: int = 15


class OnboardingPathResponse(BaseModel):
    id: str
    repository_id: str
    commit_sha: str
    graph_backed: bool = True
    overview: RepositoryOverview
    modules: List[OnboardingModule] = Field(default_factory=list)
    created_at: Optional[datetime] = None


class OnboardingLessonResponse(BaseModel):
    module_id: str
    title: str
    commit_sha: str
    content_markdown: str
    code_references: List[Dict[str, Any]] = Field(default_factory=list)
    graph_relationships: List[Dict[str, Any]] = Field(default_factory=list)
    practical_exercises: List[str] = Field(default_factory=list)
    estimated_minutes: int = 15


class OnboardingAskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000)
    module_id: Optional[str] = None
    commit_sha: Optional[str] = None


class OnboardingAskResponse(BaseModel):
    question: str
    answer: str
    intent: str
    commit_sha: Optional[str] = None
    sources: List[Dict[str, Any]] = Field(default_factory=list)
    graph_context: Dict[str, Any] = Field(default_factory=dict)


class OnboardingQuizQuestion(BaseModel):
    id: str
    category: str = "multiple_choice"
    question: str
    options: List[str] = Field(default_factory=list)
    related_files: List[str] = Field(default_factory=list)
    correct_option_index: Optional[int] = None
    explanation: Optional[str] = None


class OnboardingQuizResponse(BaseModel):
    repository_id: str
    commit_sha: str
    module_id: str
    questions: List[OnboardingQuizQuestion] = Field(default_factory=list)
    modification_challenge: Optional[Dict[str, Any]] = None


class OnboardingQuizSubmitRequest(BaseModel):
    answers: List[int]
    commit_sha: Optional[str] = None
    user_id: str = "default"


class OnboardingQuizSubmitResponse(BaseModel):
    module_id: str
    commit_sha: str
    score: float
    correct_count: int
    total_questions: int
    feedback: List[Dict[str, Any]] = Field(default_factory=list)


class OnboardingProgressResponse(BaseModel):
    repository_id: str
    commit_sha: str
    user_id: str
    completed_modules: List[str] = Field(default_factory=list)
    quiz_scores: Dict[str, Any] = Field(default_factory=dict)
    completed_challenges: List[str] = Field(default_factory=list)


class CompleteOnboardingModuleRequest(BaseModel):
    commit_sha: Optional[str] = None
    user_id: str = "default"
    time_spent_seconds: int = 0


class CompleteOnboardingChallengeRequest(BaseModel):
    commit_sha: Optional[str] = None
    user_id: str = "default"
    used_hint: bool = False
