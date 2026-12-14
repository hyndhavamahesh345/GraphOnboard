'use client';

import { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import { Loader2, LogOut } from 'lucide-react';
import { api, AuthUser } from '@/lib/api-client';

interface AuthGuardProps {
    children: React.ReactNode;
}

export function AuthGuard({ children }: AuthGuardProps) {
    const router = useRouter();
    const [checking, setChecking] = useState(true);
    const [user, setUser] = useState<AuthUser | null>(null);
    const [demoMode, setDemoMode] = useState(false);

    useEffect(() => {
        let cancelled = false;
        async function verify() {
            try {
                const cfg = await api.getPlatformConfig().catch(() => null);
                if (cfg?.demo_mode) {
                    if (!cancelled) {
                        setDemoMode(true);
                        setChecking(false);
                    }
                    return;
                }

                if (!api.getAccessToken()) {
                    const refreshed = await api.refreshSession();
                    if (!refreshed) {
                        router.replace('/login');
                        return;
                    }
                }

                const me = await api.getCurrentUser();
                if (!cancelled) {
                    setUser(me);
                    setChecking(false);
                }
            } catch {
                if (!cancelled) {
                    router.replace('/login');
                }
            }
        }
        verify();
        return () => {
            cancelled = true;
        };
    }, [router]);

    const handleLogout = async () => {
        await api.logout();
        router.replace('/login');
    };

    if (checking) {
        return (
            <div className="flex min-h-screen items-center justify-center bg-slate-950 text-slate-400">
                <Loader2 className="h-7 w-7 animate-spin" />
            </div>
        );
    }

    return (
        <>
            {!demoMode && user && (
                <div className="border-b border-slate-800/80 bg-slate-950 px-4 py-1.5 text-right text-xs text-slate-400">
                    <span className="mr-3 text-slate-300">{user.email}</span>
                    <button
                        onClick={handleLogout}
                        className="inline-flex items-center gap-1 rounded border border-slate-700 px-2 py-0.5 text-[11px] text-slate-200 hover:bg-slate-800"
                    >
                        <LogOut size={11} />
                        Sign Out
                    </button>
                </div>
            )}
            {children}
        </>
    );
}
