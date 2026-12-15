# GraphOnboard — Graphify-Powered AI Codebase Onboarding Assistant

**Understand, navigate, and onboard onto unfamiliar codebases using structural code graphs and graph-aware AI.**

GraphOnboard extends the open-source [CodebaseQA](https://github.com/ShreeBohara/codebaseqa) project with **Graphify** as the core code intelligence layer, **graph-aware RAG**, an **8-module AI onboarding curriculum**, **multi-tenant authentication**, and **resilient partial indexing**.

---

## Key Capabilities

### 1. Graphify Code Intelligence (Phase 1 & 6)
- **Commit-keyed Graph Extraction**: Runs the `graphify` CLI (`graphify-out/graph.json`) during repository indexing, persisted separately from the legacy Tree-sitter dependency graph in `graphify_snapshots`, `graphify_nodes`, and `graphify_edges` keyed by `(repository_id, commit_sha)`.
- **Confidence Preservation**: Preserves Graphify edge classifications (`EXTRACTED`, `INFERRED`, `AMBIGUOUS`), community clustering (`community_id`), and high-connectivity **god nodes**.
- **Backend Pagination & Filtering**: Search, community filters, and edge-confidence filters operate across the full persisted graph on the backend rather than loading unbounded graphs into the browser.
- **Embedding-Independent Extraction**: Graphify extraction runs independently of vector embedding generation. If embedding or LLM credentials are unavailable, the repository enters `partial` status while preserving files, chunks, dependencies, and Graphify data.

### 2. Graph-Aware RAG & Hybrid Retrieval (Phase 2)
- **`GraphRetrievalService`**: Combines ChromaDB vector/hybrid search hits with Graphify node matching, bounded BFS traversal, community context, and god-node fallback for architecture queries.
- **Explicit Evidence Separation**: Distinguishes textual chunk citations from structural graph evidence (`EXTRACTED` vs. `INFERRED` / `AMBIGUOUS`) and falls back gracefully to standard RAG if Graphify data is absent.

### 3. 8-Module AI Onboarding Assistant (Phase 3)
- Generates a repository-specific onboarding curriculum per `(repository_id, commit_sha, user_id)`:
  1. Project Fundamentals
  2. Architecture and Module Relationships
  3. Application Entry Points (with Python library `__init__.py` awareness)
  4. Core Execution Flow
  5. Important Functions and Dependencies
  6. Data Flow
  7. Testing and Debugging
  8. Making Your First Code Change
- Includes repository-grounded multiple-choice quizzes evaluated on the backend, practical exercises, interactive Q&A, and persistent user progress.

### 4. Interactive Frontend (Phase 4 & 9.3)
- **Repository Intelligence Dashboard**: Displays Graphify status, commit SHA, node/edge counts, communities, and god nodes.
- **React Flow Graphify Explorer**: Visualizes nodes, god-node highlights, community filtering, `EXTRACTED` vs. `INFERRED` vs. `AMBIGUOUS` edge styling, and a node detail inspector.
- **Partial-Indexing UX**: Clearly distinguishes `Ready` (`completed`) from `Partial` (`partial`) repositories. When embedding/LLM credentials are missing, `Learn` and `Graph` remain accessible while `Chat` is marked unavailable with a clear explanation.

### 5. Multi-Tenant Authentication & Security Hardening (Phases 7–10)
- **JWT + Rotating Refresh Tokens**: Short-lived `Bearer` access tokens (`15m` default) and `HttpOnly` rotating refresh cookies (`devonboard_refresh_token`) with reuse detection, family revocation, and `X-Requested-With` CSRF protection.
- **Environment-Aware Cookie Security**: Refresh cookies set `Secure` when `AUTH_COOKIE_SECURE=true`, on HTTPS requests (`https` / `X-Forwarded-Proto: https`), or in non-debug/non-demo production with `ENFORCE_HTTPS_IN_PRODUCTION=true`, while allowing plain HTTP local development when `ENFORCE_HTTPS_IN_PRODUCTION=false`.
- **Tenant Isolation**: All repository, Graphify, onboarding, learning, search, and chat routes enforce `require_repo_access()` **before** initializing optional AI services (`dependencies.py:resolve_dependency`), returning `401` for unauthenticated requests and `404` for cross-user UUIDs.
- **Per-User Encrypted GitHub Tokens**: Private repository tokens are encrypted at rest via Fernet derived from `AUTH_SECRET_KEY`, never returned in API responses, and isolated per owner.
- **Demo Mode**: Preserved via `DEMO_MODE=true` for single-repository read/chat/learn demos without bypassing tenant isolation.

### Preserved CodebaseQA Features
- GitHub repository cloning & Tree-sitter parsing
- Streaming SSE RAG chat & semantic search
- Persona-based learning tracks, challenges (Bug Hunt, Code Trace, Fill-in-the-Blank), gamification (XP, levels, streaks, achievements), and CodeTour (`.tour`) export
- Optional GraphQL dashboard endpoint (`/graphql`) alongside REST

---

## Architecture Overview

![GraphOnboard architecture diagram](./docs/devonboard_arch.svg)

```mermaid
flowchart LR
  Web["Next.js 16 Frontend<br/>(React Flow Graphify UI, Onboarding, Chat)"] --> API["FastAPI + Auth Middleware<br/>(JWT, Refresh Cookies, Tenant Isolation)"]
  API --> Index["Indexing Pipeline"]
  Index --> TS["Tree-sitter Parser<br/>(Files & Chunks)"]
  Index --> GF["Graphify CLI<br/>(Nodes, Edges, Communities, God Nodes)"]
  Index --> VS["ChromaDB Vector Store<br/>(Embeddings, optional/partial-safe)"]
  API --> RAG["Graph-Aware RAG<br/>(Hybrid Search + GraphRetrievalService)"]
  API --> Onb["Onboarding Engine<br/>(8 Modules, Quizzes, Progress)"]
  GF --> DB[("SQLite / PostgreSQL<br/>(Commit-Keyed Snapshots)")]
  TS --> DB
  Onb --> DB
  RAG --> VS
  RAG --> DB
```

![CodebaseQA / GraphOnboard architecture diagram](./docs/arch_final.png)

| Layer | Technology | Location |
|-------|------------|----------|
| **Frontend** | Next.js 16 (App Router), React 19, TypeScript, Tailwind CSS, React Flow (`@xyflow/react`), Zustand | `apps/web/` |
| **Backend API** | FastAPI, SQLAlchemy (SQLite / PostgreSQL), Strawberry GraphQL, Tree-sitter, Graphify CLI | `apps/api/` |
| **Vector & Cache** | ChromaDB (vector/hybrid search), Redis (optional multi-worker rate limits, cache, SSE progress) | `apps/api/src/core/` |
| **Graph Store** | SQLite/PostgreSQL Graphify tables (primary), optional Neo4j projection | `apps/api/src/services/graphify_service.py` |

---

## Project Structure

```text
codebaseqa/
├── README.md                                  # Project overview, setup, API & validation summary
├── LICENSE                                    # MIT License (Copyright (c) 2026 Shree Bohara)
├── docs/
│   ├── devonboard_arch.svg                    # 4-layer GraphOnboard architecture diagram
│   ├── phase10_benchmark_click.json           # 20-question pallets/click evaluation benchmark
│   ├── usability_study_protocol.md            # 5-developer usability study protocol
│   └── deployment_postgres_redis.md           # PostgreSQL, Redis & security deployment guide
│
├── apps/
│   ├── web/                                   # FRONTEND (Next.js 16, React 19, TypeScript)
│   │   ├── package.json
│   │   └── src/
│   │       ├── lib/api-client.ts              # Typed REST client + JWT auth
│   │       ├── app/                           # App Router pages (/, /login, /repos, /learn, /chat)
│   │       └── components/                    # Branding, Hero, BentoGrid, RepoList, Graphify & Onboarding UI
│   │
│   └── api/                                   # BACKEND (FastAPI, SQLAlchemy, Graphify)
│       ├── .env                               # Local secrets & AI provider config (gitignored)
│       ├── requirements.txt
│       ├── src/
│       │   ├── main.py                        # FastAPI entrypoint & middleware
│       │   ├── config.py                      # Settings (app_name="GraphOnboard")
│       │   ├── dependencies.py                # DB/session & lazy resolve_dependency()
│       │   ├── api/                           # REST routes (auth, repos, graphify, onboarding, chat, search) & GraphQL
│       │   ├── core/                          # Auth, rate limiting, RepoManager, RAG pipeline
│       │   ├── models/                        # SQLAlchemy models, migrations, Pydantic schemas
│       │   └── services/                      # Indexing, Graphify, GraphRetrieval & Onboarding services
│       └── tests/                             # Unit & integration test suites
```

---

## Quick Start

### Prerequisites
- **Python 3.11+** and **Node.js 20+** (`pnpm`)
- **Graphify CLI** (`graphify`) installed and available on `PATH` (or configured via `GRAPHIFY_BIN`)
- **Optional AI Providers**: OpenAI (`OPENAI_API_KEY`), Azure OpenAI (`AZURE_OPENAI_*`), Anthropic (`ANTHROPIC_API_KEY`), or Ollama (`OLLAMA_BASE_URL`) for embeddings and LLM chat

### Local Development

```bash
# 1. Install frontend workspace dependencies (from repo root)
pnpm install

# 2. Start Backend API (Terminal 1)
cd apps/api
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

# Required for authentication
export AUTH_SECRET_KEY="replace-with-a-random-32-plus-char-secret"
# For plain HTTP local dev (http://127.0.0.1:8000):
export ENFORCE_HTTPS_IN_PRODUCTION="false"
# Optional AI credentials:
# export OPENAI_API_KEY="sk-..."

uvicorn src.main:app --reload --host 127.0.0.1 --port 8000

# 3. Start Web Frontend (Terminal 2)
cd apps/web
pnpm dev
```

Endpoints:
- Web UI: `http://localhost:3000`
- API Docs: `http://127.0.0.1:8000/docs`
- Liveness Probe: `http://127.0.0.1:8000/health`
- Diagnostics: `http://127.0.0.1:8000/health/details`

---

## Key API Endpoints

| Area | Endpoints |
|------|-----------|
| **Auth** | `POST /api/auth/register`, `POST /api/auth/login`, `POST /api/auth/refresh`, `POST /api/auth/logout`, `GET /api/auth/me`, `PUT /api/auth/github-token` |
| **Repositories** | `POST /api/repos/`, `GET /api/repos/`, `GET /api/repos/{repo_id}`, `DELETE /api/repos/{repo_id}`, `GET /api/repos/{repo_id}/files/content` |
| **Graphify** | `GET /api/repos/{repo_id}/graphify/status`, `GET /api/repos/{repo_id}/graphify`, `GET /api/repos/{repo_id}/graphify/communities`, `GET /api/repos/{repo_id}/graphify/god-nodes` |
| **Onboarding** | `POST /api/repos/{repo_id}/onboarding/generate`, `GET /api/repos/{repo_id}/onboarding/modules/{module_id}`, `GET .../quiz`, `POST .../quiz/submit`, `POST .../complete`, `GET .../progress` |
| **Chat & Search** | `POST /api/chat/sessions`, `POST /api/chat/sessions/{session_id}/messages`, `POST /api/search/` |
| **GraphQL** | `POST /graphql` (`repo`, `learnerDashboard`, `completeLesson`) |

---

## Running Tests

### Backend (`apps/api`)
```bash
cd apps/api
pytest -q
```
> Note: `tests/integration/test_neo4j_live.py` (9 tests) skips unless `NEO4J_TEST_URI` and `NEO4J_TEST_PASSWORD` are set.

### Frontend (`apps/web`)
```bash
cd apps/web
pnpm test
pnpm type-check
pnpm lint
pnpm build
```

---

## Documentation & Validation Artifacts

- **20-Question Evaluation Benchmark (`pallets/click`)**: [`docs/phase10_benchmark_click.json`](./docs/phase10_benchmark_click.json)
- **5-Developer Usability Study Protocol**: [`docs/usability_study_protocol.md`](./docs/usability_study_protocol.md)
- **PostgreSQL, Redis & Security Deployment Guide**: [`docs/deployment_postgres_redis.md`](./docs/deployment_postgres_redis.md)

---

## Current Limitations

- **AI Credentials Required for Full Indexing & Chat**: Without LLM/embedding credentials, repositories stop at `partial` status (Graphify and onboarding work; vector semantic search and AI chat are unavailable).
- **Static Graph Scope**: Graphify represents static structural and inferred code relationships and does not prove complete runtime execution paths.
- **Validation Status**: Automated backend (`204` tests), frontend (`18` tests, type-check, lint, build), migration, and live HTTP multi-tenant smoke tests pass; live LLM answer quality, real browser E2E screenshots, and the 5-developer usability study still require an environment with AI credentials, browser automation, and human participants.

---

## Attribution & License

GraphOnboard is extended from **CodebaseQA** by **Shree Bohara** ([GitHub](https://github.com/ShreeBohara) • [LinkedIn](https://linkedin.com/in/ShreeBohara)).

Licensed under the **MIT License** — see [`LICENSE`](./LICENSE) for the full copyright and permission notice (`Copyright (c) 2026 Shree Bohara`).
