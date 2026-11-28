# OpsPilot AI: Product Features

**Multi-agent incident analysis for DevOps, SRE and incident-management teams**

Version 0.1.0 · November 2026 · Status: live on Render, verified end to end with a real LLM, JIRA Cloud and Slack

---

## 1. What OpsPilot does

When production breaks, engineers spend the first, most expensive minutes of an incident reading thousands of log lines, guessing at the cause, searching old postmortems, writing a ticket and alerting the team. OpsPilot automates that first response.

You upload operational logs. Five specialised AI agents then work through the incident in sequence:

1. **Read and classify** the logs: what broke, where, how often, how severe.
2. **Investigate the root cause**, separating facts proven by the logs from hypotheses, and citing your own runbooks and past incidents.
3. **Write a runbook**: a step-by-step fix with validation and rollback, flagging anything dangerous.
4. **Open a JIRA ticket**, after a human approves.
5. **Notify the team in Slack**, after a human approves.

Nothing touches your infrastructure. OpsPilot recommends and documents; people decide and act.

### Measured on the live system

| Metric | Result |
|---|---|
| Time from upload to root cause + runbook | about 20–30 seconds |
| LLM cost per incident (gpt-4o-mini via OpenRouter) | about **$0.0012–0.0015** |
| Classification accuracy on the 6 labelled scenarios | **100%** for category, severity and service |
| Automated tests | **194**, 94.6% code coverage, run in CI on every change |
| Known dependency vulnerabilities | **0** (`pip-audit` in CI) |

---

## 2. Who it is for

| Role | What they get |
|---|---|
| **On-call engineer / SRE** | A ranked list of what's wrong, the probable cause with evidence, and a ready-to-follow runbook in under a minute |
| **Incident commander** | One place to review the analysis and approve the JIRA ticket and Slack alert |
| **Engineering manager** | A dashboard of incident trends, most-affected services, agent performance and LLM cost |
| **Platform admin** | Secure user, role and integration management, with an audit trail |

---

## 3. The five agents

All five run inside the backend service and are orchestrated by a **LangGraph** workflow. Each has a typed input and output contract, its own prompt, error handling, execution tracking and unit tests.

### Agent 1: Log Reader / Classifier

Turns raw logs into structured, ranked issues.

* **Formats:** plain text / `.log`, syslog, JSON (single object, array, or one object per line), CSV with any common column names.
* **Extracts** timestamps (ISO-8601, syslog, Apache), log level, service name (including from Kubernetes pod names), error codes (HTTP status, `ORA-`, `SQLSTATE`, `ECONNREFUSED`, `OOMKilled`, `CrashLoopBackOff`, exit codes, exception names), and trace / request IDs.
* **Merges multi-line stack traces** into the line that caused them.
* **Groups duplicates** by normalising variable parts (numbers, IDs, IPs, timestamps, pod hashes), so 500 identical timeouts become one issue with a count.
* **Correlates related groups**: for example, failed SSH logins for 6 different usernames from one IP are recognised together as a brute-force pattern.
* **Classifies** each issue into one of 10 categories (database connection, HTTP 5xx, memory pressure, auth failure, Kubernetes pod crash, network, disk, timeout, application error, unknown).
* **Assigns severity** (CRITICAL / HIGH / MEDIUM / LOW) with explicit, explainable rules. For example, repeated 5xx on a business-critical service is CRITICAL. Every issue carries a plain-English rationale.
* **Uses the LLM only where rules can't decide**, sending redacted excerpts. Basic parsing never depends on the LLM, and if the LLM fails the rule-based result stands.

### Agent 2: Remediation

Finds the probable root cause and recommends corrective actions.

