'use client';

import React, { useCallback, useEffect, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import {
    AlertCircle,
    Award,
    CheckCircle2,
    Clock,
    Compass,
    FileCode,
    HelpCircle,
    Loader2,
    MessageSquare,
    Network,
    RefreshCw,
    Send,
    Sparkles,
    Terminal,
} from 'lucide-react';
import {
    api,
    type GraphifyStatusResponse,
    type OnboardingAskResponse,
    type OnboardingLessonResponse,
    type OnboardingModule,
    type OnboardingPathResponse,
    type OnboardingProgressResponse,
    type OnboardingQuizResponse,
    type OnboardingQuizSubmitResponse,
} from '@/lib/api-client';

interface OnboardingDashboardProps {
    repoId: string;
    onOpenGraphTab?: () => void;
    onProgressUpdated?: () => void;
}

export function OnboardingDashboard({
    repoId,
    onOpenGraphTab,
    onProgressUpdated,
}: OnboardingDashboardProps) {
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [regenerating, setRegenerating] = useState(false);

    const [graphifyStatus, setGraphifyStatus] = useState<GraphifyStatusResponse | null>(null);
    const [path, setPath] = useState<OnboardingPathResponse | null>(null);
    const [progress, setProgress] = useState<OnboardingProgressResponse | null>(null);

    // Active module modal/panel state
    const [activeModule, setActiveModule] = useState<OnboardingModule | null>(null);
    const [panelTab, setPanelTab] = useState<'lesson' | 'quiz' | 'ask'>('lesson');
    const [lesson, setLesson] = useState<OnboardingLessonResponse | null>(null);
    const [loadingLesson, setLoadingLesson] = useState(false);

    // Quiz state
    const [quiz, setQuiz] = useState<OnboardingQuizResponse | null>(null);
    const [loadingQuiz, setLoadingQuiz] = useState(false);
    const [selectedAnswers, setSelectedAnswers] = useState<Record<number, number>>({});
    const [quizResult, setQuizResult] = useState<OnboardingQuizSubmitResponse | null>(null);
    const [submittingQuiz, setSubmittingQuiz] = useState(false);

    // Inline Q&A state
    const [question, setQuestion] = useState('');
    const [asking, setAsking] = useState(false);
    const [askResult, setAskResult] = useState<OnboardingAskResponse | null>(null);

    const loadAll = useCallback(async (forceRegenerate = false) => {
        if (forceRegenerate) setRegenerating(true);
        else setLoading(true);
        setError(null);

        try {
            const [statusRes, pathRes] = await Promise.all([
                api.getGraphifyStatus(repoId).catch(() => null),
                api.generateOnboardingPath(repoId, { forceRegenerate }),
            ]);
            setGraphifyStatus(statusRes);
            setPath(pathRes);

            const progRes = await api
                .getOnboardingProgress(repoId, { commitSha: pathRes.commit_sha })
                .catch(() => null);
            setProgress(progRes);
        } catch (err) {
            setError(err instanceof Error ? err.message : 'Failed to load onboarding dashboard');
        } finally {
            setLoading(false);
            setRegenerating(false);
        }
    }, [repoId]);

    useEffect(() => {
        loadAll(false);
    }, [loadAll]);

    const openModule = async (mod: OnboardingModule, initialTab: 'lesson' | 'quiz' | 'ask' = 'lesson') => {
        setActiveModule(mod);
        setPanelTab(initialTab);
        setLesson(null);
        setQuiz(null);
        setQuizResult(null);
        setSelectedAnswers({});
        setAskResult(null);

        if (initialTab === 'lesson') {
            setLoadingLesson(true);
            try {
                const data = await api.getOnboardingLesson(repoId, mod.id, path?.commit_sha);
                setLesson(data);
            } catch (err) {
                console.error('Failed to load lesson:', err);
            } finally {
                setLoadingLesson(false);
            }
        } else if (initialTab === 'quiz') {
            await loadQuiz(mod.id);
        }
    };

    const loadQuiz = async (moduleId: string) => {
        setLoadingQuiz(true);
        try {
            const q = await api.getOnboardingQuiz(repoId, moduleId, path?.commit_sha);
            setQuiz(q);
        } catch (err) {
            console.error('Failed to load quiz:', err);
        } finally {
            setLoadingQuiz(false);
        }
    };

    const handleTabSwitch = async (tab: 'lesson' | 'quiz' | 'ask') => {
        setPanelTab(tab);
        if (!activeModule) return;
        if (tab === 'lesson' && !lesson && !loadingLesson) {
            setLoadingLesson(true);
            try {
                setLesson(await api.getOnboardingLesson(repoId, activeModule.id, path?.commit_sha));
            } finally {
                setLoadingLesson(false);
            }
        } else if (tab === 'quiz' && !quiz && !loadingQuiz) {
            await loadQuiz(activeModule.id);
        }
    };

    const handleCompleteModule = async (moduleId: string) => {
        try {
            const updated = await api.completeOnboardingModule(repoId, moduleId, {
                commitSha: path?.commit_sha,
            });
            setProgress(updated);
            onProgressUpdated?.();
        } catch (err) {
            console.error('Failed to complete module:', err);
        }
    };

    const handleCompleteChallenge = async (challengeId: string) => {
        try {
            const updated = await api.completeOnboardingChallenge(repoId, challengeId, {
                commitSha: path?.commit_sha,
            });
            setProgress(updated);
            onProgressUpdated?.();
        } catch (err) {
            console.error('Failed to complete challenge:', err);
        }
    };

    const handleSubmitQuiz = async () => {
        if (!activeModule || !quiz) return;
        setSubmittingQuiz(true);
        try {
            const answers = quiz.questions.map((_, idx) => selectedAnswers[idx] ?? -1);
            const result = await api.submitOnboardingQuiz(repoId, activeModule.id, answers, {
                commitSha: path?.commit_sha,
            });
            setQuizResult(result);
            const updated = await api.getOnboardingProgress(repoId, { commitSha: path?.commit_sha });
            setProgress(updated);
            onProgressUpdated?.();
        } catch (err) {
            console.error('Failed to submit quiz:', err);
        } finally {
            setSubmittingQuiz(false);
        }
    };

    const handleAsk = async (e: React.FormEvent) => {
        e.preventDefault();
        if (!question.trim() || asking) return;
        setAsking(true);
        try {
            const res = await api.askOnboardingQuestion(repoId, question.trim(), {
                moduleId: activeModule?.id,
                commitSha: path?.commit_sha,
            });
            setAskResult(res);
        } catch (err) {
            console.error('Failed to ask onboarding question:', err);
        } finally {
            setAsking(false);
        }
    };

    if (loading) {
        return (
            <div className="space-y-4">
                <div className="h-28 animate-pulse rounded-2xl border border-slate-800 bg-slate-900/60" />
                <div className="grid gap-4 md:grid-cols-2">
                    {[1, 2, 3, 4].map((i) => (
                        <div key={i} className="h-36 animate-pulse rounded-xl border border-slate-800 bg-slate-900/50" />
                    ))}
                </div>
            </div>
        );
    }

    if (error || !path) {
        return (
            <div className="rounded-2xl border border-rose-500/30 bg-rose-950/20 p-6 text-center">
                <AlertCircle className="mx-auto mb-3 h-8 w-8 text-rose-400" />
                <p className="text-sm font-medium text-rose-200">{error || 'Onboarding data unavailable.'}</p>
                <button
                    onClick={() => loadAll(false)}
                    className="mt-4 inline-flex items-center gap-2 rounded-lg border border-rose-500/40 bg-rose-500/10 px-4 py-1.5 text-xs font-medium text-rose-200 hover:bg-rose-500/20"
                >
                    <RefreshCw size={14} />
                    Retry
                </button>
            </div>
        );
    }

    const latestSnap = graphifyStatus?.latest;
    const completedSet = new Set(progress?.completed_modules ?? []);
    const completionPct = path.modules.length
        ? Math.round((completedSet.size / path.modules.length) * 100)
        : 0;

    return (
        <div className="space-y-8">
            {/* Repository Intelligence Header */}
            <section className="rounded-2xl border border-slate-800 bg-slate-900/70 p-6">
                <div className="flex flex-wrap items-start justify-between gap-4">
                    <div>
                        <div className="flex items-center gap-2">
                            <Sparkles size={18} className="text-indigo-400" />
                            <h2 className="text-lg font-semibold text-white">Repository Intelligence</h2>
                            <span className="rounded-full border border-slate-700 bg-slate-950 px-2.5 py-0.5 font-mono text-[11px] text-slate-300">
                                {path.commit_sha.slice(0, 8)}
                            </span>
                        </div>
                        <p className="mt-2 max-w-3xl text-sm text-slate-300">{path.overview.summary}</p>
                    </div>

                    <div className="flex items-center gap-2">
                        {onOpenGraphTab && (
                            <button
                                onClick={onOpenGraphTab}
                                className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-500/40 bg-indigo-500/10 px-3 py-1.5 text-xs font-medium text-indigo-300 hover:bg-indigo-500/20"
                            >
                                <Network size={14} />
                                Explore Graph
                            </button>
                        )}
                        <button
                            onClick={() => loadAll(true)}
                            disabled={regenerating}
                            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800 disabled:opacity-50"
                        >
                            <RefreshCw size={13} className={regenerating ? 'animate-spin' : ''} />
                            Regenerate
                        </button>
                    </div>
                </div>

                {/* Graphify Metrics Strip */}
                <div className="mt-5 grid grid-cols-2 gap-3 sm:grid-cols-5">
                    <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
                        <p className="text-[11px] uppercase tracking-wider text-slate-500">Graphify Status</p>
                        <p className="mt-1 text-sm font-semibold text-slate-100">
                            {latestSnap ? latestSnap.status : path.graph_backed ? 'completed' : 'not indexed'}
                        </p>
                    </div>
                    <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
                        <p className="text-[11px] uppercase tracking-wider text-slate-500">Nodes</p>
                        <p className="mt-1 text-sm font-semibold text-white">{latestSnap?.node_count ?? 0}</p>
                    </div>
                    <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
                        <p className="text-[11px] uppercase tracking-wider text-slate-500">Edges (AST / Inf)</p>
                        <p className="mt-1 text-sm font-semibold text-white">
                            {latestSnap ? `${latestSnap.extracted_edge_count} / ${latestSnap.inferred_edge_count}` : '0 / 0'}
                        </p>
                    </div>
                    <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
                        <p className="text-[11px] uppercase tracking-wider text-slate-500">Communities</p>
                        <p className="mt-1 text-sm font-semibold text-white">
                            {latestSnap?.community_count ?? path.overview.architectural_components.length}
                        </p>
                    </div>
                    <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
                        <p className="text-[11px] uppercase tracking-wider text-slate-500">God Nodes</p>
                        <p className="mt-1 text-sm font-semibold text-amber-300">{latestSnap?.god_node_count ?? 0}</p>
                    </div>
                </div>

                {/* Tech, Entrypoints & Reading Order */}
                <div className="mt-5 grid gap-4 md:grid-cols-3">
                    <div className="rounded-xl border border-slate-800/80 bg-slate-950/50 p-3.5">
                        <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">Technologies</h3>
                        <div className="mt-2 flex flex-wrap gap-1.5">
                            {path.overview.technologies.length ? (
                                path.overview.technologies.map((t) => (
                                    <span key={t} className="rounded-md bg-slate-800 px-2 py-0.5 text-xs text-slate-200">
                                        {t}
                                    </span>
                                ))
                            ) : (
                                <span className="text-xs text-slate-500">Detected from indexed files</span>
                            )}
                        </div>
                    </div>

                    <div className="rounded-xl border border-slate-800/80 bg-slate-950/50 p-3.5">
                        <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">Entry Points</h3>
                        <ul className="mt-2 space-y-1 font-mono text-xs text-indigo-300">
                            {path.overview.entry_points.length ? (
                                path.overview.entry_points.slice(0, 4).map((ep) => <li key={ep}>{ep}</li>)
                            ) : (
                                <li className="font-sans text-slate-500">No explicit entrypoints detected</li>
                            )}
                        </ul>
                    </div>

                    <div className="rounded-xl border border-slate-800/80 bg-slate-950/50 p-3.5">
                        <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">Suggested Reading Order</h3>
                        <ol className="mt-2 list-inside list-decimal space-y-1 font-mono text-xs text-slate-300">
                            {path.overview.reading_order.slice(0, 4).map((f) => (
                                <li key={f} className="truncate">{f}</li>
                            ))}
                        </ol>
                    </div>
                </div>
            </section>

            {/* Onboarding Progress + 8 Modules */}
            <section className="space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                        <h2 className="text-lg font-semibold text-white">Guided Onboarding Path</h2>
                        <p className="text-xs text-slate-400">
                            8 structured modules grounded in repository files and Graphify relationships
                        </p>
                    </div>
                    <div className="flex items-center gap-3">
                        <span className="text-xs font-medium text-slate-300">
                            {completedSet.size} / {path.modules.length} completed ({completionPct}%)
                        </span>
                        <div className="h-2 w-32 overflow-hidden rounded-full bg-slate-800">
                            <div
                                className="h-full bg-emerald-500 transition-all"
                                style={{ width: `${completionPct}%` }}
                            />
                        </div>
                    </div>
                </div>

                <div className="grid gap-4 md:grid-cols-2">
                    {path.modules.map((mod) => {
                        const isDone = completedSet.has(mod.id);
                        const quizScore = progress?.quiz_scores?.[mod.id];
                        return (
                            <div
                                key={mod.id}
                                className={`flex flex-col justify-between rounded-2xl border p-5 transition-colors ${
                                    isDone
                                        ? 'border-emerald-500/40 bg-emerald-950/10'
                                        : 'border-slate-800 bg-slate-900/60 hover:border-slate-700'
                                }`}
                            >
                                <div>
                                    <div className="flex items-start justify-between gap-2">
                                        <div className="flex items-center gap-2">
                                            <span className="flex h-6 w-6 items-center justify-center rounded-full bg-indigo-500/20 text-xs font-bold text-indigo-300">
                                                {mod.order}
                                            </span>
                                            <h3 className="text-base font-semibold text-white">{mod.title}</h3>
                                        </div>
                                        <div className="flex items-center gap-2 text-xs">
                                            {quizScore && (
                                                <span className="rounded-full bg-amber-500/15 px-2 py-0.5 text-[11px] font-medium text-amber-300">
                                                    Quiz {Math.round(quizScore.score * 100)}%
                                                </span>
                                            )}
                                            {isDone && <CheckCircle2 size={16} className="text-emerald-400" />}
                                        </div>
                                    </div>

                                    <p className="mt-2 text-xs leading-relaxed text-slate-300">{mod.explanation}</p>

                                    {mod.learning_objectives.length > 0 && (
                                        <ul className="mt-3 space-y-1 text-xs text-slate-400">
                                            {mod.learning_objectives.slice(0, 2).map((obj) => (
                                                <li key={obj} className="flex items-start gap-1.5">
                                                    <Compass size={12} className="mt-0.5 shrink-0 text-indigo-400" />
                                                    <span>{obj}</span>
                                                </li>
                                            ))}
                                        </ul>
                                    )}

                                    {mod.relevant_files.length > 0 && (
                                        <div className="mt-3 flex flex-wrap gap-1.5">
                                            {mod.relevant_files.slice(0, 3).map((file) => (
                                                <span
                                                    key={file}
                                                    className="inline-flex items-center gap-1 rounded border border-slate-800 bg-slate-950 px-2 py-0.5 font-mono text-[11px] text-slate-300"
                                                >
                                                    <FileCode size={11} className="text-slate-500" />
                                                    {file}
                                                </span>
                                            ))}
                                        </div>
                                    )}
                                </div>

                                <div className="mt-4 flex items-center justify-between border-t border-slate-800/80 pt-3">
                                    <span className="inline-flex items-center gap-1 text-xs text-slate-400">
                                        <Clock size={12} />
                                        ~{mod.estimated_minutes} min
                                    </span>
                                    <div className="flex items-center gap-2">
                                        <button
                                            onClick={() => openModule(mod, 'quiz')}
                                            className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs font-medium text-slate-200 hover:bg-slate-800"
                                        >
                                            Quiz
                                        </button>
                                        <button
                                            onClick={() => openModule(mod, 'lesson')}
                                            className="rounded-lg bg-indigo-600 px-3 py-1 text-xs font-medium text-white hover:bg-indigo-500"
                                        >
                                            Open Lesson
                                        </button>
                                    </div>
                                </div>
                            </div>
                        );
                    })}
                </div>
            </section>

            {/* Active Module Lesson / Quiz / Ask Modal */}
            {activeModule && (
                <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm">
                    <div className="flex max-h-[90vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border border-slate-700 bg-slate-950 shadow-2xl">
                        {/* Modal Header */}
                        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 bg-slate-900 px-6 py-4">
                            <div>
                                <span className="text-xs font-medium text-indigo-400">Module {activeModule.order}</span>
                                <h3 className="text-lg font-semibold text-white">{activeModule.title}</h3>
                            </div>
                            <div className="flex items-center gap-2">
                                {(['lesson', 'quiz', 'ask'] as const).map((tab) => (
                                    <button
                                        key={tab}
                                        onClick={() => handleTabSwitch(tab)}
                                        className={`rounded-lg px-3 py-1.5 text-xs font-medium capitalize transition-colors ${
                                            panelTab === tab
                                                ? 'bg-indigo-600 text-white'
                                                : 'border border-slate-700 bg-slate-950 text-slate-300 hover:bg-slate-800'
                                        }`}
                                    >
                                        {tab === 'ask' ? 'Ask Assistant' : tab}
                                    </button>
                                ))}
                                <button
                                    onClick={() => setActiveModule(null)}
                                    className="ml-2 rounded-lg border border-slate-700 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-800"
                                >
                                    Close
                                </button>
                            </div>
                        </div>

                        {/* Modal Body */}
                        <div className="flex-1 overflow-y-auto p-6">
                            {panelTab === 'lesson' && (
                                <div className="space-y-6">
                                    {loadingLesson ? (
                                        <div className="flex items-center justify-center py-12">
                                            <Loader2 className="h-6 w-6 animate-spin text-indigo-400" />
                                        </div>
                                    ) : lesson ? (
                                        <>
                                            <div className="prose prose-invert prose-sm max-w-none">
                                                <ReactMarkdown>{lesson.content_markdown}</ReactMarkdown>
                                            </div>

                                            {lesson.code_references.length > 0 && (
                                                <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
                                                    <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                                                        Code References
                                                    </h4>
                                                    <div className="mt-2 space-y-2">
                                                        {lesson.code_references.map((ref, idx) => (
                                                            <div
                                                                key={`${ref.file_path}-${idx}`}
                                                                className="flex items-center justify-between rounded-lg border border-slate-800 bg-slate-950 px-3 py-2 text-xs"
                                                            >
                                                                <span className="font-mono text-indigo-300">
                                                                    {ref.file_path}:L{ref.start_line}-L{ref.end_line}
                                                                </span>
                                                                <span className="text-slate-400">{ref.description}</span>
                                                            </div>
                                                        ))}
                                                    </div>
                                                </div>
                                            )}

                                            {lesson.graph_relationships.length > 0 && (
                                                <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
                                                    <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                                                        Graph Relationships
                                                    </h4>
                                                    <div className="mt-2 space-y-1.5">
                                                        {lesson.graph_relationships.map((rel, idx) => (
                                                            <div
                                                                key={idx}
                                                                className="flex items-center justify-between rounded-lg border border-slate-800 bg-slate-950 px-3 py-1.5 text-xs"
                                                            >
                                                                <span className="text-slate-200">
                                                                    <code>{rel.source}</code>{' '}
                                                                    <span className="text-slate-400">--[{rel.relation}]--&gt;</span>{' '}
                                                                    <code>{rel.target}</code>
                                                                </span>
                                                                <span
                                                                    className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                                                                        rel.confidence === 'EXTRACTED'
                                                                            ? 'bg-indigo-500/20 text-indigo-300'
                                                                            : 'bg-cyan-500/20 text-cyan-300'
                                                                    }`}
                                                                >
                                                                    {rel.confidence}
                                                                </span>
                                                            </div>
                                                        ))}
                                                    </div>
                                                </div>
                                            )}

                                            <div className="flex justify-end">
                                                <button
                                                    onClick={() => handleCompleteModule(activeModule.id)}
                                                    className="inline-flex items-center gap-2 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-500"
                                                >
                                                    <CheckCircle2 size={14} />
                                                    {completedSet.has(activeModule.id) ? 'Completed' : 'Mark Module Complete'}
                                                </button>
                                            </div>
                                        </>
                                    ) : (
                                        <p className="text-sm text-slate-400">Lesson content unavailable.</p>
                                    )}
                                </div>
                            )}

                            {panelTab === 'quiz' && (
                                <div className="space-y-6">
                                    {loadingQuiz ? (
                                        <div className="flex items-center justify-center py-12">
                                            <Loader2 className="h-6 w-6 animate-spin text-indigo-400" />
                                        </div>
                                    ) : quiz ? (
                                        <>
                                            {quiz.questions.map((q, qIdx) => {
                                                const fb = quizResult?.feedback.find((f) => f.question_id === q.id);
                                                return (
                                                    <div key={q.id} className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
                                                        <div className="flex items-center justify-between gap-2">
                                                            <span className="inline-flex items-center gap-1.5 text-xs font-medium text-indigo-300">
                                                                <HelpCircle size={13} />
                                                                Question {qIdx + 1} ({q.category})
                                                            </span>
                                                            {fb && (
                                                                <span
                                                                    className={`text-xs font-semibold ${
                                                                        fb.is_correct ? 'text-emerald-400' : 'text-rose-400'
                                                                    }`}
                                                                >
                                                                    {fb.is_correct ? 'Correct' : 'Incorrect'}
                                                                </span>
                                                            )}
                                                        </div>
                                                        <p className="mt-2 text-sm font-medium text-white">{q.question}</p>
                                                        <div className="mt-3 space-y-2">
                                                            {q.options.map((opt, oIdx) => {
                                                                const chosen = selectedAnswers[qIdx] === oIdx;
                                                                return (
                                                                    <button
                                                                        key={oIdx}
                                                                        onClick={() =>
                                                                            setSelectedAnswers((prev) => ({
                                                                                ...prev,
                                                                                [qIdx]: oIdx,
                                                                            }))
                                                                        }
                                                                        className={`w-full rounded-lg border px-3 py-2 text-left text-xs transition-colors ${
                                                                            chosen
                                                                                ? 'border-indigo-500 bg-indigo-500/20 text-white'
                                                                                : 'border-slate-800 bg-slate-950 text-slate-300 hover:border-slate-700'
                                                                        }`}
                                                                    >
                                                                        {opt}
                                                                    </button>
                                                                );
                                                            })}
                                                        </div>
                                                        {fb?.explanation && (
                                                            <p className="mt-3 rounded-lg bg-slate-950 p-2.5 text-xs text-slate-300">
                                                                {fb.explanation}
                                                            </p>
                                                        )}
                                                    </div>
                                                );
                                            })}

                                            <div className="flex items-center justify-between">
                                                {quizResult ? (
                                                    <div className="inline-flex items-center gap-2 text-sm font-semibold text-emerald-300">
                                                        <Award size={16} />
                                                        Score: {Math.round(quizResult.score * 100)}% ({quizResult.correct_count}/{quizResult.total_questions})
                                                    </div>
                                                ) : (
                                                    <div />
                                                )}
                                                <button
                                                    onClick={handleSubmitQuiz}
                                                    disabled={submittingQuiz}
                                                    className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
                                                >
                                                    {submittingQuiz ? 'Evaluating...' : 'Submit Answers'}
                                                </button>
                                            </div>

                                            {quiz.modification_challenge && (
                                                <div className="rounded-xl border border-amber-500/30 bg-amber-950/10 p-4">
                                                    <div className="flex items-center gap-2 text-xs font-semibold text-amber-300">
                                                        <Terminal size={14} />
                                                        {quiz.modification_challenge.title}
                                                    </div>
                                                    <p className="mt-2 text-xs text-slate-300">
                                                        {quiz.modification_challenge.prompt}
                                                    </p>
                                                    <button
                                                        onClick={() => handleCompleteChallenge(quiz.modification_challenge!.id)}
                                                        className="mt-3 rounded-lg border border-amber-500/40 bg-amber-500/15 px-3 py-1.5 text-xs font-medium text-amber-200 hover:bg-amber-500/25"
                                                    >
                                                        {progress?.completed_challenges.includes(quiz.modification_challenge.id)
                                                            ? 'Challenge Completed'
                                                            : 'Mark Challenge Complete'}
                                                    </button>
                                                </div>
                                            )}
                                        </>
                                    ) : (
                                        <p className="text-sm text-slate-400">Quiz unavailable.</p>
                                    )}
                                </div>
                            )}

                            {panelTab === 'ask' && (
                                <div className="space-y-4">
                                    <form onSubmit={handleAsk} className="flex gap-2">
                                        <input
                                            type="text"
                                            value={question}
                                            onChange={(e) => setQuestion(e.target.value)}
                                            placeholder={`Ask about ${activeModule.title}...`}
                                            className="flex-1 rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-white placeholder:text-slate-500 focus:border-indigo-500 focus:outline-none"
                                        />
                                        <button
                                            type="submit"
                                            disabled={asking || !question.trim()}
                                            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
                                        >
                                            {asking ? <Loader2 size={14} className="animate-spin" /> : <Send size={14} />}
                                            Ask
                                        </button>
                                    </form>

                                    {askResult && (
                                        <div className="space-y-3 rounded-xl border border-slate-800 bg-slate-900/60 p-4">
                                            <div className="flex flex-wrap items-center gap-2 text-[11px]">
                                                <span className="inline-flex items-center gap-1 rounded bg-indigo-500/15 px-2 py-0.5 text-indigo-300">
                                                    <MessageSquare size={11} />
                                                    intent: {askResult.intent}
                                                </span>
                                                {askResult.graph_context?.available && (
                                                    <span className="inline-flex items-center gap-1 rounded bg-cyan-500/15 px-2 py-0.5 text-cyan-300">
                                                        <Network size={11} />
                                                        Graph Evidence: {askResult.graph_context.nodes ?? 0} nodes,{' '}
                                                        {askResult.graph_context.extracted_edges ?? 0} EXTRACTED /{' '}
                                                        {askResult.graph_context.inferred_edges ?? 0} INFERRED edges
                                                    </span>
                                                )}
                                            </div>
                                            <div className="prose prose-invert prose-sm max-w-none">
                                                <ReactMarkdown>{askResult.answer}</ReactMarkdown>
                                            </div>
                                            {askResult.sources.length > 0 && (
                                                <div className="border-t border-slate-800 pt-2">
                                                    <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                                                        Source Citations
                                                    </p>
                                                    <div className="mt-1.5 flex flex-wrap gap-1.5">
                                                        {askResult.sources.map((s, idx) => (
                                                            <span
                                                                key={`${s.file}-${idx}`}
                                                                className="rounded border border-slate-800 bg-slate-950 px-2 py-0.5 font-mono text-[11px] text-slate-300"
                                                            >
                                                                {s.file}:L{s.start_line}-L{s.end_line}
                                                            </span>
                                                        ))}
                                                    </div>
                                                </div>
                                            )}
                                        </div>
                                    )}
                                </div>
                            )}
                        </div>
                    </div>
                </div>
            )}
        </div>
    );
}
