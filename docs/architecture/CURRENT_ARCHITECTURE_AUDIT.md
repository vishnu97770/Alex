# Current architecture audit (Phase 0)

Audited: 2026-12-02. Source: the local clone at commit `2381edf`. It is functionally identical to `upstream/main` (`bd800e0`). The only differences are `README.md` and `frontend/vite.config.js`, where upstream lets the dev port and API target be set by environment variables.

Test baseline at audit time: backend 96 passed, agent 64 passed, frontend 87 passed (`make test`, `npx vitest --run`).

Everything below was read from the code. Where something could not be verified from the repository, it is marked **Unverified**.

---

## 1. System overview

```
Browser (React SPA) ──/api/v1──► nginx (frontend container) ──► FastAPI backend ──► PostgreSQL
      │                                                          │  ▲
      │ LiveKit token (from backend)                             │  │ /internal/* (bearer INTERNAL_API_TOKEN)
      ▼                                                          ▼  │
 LiveKit Cloud room ◄──── dispatch (agent_name + {call_id}) ──── Agent worker (livekit-agents 1.8)
      ▲                                                             │  Deepgram STT/TTS, Gemini LLM,
      └── SIP participant ◄── LiveKit outbound trunk ◄── Twilio Elastic SIP trunk (phone calls, off until configured)
```

There are four deployable services: `frontend` (nginx and the built SPA), `backend` (FastAPI, which runs `alembic upgrade head` on start), `agent` (the LiveKit worker) and Postgres. Redis appears in `docker-compose*.yml`, but **no code uses it**.

## 2. Tenancy as it exists today

The project has **no Business/Organization entity**. The closest thing is the `workspaces` table (`backend/app/db/models/core.py::Workspace`):

- `users.workspace_id` is `UNIQUE` (`backend/app/db/models/accounts.py::User`, migration `0002`). This gives **exactly one user per workspace and one workspace per user**.
- `account_service.create_user` creates the workspace and the user in one transaction.
- Call, profile and audit data are keyed by `workspace_id`: `calls.workspace_id`, `agent_profiles.workspace_id`, `agent_profile_versions.workspace_id` and `audit_events.workspace_id`.
- Newer data is keyed by user: `agents.uid`, `call_links.uid`, `bulk_jobs.uid`, `screen_time_daily.uid` and `next_action_done.uid`.

There are therefore two scoping keys, and the user-to-workspace mapping is 1:1, so they are equivalent today. **A workspace is effectively the tenant, but it has no name, industry, status or members.**

### How identity is established

