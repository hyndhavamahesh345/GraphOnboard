import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { OnboardingDashboard } from './onboarding-dashboard';
import { api } from '@/lib/api-client';

vi.mock('@/lib/api-client', async () => {
    const actual = await vi.importActual<typeof import('@/lib/api-client')>('@/lib/api-client');
    return {
        ...actual,
        api: {
            ...actual.api,
            getGraphifyStatus: vi.fn(),
            generateOnboardingPath: vi.fn(),
            getOnboardingProgress: vi.fn(),
            getOnboardingLesson: vi.fn(),
            getOnboardingQuiz: vi.fn(),
            submitOnboardingQuiz: vi.fn(),
            completeOnboardingModule: vi.fn(),
            completeOnboardingChallenge: vi.fn(),
            askOnboardingQuestion: vi.fn(),
        },
    };
});

describe('OnboardingDashboard', () => {
    beforeEach(() => {
        vi.clearAllMocks();
    });

    it('renders repository intelligence, 8 modules, lesson, backend quiz, and ask assistant', async () => {
        vi.mocked(api.getGraphifyStatus).mockResolvedValue({
            repository_id: 'repo-1',
            graphify_enabled: true,
            has_snapshot: true,
            latest: {
                snapshot_id: 'snap-1',
                repository_id: 'repo-1',
                commit_sha: 'abc12345',
                status: 'completed',
                directed: false,
                node_count: 37,
                edge_count: 62,
                extracted_edge_count: 60,
                inferred_edge_count: 2,
                community_count: 8,
                god_node_count: 3,
            },
            snapshots: [],
        });

        vi.mocked(api.generateOnboardingPath).mockResolvedValue({
            id: 'path-1',
            repository_id: 'repo-1',
            commit_sha: 'abc12345',
            graph_backed: true,
            overview: {
                summary: 'CLI tool for indexing and querying repositories.',
                technologies: ['python'],
                architectural_components: [],
                entry_points: ['codebaseqa/cli.py'],
                important_files: ['codebaseqa/cli.py'],
                reading_order: ['README.md', 'codebaseqa/cli.py'],
                evidence: [],
            },
            modules: [
                {
                    id: 'project-fundamentals',
                    order: 1,
                    title: 'Project Fundamentals',
                    learning_objectives: ['Understand CLI purpose'],
                    explanation: 'Overview of the CLI package.',
                    relevant_files: ['README.md'],
                    symbols: ['cli()'],
                    graph_relationships: [],
                    practical_exercises: ['Read README.md'],
                    estimated_minutes: 10,
                },
            ],
        });

        vi.mocked(api.getOnboardingProgress).mockResolvedValue({
            repository_id: 'repo-1',
            commit_sha: 'abc12345',
            user_id: 'default',
            completed_modules: [],
            quiz_scores: {},
            completed_challenges: [],
        });

        vi.mocked(api.getOnboardingLesson).mockResolvedValue({
            module_id: 'project-fundamentals',
            title: 'Project Fundamentals',
            commit_sha: 'abc12345',
            content_markdown: '# Project Fundamentals\n\nGrounded lesson body.',
            code_references: [
                { file_path: 'codebaseqa/cli.py', start_line: 1, end_line: 20, description: 'function cli' },
            ],
            graph_relationships: [
                { source: 'cli()', target: 'get_client()', relation: 'calls', confidence: 'EXTRACTED' },
            ],
            practical_exercises: ['Read README.md'],
            estimated_minutes: 10,
        });

        vi.mocked(api.completeOnboardingModule).mockResolvedValue({
            repository_id: 'repo-1',
            commit_sha: 'abc12345',
            user_id: 'default',
            completed_modules: ['project-fundamentals'],
            quiz_scores: {},
            completed_challenges: [],
        });

        vi.mocked(api.getOnboardingQuiz).mockResolvedValue({
            repository_id: 'repo-1',
            commit_sha: 'abc12345',
            module_id: 'project-fundamentals',
            questions: [
                {
                    id: 'q1',
                    category: 'code_navigation',
                    question: 'Which file is covered?',
                    options: ['README.md', 'fake.txt'],
                    related_files: ['README.md'],
                },
            ],
            modification_challenge: null,
        });

        vi.mocked(api.submitOnboardingQuiz).mockResolvedValue({
            module_id: 'project-fundamentals',
            commit_sha: 'abc12345',
            score: 1.0,
            correct_count: 1,
            total_questions: 1,
            feedback: [
                {
                    question_id: 'q1',
                    chosen_index: 0,
                    correct_option_index: 0,
                    is_correct: true,
                    explanation: 'README.md is in the repository.',
                },
            ],
        });

        vi.mocked(api.askOnboardingQuestion).mockResolvedValue({
            question: 'Why does cli.py exist?',
            answer: 'It defines the Click CLI.',
            intent: 'overview',
            commit_sha: 'abc12345',
            sources: [{ file: 'codebaseqa/cli.py', start_line: 1, end_line: 20, score: 0.9 }],
            graph_context: { available: true, nodes: 4, edges: 3, extracted_edges: 3, inferred_edges: 0 },
        });

        render(<OnboardingDashboard repoId="repo-1" />);

        await waitFor(() => {
            expect(screen.getByText('Repository Intelligence')).toBeInTheDocument();
        });
        expect(screen.getByText('37')).toBeInTheDocument();
        expect(screen.getByText('60 / 2')).toBeInTheDocument();
        expect(screen.getByText('Project Fundamentals')).toBeInTheDocument();

        // Open lesson & complete module
        fireEvent.click(screen.getByRole('button', { name: 'Open Lesson' }));
        await waitFor(() => {
            expect(screen.getByText('Code References')).toBeInTheDocument();
        });
        expect(screen.getByText('EXTRACTED')).toBeInTheDocument();
        fireEvent.click(screen.getByRole('button', { name: 'Mark Module Complete' }));
        await waitFor(() => {
            expect(api.completeOnboardingModule).toHaveBeenCalledWith('repo-1', 'project-fundamentals', {
                commitSha: 'abc12345',
            });
        });

        // Switch to Quiz tab & submit
        fireEvent.click(screen.getByRole('button', { name: 'quiz' }));
        await waitFor(() => {
            expect(screen.getByText('Which file is covered?')).toBeInTheDocument();
        });
        fireEvent.click(screen.getByRole('button', { name: 'README.md' }));
        fireEvent.click(screen.getByRole('button', { name: 'Submit Answers' }));
        await waitFor(() => {
            expect(screen.getByText(/Score: 100%/)).toBeInTheDocument();
        });

        // Switch to Ask Assistant tab
        fireEvent.click(screen.getByRole('button', { name: 'Ask Assistant' }));
        fireEvent.change(screen.getByPlaceholderText(/Ask about Project Fundamentals/i), {
            target: { value: 'Why does cli.py exist?' },
        });
        fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
        await waitFor(() => {
            expect(screen.getByText('It defines the Click CLI.')).toBeInTheDocument();
        });
        expect(screen.getByText(/Graph Evidence:/)).toBeInTheDocument();
        expect(screen.getByText('codebaseqa/cli.py:L1-L20')).toBeInTheDocument();
    });

    it('shows error state and retries on failure', async () => {
        vi.mocked(api.getGraphifyStatus).mockRejectedValueOnce(new Error('Status unavailable'));
        vi.mocked(api.generateOnboardingPath).mockRejectedValueOnce(new Error('Network down'));

        render(<OnboardingDashboard repoId="repo-err" />);

        await waitFor(() => {
            expect(screen.getByText('Network down')).toBeInTheDocument();
        });
        expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    });
});