* Produces a **root-cause summary** with a **confidence score**.
* Keeps **confirmed facts** (taken directly from the logs) strictly separate from **hypotheses** (to verify).
* **Cites evidence**: exact log lines with line numbers.
* **Retrieves your knowledge base** (runbooks, past postmortems) and cites the sources it used, with similarity scores.
* Lists **related historical incidents**: in the live demo it matched a new payment outage to the past CardPay postmortem.
* **Recommendations** are ordered (diagnose, mitigate, fix) and tagged with risk level (low / medium / high) and confirmed-or-hypothesis.
* **Anti-hallucination checks:**
  * evidence must appear word for word in the logs;
  * sources must be documents that were actually retrieved;
  * "facts" the logs can't support are demoted to hypotheses;
  * confidence is capped when no evidence is verifiable.
* **Falls back to curated playbooks** for 8 incident types if no LLM is configured or the LLM fails.

### Agent 3: Cookbook Synthesizer

Turns recommendations into an actionable runbook.

* Prerequisites checklist.
* Ordered steps, each with instructions, an example command, the **expected result**, a **validation** check and **rollback** instructions.
* **Dangerous operations are flagged by code**, not by the LLM: deletes, rollbacks, restarts, scaling, firewall changes, data changes. A dangerous step without a rollback gets an explicit warning.
* **Downloadable Markdown runbook**, ready to paste into a wiki or ticket.
* An interactive checklist in the UI, so engineers can tick steps off as they go.

### Agent 4: JIRA Ticket

Creates the incident ticket in Atlassian JIRA Cloud.

* Runs for **CRITICAL** incidents always, and for **HIGH** incidents when enabled.
* The ticket contains the summary, severity, category, affected services, probable root cause with confidence, recommended actions, log references, and a link back to OpsPilot.
* **Priority mapping:** CRITICAL → Highest, HIGH → High, and so on. If the project doesn't allow setting priority, it retries without it automatically.
* **Duplicate prevention:** the same failure within 24 hours links to the existing ticket instead of opening a new one.
* **Retries** on rate limits and server errors. Clear error messages for bad credentials or permissions.
* The ticket key and URL are stored with the incident.

### Agent 5: Notification

Alerts the team in Slack.

* A formatted Slack message: severity, affected service, category, error summary, probable root cause, top 3 next steps, plus **Open JIRA ticket** and **Open in OpsPilot** buttons.
* Configurable minimum severity (default HIGH).
* **Duplicate prevention:** no repeat alert for the same failure within 60 minutes.
* Retries with Slack's rate-limit timing. Actionable errors (for example, "invite the bot to the channel").
* Delivery status and message ID are stored with the incident.

---

## 4. Workflow and human approval

```
Upload logs
  → Log Reader / Classifier
  → Knowledge-base search (runbooks + past incidents)
  → Remediation
  → Cookbook Synthesizer
  → Plan external actions (by severity and configuration)
  → ⏸ Human approval: Approve / Reject
  → JIRA Ticket
  → Notification
  → Final report
```

* **Asynchronous:** an analysis starts instantly and returns an incident ID; the UI follows progress live.
* **Human-in-the-loop:** before anything leaves OpsPilot (ticket or Slack message), the workflow **pauses** and waits for an engineer or admin to approve or reject. Decisions are atomic (only one can win), recorded with who and when, and audit-logged.
* **Explainable skips:** if an agent doesn't run (severity below threshold, integration not configured, rejected by the approver), the reason is shown.
* **Resilient:** workflow progress is saved in PostgreSQL. If the server restarts mid-analysis or while waiting for approval, the incident resumes where it left off.
* **Graceful degradation:** only the Log Reader is mandatory. If the LLM, JIRA or Slack fails, the error is recorded and the rest of the analysis still completes.
* **Safe by design:** agents cannot run shell commands or change infrastructure. Runbook commands are text for humans.

---

## 5. Knowledge base (RAG)

Teach OpsPilot your organisation's operational knowledge.

