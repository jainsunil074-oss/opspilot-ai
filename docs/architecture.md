# OpsPilot AI: Architecture

Status: Milestones 1–3 implemented and tested. Items marked **(M4)** are not built yet.

## 1. Requirements analysis and key decisions

| # | Decision | Why |
|---|----------|-----|
| D1 | **Python end to end**: FastAPI backend, Streamlit frontend, communicating only over REST + SSE. | Required by the brief. Keeps the UI replaceable and the agent logic UI-independent. |
| D2 | **Agents are pure functions** (`typed input → typed output`, no DB/HTTP inside). Persistence, retries and tracking live in the orchestration layer (`ExecutionTracker`, later LangGraph nodes). | Every agent is unit-testable in isolation; the LangGraph migration in M2 does not touch agent code. |
| D3 | **Deterministic first, LLM second.** Parsing, grouping and severity are rule-based; the LLM only refines groups the rules could not categorise, and its output is schema-validated and clamped (e.g. FATAL is never below HIGH). | The brief forbids relying on an LLM for basic parsing. Results are reproducible and auditable, and the system works with no API key. |
| D4 | **Redact on ingest.** Uploaded logs are redacted *before* they are stored, logged or sent to an LLM. | One choke point. Nothing downstream can leak what was never stored. |
| D5 | **Uploads live in Postgres (`uploaded_files.content`)**, capped at 10 MB/file. | Render web services have ephemeral disks. With a size cap, DB storage is simpler and safer than adding object storage to the MVP. A `FileService` boundary allows swapping in S3-compatible storage later. |
| D6 | **In-process background tasks, one Uvicorn worker** for analysis in M1–M3. Redis is used for rate limiting. Celery stays optional. | "Keep the first implementation as simple as possible." Analyses take milliseconds (rules) to seconds (LLM). On restart, interrupted incidents are marked failed (M1) and later resumed from LangGraph checkpoints (M2). |
| D7 | **SSE progress by DB polling** (1 s) rather than in-memory pub/sub. | Works across processes and restarts, and needs no extra infrastructure. |
| D8 | **Tenant isolation at the query layer.** Every tenant-owned table has `tenant_id`, every service query filters on it, and a cross-tenant lookup returns 404 (not 403) to avoid ID enumeration. | Multi-user ready without Postgres RLS complexity. RLS can be layered on later. |
| D9 | **Human approval gates all external side effects** (JIRA, Slack) via LangGraph `interrupt` **(M3)**. The platform never executes remediation commands. | Required by the brief. Cookbook commands are display-only. |

## 2. System architecture

```mermaid
flowchart TB
  subgraph Client["Streamlit frontend :8501"]
    UI[Pages: Dashboard · Upload · Incident Analysis · Agent Monitor · History · Knowledge Base · Settings]
    APIC[services/api_client.py<br/>REST + SSE client]
    UI --> APIC
  end

  subgraph API["FastAPI backend :8000"]
    MW[Middleware: request-id · structured logs · CORS · rate limit · security headers]
    R[Routers: auth · logs · incidents · dashboard · health]
    SVC[Services: FileService · IncidentService · Audit · Bootstrap]
    RUN[IncidentAnalysisRunner<br/>LangGraph StateGraph + Postgres checkpoints]
    TRK[ExecutionTracker<br/>retries · timings · tokens · cost]
    MW --> R --> SVC
    R -- BackgroundTasks --> RUN --> TRK
  end

  subgraph Agents["Agents (pure, independently testable)"]
    A1[1 Log Reader / Classifier]
    A2[2 Remediation]
    A3[3 Cookbook Synthesizer]
    A4[4 JIRA Ticket]
    A5[5 Notification]
    TOOLS[tools/: log_parser · log_classifier · redaction]
    RAG[rag/: extract · chunk · embed · pgvector search · injection guard]
  end

  subgraph Data["Data"]
    PG[(PostgreSQL 16 + pgvector)]
    RD[(Redis: rate limiting)]
  end

  EXT1[OpenAI-compatible API<br/>OpenAI / OpenRouter]
  EXT2[Slack Web API]
  EXT3[JIRA Cloud REST v3]
  LS[LangSmith tracing (optional)]

  APIC -- HTTPS JSON / SSE --> MW
  TRK --> A1 & A2 & A3 & A4 & A5
  A1 --> TOOLS
  A2 --> RAG --> PG
  SVC --> PG
  RUN --> PG
  MW --> RD
  A1 -. redacted samples only .-> EXT1
  A4 --> EXT3
  A5 --> EXT2
  RUN -. traces .-> LS
```

