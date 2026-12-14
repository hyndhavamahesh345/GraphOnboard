'use client';

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
    Background,
    BackgroundVariant,
    Controls,
    MarkerType,
    MiniMap,
    ReactFlow,
    ReactFlowProvider,
    useEdgesState,
    useNodesState,
    type Edge,
    type Node,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { AlertCircle, Crown, Filter, Layers, Loader2, RefreshCw, Search, Sparkles, X } from 'lucide-react';
import {
    api,
    ApiError,
    type GraphifyCommunitiesResponse,
    type GraphifyConfidence,
    type GraphifyEdgeItem,
    type GraphifyGodNodesResponse,
    type GraphifyGraphResponse,
    type GraphifyNodeItem,
} from '@/lib/api-client';
import { applyAutoLayout } from './graph/graph-layouts';

interface GraphifyGraphViewProps {
    repoId: string;
}

const COMMUNITY_COLORS = [
    '#818cf8',
    '#22d3ee',
    '#34d399',
    '#f59e0b',
    '#f472b6',
    '#a78bfa',
    '#fb7185',
    '#38bdf8',
];

const PAGE_NODE_LIMIT = 180;
const PAGE_EDGE_LIMIT = 360;

function communityColor(cid?: number | null): string {
    if (cid === null || cid === undefined) return '#64748b';
    return COMMUNITY_COLORS[Math.abs(cid) % COMMUNITY_COLORS.length];
}

