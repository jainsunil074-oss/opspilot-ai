# OpsPilot AI: REST API contracts

Base URL: `http://localhost:8000` locally. Interactive docs: `/docs` (Swagger) and `/openapi.json`.

## Conventions

**Envelope**: every JSON response has this shape:

```json
{ "success": true, "data": { }, "error": null, "meta": { } }
{ "success": false, "data": null, "error": { "code": "validation_error", "message": "...", "details": [ ] }, "meta": { } }
```

Error codes: `unauthorized` (401), `forbidden` (403), `not_found` (404), `conflict` (409), `payload_too_large` (413), `validation_error` (422), `rate_limited` (429), `internal_error` (500).

**Auth**: `Authorization: Bearer <JWT>` from `POST /api/auth/login`. Roles: `viewer` (read), `engineer` (+ upload/analyze/resolve/approve), `admin` (+ users, integrations).

**Headers on every response**: `X-Request-ID` (echoed if the client sends a valid one), `X-RateLimit-Limit`, `X-RateLimit-Remaining`. A 429 includes `Retry-After`.

**Tenancy**: all resources are scoped to the caller's tenant. Other tenants' resources return 404.

## Endpoints

| Method | Path | Role | Status | Description |
|---|---|---|---|---|
| GET | `/api/health` | none | ✅ M1 | DB/Redis checks, `llm_enabled`, `demo_mode`. 503 if the DB is down |
| POST | `/api/auth/login` | none | ✅ M1 | `{email, password}` → `{access_token, expires_in, user}` |
| GET | `/api/auth/me` | viewer | ✅ M1 | Current user |
| POST | `/api/auth/users` | admin | ✅ M1 | Create a user in the caller's tenant `{email, password(≥10), role, full_name?}` |
| POST | `/api/logs/upload` | engineer | ✅ M1 | multipart `files` (1–10; .txt/.log/.json/.csv; ≤10 MB each) → `201 [UploadedFile]`. Content is redacted before storage. All-or-nothing per request |
| POST | `/api/incidents/analyze` | engineer | ✅ M1 | `{file_ids: [uuid] (1–10), title?}` → `202 {incident_id, status: "pending", stream_url}`. Runs asynchronously |
| GET | `/api/incidents` | viewer | ✅ M1 | Query: `q`, `severity` (repeatable), `status` (repeatable), `service`, `date_from`, `date_to` (ISO-8601), `page` (≥1), `page_size` (1–100) → `{items, total, page, page_size}` |
| GET | `/api/incidents/services` | viewer | ✅ M1 | Distinct affected services (for filters) |
| GET | `/api/incidents/{id}` | viewer | ✅ M1 | `IncidentDetail`: summary + `issues`, `agents`, `files`, `level_counts`, `parse_stats`, `analysis` (IncidentState-shaped JSON) |
| GET | `/api/incidents/{id}/stream` | viewer | ✅ M1 | `text/event-stream`. Events: `update` (snapshot on change), `awaiting_approval` (workflow paused at the human gate), `complete` (terminal status), `timeout` (15 min). `: keep-alive` comments every 15 s |
| GET | `/api/incidents/{id}/agents` | viewer | ✅ M1 | `[AgentExecution]`: status, timings, retries, input/output summaries, tokens, cost, error |
| GET | `/api/incidents/{id}/logs` | viewer | ✅ M1 | Parsed entries. Query: `level` (repeatable), `limit` (≤2000), `offset` |
| POST | `/api/incidents/{id}/resolve` | engineer | ✅ M1 | `completed`/`awaiting_approval` → `resolved`. 409 otherwise |
| GET | `/api/dashboard/stats` | viewer | ✅ M1 | Query `days` (1–365). Totals by severity, resolved, active, failed, avg duration, daily trends, top services, per-agent stats, tokens, cost |
| POST | `/api/incidents/{id}/approve` | engineer | ✅ M3 | `{comment?}`. Atomically claims the incident (409 if not `awaiting_approval`), records the decision, and resumes the LangGraph interrupt so JIRA/Slack run |
| POST | `/api/incidents/{id}/reject` | engineer | ✅ M3 | `{comment?}`. Resumes; JIRA/Slack are skipped with reason "rejected by approver" |
| POST | `/api/knowledge/upload` | engineer | ✅ M3 | multipart `file` (.md/.txt/.pdf/.log/.json/.csv, ≤5 MB) + `doc_type` (runbook, incident_report, troubleshooting, technical_doc, remediation_report) + `title?`. Redacted, chunked, embedded. 409 on duplicate |
| GET | `/api/knowledge` | viewer | ✅ M3 | Documents with metadata (`?doc_type=`); `meta` has chunk counts and the embedding model |
| GET | `/api/knowledge/search` | viewer | ✅ M3 | `?q=&top_k=` semantic search: chunks with similarity scores and `suspicious` (prompt-injection) flag |
| GET | `/api/knowledge/{id}` | viewer | ✅ M3 | Document metadata; `meta.preview` holds the first 3,000 characters |
| DELETE | `/api/knowledge/{id}` | engineer | ✅ M3 | Delete document and its chunks |
| POST | `/api/knowledge/{id}/reindex` | engineer | ✅ M3 | Re-chunk and re-embed (e.g. after changing the embedding model) |
| GET | `/api/integrations` | admin | ✅ M3 | LLM, Slack, JIRA status with **secrets masked** (`••••abcd`, never the value) and `source` (`env` or `settings`) |
| POST | `/api/integrations/slack` | admin | ✅ M3 | `{bot_token?, channel_id, enabled, notify_min_severity}`. Blank token keeps the stored one; secrets are Fernet-encrypted at rest |
| POST | `/api/integrations/jira` | admin | ✅ M3 | `{base_url (https, public host only), email, api_token?, project_key, issue_type, enabled, create_for_high}` |
| POST | `/api/integrations/{slack\|jira}/test` | admin | ✅ M3 | Verifies credentials against the real API (Slack `auth.test`; JIRA `/myself` + project + issue type). Creates nothing |

## Key payloads

`UploadedFile`
```json
{"id":"uuid","filename":"01_database_timeout.log","file_format":"log","size_bytes":2439,
 "line_count":19,"sha256":"…","redaction_count":1,"created_at":"2026-11-28T12:40:01Z"}
```

`IncidentSummary`
```json
{"id":"uuid","title":"Log analysis: 01_database_timeout.log","status":"completed","severity":"CRITICAL",
 "primary_category":"database_connection","affected_services":["order-service","api-gateway"],
 "error_summary":"Parsed 16 log entries …","created_at":"…","completed_at":"…","duration_ms":21}
```

`ClassifiedIssue` (inside `IncidentDetail.issues`)
```json
{"signature":"Database connection timeout after <n>ms host=orders-db.internal:<n> …","category":"database_connection",
 "severity":"CRITICAL","level":"ERROR","service":"order-service","error_code":null,"count":6,
 "first_seen":"…","last_seen":"…","is_recurring":true,"sample_messages":["…"],"trace_ids":["b81c2d9e55aa4f10"],
 "line_numbers":[7,11,12],"classification_source":"rule",
 "rationale":"matched database_connection rules (base HIGH); sustained database connectivity failure; recurring: 6 occurrences; correlated with related groups: 10 occurrences in total"}
```

SSE frame
```
event: update
data: {"incident_id":"…","status":"running","severity":null,"error":null,"agents":[{"agent_name":"log_reader","status":"running",…}]}
```