### Request flow (Milestone 1, implemented)

```mermaid
sequenceDiagram
  participant U as Streamlit
  participant A as FastAPI
  participant DB as Postgres
  participant W as Background runner
  U->>A: POST /api/logs/upload (multipart)
  A->>A: validate type/size/structure → sanitise name → redact secrets
  A->>DB: INSERT uploaded_files (redacted content), audit_logs
  A-->>U: 201 [{id, redaction_count, ...}]
  U->>A: POST /api/incidents/analyze {file_ids}
  A->>DB: INSERT incidents(pending), incident_files, audit_logs
  A-->>U: 202 {incident_id, stream_url}
  A->>W: BackgroundTasks.add_task(run)
  W->>DB: status=running, agent_executions(running)
  W->>W: LogReaderAgent.run() (parse → group → classify → optional LLM)
  W->>DB: log_entries (bulk), classified_issues, agent_executions(succeeded), incident(completed)
  U->>A: GET /api/incidents/{id}/stream (SSE)
  loop every 1s until terminal
    A->>DB: snapshot status + agent executions
    A-->>U: event: update
  end
  A-->>U: event: complete
```

## 3. Database ER diagram

All tables are created by Alembic migration `0001_initial_schema` (including pgvector and the HNSW/GIN indexes). Tables for M2–M4 already exist, so later milestones need no schema churn.

```mermaid
erDiagram
  tenants ||--o{ users : has
  tenants ||--o{ uploaded_files : owns
  tenants ||--o{ incidents : owns
  tenants ||--o{ runbooks : owns
  tenants ||--o{ integration_configs : configures
  tenants ||--o{ audit_logs : records
  users ||--o{ incidents : created_by
  users ||--o{ uploaded_files : uploaded_by
  incidents ||--o{ incident_files : uses
  uploaded_files ||--o{ incident_files : in
  incidents ||--o{ log_entries : contains
  incidents ||--o{ classified_issues : groups
  incidents ||--o{ agent_executions : traced_by
  incidents ||--o{ remediation_actions : recommends
  incidents ||--o{ jira_tickets : raises
  incidents ||--o{ slack_notifications : sends
  incidents ||--o{ approvals : gated_by
  runbooks ||--o{ document_chunks : split_into

  tenants { uuid id PK  string name  string slug UK }
  users { uuid id PK  uuid tenant_id FK  string email UK  string password_hash  string role  bool is_active }
  uploaded_files { uuid id PK  uuid tenant_id FK  string filename  string file_format  int size_bytes  string sha256  int redaction_count  bytea content }
  incidents { uuid id PK  uuid tenant_id FK  string status  string severity  string primary_category  jsonb affected_services  jsonb analysis  jsonb root_cause  string approval_status  int duration_ms  int total_tokens  float total_cost_usd }
  incident_files { uuid incident_id PK,FK  uuid uploaded_file_id PK,FK }
  log_entries { uuid id PK  uuid incident_id FK  int line_number  timestamptz timestamp  string level  string service  text message  string error_code  string trace_id  jsonb attributes }
  classified_issues { uuid id PK  uuid incident_id FK  string signature  string category  string severity  int count  bool is_recurring  jsonb sample_messages  jsonb trace_ids  string classification_source }
  agent_executions { uuid id PK  uuid incident_id FK  string agent_name  string status  int duration_ms  int retry_count  jsonb input_summary  jsonb output_summary  int prompt_tokens  int completion_tokens  float cost_usd }
  remediation_actions { uuid id PK  uuid incident_id FK  string title  float confidence  bool is_hypothesis  string risk_level  jsonb evidence  jsonb sources }
  runbooks { uuid id PK  uuid tenant_id FK  string title  string doc_type  string sha256  text content_text  jsonb metadata  int chunk_count }
  document_chunks { uuid id PK  uuid runbook_id FK  uuid tenant_id FK  int chunk_index  text content  vector embedding  jsonb metadata }
  jira_tickets { uuid id PK  uuid incident_id FK  string dedup_key UK  string issue_key  string issue_url  string status  int attempts  bool is_demo }
  slack_notifications { uuid id PK  uuid incident_id FK  string dedup_key UK  string channel_id  string message_ts  string status  bool is_demo }
  approvals { uuid id PK  uuid incident_id FK  string action_type  string status  uuid decided_by FK  timestamptz decided_at }
  integration_configs { uuid id PK  uuid tenant_id FK  string provider  jsonb config  bytea encrypted_secrets  bool is_enabled }
  audit_logs { bigint id PK  uuid tenant_id FK  uuid user_id FK  string action  string resource_type  string resource_id  jsonb details  string ip_address }
```

