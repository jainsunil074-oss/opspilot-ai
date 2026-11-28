# OpsPilot AI

Multi-agent DevOps incident analysis. Upload operational logs, and OpsPilot parses, groups and classifies them, then (as milestones land) investigates root causes, writes runbooks, and opens JIRA tickets and Slack notifications behind human approval.

**Current status: Milestones 1–4 complete.** Verified end to end locally with a real LLM, JIRA and Slack; ready to deploy to Render. See the [implementation checklist](docs/implementation-checklist.md) for exactly what is and isn't built.

| What works today | Coming next |
|---|---|
| 5 agents on a LangGraph StateGraph with Postgres checkpoints · grounded root-cause analysis (facts vs hypotheses, confidence, evidence, cited sources) · runbooks with danger flags and rollback · RAG knowledge base on pgvector with prompt-injection screening · JIRA tickets + Slack notifications behind human approval, deduplicated · encrypted integration settings · secure upload with redaction · RBAC + tenant isolation · 7-page Streamlit UI | M4: security test pass, CI, Render deployment |

Docs: [Architecture & diagrams](docs/architecture.md) · [API contracts](docs/api-contracts.md) · [Checklist](docs/implementation-checklist.md)

## Quick start (local Docker)

Requirements: Docker Desktop (or Docker Engine) with Compose v2.24+. No local Python needed.

```bash
cp .env.example .env        # optional, every setting has a safe local default
docker compose up --build
```

| Service | URL |
|---|---|
| Frontend (Streamlit) | http://localhost:8501 |
| Backend API | http://localhost:8000 |
| API docs (Swagger) | http://localhost:8000/docs |
| PostgreSQL (pgvector) | `localhost:5432` (user/pass/db `opspilot`) |
| Redis | `localhost:6379` |

Sign in with the bootstrap admin: **`admin@opspilot.local` / `ChangeMe123!`** (set `ADMIN_EMAIL`/`ADMIN_PASSWORD` in `.env` before the first start to change it). Then go to **Log Upload → Sample log files → Analyze**.

If a host port is taken, override it in `.env` (`POSTGRES_HOST_PORT`, `REDIS_HOST_PORT`).

### LLM, Slack and JIRA

All set in `.env` (see `.env.example`), or for Slack/JIRA on the **Integration Settings** page (encrypted at rest).

* **LLM:** `OPENAI_API_KEY`. For an OpenRouter key also set `OPENAI_BASE_URL=https://openrouter.ai/api/v1`, `LLM_MODEL=openai/gpt-4o-mini`, `EMBEDDING_MODEL=openai/text-embedding-3-small`.
* **Slack:** `SLACK_BOT_TOKEN` (scope `chat:write`) and `SLACK_CHANNEL_ID`, then `/invite @your-bot` in the channel.
* **JIRA Cloud:** `JIRA_BASE_URL`, `JIRA_EMAIL`, `JIRA_API_TOKEN`, `JIRA_PROJECT_KEY`, `JIRA_ISSUE_TYPE`.
* Use **Test connection** on the settings page to verify. CRITICAL (and optionally HIGH) incidents pause for approval before anything is sent.

Without an LLM key the platform still runs end to end: the Log Reader is deterministic, Remediation and Cookbook fall back to curated playbooks, and RAG uses an offline hashing embedder. The LLM only ever sees redacted excerpts. For LangSmith tracing, set `LANGSMITH_TRACING=true` and `LANGSMITH_API_KEY`.

## Database migrations

Migrations run automatically when the backend container starts (`RUN_MIGRATIONS=true`, with retries). Manual commands:

```bash
docker compose exec backend alembic upgrade head          # apply
docker compose exec backend alembic current               # show revision
docker compose exec backend alembic downgrade -1          # roll back one
docker compose exec backend alembic check                 # verify models == migrations
# create a new migration after changing database/models.py:
docker compose run --rm -v "$PWD/database/migrations/versions:/app/database/migrations/versions" \
  backend alembic revision --autogenerate -m "describe change"
```

The Postgres init script (`infrastructure/docker/postgres-init/01-init.sh`) enables `pgvector` and creates the `opspilot_test` database on first boot. To reset all data: `docker compose down -v`.

## Tests and quality checks

Everything runs inside the backend container (dev tools are installed in the local image):

```bash
docker compose exec backend pytest                                   # 191 tests (unit + API/workflow/security on real Postgres + eval)
docker compose exec backend pytest --cov=backend --cov=database      # coverage (94%)
docker compose exec backend python -m backend.services.evaluation test-data   # evaluation report (JSON)
docker compose run --rm --no-deps -v "$PWD:/src" -w /src backend sh -c "ruff check . && black --check . && mypy"
```

* `tests/unit`: parser, classifier, severity rules, Log Reader agent (LLM mocked), redaction, security, config, rate limiting, file validation.
* `tests/integration`: the HTTP API end to end on the `opspilot_test` database, covering auth, RBAC, tenant isolation, upload validation, redaction-at-rest, analysis, SSE, filters, dashboard, retries. Each session runs the migrations down and up.
* `tests/eval`: quality gate on the labelled datasets in `test-data/eval/expected.json`.

Mocks are used only in automated tests. The application never substitutes mock data for real functionality. A labelled demo mode for integrations arrives with them in M3.

## Project layout

```
backend/          FastAPI app
  agents/         one module per agent (pure: typed input -> typed output)
  api/            routers + dependencies (auth, RBAC)
  core/           config, logging, errors, security, redaction, rate limiting, LLM provider
  graph/          LangGraph state contract (workflow in M2)
  prompts/        versioned prompts with prompt-injection guards
  schemas/        shared Pydantic contracts (API + agents)
  services/       file storage, incidents, analysis runner, execution tracker, audit, evaluation
  tools/          deterministic log parser and classifier
database/         SQLAlchemy models, session, Alembic migrations
frontend/         Streamlit app (pages/, components/, services/api_client.py)
tests/            unit / integration / eval
test-data/        sample logs (6 incident types) + evaluation ground truth
infrastructure/   docker entrypoint + postgres init (render/ in M4)
docs/             architecture, API contracts, checklist
```

## Configuration

All configuration comes from environment variables. See [.env.example](.env.example). Never commit `.env`. In `APP_ENV=production` the backend refuses to start with the default `SECRET_KEY` or `ADMIN_PASSWORD`.

## Deployment (Render)

`render.yaml` is a Render Blueprint that creates PostgreSQL 16 (pgvector) and two Docker web services. Follow **[docs/render-deployment.md](docs/render-deployment.md)**: step-by-step setup, environment variables, migrations, restarts, monitoring, and free-plan limitations. The most important limitation: free Postgres expires after 30 days.

## Security

See **[docs/security.md](docs/security.md)** for the Milestone 4 review, fixes, verified controls and residual risks. CI runs lint, types, the full test suite (≥90% coverage), `pip-audit` and Docker builds on every pull request.

## Contributing

Two-track ownership (platform vs. AI/agents) is described in [architecture.md §8](docs/architecture.md#8-team-split). Work on feature branches, open PRs, and require review plus green tests before merging. Changes to `backend/schemas/` or `backend/graph/state.py` are contract changes and need both owners' approval.