* **Upload** runbooks, historical incident reports and postmortems, troubleshooting guides, technical documentation, and previous remediation reports.
* **Formats:** Markdown, text, PDF, log, JSON, CSV (up to 5 MB each).
* **Pipeline:** extract text, clean it, **redact secrets**, split into structure-aware chunks, generate embeddings (OpenAI `text-embedding-3-small`, 1536 dimensions), and store them in **PostgreSQL + pgvector** with an HNSW index.
* **Semantic search** in the UI with similarity scores.
* **Document management:** metadata, chunk counts, delete, re-index.
* **Prompt-injection protection:** chunks that look like instructions to the AI ("ignore previous instructions…", fake system tags) are flagged at upload and **never sent to the LLM**, while staying visible to humans.
* **Works offline too:** without an API key it switches to a built-in lexical embedder, so search still works.

---

## 6. User interface (7 pages)

| Page | Features |
|---|---|
| **Dashboard** | Totals by severity, resolved and active investigations, average analysis time, LLM tokens and cost. Incident trend chart, severity mix, most-affected services, per-agent success/failure statistics. An **"Approval needed"** banner with a one-click **Review** button. |
| **Log Upload** | Drag-and-drop for up to 10 files (TXT/LOG/JSON/CSV, 10 MB each), validation before upload, progress bar, optional incident title. **6 built-in sample scenarios** to download or analyse with one click. |
| **Incident Analysis** | Live progress while agents run. Severity and status badges. Error summary and charts. Issue groups with log evidence, line numbers and trace IDs. Root cause (facts vs hypotheses, confidence, sources, related incidents). Runbook checklist with Markdown download. JIRA and Slack status. Raw log viewer with level filter. **Approve / Reject** panel. **Mark resolved**. JSON report download. |
| **Agent Monitor** | A visual pipeline of all 5 agents. Per agent: status, start and end time, duration, retries, model, tokens, cost, input and output summary, errors. Auto-refreshes while running. |
| **Incident History** | Search by text, filter by severity, service, status and date range, paginate, and open any past incident. |
| **Knowledge Base** | Upload documents (or load the 4 samples), semantic search, document list with status, redaction and suspicious-chunk counts, re-index, delete. |
| **Integration Settings** | LLM status. Slack and JIRA configuration, with secrets masked (`••••last4`), a **Test connection** button, and on/off switches. Admin only. |

Light and dark themes are both supported. Links in JIRA tickets and Slack messages open the incident directly, even when you need to sign in first.

---

## 7. Security

| Area | Feature |
|---|---|
| **Authentication** | JWT tokens, bcrypt-hashed passwords, generic login errors, stricter login rate limit |
| **Authorisation** | Roles: **viewer** (read only), **engineer** (upload, analyse, approve, resolve, knowledge base), **admin** (plus users and integrations) |
| **Tenant isolation** | Every record is scoped to an organisation. Other tenants' data returns "not found" |
| **Secret redaction** | API keys (AWS, OpenAI, GitHub, Slack), JWTs, bearer tokens, passwords, URL credentials, private keys, card numbers and emails are removed **before** logs are stored, logged or sent to an LLM |
| **Integration secrets** | Encrypted at rest (Fernet), never returned by the API |
| **Input validation** | File type allow-list, size limits, binary rejection, structure checks, filename sanitisation, JSON nesting-bomb protection |
| **Prompt-injection defence** | Logs and documents are treated as untrusted data. Suspicious knowledge-base chunks are excluded. LLM output is schema-validated and grounded |
| **SSRF protection** | JIRA URLs must be HTTPS and on a public host |
| **Rate limiting** | 120 requests/minute per client, 10 login attempts/minute (Redis-backed, in-memory fallback) |
| **Audit log** | Logins (successful and failed), user creation, uploads, analyses, approvals and rejections, resolutions, knowledge-base and integration changes, admin resets |
| **HTTP hardening** | HSTS in production, `no-store` caching on the API, `nosniff`, frame denial, CORS allow-list, request IDs |
| **Safe production defaults** | Refuses to start with default secrets or a weak admin password. Opt-in admin recovery switch for lock-outs |
| **Continuous checks** | A security test suite checks every API route for authentication, plus role checks, fuzzing and injection tests. Dependency vulnerability scan on every pull request |

---

## 8. Observability and operations

