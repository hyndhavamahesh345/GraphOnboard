import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { GraphifyGraphView } from './graphify-graph-view';
import { api, ApiError } from '@/lib/api-client';

vi.mock('@xyflow/react', async () => {
    const React = await import('react');
    return {
        ReactFlowProvider: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
        ReactFlow: ({
            nodes = [],
            onNodeClick,
            children,
        }: {
            nodes?: Array<{ id: string; data: { label: string } }>;
            onNodeClick?: (e: React.MouseEvent, node: { id: string }) => void;
            children?: React.ReactNode;
        }) => (
            <div data-testid="react-flow-mock">
                {nodes.map((n) => (
                    <button key={n.id} onClick={(e) => onNodeClick?.(e, n)}>
                        {n.data.label}
                    </button>
                ))}
                {children}
            </div>
        ),
        Position: { Left: 'left', Right: 'right', Top: 'top', Bottom: 'bottom' },
        Background: () => null,
        Controls: () => null,
        MiniMap: () => null,
        BackgroundVariant: { Dots: 'dots' },
        MarkerType: { ArrowClosed: 'arrowclosed' },
        useNodesState: (initial: unknown[]) => {
            const [state, setState] = React.useState(initial);
            return [state, setState, vi.fn()];
        },
        useEdgesState: (initial: unknown[]) => {
            const [state, setState] = React.useState(initial);
            return [state, setState, vi.fn()];
        },
    };
});

vi.mock('@/lib/api-client', async () => {
    const actual = await vi.importActual<typeof import('@/lib/api-client')>('@/lib/api-client');
    return {
        ...actual,
        api: {
            ...actual.api,
            getGraphifyGraph: vi.fn(),
            getGraphifyCommunities: vi.fn(),
            getGraphifyGodNodes: vi.fn(),
        },
    };
});

describe('GraphifyGraphView', () => {
    beforeEach(() => {
        vi.clearAllMocks();
    });

    it('renders Graphify nodes, god nodes, community filter, and node inspector', async () => {
        vi.mocked(api.getGraphifyGraph).mockResolvedValue({
            meta: {
                snapshot_id: 'snap-1',
                repository_id: 'repo-1',
                commit_sha: 'deadbeef1234',
                status: 'completed',
                directed: false,
                node_count: 2,
                edge_count: 1,
                extracted_edge_count: 1,
                inferred_edge_count: 0,
                community_count: 1,
                god_node_count: 1,
            },
            nodes: [
                {
                    node_id: 'n_auth',
                    label: 'login()',
                    source_file: 'src/auth.py',
                    source_location: 'L10',
                    community_id: 0,
                    is_callable: true,
                    is_external: false,
                    is_god_node: true,
                    degree: 5,
                    origin: 'ast',
                },
                {
                    node_id: 'n_db',
                    label: 'get_user()',
                    source_file: 'src/db.py',
                    source_location: 'L20',
                    community_id: 0,
                    is_callable: true,
                    is_external: false,
                    is_god_node: false,
                    degree: 2,
                    origin: 'ast',
                },
            ],
            edges: [
                {
                    source: 'n_auth',
                    target: 'n_db',
                    relation: 'calls',
                    confidence: 'EXTRACTED',
                    confidence_score: 1.0,
                    weight: 1.0,
                },
            ],
            communities: {},
            god_nodes: [],
            surprises: [],
            pagination: { node_limit: 180, node_offset: 0, edge_limit: 360, edge_offset: 0 },
        });
        vi.mocked(api.getGraphifyCommunities).mockResolvedValue({
            repository_id: 'repo-1',
            commit_sha: 'deadbeef1234',
            total: 1,
            communities: [{ community_id: '0', cohesion: 0.9, node_count: 2, node_ids: ['n_auth', 'n_db'] }],
        });
        vi.mocked(api.getGraphifyGodNodes).mockResolvedValue({
            repository_id: 'repo-1',
            commit_sha: 'deadbeef1234',
            total: 1,
            god_nodes: [{ id: 'n_auth', label: 'login()', degree: 5, source_file: 'src/auth.py', source_location: 'L10', community_id: 0 }],
        });

        render(<GraphifyGraphView repoId="repo-1" />);

        await waitFor(() => {
            expect(screen.getByText(/Showing 2 \/ 2 nodes/)).toBeInTheDocument();
        });

        fireEvent.click(screen.getByRole('button', { name: /login\(\) \(5\)/ }));
        await waitFor(() => {
            expect(screen.getByText('src/auth.py:L10')).toBeInTheDocument();
        });
        expect(screen.getByText(/Connected Edges \(1\)/)).toBeInTheDocument();
    });

    it('shows empty state on 404 when no Graphify snapshot exists', async () => {
        vi.mocked(api.getGraphifyGraph).mockRejectedValue(new ApiError('Not found', 404));

        render(<GraphifyGraphView repoId="repo-empty" />);

        await waitFor(() => {
            expect(screen.getByText('No Graphify Snapshot Available')).toBeInTheDocument();
        });
    });
});
