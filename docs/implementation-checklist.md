# Implementation checklist

Legend: ✅ implemented and tested · ⏳ planned · 🔸 partial (see note)

## Process steps (brief §18)

- ✅ 1. Requirements analysis and architecture documentation ([architecture.md](architecture.md) §1)
- ✅ 2. System architecture diagram (§2)
- ✅ 3. Database ER diagram (§3)
- ✅ 4. Shared Pydantic schemas for all five agents (§4, `backend/schemas/`)
- ✅ 5. REST API contracts ([api-contracts.md](api-contracts.md))
- ✅ 6. LangGraph workflow design (§5) and `IncidentState` contract (`backend/graph/state.py`)
- ✅ 7. Project folder structure
- ✅ 8. Milestone 1
- ✅ 9. Docker Compose verified: all four services healthy, live E2E over HTTP
- ✅ 10. Automated tests: 108 passing, 94% backend coverage; ruff, black and mypy clean
- ⏳ 11. Milestones 2–4
- ⏳ 12. Full local E2E, then Render

## Milestone 1: Foundation ✅

| Item | Status | Evidence |
|---|---|---|
| Repo setup, pinned deps, ruff/black/mypy/pytest config | ✅ | `pyproject.toml`, `requirements*.txt` |
| Docker Compose: postgres+pgvector, redis, backend, frontend, health checks, volumes | ✅ | `docker compose ps`: all healthy |
| Alembic migration for all 16 tables + pgvector + indexes | ✅ | up/down/up exercised every test session, `alembic check` clean |
| FastAPI: envelope, central errors, request IDs, JSON logs, CORS, security headers | ✅ | `backend/main.py`, `core/` |
| Auth: JWT + bcrypt, RBAC (viewer/engineer/admin), bootstrap admin, user creation | ✅ | `tests/integration/test_api.py` |
| Tenant isolation | ✅ | `test_tenant_isolation` |
| Rate limiting (Redis, in-memory fallback) | ✅ | `test_rate_limit_and_files.py`, live headers |
| Audit logs | ✅ | login/upload/analyze/resolve/user-create |
| Log upload: type/size/structure validation, sanitised names, secret redaction before storage | ✅ | upload tests |
| Log Reader Agent: deterministic TXT/LOG/JSON/NDJSON/CSV parsing, timestamps, levels, services, error codes, trace IDs, multi-line stacks | ✅ | `test_log_parser.py` |
| Duplicate grouping, recurring detection, related-group correlation, rule-based severity | ✅ | `test_log_classifier.py` |
| LLM semantic classification for ambiguous groups (structured output, validated, floors, failure-tolerant) | ✅ (mocked in tests) | `test_log_reader_agent.py`. Not exercised against the real OpenAI API (no key in this environment) |
| Async analysis + SSE progress | ✅ | `test_sse_stream_emits_update_and_complete`, live curl |
| Agent execution tracking: timings, retries, tokens, cost | ✅ | `test_execution_tracker_retries_retryable_errors` |
| Restart recovery (interrupted → failed) | ✅ | `recover_interrupted_incidents`. Replaced by checkpoint resume in M2 |
| Streamlit: login, Dashboard, Log Upload (+samples), Incident Analysis, Agent Monitor, Incident History | ✅ | headless `AppTest` run of every page against the live backend: 0 exceptions |
| Six sample datasets + evaluation ground truth | ✅ | `test-data/`. Eval: category/severity/service/evidence/redaction accuracy all 1.0 |

## Milestone 2: Multi-agent workflow ⏳

- ⏳ Remediation Agent (facts vs hypotheses, confidence, evidence refs). Initially without RAG, RAG added in M3
- ⏳ Cookbook Synthesizer Agent (prerequisites, steps, validation, rollback, danger flags, Markdown export)
- ⏳ LangGraph `StateGraph` in `backend/graph/` replacing the sequential runner
- ⏳ Postgres checkpointing + resume after restart
- ⏳ Per-node retry policy
- ⏳ Remediation/cookbook evaluation metrics (root-cause evidence recall, recommendation quality rubric)
- ⏳ Incident Analysis page: render root cause / remediation / cookbook tabs (placeholders already wired)

## Milestone 3: Intelligence and integrations ⏳

- ⏳ RAG: upload, extract, clean, chunk, embed, pgvector search, source references, delete/re-index, injection guard
- ⏳ JIRA agent (REST API, dedup key, retries, priority mapping)
- ⏳ Notification agent (Slack Web API, dedup, status tracking)
- ⏳ Human approval: `interrupt` + `/approve` `/reject`
- ⏳ Integration settings API + page (Fernet-encrypted secrets, masked responses)
- ⏳ Knowledge Base and Settings pages
- ⏳ Demo mode (clearly labelled simulated integrations)

## Milestone 4: Production readiness ⏳

- ⏳ Security test pass (authz matrix, injection, upload fuzzing)
- ⏳ LangSmith tracing verified with a real key
- ⏳ `render.yaml`, Render deployment guide, free-plan limitations
- ⏳ CI workflow (lint, type, test on PR)

## Known limitations (current)

- Streamlit sessions are in-memory: a browser refresh requires signing in again.
- Analysis runs in-process (single Uvicorn worker). Celery/Render worker is deferred until analyses need it (decision D6).
- Syslog timestamps have no year, so the current UTC year is assumed.