* **Structured JSON logs** with request and incident IDs. Secrets are redacted from logs automatically.
* **Health endpoint** reporting database and Redis status. Render restarts the service automatically if the check fails.
* **Execution metrics** per agent: duration, retries, tokens and cost, visible in the UI and aggregated on the dashboard.
* **Token and cost tracking** per incident and in total.
* **LangSmith tracing**, optional, for deep LLM debugging.
* **Evaluation harness** with labelled scenarios, measuring classification, severity, service and evidence accuracy plus speed.

---

## 9. Integrations

| Integration | Purpose | Setup |
|---|---|---|
| **OpenAI-compatible LLM** (OpenAI or OpenRouter) | Classification of ambiguous errors, root-cause analysis, runbook writing, embeddings | `OPENAI_API_KEY` (+ `OPENAI_BASE_URL` for OpenRouter) |
| **Atlassian JIRA Cloud** | Incident tickets | Site URL, account email, API token, project key, issue type |
| **Slack** | Team notifications | Bot token (`chat:write`), channel ID, bot invited to the channel |
| **LangSmith** (optional) | LLM tracing | API key |

Integrations can be set with environment variables or per organisation in **Integration Settings**. A clearly labelled **demo mode** simulates JIRA and Slack for presentations without real accounts.

---

## 10. Deployment and architecture

| Layer | Technology |
|---|---|
| Frontend | Python, Streamlit, Plotly |
| Backend API | Python 3.12, FastAPI, Pydantic, Server-Sent Events for live progress |
| Agent orchestration | LangGraph (stateful graph, conditional routing, human-in-the-loop interrupts, Postgres checkpointing), LangChain |
| Database | PostgreSQL 16 + pgvector, SQLAlchemy 2, Alembic migrations |
| Cache / rate limiting | Redis (optional) |
| Packaging | Docker, Docker Compose |
| Cloud | Render (Blueprint: database + backend + frontend) |
| Quality | pytest, ruff, black, mypy, pip-audit, GitHub Actions CI |

* **Local:** `docker compose up --build` starts the full stack. No local Python install is needed.
* **Cloud:** a one-click Render Blueprint (`render.yaml`) with a step-by-step guide covering free-plan limitations.
* **API:** 26 REST endpoints with interactive Swagger docs at `/docs`.

---

## 11. Sample scenarios included

| Scenario | Format | Detected as |
|---|---|---|
| Database connection timeout / pool exhaustion | `.log` | CRITICAL · database_connection · order-service |
| Payment API HTTP 500 (card processor) | `.json` | CRITICAL · http_5xx · payment-api |
| Memory utilisation above 95% | `.csv` | HIGH · memory_pressure · search-indexer |
| SSH brute-force / authentication failures | `.txt` (syslog) | HIGH · auth_failure · sshd |
| Kubernetes pod CrashLoopBackOff | `.log` | CRITICAL · k8s_pod_crash · inventory-service |
| Network connectivity loss | `.json` | HIGH · network · notification-worker |

Plus 4 knowledge-base documents: a CardPay postmortem and runbooks for database pools, CrashLoopBackOff and JVM memory pressure.

---

## 12. Current limitations

* **No MFA or SSO yet.** For production, place the app behind your identity provider.
* **Streamlit sessions end on browser refresh**, so you sign in again.
* **Analyses run inside the API process.** This is fine for team-scale use; a dedicated worker would be needed for very high volume.
* **Embedding cost** is not yet included in per-incident cost totals (chat tokens are).
* **Render free-plan limits:**
  * services sleep after 15 minutes idle and take about 1 minute to wake;
  * the **free database is deleted after 30 days** (plus a 14-day grace period).

  Use paid plans for real data.

## 13. Possible next steps

* SSO (SAML / OIDC) and MFA.
* More integrations: PagerDuty, Opsgenie, Microsoft Teams, ServiceNow.
* Direct log ingestion from Datadog, Elastic, CloudWatch or Loki, instead of file upload.
* Incident timeline and post-incident review (postmortem) generation.
* Learning loop: resolved incidents automatically become knowledge-base entries.
* Background worker for large-scale or scheduled analysis.