| Mechanism | Where | Used by |
|---|---|---|
| JWT access cookie (`access_token`, HS256, `AUTH_JWT_SECRET`) plus CSRF double-submit cookie (`csrf_token`, an HMAC of the access token) | `app/core/auth.py`, `app/api/auth_deps.py::get_current_user` | Every `/users/{uid}/...` route |
| Path-uid ownership check | `app/api/auth_deps.py::get_user_for_uid` (403 if the `uid` in the path ≠ the token's `uid`) | agent, collections, bulk-calls, dashboard, stats, screen-time, users |
| Anonymous signed workspace cookie (`workspace_id`, itsdangerous) | `app/core/security.py`, `app/api/deps.py::get_workspace_id` | Legacy `/calls`, `/agent-profiles` routes; also `GET /calls/{id}` and `POST /calls/{id}/end`, which the UI uses |
| Internal bearer token (`INTERNAL_API_TOKEN`) | `app/core/security.py::require_internal_token` | `/internal/*` (agent → backend) |

Findings:

- **F-T1. Anonymous callers can create workspaces.** `get_workspace_id` creates a new `Workspace` row for any request without a valid cookie. It is used by `POST /api/v1/calls` and `POST /api/v1/agent-profiles/generate` (which calls Gemini). Both are only IP rate-limited, at `RATE_LIMIT_PUBLIC=30/minute`. The current UI does not use these two endpoints (verified with grep on `frontend/src`), but they are publicly reachable through nginx. An unauthenticated visitor can spend Gemini, LiveKit and Deepgram money.
- **F-T2. Cross-tenant checks are in each route.** They are not enforced centrally. The convention (`get_user_for_uid` plus `workspace_id`/`uid` filters in services) is applied consistently in the routes read. There are 15 assertions on 403/ownership across 7 backend test files. There is no automated check that a new route remembers to scope.
- **F-T3.** `/internal/*` accepts any `call_id` once the single shared token is presented (`call_service.get_call_any`). This is acceptable while the agent worker is the only holder of the token.

## 3. Backend (`backend/app/`)

FastAPI, SQLAlchemy 2 async (asyncpg), Alembic, pydantic-settings and slowapi. `app/main.py::create_app` wires the CORS (single origin `APP_ORIGIN`), correlation-id and Prometheus middleware. It also starts two in-process background loops.

### 3.1 Routes (all under `/api/v1` except `/internal`, `/healthz`, `/readyz`, `/metrics`)

| File | Routes | Auth | Used by UI |
|---|---|---|---|
| `api/v1/auth.py` | `GET /auth/config`, `POST /auth/register`, `POST /auth/login`, `GET /auth/me`, `POST /auth/logout`, `GET /auth/google/start`, `GET /auth/google/callback` | public or cookie | yes |
| `api/v1/users.py` | `GET /users/{uid}`, `PUT/GET /users/{uid}/avatar` | `get_user_for_uid` | yes |
| `api/v1/agent.py` | `GET/POST/PUT/DELETE /users/{uid}/agent` (single agent) | `get_user_for_uid` | yes |
| `api/v1/collections.py` | `POST /users/{uid}/collections/calls` (`mode` web/phone) | `get_user_for_uid` | yes |
| `api/v1/bulk_calls.py` | `POST /users/{uid}/bulk-calls/preview`, `POST /users/{uid}/bulk-calls`, `GET .../current`, `POST .../{job_id}/{pause\|resume\|cancel}` | `get_user_for_uid` | yes |
| `api/v1/dashboard.py` | `GET /users/{uid}/dashboard?tz=`, `PUT /users/{uid}/dashboard/next-actions/{call_id}/{index}` | `get_user_for_uid` | yes |
| `api/v1/stats.py` | `GET /users/{uid}/stats/calls-per-day?tz=` | `get_user_for_uid` | yes |
| `api/v1/screen_time.py` | `POST /users/{uid}/screen-time/heartbeat`, `GET /users/{uid}/screen-time` | `get_user_for_uid` | yes |
| `api/v1/calls.py` | `POST /calls`, `GET /calls`, `GET /calls/{id}`, `POST /calls/{id}/end` | workspace (user or anonymous cookie) | only `GET /calls/{id}` and `POST /calls/{id}/end` |
| `api/v1/agent_profiles.py` | `POST /agent-profiles/generate`, `GET /agent-profiles/active`, `PUT /agent-profiles/{id}` | workspace | no (legacy) |
| `api/v1/internal.py` | `GET /internal/calls/{id}/context`, `POST .../turns`, `POST .../events`, `POST .../summary`, `POST .../summary/fallback` | internal token | agent worker |
| `api/v1/health.py` | `/healthz`, `/readyz`, `/metrics` | none (`/internal` and `/metrics` blocked by nginx) | ops |

**WebSocket endpoints: none.** All real-time media and transcript traffic goes through LiveKit. The transcript reaches the browser on the LiveKit text-stream topic `lk.transcription`.

### 3.2 Services (`app/services/`)

| Service | What it does | Multi-business reusable? |
|---|---|---|
| `account_service.py` | Creates the user and workspace (`create_user`); email lookup; avatar URL | Partly. Assumes one user per workspace |
| `agent_service.py` | One agent per user: `create`, `rename`, `delete` (soft, `lifecycle=DELETED`), `is_busy` (unended linked call < 30 min old), `system_prompt`. `VOICES`/`HINDI_VOICES` map `male/female` to Deepgram Aura-2 and Cartesia voice IDs. `agent_fields` builds the profile fields | **No.** `ROLE = "Loan-Recovery Agent"` and the prompt is always `build_recovery_prompt` |
| `collections_prompt.py` | The loan-recovery system prompt (`build_recovery_prompt`, `opening_line`), `BorrowerDetails`, and the input sanitisers `clean`, `clean_block` and `normalize_phone` | **No** (loan-specific content). The sanitisers are reusable |
| `collections_service.py` | `start_solo_call` and `call_borrower`. **Each call creates a new detached `AgentProfile` plus version** containing the borrower facts, then a web or phone call | The per-call snapshot idea is reusable. The loan fields are not |
| `call_service.py` | `create_web_call` (mints a browser token whose room config dispatches the agent), `create_phone_call` (creates the room and dispatches through the API, listener token), `upsert_turns` (idempotent by `(call_id, seq)`), `apply_event`, `runtime_context` (adds `dial` for phone calls) | **Yes**, generic |
| `livekit_service.py` | `mint_participant_token` (TTL `TOKEN_TTL_SECONDS=600`, room-scoped grants), `mint_listener_token` (no publish), `close_room`, `dispatch_agent`. Room names are `call-<16 hex>` | **Yes** |
| `summary_service.py` | Validates the summary against `contracts/call-summary.schema.json`, stores it, and has the fallback summariser (`run_fallback`) | Mostly. The contract requires the loan-specific `promise_to_pay` |
| `profile_service.py` / `profile_builder.py` | Immutable profile versions (`create_and_activate`, `edit_prompt`, `create_detached`, `append_version`, `current_version`). `build_generic_profile` maps stored fields to the runtime `AgentProfileSpec` (**hardcodes `latency_profile: "aggressive"` and `allowed_tools: ["end_call"]`**) | **Yes.** This is the natural seed for config versioning |
| `context_prompt_generator.py` | Gemini structured output: turns a free-text role description into `ContextPromptFields` and renders a deterministic Markdown brief with `[CLIENT-PROVIDED: …]` placeholders. It has prompt-injection framing | **Yes.** Reusable for the agent builder ("describe your agent"). Only the legacy route uses it today |
| `bulk_csv_service.py` | CSV parse and validation (aliases, day-first dates, 1 MB / 1000 rows) | No (loan columns: amount, deadline, lender) |
| `bulk_jobs_service.py` | Bulk queue `tick`: closes finished items, starts the next call; `MAX_CONCURRENT_CALLS = 1` **across the whole platform**, not per user | The mechanism is reusable; the limits are not tenant-aware |
| `dashboard_service.py` / `stats_service.py` | Today's figures (promise-to-pay rate, need-a-person, average `e2e_latency`), recent calls, next actions, calls per day | Partly. Promise-to-pay is loan-specific |
| `audit_service.py` | Append-only `audit_events` insert (`record`) | **Yes** |

### 3.3 Background workers (in the backend process)

- `app/workers/sweeper.py::run_forever`: every 30 s it summarises calls whose agent never delivered a summary. Ended calls get a 60 s grace period; calls silent for 30 min are marked `worker_lost`.
- `bulk_jobs_service.run_forever`: every `BULK_CALL_INTERVAL_SECONDS` (5 s), but only when phone calls are enabled.
- **F-B1.** Neither loop takes a lock (no `FOR UPDATE`, `SKIP LOCKED` or advisory lock anywhere in `backend/app`). With more than one backend replica, both replicas would run `tick` and could **dial the same borrower twice**. The deployment is single-replica today.
- **F-B2.** The slowapi limiter (`app/core/ratelimit.py`) uses the default in-memory storage. Limits are per process and reset on restart.

### 3.4 Data model (PostgreSQL; migrations `0001`–`0008`)

| Table | Key columns | Notes |
|---|---|---|
| `workspaces` | `id`, `active_profile_id` | Tenant seed; no business fields |
| `users` | `uid`, `username`, `email` (unique), `password_hash` (nullable), `google_sub` (unique), `avatar_*`, `workspace_id` (**unique**) | No role column |
| `agents` | `aid`, `uid`, `name`, `role_behavior`, `voice` (male/female), `lifecycle` (ACTIVE/DELETED), `profile_id`, `updated_at` | Partial unique index `uq_agents_one_active_per_user` (Postgres `WHERE lifecycle='ACTIVE'`) |
| `agent_profiles` | `id`, `workspace_id`, `current_version` | One per agent, **plus one per call** (detached snapshots) |
| `agent_profile_versions` | `profile_id`, `version` (unique together), `structured_fields` JSONB, `context_prompt`, `placeholders`, `generator_model`, `source_description` | Immutable versions; no draft/published status |
| `calls` | `id`, `workspace_id`, `direction` (WEB/OUTBOUND), `state` (CREATED/ACTIVE/COMPLETED/FAILED), `room_name` (unique), `correlation_id`, `profile_version_id`, `title`, `summary_status`, `started_at`, `ended_at`, `end_reason`, `dial_to` (cleared at end) | Pins the exact prompt version used |
| `call_links` | `call_id` (PK), `uid`, `agent_aid` | Ownership; added later without touching `calls` |
| `call_turns` | `call_id`, `seq` (unique together), `speaker`, `text`, `metrics_json` | Per-turn latency metrics |
| `call_summaries` | `call_id` (unique), `summary_json`, `model_version`, `status` | |
| `audit_events` | `correlation_id`, `workspace_id`, `call_id`, `actor`, `event_type`, `payload`, `model_versions` | Append-only by convention (no DB enforcement) |
| `bulk_jobs` / `bulk_job_items` | job status; item `phone` (cleared at end), `phone_last4`, loan fields, `status`, `result`, `call_id` | |
| `screen_time_daily`, `next_action_done` | per-user UI data | |

There are no SQLAlchemy `relationship()` declarations; all joins are explicit. Tables dropped in `0004`: `managers`, `agent_payments`.

**F-D1. Migrations are not tested against Postgres.** The tests build the schema with `Base.metadata.create_all` on SQLite (`backend/tests/conftest.py`). Postgres-only migration SQL (`DISTINCT ON` in `0004`, partial indexes) is exercised only at deploy time, when the backend container runs `alembic upgrade head`.

**F-D2.** The `0001` migration includes tables or columns for an earlier "underwriting/application" domain (`ApplicationState`, `audit_events.application_id`). `app/domain/underwriting/` is an empty package.

### 3.5 Usage tracking

What exists:

- Call duration, from `calls.started_at` (reset to the answer time for phone calls by the `answered` event) and `calls.ended_at`.
- Per-turn latency in `call_turns.metrics_json`.
- `audit_events`.

What does not exist: minutes metering, token or character usage persistence, concurrency counters, and per-tenant limits. LLM token counts are only **logged** by the agent (`worker.py::_on_metrics`), never stored.

### 3.6 Configuration

`app/core/config.py::Settings` fails fast and lists missing names only. Several settings are defined but **unused**: `REDIS_URL`, `FEATURE_OUTBOUND_PANEL`, `SUMMARY_WEBHOOK_URL`/`SECRET`, `TRANSCRIPT_RETENTION_DAYS` (no retention job exists).

## 4. Voice agent (`agent/src/voice_agent/`)

| Concern | Implementation | Industry-independent? |
|---|---|---|
| Entry | `worker.py::entrypoint`. Reads `call_id` from the dispatch metadata, then `open_call` runs `ctx.connect()` and `backend.get_context()` in parallel and prewarms TTS | Yes |
| Worker options | `worker_options()`: `agent_name` from env `AGENT_NAME` (one shared pool), `num_idle_processes` (`AGENT_IDLE_PROCESSES`, prod default 1), `shutdown_process_timeout=60`, `max_retry=8640` | Yes |
| Profile contract | `profile/schema.py::AgentProfileSpec` (pydantic, `extra="forbid"`), exported to `contracts/agent-profile.schema.json` by `agent/scripts/export_contracts.py` | Yes, generic by design |
| Prompt layering | `profile/prompt_composer.py::compose_instructions`: `PLATFORM_GUARDRAILS` (`profile/guardrails.py`), then the "Role brief from the client" (`profile.context_prompt`), then the runtime layer (direction, time, call id; `authorized_facts` is supported but **never populated**) | Yes. The loan content lives in the backend prompt, not here |
| Session | `session_factory.py::build_session`. Pipeline mode: `AgentSession(vad, stt, llm, tts, turn_handling, conn_options)`. Realtime mode (`AGENT_VOICE_MODE=realtime`, Gemini Live) exists but is off | Yes |
| STT | `providers/stt.py::build_stt`. Deepgram `nova-3`, `language=STT_LANGUAGE` (`multi`), `language_hint` en/hi injected into the websocket URL by `_HintedSession`, `endpointing_ms=100` | Language is **global env**, not per agent |
| LLM | `providers/llm.py::build_llm`. `google.LLM(AGENT_LLM_MODEL)`, optional `FallbackAdapter`; `CALL_LLM_CONN_OPTIONS` (timeout 30 s, 1 retry) | Model is **global env** |
| TTS | `providers/tts.py::build_tts`. Deepgram Aura-2 with `voice_id` from the profile (per agent). `build_hindi_tts`: Cartesia `sonic-3` through LiveKit Inference with `hindi_voice_id` | Voice per agent; providers fixed |
| Bilingual | `bilingual.py::BilingualAgent.tts_node` peeks at the first ~12 letters of each reply; Devanagari routes to the Hindi TTS | Hindi/English only |
| Turn detection / VAD | `providers/turn_detection.py` (`inference.TurnDetector` semantic, falls back to VAD); `providers/vad.py` (Silero, loaded in prewarm) | Yes |
| Interruptions | `TurnHandlingOptions.interruption` from `voice_behavior.interruption` (enabled, `min_duration_s` 0.5, `min_words` 1); endpointing `fixed` with min/max delay from `latency_profiles.LATENCY_PROFILES` | Yes. **But** `profile_builder` always sends `latency_profile="aggressive"` (0.2–1.2 s), so the env `LATENCY_PROFILE` has no effect |
| Noise | `providers/noise.py`: BVC for web, BVCTelephony for SIP | Yes |
| Tools | `tools/registry.py`: only `propose_end_call` and `end_call` (two-step confirmed hang-up). Unknown tool names fail closed | Framework yes; no business tools |
| Telephony | `telephony.py::dial_borrower` (`CreateSIPParticipantRequest`, `wait_until_answered`) and the SIP status → reason mapping | Yes (names say "borrower") |
| Transcript | `lifecycle/transcript_recorder.py`: each `conversation_item_added` is posted to `/internal/.../turns` with the metric keys `end_of_turn_delay`, `transcription_delay`, `llm_node_ttft`, `tts_node_ttfb`, `e2e_latency`, `interrupted` | Yes |
| Summary | `lifecycle/summarizer.py`: Gemini JSON validated against the contract, one repair retry, 30 s timeout; `summary_schema_extensions` supported but unused; `lifecycle/shutdown.py::finalize_call` falls back to the backend | Contract has loan fields |
| Errors | `_on_error`: recoverable errors are ignored; unrecoverable ones speak a fallback line; 3 in a row ends the call. `max_call_seconds` (3600) limit | Yes |

### Latency (measured vs. claimed)

- Stored per turn: `end_of_turn_delay`, `transcription_delay`, `llm_node_ttft`, `tts_node_ttfb`, `e2e_latency`, `interrupted`.
- Logged only: `llm_metrics.ttft`/tokens, `tts_metrics.ttfb`, `eou_metrics`.
- **Not measured anywhere:** interruption response time (time from the user's speech to agent audio stopping), call failure rate as an aggregate, STT latency separate from `transcription_delay`.
- The README states "STT ≈ 0.4 s, TTS 0.15–0.3 s, Gemini TTFT 2–9 s, target < 800 ms". **Unverified.** No analysis artefact is in the repo; the production `call_turns` data must be queried to confirm it.
- Measured during this audit: one realistic loan-recovery call prompt (`build_recovery_prompt` with a borrower) is **8,924 characters / 1,617 words**. With `PLATFORM_GUARDRAILS` (2,023 chars) and the runtime layer, the system instructions are about 11 k characters per LLM request.

## 5. Frontend (`frontend/src/`)

React 18 in plain JSX (no TypeScript, by decision), Vite, Redux Toolkit plus RTK Query, react-router 7, livekit-client 2 and three.js.

| Area | Files | Notes |
|---|---|---|
| Routing | `app/router.jsx` | `/home`, `/checkin`; protected by `RequireAuth` (`/dashboard/:uid`, `/agent/:uid`, `/call/:uid`, `/bulk-calling/:uid`, `/profile/:uid`, `/settings/:uid`). A wrong `:uid` redirects to the user's own route |
| API | `api/api.js` | `createApi` with tags; sends the CSRF header from the cookie; a 401 redirects to `/checkin` |
| State | `app/store.js`; `features/call/slice.js`, `features/transcript/slice.js`, `features/bulk/slice.js` (the CSV preview is kept in the browser session only) | |
| Call runtime | `features/call/CallProvider.jsx` (mounted in `AppLayout`, so a call survives navigation), `lib/livekit/roomManager.js` (room, level meters, transcript stream, SIP status) | Generic |
| Agent UI | `pages/YourAgent.jsx` (single-agent holder, create with name and voice, details show the read-only system prompt, rename, delete), `components/CallAgent/CallAgent.jsx` (individual call form with **loan fields**: phone, amount in INR, deadline, context; bulk modal) | Single-agent, loan-specific |
| Dashboard | `pages/Dashboard.jsx`, `components/Dashboard/*` | Promise-to-pay card is loan-specific |
| Other | `pages/BulkCalling.jsx` (loan CSV), `ProfilePage.jsx`, `Settings.jsx` (theme/accent/font), `CallPage.jsx` (sphere, transcript, summary panel) | |
| Reusable components | `Modal`, `Pill`, `LineChart`, `Navbar` (has `NAV_ITEMS` with a disabled "Calls · Soon"), `SummaryCard`/`SummaryPanel`, `ChatBox`, `Sphere`, `CallControls` | |
| Landing | `pages/Landing.jsx`, `features/landing/**` | Describes a **generic appointment-booking platform** ("CareCall", healthcare front desk), not loan recovery. It claims features that do not exist (API, signed webhooks, triggers, consent windows, booking tools). The "Platform" and "Explore the platform" links scroll to a missing `#product` section. Branded "Real-Time Voice Agent", not Alex |

There is no agent configuration screen beyond name and voice, no calls list, no business settings, and no usage or subscription UI.

## 6. Infrastructure

| Item | Where | Notes |
|---|---|---|
| Images | `infra/docker/{backend,agent,frontend}.Dockerfile` | Python 3.12.7-slim, uv 0.5 frozen lockfiles, non-root uid 10001; the agent downloads model weights at build; the frontend is `nginx-unprivileged` |
| Proxy | `infra/nginx/default.conf.template` | `/api/` proxied to `${BACKEND_UPSTREAM}` with re-resolving DNS; `/internal` and `/metrics` return 404; `nosniff`, `no-referrer` |
| Compose | `docker-compose.yml` (full stack on 8080), `docker-compose.dev.yml` (Postgres 5443, Redis 6390) | |
| CI | `.github/workflows/ci.yml` | Backend: ruff, mypy strict, pytest; agent: ruff, pytest; frontend: lint, test, build; image builds (backend and agent) |
| Deployment | Railway: `frontend`, `backend`, `agent`, Postgres. Manual `railway up`; README says it is not connected to GitHub | Railway Redis: **Unverified** (not in the README's service list) |
| Secrets | `.env` (gitignored), `.env.example` template, Railway variables | No secrets were found in tracked files during this audit |
| LiveKit Cloud | URL, key and secret; one `AGENT_NAME` per environment | Noise cancellation and LiveKit Inference (turn detector, Cartesia) use LiveKit Cloud |
| Twilio | `backend/app/scripts/setup_phone_calls.py` creates the trunk `alex-livekit`, the credential list, attaches **one** number (`TWILIO_PHONE_NUMBER`) and the LiveKit outbound trunk `alex-twilio` | **One caller ID for the whole platform** |
| Third parties | Google OAuth (optional), Gemini (`google-genai`), Deepgram, Cartesia through LiveKit Inference | |

## 7. Per-component verdict

| Component | Reusable for many businesses? | Must change | Keep unchanged |
|---|---|---|---|
| Auth (JWT+CSRF, Google) | Yes | Add business membership and role to the auth context | Cookie/CSRF scheme, argon2, Google flow |
| Tenant model (`workspaces`) | Partly | Add business fields, roles, multi-user | Keep the table and all `workspace_id` FKs |
| Agent model (`agents`) | No | Multiple agents per business, industry, status, config link | Soft delete, `profile_id` link |
| Prompt (`collections_prompt.py`) | No | Becomes the loan-recovery **template/capability** | Its content (it is the tested loan behaviour) |
| Profile versions | Yes | Add draft/published/archived and a structured config | Immutability, calls pinning `profile_version_id` |
| Call pipeline (`call_service`, `livekit_service`, `/internal`) | Yes | Per-call data as a data layer; agent selection | Token minting, dispatch, turns, events, summary |
| Agent worker | Mostly yes | Per-agent language, LLM and summary extensions from the profile | Session factory, providers, bilingual TTS, telephony, recorder, end-call protocol |
| Summary contract | Partly | `promise_to_pay` should become a loan extension | Validation and fallback flow |
| Bulk calling | Mechanism yes | Per-business concurrency, generic columns per template, locking | Queue semantics, number erasure |
| Dashboard | Partly | Industry-neutral metrics plus template-specific cards | Layout and components |
| Twilio/SIP | Yes (one tenant) | Per-business caller ID decision | Setup script, dial path |
| Infra | Yes | Single-runner background jobs, shared rate-limit store before scaling out | Docker, nginx, Railway layout |

## 8. Existing features that must be preserved

1. Email/password and Google sign-in; JWT cookie with CSRF.
2. One loan-recovery agent per existing user, with name and male/female voice, rename, and soft delete that keeps call history.
3. Individual calls in the browser (`mode=web`) and to a phone (`mode=phone`, when the trunk is configured).
4. Bulk CSV preview and phone bulk runs one at a time, with pause, resume and cancel.
5. Live transcript, per-turn latency metrics, structured summary, fallback summariser and sweeper.
6. English/Hindi replies with a gender-matched Hindi voice.
7. Number minimisation (`dial_to` and `bulk_job_items.phone` cleared at call end; last 4 digits only in API output).
8. Dashboard figures, 7-day chart, next actions with tick-boxes, screen time, appearance settings.
9. Audit events; correlation IDs; immutable prompt versions pinned per call.
10. All `/api/v1/users/{uid}/...` contracts used by the current frontend, and the `/internal` contract used by the agent.

## 9. Missing information (could not be determined from the repository)

- Production volumes: number of users, agents and calls; the real latency distribution in `call_turns`.
- Whether Railway has Redis provisioned, and the number of backend and agent replicas and their memory sizes (the README mentions a 1 GB plan).
- Vendor contracts (DPA/BAA) with Google (Gemini), Deepgram, LiveKit, Cartesia and Twilio; data residency of each.
- Target markets and jurisdictions (affects consent, recording disclosure, DNC rules, healthcare and finance regulation).
- Pricing, plan limits and the billing provider preference.