function GraphifyGraphInner({ repoId }: GraphifyGraphViewProps) {
    const [nodes, setNodes, onNodesChange] = useNodesState<Node>([]);
    const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);

    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [graphData, setGraphData] = useState<GraphifyGraphResponse | null>(null);
    const [communities, setCommunities] = useState<GraphifyCommunitiesResponse | null>(null);
    const [godNodes, setGodNodes] = useState<GraphifyGodNodesResponse | null>(null);

    const [confidenceFilter, setConfidenceFilter] = useState<'ALL' | GraphifyConfidence>('ALL');
    const [selectedCommunity, setSelectedCommunity] = useState<string>('ALL');
    const [searchQuery, setSearchQuery] = useState('');
    const [debouncedSearch, setDebouncedSearch] = useState('');
    const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
    const [nodeOffset, setNodeOffset] = useState(0);

    useEffect(() => {
        const timer = setTimeout(() => setDebouncedSearch(searchQuery.trim()), 200);
        return () => clearTimeout(timer);
    }, [searchQuery]);

    const loadGraphify = useCallback(async (offset = 0) => {
        setLoading(true);
        setError(null);
        try {
            const parsedCommunity = selectedCommunity !== 'ALL' ? Number.parseInt(selectedCommunity, 10) : undefined;
            const [graphRes, commRes, godRes] = await Promise.all([
                api.getGraphifyGraph(repoId, {
                    confidence: confidenceFilter === 'ALL' ? undefined : confidenceFilter,
                    communityId: Number.isFinite(parsedCommunity) ? parsedCommunity : undefined,
                    search: debouncedSearch || undefined,
                    nodeLimit: PAGE_NODE_LIMIT,
                    nodeOffset: offset,
                    edgeLimit: PAGE_EDGE_LIMIT,
                    edgeOffset: 0,
                }),
                api.getGraphifyCommunities(repoId).catch(() => null),
                api.getGraphifyGodNodes(repoId).catch(() => null),
            ]);
            setGraphData(graphRes);
            setCommunities(commRes);
            setGodNodes(godRes);
            setNodeOffset(offset);
        } catch (err) {
            if (err instanceof ApiError && err.status === 404) {
                setGraphData(null);
                setError(null);
            } else {
                setError(err instanceof Error ? err.message : 'Failed to load Graphify graph');
            }
        } finally {
            setLoading(false);
        }
    }, [repoId, confidenceFilter, selectedCommunity, debouncedSearch]);

    useEffect(() => {
        loadGraphify(0);
    }, [loadGraphify]);

    const filteredGraph = useMemo(() => {
        if (!graphData) return { nodes: [] as GraphifyNodeItem[], edges: [] as GraphifyEdgeItem[] };
        const visibleIds = new Set(graphData.nodes.map((n) => n.node_id));
        const filteredEdges = graphData.edges.filter(
            (e) => visibleIds.has(e.source) && visibleIds.has(e.target)
        );
        return { nodes: graphData.nodes, edges: filteredEdges };
    }, [graphData]);

    useEffect(() => {
        if (!filteredGraph.nodes.length) {
            setNodes([]);
            setEdges([]);
            return;
        }

        let cancelled = false;
        const rawNodes: Node[] = filteredGraph.nodes.map((n) => {
            const accent = communityColor(n.community_id);
            const isSelected = selectedNodeId === n.node_id;
            return {
                id: n.node_id,
                type: 'default',
                position: { x: 0, y: 0 },
                data: {
                    label: `${n.is_god_node ? '★ ' : ''}${n.label}`,
                    filePath: n.source_file || n.node_id,
                },
                style: {
                    background: n.is_god_node ? 'rgba(245, 158, 11, 0.16)' : 'rgba(15, 23, 42, 0.92)',
                    color: '#e2e8f0',
                    border: isSelected
                        ? '2px solid #f8fafc'
                        : n.is_god_node
                            ? '2px solid #f59e0b'
                            : `1.5px solid ${accent}`,
                    borderRadius: '10px',
                    padding: '8px 12px',
                    fontSize: '12px',
                    fontWeight: n.is_god_node ? 700 : 500,
                    minWidth: 140,
                    maxWidth: 220,
                    boxShadow: n.is_god_node ? '0 0 18px rgba(245, 158, 11, 0.25)' : undefined,
                },
            };
        });

        const rawEdges: Edge[] = filteredGraph.edges.map((e, idx) => {
            const isInferred = e.confidence === 'INFERRED';
            const isAmbiguous = e.confidence === 'AMBIGUOUS';
            const stroke = isInferred ? '#22d3ee' : isAmbiguous ? '#94a3b8' : '#818cf8';
            return {
                id: `gf-${idx}-${e.source}-${e.target}-${e.relation}`,
                source: e.source,
                target: e.target,
                label: e.relation,
                type: 'smoothstep',
                animated: isInferred,
                markerEnd: { type: MarkerType.ArrowClosed, color: stroke },
                style: {
                    stroke,
                    strokeWidth: e.confidence === 'EXTRACTED' ? 1.8 : 1.4,
                    strokeDasharray: isInferred ? '6 4' : isAmbiguous ? '2 4' : undefined,
                    opacity: isAmbiguous ? 0.65 : 0.9,
                },
                labelStyle: { fill: '#cbd5e1', fontSize: 10 },
                labelBgStyle: { fill: '#0f172a', fillOpacity: 0.85 },
            };
        });

        applyAutoLayout(rawNodes, rawEdges).then((layoutedNodes) => {
            if (cancelled) return;
            setNodes(layoutedNodes);
            setEdges(rawEdges);
        });

        return () => {
            cancelled = true;
        };
    }, [filteredGraph, selectedNodeId, setNodes, setEdges]);

    const selectedNode = useMemo(
        () => graphData?.nodes.find((n) => n.node_id === selectedNodeId) ?? null,
        [graphData, selectedNodeId]
    );

    const connectedEdges = useMemo(() => {
        if (!selectedNodeId || !graphData) return [];
        return graphData.edges.filter(
            (e) => e.source === selectedNodeId || e.target === selectedNodeId
        );
    }, [graphData, selectedNodeId]);

    const nodeLookup = useMemo(() => {
        const map = new Map<string, GraphifyNodeItem>();
        for (const n of graphData?.nodes ?? []) {
            map.set(n.node_id, n);
        }
        return map;
    }, [graphData]);

    if (loading) {
        return (
            <div className="flex h-full min-h-[520px] items-center justify-center bg-slate-950/60">
                <div className="text-center">
                    <Loader2 className="mx-auto mb-3 h-8 w-8 animate-spin text-indigo-400" />
                    <p className="text-sm text-slate-400">Loading Graphify knowledge graph...</p>
                </div>
            </div>
        );
    }

    if (error) {
        return (
            <div className="flex h-full min-h-[520px] items-center justify-center bg-slate-950/60 p-6">
                <div className="max-w-md rounded-xl border border-rose-500/30 bg-rose-950/20 p-6 text-center">
                    <AlertCircle className="mx-auto mb-3 h-8 w-8 text-rose-400" />
                    <p className="text-sm font-medium text-rose-200">{error}</p>
                    <button
                        onClick={() => loadGraphify(nodeOffset)}
                        className="mt-4 inline-flex items-center gap-2 rounded-lg border border-rose-500/40 bg-rose-500/10 px-4 py-1.5 text-xs font-medium text-rose-200 hover:bg-rose-500/20"
                    >
                        <RefreshCw size={14} />
                        Retry
                    </button>
                </div>
            </div>
        );
    }

    if (!graphData || graphData.nodes.length === 0) {
        return (
            <div className="flex h-full min-h-[520px] items-center justify-center bg-slate-950/60 p-6">
                <div className="max-w-md rounded-xl border border-slate-800 bg-slate-900/70 p-6 text-center">
                    <Sparkles className="mx-auto mb-3 h-8 w-8 text-slate-400" />
                    <h3 className="text-sm font-semibold text-slate-200">No Graphify Snapshot Available</h3>
                    <p className="mt-1 text-xs text-slate-400">
                        Index or re-index this repository to generate a Graphify knowledge graph, or switch to the Deterministic Dependency Graph.
                    </p>
                </div>
            </div>
        );
    }

    const totalNodes = graphData.pagination.filtered_node_count ?? graphData.meta.node_count;
    const hasNextPage = nodeOffset + graphData.nodes.length < totalNodes;
    const hasPrevPage = nodeOffset > 0;

    return (
        <div className="flex h-full flex-col bg-slate-950">
            {/* Toolbar */}
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 bg-slate-900/80 px-4 py-2.5">
                <div className="flex flex-wrap items-center gap-2">
                    <div className="relative">
                        <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-500" />
                        <input
                            type="text"
                            value={searchQuery}
                            onChange={(e) => setSearchQuery(e.target.value)}
                            placeholder="Filter nodes or files..."
                            className="w-48 rounded-lg border border-slate-700 bg-slate-950 py-1 pl-8 pr-3 text-xs text-slate-200 placeholder:text-slate-500 focus:border-indigo-500 focus:outline-none"
                        />
                    </div>

                    <div className="flex items-center gap-1 rounded-lg border border-slate-800 bg-slate-950 p-0.5 text-xs">
                        <Filter size={12} className="ml-1.5 text-slate-500" />
                        {(['ALL', 'EXTRACTED', 'INFERRED', 'AMBIGUOUS'] as const).map((conf) => (
                            <button
                                key={conf}
                                onClick={() => setConfidenceFilter(conf)}
                                className={`rounded-md px-2 py-1 text-[11px] font-medium transition-colors ${
                                    confidenceFilter === conf
                                        ? 'bg-indigo-500/20 text-indigo-300'
                                        : 'text-slate-400 hover:text-slate-200'
                                }`}
                            >
                                {conf}
                            </button>
                        ))}
                    </div>

                    {communities && communities.communities.length > 0 && (
                        <div className="flex items-center gap-1.5">
                            <Layers size={13} className="text-slate-500" />
                            <select
                                aria-label="Filter by community"
                                value={selectedCommunity}
                                onChange={(e) => setSelectedCommunity(e.target.value)}
                                className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-200 focus:border-indigo-500 focus:outline-none"
                            >
                                <option value="ALL">All Communities ({communities.total})</option>
                                {communities.communities.map((c) => (
                                    <option key={c.community_id} value={c.community_id}>
                                        Community {c.community_id} ({c.node_count} nodes, cohesion {c.cohesion.toFixed(2)})
                                    </option>
                                ))}
                            </select>
                        </div>
                    )}
                </div>

                <div className="flex items-center gap-3 text-xs text-slate-400">
                    <span>
                        Showing {filteredGraph.nodes.length} / {totalNodes} nodes · {filteredGraph.edges.length} edges
                    </span>
                    <span className="rounded border border-slate-700 bg-slate-950 px-2 py-0.5 font-mono text-[11px]">
                        {graphData.meta.commit_sha.slice(0, 8)}
                    </span>
                    {(hasPrevPage || hasNextPage) && (
                        <div className="flex items-center gap-1">
                            <button
                                disabled={!hasPrevPage}
                                onClick={() => loadGraphify(Math.max(0, nodeOffset - PAGE_NODE_LIMIT))}
                                className="rounded border border-slate-700 px-2 py-0.5 text-[11px] disabled:opacity-40"
                            >
                                Prev
                            </button>
                            <button
                                disabled={!hasNextPage}
                                onClick={() => loadGraphify(nodeOffset + PAGE_NODE_LIMIT)}
                                className="rounded border border-slate-700 px-2 py-0.5 text-[11px] disabled:opacity-40"
                            >
                                Next
                            </button>
                        </div>
                    )}
                </div>
            </div>

            {/* God-node quick bar */}
            {godNodes && godNodes.god_nodes.length > 0 && (
                <div className="flex flex-wrap items-center gap-2 border-b border-slate-800/80 bg-slate-900/40 px-4 py-1.5 text-xs">
                    <span className="inline-flex items-center gap-1 font-medium text-amber-300">
                        <Crown size={12} />
                        God Nodes:
                    </span>
                    {godNodes.god_nodes.slice(0, 6).map((g) => (
                        <button
                            key={g.id}
                            onClick={() => setSelectedNodeId(g.id)}
                            className={`rounded-full border px-2.5 py-0.5 text-[11px] transition-colors ${
                                selectedNodeId === g.id
                                    ? 'border-amber-400 bg-amber-500/20 text-amber-200'
                                    : 'border-amber-500/30 bg-amber-500/10 text-amber-300/90 hover:bg-amber-500/20'
                            }`}
                        >
                            {g.label} ({g.degree})
                        </button>
                    ))}
                </div>
            )}

            {/* Canvas + Detail Panel */}
            <div className="relative flex-1 min-h-[460px]">
                <ReactFlow
                    nodes={nodes}
                    edges={edges}
                    onNodesChange={onNodesChange}
                    onEdgesChange={onEdgesChange}
                    onNodeClick={(_, node) => setSelectedNodeId(node.id)}
                    fitView
                    minZoom={0.15}
                    maxZoom={2}
                >
                    <Background variant={BackgroundVariant.Dots} gap={18} size={1} color="#1e293b" />
                    <Controls className="!border-slate-700 !bg-slate-900 !text-slate-200" />
                    <MiniMap
                        nodeColor={(n) => (String(n.data?.label || '').startsWith('★') ? '#f59e0b' : '#6366f1')}
                        className="!border-slate-700 !bg-slate-900/90"
                    />
                </ReactFlow>

                {/* Legend */}
                <div className="pointer-events-none absolute bottom-3 left-3 rounded-lg border border-slate-800 bg-slate-950/90 px-3 py-2 text-[11px] text-slate-300">
                    <div className="flex flex-wrap items-center gap-3">
                        <span className="inline-flex items-center gap-1.5">
                            <span className="inline-block h-0.5 w-4 bg-indigo-400" />
                            EXTRACTED (static AST)
                        </span>
                        <span className="inline-flex items-center gap-1.5">
                            <span className="inline-block h-0.5 w-4 border-t-2 border-dashed border-cyan-400" />
                            INFERRED (hypothesis)
                        </span>
                        <span className="inline-flex items-center gap-1.5">
                            <span className="inline-block h-2.5 w-2.5 rounded-sm border border-amber-400 bg-amber-500/20" />
                            God Node
                        </span>
                    </div>
                </div>

                {/* Selected Node Inspector */}
                {selectedNode && (
                    <aside className="absolute right-3 top-3 z-10 max-h-[calc(100%-24px)] w-80 overflow-y-auto rounded-xl border border-slate-700 bg-slate-950/95 p-4 shadow-2xl backdrop-blur">
                        <div className="flex items-start justify-between gap-2">
                            <div>
                                <div className="flex items-center gap-1.5">
                                    {selectedNode.is_god_node && <Crown size={14} className="text-amber-400" />}
                                    <h4 className="text-sm font-semibold text-white">{selectedNode.label}</h4>
                                </div>
                                <p className="mt-0.5 break-all font-mono text-[11px] text-slate-400">
                                    {selectedNode.source_file || 'external/concept'}
                                    {selectedNode.source_location ? `:${selectedNode.source_location}` : ''}
                                </p>
                            </div>
                            <button
                                aria-label="Close node details"
                                onClick={() => setSelectedNodeId(null)}
                                className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-white"
                            >
                                <X size={14} />
                            </button>
                        </div>

                        <div className="mt-3 flex flex-wrap gap-1.5 text-[11px]">
                            <span className="rounded bg-slate-800 px-2 py-0.5 text-slate-300">
                                degree: {selectedNode.degree}
                            </span>
                            {selectedNode.community_id !== null && selectedNode.community_id !== undefined && (
                                <span className="rounded bg-indigo-500/15 px-2 py-0.5 text-indigo-300">
                                    community {selectedNode.community_id}
                                </span>
                            )}
                            {selectedNode.origin && (
                                <span className="rounded bg-slate-800 px-2 py-0.5 text-slate-400">
                                    origin: {selectedNode.origin}
                                </span>
                            )}
                        </div>

                        <div className="mt-4">
                            <h5 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                                Connected Edges ({connectedEdges.length})
                            </h5>
                            <div className="mt-2 space-y-1.5">
                                {connectedEdges.slice(0, 20).map((edge, idx) => {
                                    const otherId = edge.source === selectedNode.node_id ? edge.target : edge.source;
                                    const other = nodeLookup.get(otherId);
                                    const direction = edge.source === selectedNode.node_id ? '→' : '←';
                                    return (
                                        <button
                                            key={`${edge.source}-${edge.target}-${idx}`}
                                            onClick={() => setSelectedNodeId(otherId)}
                                            className="flex w-full items-center justify-between rounded-lg border border-slate-800 bg-slate-900/70 px-2.5 py-1.5 text-left text-xs hover:border-slate-600"
                                        >
                                            <span className="truncate text-slate-200">
                                                {direction} <span className="text-slate-400">{edge.relation}</span>{' '}
                                                {other?.label || otherId}
                                            </span>
                                            <span
                                                className={`ml-2 shrink-0 rounded px-1.5 py-0.5 text-[10px] font-medium ${
                                                    edge.confidence === 'EXTRACTED'
                                                        ? 'bg-indigo-500/20 text-indigo-300'
                                                        : edge.confidence === 'INFERRED'
                                                            ? 'bg-cyan-500/20 text-cyan-300'
                                                            : 'bg-slate-700 text-slate-300'
                                                }`}
                                            >
                                                {edge.confidence}
                                            </span>
                                        </button>
                                    );
                                })}
                            </div>
                        </div>
                    </aside>
                )}
            </div>
        </div>
    );
}

export function GraphifyGraphView(props: GraphifyGraphViewProps) {
    return (
        <ReactFlowProvider>
            <GraphifyGraphInner {...props} />
        </ReactFlowProvider>
    );
}
