'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { ArrowLeft, Loader2 } from 'lucide-react';
import { api, Repository } from '@/lib/api-client';
import { ChatInterface } from '@/components/chat/chat-interface';
import { DemoBanner } from '@/components/common/demo-banner';
import { BrandLogo } from '@/components/common/brand-logo';
import { RepoContextBadge } from '@/components/common/repo-context-badge';
import { AuthGuard } from '@/components/common/auth-guard';

interface ChatPageProps {
    params: Promise<{ repoId: string }>;
}

function ChatPageContent({ repoId }: { repoId: string }) {
    const router = useRouter();
    const [repo, setRepo] = useState<Repository | null>(null);
    const [sessionId, setSessionId] = useState<string | null>(null);
    const [loading, setLoading] = useState(true);

    useEffect(() => {
        let cancelled = false;
        async function init() {
            try {
                const r = await api.getRepo(repoId);
                if (r.status !== 'completed' && r.status !== 'partial') {
                    router.replace('/repos');
                    return;
                }
                const s = await api.createSession(repoId);
                if (!cancelled) {
                    setRepo(r);
                    setSessionId(s.id);
                    setLoading(false);
                }
            } catch {
                if (!cancelled) {
                    router.replace('/repos');
                }
            }
        }
        init();
        return () => {
            cancelled = true;
        };
    }, [repoId, router]);

    if (loading || !repo || !sessionId) {
        return (
            <div className="flex h-screen items-center justify-center bg-slate-950 text-slate-400">
                <Loader2 className="h-7 w-7 animate-spin" />
            </div>
        );
    }

    return (
        <div className="h-screen flex flex-col bg-slate-950">
            <DemoBanner />
            <header className="sticky top-0 z-20 border-b border-slate-800 bg-slate-950/95 backdrop-blur-md">
                <div className="flex items-center justify-between px-4 py-3">
                    <div className="flex min-w-0 items-center gap-3">
                        <Link
                            href="/repos"
                            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900/80 px-2.5 py-1.5 text-sm font-medium text-slate-300 transition-colors hover:bg-slate-800 hover:text-white"
                        >
                            <ArrowLeft className="h-4 w-4" />
                            <span>Repositories</span>
                        </Link>
                        <RepoContextBadge repoName={`${repo.github_owner}/${repo.github_name}`} />
                    </div>
                    <BrandLogo />
                </div>
            </header>

            <main className="flex-1 min-h-0 flex flex-col">
                {repo.status === 'partial' && (
                    <div
                        role="status"
                        className="border-b border-amber-500/30 bg-amber-500/10 px-4 py-2 text-xs text-amber-200"
                    >
                        Partial index: vector embeddings or LLM credentials are unavailable, so semantic search and AI chat responses are degraded or unavailable. Graphify graph and onboarding remain available in Learn.
                    </div>
                )}
                <div className="flex-1 min-h-0">
                    <ChatInterface
                        sessionId={sessionId}
                        repoName={`${repo.github_owner}/${repo.github_name}`}
                    />
                </div>
            </main>
        </div>
    );
}

export default function ChatPage({ params }: ChatPageProps) {
    const [repoId, setRepoId] = useState<string>('');

    useEffect(() => {
        params.then((p) => setRepoId(p.repoId));
    }, [params]);

    return (
        <AuthGuard>
            {repoId ? <ChatPageContent repoId={repoId} /> : null}
        </AuthGuard>
    );
}
