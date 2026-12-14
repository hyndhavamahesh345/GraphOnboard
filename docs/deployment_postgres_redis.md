# PostgreSQL, Redis, and Security Deployment Guide (Task 5)

> [!IMPORTANT]
> This document describes deployment requirements and observed configuration behavior. Full multi-user production readiness requires live staging deployment testing with TLS, PostgreSQL, Redis, and configured AI credentials.

## 1. PostgreSQL Migration Requirements

- **Connection String**: Set `DATABASE_URL` to a PostgreSQL driver URL (e.g., `postgresql+psycopg2://user:pass@host:5432/devonboard` or `postgresql+psycopg://...`).
- **Schema Initialization & Runtime Migrations**:
  - `init_db(engine)` (`src/models/database.py`) creates missing tables via `Base.metadata.create_all(bind=engine)`.
  - `run_pending_migrations(engine)` (`src/models/migrations.py`) applies idempotent `ALTER TABLE ... ADD COLUMN` and `CREATE INDEX IF NOT EXISTS` statements.
  - Note: `_drop_legacy_github_url_unique_sqlite()` runs **only** on SQLite (`engine.dialect.name == "sqlite"`). On a fresh PostgreSQL database, `repositories.github_url` is already created without a global `UNIQUE` constraint (scoped by `owner_id`). If migrating an existing pre-Phase-7 PostgreSQL database, drop any legacy `repositories_github_url_key` constraint explicitly via `ALTER TABLE repositories DROP CONSTRAINT IF EXISTS repositories_github_url_key;`.
- **Production Backup**: Run `pg_dump` before schema upgrades and test `pg_restore` against a staging instance.

## 2. Redis Requirements

Set `REDIS_URL` (e.g., `redis://redis-host:6379/0`) in multi-worker / production deployments:
1. **Auth & Demo Rate Limiting** (`src/core/rate_limit.py`): Without Redis, rate-limit counters live in process memory (`InMemoryRateLimiter`) and do not coordinate across multiple Uvicorn/Gunicorn workers.
2. **Chat Cache** (`src/core/cache/chat_cache.py`): Caches query embeddings and retrieval results across workers.
3. **Indexing Progress Streams** (`src/core/progress.py`): Shares SSE indexing progress across workers; falls back to in-memory state on single-process local setups.

## 3. Security & Refresh Cookie Review

### Refresh Cookie `Secure` Flag (Fixed in Phase 10)
- `src/api/routes/auth.py` (`_is_cookie_secure(request)`):
  - Sets `Secure` on `devonboard_refresh_token` when:
    1. `AUTH_COOKIE_SECURE=true`, **or**
    2. `DEBUG=false`, `DEMO_MODE=false`, and `ENFORCE_HTTPS_IN_PRODUCTION=true`, **or**
    3. The incoming request is HTTPS (`request.url.scheme == "https"` or `X-Forwarded-Proto: https`).
  - Plain HTTP local development (`http://127.0.0.1` / `http://localhost` with `ENFORCE_HTTPS_IN_PRODUCTION=false`) omits `Secure` so browser and HTTP client refresh/logout flows work without HTTPS, while HTTPS/production deployments enforce `Secure`, `HttpOnly`, `SameSite=lax`, and `X-Requested-With` CSRF checks.

### Tenant Isolation & Private GitHub Token Handling
- **Ownership Enforcement**: All repository, Graphify, onboarding, learning, search, and chat endpoints verify `require_repo_access(db, repo_id, current_user)` before initializing optional AI services (`dependencies.py:resolve_dependency`), returning `401` for unauthenticated requests and `404` for cross-user UUIDs.
- **Private GitHub Tokens** (`src/core/auth.py`, `src/core/github/repo_manager.py`):
  - Per-user tokens are encrypted at rest (`User.github_token_encrypted` via Fernet derived from `AUTH_SECRET_KEY`) and never returned in API responses (`UserResponse.has_github_token` exposes only a boolean).
  - `resolve_repo_github_token()` uses only the repository owner's encrypted token; server-wide `GITHUB_TOKEN` is blocked unless explicitly opted in for admin-authorized flows.
  - `RepoManager` validates GitHub URLs (`GITHUB_TOKEN_HOSTS = {"github.com", "www.github.com"}`), enforces path containment inside tenant-scoped directories (`data/repos/{tenant_id}/{owner}/{name}`), and avoids shell interpolation.
- **Production Secrets**: `validate_production_config()` (`src/core/auth.py`) rejects startup in `ENVIRONMENT=production` if `AUTH_SECRET_KEY` is missing or weak, and `HTTPSRedirectMiddleware` enforces HTTPS when `ENFORCE_HTTPS_IN_PRODUCTION=true`.