Indexes: `(tenant_id, created_at|severity|status)` on incidents, GIN on `incidents.affected_services` (service filter), `(incident_id, level)` and `trace_id` on log_entries, HNSW `vector_cosine_ops` on `document_chunks.embedding`, unique `dedup_key` on jira_tickets/slack_notifications (duplicate prevention at the DB level).

## 4. Shared Pydantic schemas (contract between Developer A and B)

| File | Contents |
|------|----------|
| [`backend/schemas/common.py`](../backend/schemas/common.py) | `Severity`, `LogLevel`, `IssueCategory`, `IncidentStatus`, `AgentName`, `AgentStatus`, `Role`, `ApprovalStatus`, `ApiResponse[T]` envelope |
| [`backend/schemas/logs.py`](../backend/schemas/logs.py) | `LogEntry`, `ParseStats`, `IssueGroup`, `ClassifiedIssue` |
| [`backend/schemas/agents.py`](../backend/schemas/agents.py) | I/O for all five agents: `LogReaderInput/Output`, `RemediationOutput` (`RootCause` with separate `confirmed_facts` and `hypotheses`, `Evidence`, `SourceReference`), `CookbookOutput` (`CookbookStep` with `is_dangerous`, `rollback`), `JiraTicketOutput`, `NotificationOutput`, `TokenUsage` |
| [`backend/schemas/api.py`](../backend/schemas/api.py) | REST request/response models |
| [`backend/graph/state.py`](../backend/graph/state.py) | `IncidentState` TypedDict for LangGraph (list fields merged with `operator.add`) |

Changing any of these files is a contract change and needs review from both developers.

## 5. LangGraph workflow (implemented: `backend/graph/`)

```mermaid
flowchart TD
  START([START]) --> LR[log_reader]
  LR -->|errors / no entries| FAIL[mark_failed]
  LR --> PERSIST[persist_structured_logs]
  PERSIST --> REM[remediation<br/>RAG retrieve → LLM structured output]
  REM --> CB[cookbook]
  CB --> EVAL{evaluate_severity<br/>CRITICAL? or HIGH and JIRA_FOR_HIGH?}
  EVAL -->|no external action| NOTIFY_CHECK{notify on this severity?}
  EVAL -->|ticket required| APPROVAL{approval required?}
  APPROVAL -->|yes| INT[[interrupt: await human<br/>POST /approve or /reject]]
  INT -->|approved| JIRA[jira_ticket]
  INT -->|rejected| FINAL
  APPROVAL -->|no / auto-approved| JIRA
  JIRA --> NOTIFY[notification]
  NOTIFY_CHECK -->|yes| NOTIFY
  NOTIFY_CHECK -->|no| FINAL
  NOTIFY --> FINAL[finalize: persist results, totals]
  FINAL --> END([END])
  FAIL --> END
```

