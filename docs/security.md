# Security review: Milestone 4

Date: 2026-11-28. Scope: backend API, agents/RAG, integrations, frontend, container images, dependencies.

## Findings and fixes

| # | Finding | Severity | Status |
|---|---|---|---|
| S1 | **Vulnerable dependencies.** `pip-audit` reported known advisories in 14 packages, including PyJWT (17), python-multipart (6), starlette (7), pypdf (67), pillow (59), cryptography (7), langchain-core (6), langgraph and langgraph-checkpoint. | High | **Fixed.** All direct dependencies upgraded to current releases (FastAPI 0.165 / Starlette 1.10, LangChain 1.8, LangGraph 1.2, SQLAlchemy 2.1, …). Pillow and Starlette pinned explicitly. `pip-audit` now reports **no known vulnerabilities** and runs in CI on every PR. |
| S2 | **JSON nesting bomb → 500.** Uploading `[[[[…` (100k levels) raised `RecursionError` in upload validation and in the log parser. | Medium (DoS) | **Fixed.** `backend/core/safe_json.py` rejects nesting deeper than 64 levels with a normal validation error. All 6 untrusted `json.loads` call sites use it. Regression test in `tests/integration/test_security.py`. |
| S3 | API responses could be cached by browsers or proxies. | Low | **Fixed.** `Cache-Control: no-store` on all `/api/*` responses. |
| S4 | No HSTS in production. | Low | **Fixed.** `Strict-Transport-Security` header when `APP_ENV=production`. |
| S5 | API docs are always public. | Info | **Fixed.** `ENABLE_DOCS=false` disables `/docs`, `/redoc` and `/openapi.json`. |

## Verified controls (automated tests)

| Control | Evidence |
|---|---|
| Every `/api/*` operation (enumerated from OpenAPI) returns 401 without a token, with a malformed token, and with Basic auth | `test_every_api_route_requires_authentication` |
| Viewers get 403 on all 13 mutating or admin operations. Engineers cannot manage integrations or users | `test_viewer_cannot_mutate`, `test_engineer_cannot_manage_integrations_or_users` |
| Deactivated users' existing tokens stop working immediately | `test_deactivated_user_token_is_rejected` |
| `alg=none`, tampered, expired and foreign-key-signed JWTs are rejected | `test_security_and_config.py`, live check |
| Tenant isolation: other tenants' incidents, files and streams return 404 | `test_tenant_isolation` |
| CORS only for the configured origin | `test_cors_only_allows_configured_origin` |
| SQL/LIKE injection in search has no effect | `test_sql_and_like_injection_in_search` |
| Upload fuzzing (binary, 2 MB line, RTL/BOM unicode, broken CSV, nesting bombs) never returns 500 | `test_upload_fuzzing_never_500s` |
| Secrets redacted before storage, logging and LLM prompts | `test_upload_redacts_secrets_before_storage`, `test_redaction.py`. Live scan of all container logs: 0 tokens or keys found |
| Integration secrets encrypted at rest. The API only returns `••••last4` | `test_integration_settings_are_encrypted_and_masked` |
| SSRF guard on JIRA URL (https only, no private/link-local/internal hosts) | `test_jira_url_ssrf_guard` |
| Prompt injection: flagged KB chunks never reach the LLM. Fake delimiters are neutralised. Log content is wrapped as untrusted data | `test_suspicious_chunks_never_reach_the_llm`, `test_injection_signals` |
| LLM output is grounded: fabricated evidence and sources are dropped, and unverifiable facts become hypotheses | `test_llm_output_is_grounded` |
| External actions need human approval (atomic, audited, role-checked). No command execution anywhere | `test_workflow.py` |
| Production refuses to start with default `SECRET_KEY` or `ADMIN_PASSWORD` | `test_production_requires_real_secrets`, plus a local production-image boot test |

## Residual risks and recommendations

* **Streamlit sessions** are held in server memory and end on browser refresh. The JWT lives in server-side session state, not in the browser. There's no MFA: put the frontend behind your SSO/identity-aware proxy for production.
* **Rate limiting** is per instance without Redis. Add Render Key Value (`REDIS_URL`) if you run more than one backend instance.
* **Markdown from logs and LLMs** is rendered by Streamlit's Markdown (no raw HTML). Links in log text are therefore clickable, so treat them as untrusted.
* **Dependency drift:** re-run `pip-audit` before every release. CI does this on every PR.
* **LLM provider:** redacted log excerpts and retrieved KB excerpts are sent to the configured LLM endpoint. Review your provider's data-retention terms (OpenAI / OpenRouter).