* **State:** `IncidentState` (see §4). Each node returns a partial update. `agent_execution_history` and `errors` are reducers.
* **Node names** are `log_reader_agent`, `retrieve_context`, `remediation_agent`, `cookbook_agent`, `plan_actions`, `approval_gate`, `jira_agent`, `notification_agent`, `skip_external` and `finalize`. They must differ from state keys.
* **Checkpointing:** `langgraph-checkpoint-postgres` (`PostgresSaver`) on the same database, keyed `thread_id = incident_id`. On startup, `runner.recover()` resumes interrupted runs from their checkpoint. A test proves a workflow paused in one app instance completes after approval in a fresh one.
* **Retries:** `ExecutionTracker` retries retryable agent errors with backoff and records timings, tokens and cost. The JIRA/Slack clients retry 429/5xx and honour `Retry-After`.
* **Failure policy:** the Log Reader is mandatory. Remediation, Cookbook, JIRA and Slack failures are recorded in `errors` and the workflow continues. LLM failures fall back to deterministic playbooks (`method: "rule"`).
* **Grounding:** Remediation evidence must be verbatim from log samples, sources must be retrieved chunks, unverifiable "facts" are demoted to hypotheses, and confidence is capped without evidence. Cookbook danger flags and Markdown are deterministic.
* **Dedup:** each incident has an idempotency key (`jira:{id}` / `slack:{id}`). Cross-incident dedup uses a failure fingerprint (tenant + category + service + signature) within `JIRA_DEDUP_HOURS` / `SLACK_DEDUP_MINUTES`.
* **Human-in-the-loop:** `interrupt()` before any external side effect. `/approve` and `/reject` resume the thread with `Command(resume=...)`.
* **Permissions:** external nodes run only if the tenant's integration is enabled *and* the approval was granted by a user with role `engineer`+. Agents have no shell or infrastructure tools.
* **Tracing:** LangSmith via standard env vars when `LANGSMITH_TRACING=true` (wired in `backend/core/llm.py`).

## 6. Security model

| Control | Implementation (M1) |
|---------|---------------------|
| Authentication | JWT (HS256, issuer-checked, required claims), bcrypt (cost 12) passwords, constant-time-ish login (dummy hash for unknown users), generic error messages |
| Authorization | Roles `viewer < engineer < admin` via the `require_role` dependency. Viewers are read-only, engineers upload/analyze/resolve, admins manage users (and integrations in M3) |
| Tenant isolation | `tenant_id` in token, re-checked against the DB user. All queries are tenant-filtered, and cross-tenant access returns 404 |
| Input validation | Pydantic everywhere. Extension allow-list, 10 MB cap enforced while streaming, binary rejection, JSON/CSV structure checks, filename sanitisation (path traversal), LIKE-wildcard escaping |
| Secret redaction | `core/redaction.py`: AWS/OpenAI/GitHub/Slack keys, JWTs, bearer/basic tokens, URL credentials, key=value secrets, private keys, Luhn-valid card numbers, emails. Applied on ingest, in log formatting and in LLM prompts |
| Prompt injection | Untrusted content is wrapped in `<untrusted_data>` with an explicit system guard, LLM outputs are schema-validated, hallucinated indexes ignored and severity floors enforced. RAG chunks get the same treatment in M3 |
| Rate limiting | Fixed window per client IP (Redis, failing open to in-memory), stricter on `/api/auth/login` |
| Audit | `audit_logs`: login success/failure, user creation, uploads (with redaction counts), analysis start, resolve |
| Transport/headers | `X-Content-Type-Options`, `X-Frame-Options: DENY`, `Referrer-Policy`, CORS allow-list, request IDs |
| Secrets config | Env defaults plus per-tenant settings. Integration secrets are Fernet-encrypted at rest (`ENCRYPTION_KEY`, default `SECRET_KEY`) and the API only ever returns `••••last4`. Production refuses to boot with the default `SECRET_KEY` or `ADMIN_PASSWORD` |
| SSRF | JIRA base URL must be `https://` and a public host (no localhost, private, link-local or `.internal`) |
| External actions | Require approval by an engineer or admin (`REQUIRE_APPROVAL=true`). Decisions are atomic (one winner) and audited. The platform executes no remediation commands |

## 7. Deployment topology

* **Local (current):** `docker compose up --build` starts postgres (pgvector/pg16), redis, backend and frontend with health checks and persistent volumes. The backend entrypoint runs `alembic upgrade head` with retries.
* **Render (M4, not started by design):** two Docker web services plus Render PostgreSQL. The images already bind `0.0.0.0:$PORT`, accept `postgres://` URLs and expose health checks. `render.yaml` and the deployment guide (free-plan sleep, DB expiry, ephemeral disk) come in M4, once local E2E testing of all milestones passes.

## 8. Team split

| Developer A: Platform | Developer B: AI/Agents |
|---|---|
| `frontend/`, `backend/api/`, `backend/services/` (except runner internals), `database/`, auth, Docker, Render | `backend/agents/`, `backend/graph/`, `backend/prompts/`, `backend/rag/`, `backend/tools/`, Slack/JIRA agent logic, evaluation, LangSmith |

Shared ownership (both must review): `backend/schemas/**`, `backend/graph/state.py`, `docs/api-contracts.md`.
