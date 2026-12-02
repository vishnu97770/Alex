# Implementation roadmap

Status: **proposal, awaiting approval. Phase 1 does not start until it is approved.**

The suggested order was changed in two places, for dependency reasons:

- **Usage metering moves before subscriptions** (Phase 5 before Phase 6). Entitlement checks need usage to compare against.
- **Onboarding moves after the config engine** (Phase 7). Every existing user already has a business (their workspace), so onboarding is not a prerequisite for anything technical.

Sizes are relative effort: S < M < L < XL. They are not time estimates.

```mermaid
flowchart LR
    P0[0 Pre-work & baseline] --> P1[1 Tenant foundation]
    P1 --> P2[2 Agent config & prompt compiler]
    P2 --> P3[3 Engine parameterisation]
    P2 --> P4[4 Multi-agent API + builder UI]
    P3 --> P4
    P1 --> P5[5 Usage metering]
    P5 --> P6[6 Subscriptions & entitlements]
    P4 --> P7[7 Onboarding, landing, plan helper]
    P6 --> P7
    P6 --> P8[8 Billing provider]
    P7 --> P9[9 Hardening: security, perf, scale]
    P8 --> P9
    P9 --> P10[10 Production rollout]
```

---

### Phase 0: Pre-work and baseline (S) — partly done (this audit)

- **Objective**: a safe starting point, and measurements to compare against.
- **Tasks**:
  1. Sync the local clone with `upstream/main` (it is 3 commits behind; origin is a fork).
  2. Add a **Postgres migration CI job** (service container, `alembic upgrade head` on a DB seeded at `0008`, then `downgrade -1`).
  3. Write `backend/app/scripts/latency_report.py` (read-only) and run it on production with approval.
  4. Add a **single-runner guard** (`pg_try_advisory_lock`) around `sweeper.run_forever` and `bulk_jobs_service.run_forever`, so a second backend replica cannot double-dial (finding F-B1).
  5. Decide D-4 (legacy anonymous endpoints) and apply it.
- **Files**: `.github/workflows/ci.yml`, `backend/app/workers/sweeper.py`, `backend/app/services/bulk_jobs_service.py`, `backend/app/api/v1/calls.py`, `backend/app/api/v1/agent_profiles.py`, new `backend/app/scripts/latency_report.py`.
- **DB / API**: none, except restricting the legacy endpoints (breaking only for unused anonymous clients).
- **Risks**: none significant.
- **Tests**: test that a lock-holding tick prevents a second tick; existing suites stay green.
- **Done when**: CI runs migrations on Postgres; a latency report exists; background loops are single-runner.

### Phase 1: Multi-tenant foundation (M)

- **Objective**: the Business exists as data and is the scope of every new query; nothing visible changes for users.
- **Existing files**: `db/models/core.py` (`Workspace`), `db/models/accounts.py` (`User`, `Agent`), `db/models/bulk.py`, `api/auth_deps.py`, `services/account_service.py`, `services/agent_service.py`, `services/dashboard_service.py`, `services/stats_service.py`, `services/bulk_jobs_service.py`, `services/collections_service.py`.
- **New files**: `app/core/tenancy.py`, `app/services/business_service.py`, `app/api/v1/business.py`, `tests/unit/test_tenant_isolation.py`, `tests/unit/test_route_inventory.py`.
- **DB**: `0009_business_profile`, `0010_agent_tenancy`, `0014_bulk_tenancy` (see [MULTI_TENANT_DATABASE_DESIGN.md](MULTI_TENANT_DATABASE_DESIGN.md)).
- **API**: add `GET/PUT /api/v1/business`. Existing routes are unchanged, but their services switch from `uid` filters to `workspace_id` filters internally (same results while users and workspaces are 1:1).
- **Frontend**: none (optionally a business-name field in Settings).
- **Risks**: a backfill mistake. Mitigated by tests on a Postgres copy with production-shaped data.
- **Tests**: isolation suite (two businesses; every route returns 404 or empty across tenants); route inventory; migration up/down on Postgres; full existing suites unchanged.
- **Done when**: every agent, bulk job and call is reachable by `workspace_id`; isolation tests cover every `/business/*` route; no UI change and no failing test.

### Phase 2: Agent configuration schema and prompt compiler (L)

- **Objective**: loan recovery becomes a template; prompts come from validated, versioned config.
- **Existing files**: `services/collections_prompt.py` (content moves into the template; the module stays as a thin wrapper that calls the compiler so imports keep working), `services/agent_service.py`, `services/profile_service.py`, `services/profile_builder.py`, `services/collections_service.py`, `contracts/call-summary.schema.json`, `contracts/summary_prompt.txt`.
- **New files**: `app/services/agent_config/{schema.py, validator.py, compiler.py, templates/__init__.py, templates/loan_recovery.py, templates/custom.py}`, `contracts/agent-config.schema.json`, `scripts/backfill_agent_configs.py`.
- **DB**: `0011_config_lifecycle`, `0012_call_data`.
- **API**: none public yet (internal context gains optional `call_data`).
- **Risks**: a behaviour drift in loan calls. Mitigated by the **golden prompt tests** plus a manual test call in English and in Hindi before release.
- **Tests**: schema/validator unit tests (each rule in DYNAMIC_AGENT_CONFIGURATION.md §4); golden tests for `loan_recovery`; versioning state machine; summary contract with and without extensions.
- **Done when**: existing agents run from a backfilled `loan_recovery` config with an identical (or explicitly approved) prompt; `promise_to_pay` comes from the template extension.

### Phase 3: Voice engine parameterisation (M)

- **Objective**: language, LLM, STT, voices, tools and turn timing come from the profile, not env.
- **Existing files**: `agent/src/voice_agent/profile/schema.py`, `session_factory.py`, `providers/stt.py`, `providers/llm.py`, `providers/tts.py`, `bilingual.py`, `profile/prompt_composer.py`, `worker.py`; backend `profile_builder.py`; `contracts/agent-profile.schema.json`.
- **New files**: `backend/app/services/voice_catalogue.py` (allow-listed voices, LLM and STT models, language support).
- **DB**: none.
- **API**: internal context fields added (agent deployed first).
- **Risks**: contract mismatch between versions (deploy order), and quality of new languages.
- **Tests**: `test_session_factory.py` and `test_composer.py` variants; contract test; latency report before and after on a staging agent.
- **Done when**: two agents with different language sets and models run on the same worker build; no env change is needed per agent.

### Phase 4: Multi-agent API and agent builder UI (L)

- **Objective**: a business creates, tests, publishes, disables and versions several agents.
- **Existing files**: `frontend/src/app/router.jsx`, `api/api.js`, `pages/YourAgent.jsx` (becomes the list), `components/CallAgent/CallAgent.jsx` (call form generated from the template's `call_inputs`), `components/Navbar/Navbar.jsx` (enable "Calls"), `pages/Dashboard.jsx`; backend `api/v1/agent.py` (legacy single-agent semantics kept).
- **New files**: `backend/app/api/v1/agents.py`, `calls_list.py`, `agent_templates.py`; `frontend/src/pages/Agents.jsx`, `AgentBuilder.jsx`, `AgentDetail.jsx`, `Calls.jsx`, `CallDetail.jsx`, plus small components (`ConfigSection`, `PromptPreview`, `VersionList`).
- **DB**: `0015_multi_agent` (replace the one-active-per-user index).
- **API**: endpoints from [TARGET_SAAS_ARCHITECTURE.md](TARGET_SAAS_ARCHITECTURE.md) §7 (agents, versions, calls).
- **Risks**: legacy endpoint semantics with more than one agent (resolved in the DB design §5); UI scope creep.
- **Tests**: API tests for the lifecycle and isolation; vitest for the builder steps and validation display; existing `callAgent.test.jsx` and `features.test.jsx` pass.
- **Done when**: a receptionist-style `custom` agent and the loan agent coexist for one business; test call in the browser; publish creates a version; calls list shows both.

### Phase 5: Usage metering (S)

- **Objective**: every call produces one usage record; the business can see usage.
- **Files**: `services/call_service.py` (close hook), `workers/sweeper.py`, new `services/usage_service.py`, new `api/v1/usage.py`; agent `worker.py`/`shutdown.py` (optional `usage` payload on `session_closed`); frontend new `pages/Usage.jsx`.
- **DB**: `usage_records` (part of `0013`).
- **Tests**: idempotency (duplicate close events); dial failures give 0 seconds; period boundaries in the business's time zone.
- **Done when**: usage totals equal the sum of call durations on a fixture dataset.

### Phase 6: Subscriptions and entitlements (M)

- **Objective**: plans exist; limits are enforced deterministically; existing users keep `legacy`.
- **Files**: new `app/billing/plans.py`, `services/subscription_service.py`, `services/entitlements_service.py`, `api/v1/subscription.py`; enforcement in `services/agent_service.py`, `collections_service.py`, `bulk_jobs_service.py`, the new agents API; frontend `pages/Subscription.jsx`.
- **DB**: `subscriptions` (`0013`), with the `legacy` backfill.
- **Risks**: race conditions on concurrency (advisory lock); accidental limits for legacy users (snapshot tests).
- **Tests**: a table-driven entitlement matrix; concurrent call start test on Postgres; downgrade disables rather than deletes.
- **Done when**: every enforcement point in SUBSCRIPTION_AND_RECOMMENDATION.md §3 has a passing allow test and deny test.

### Phase 7: Onboarding, landing page, plan helper (M)

- **Objective**: a new business can understand, choose and start.
- **Files**: `frontend/src/components/landing/**` (rewrite copy; fix the missing `#product` target; brand "Alex"), new `pages/Onboarding.jsx`, `pages/Pricing.jsx`, `components/PlanHelper/*`; backend new `services/plan_recommendation.py`, `api/v1/public.py`; `sales_enquiries` (`0017`).
- **Tests**: recommendation rule tables; landing tests (`landing.test.jsx`) updated; onboarding flow test.
- **Done when**: the questionnaire returns reproducible recommendations; the landing page makes no claims that are not true.

### Phase 8: Billing provider (M, optional until there are paying customers)

- **Objective**: self-serve payments (decision D-8).
- **Files**: `app/billing/provider.py` plus one adapter, webhook route, `billing_events` table.
- **Tests**: signature verification, replay protection, state machine transitions from webhook fixtures.
- **Done when**: sandbox checkout → active subscription → cancel at period end works end to end.

### Phase 9: Hardening (M)

- Security: authorization review of every route; rate limits on a shared store (D-11); security headers (CSP) in `infra/nginx/default.conf.template`; dependency audit; secret rotation runbook; DB-level append-only `audit_events`.
- Performance: latency report regression check; load test of concurrent call starts and dashboard queries per tenant; index review.
- Scale: two backend replicas in staging (single-runner jobs verified); agent replica scaling.
- Privacy: retention job (`TRANSCRIPT_RETENTION_DAYS` per business); data export and delete per business.

### Phase 10: Production rollout (S)

- Staging environment on Railway (its own LiveKit `AGENT_NAME`); migrations rehearsed on a copy of the production DB; deploy order agent → backend → frontend; feature flags for multi-agent, subscriptions and the new landing page; rollback plan (migrations are additive, so downgrade is not normally needed).

## Testing strategy (all phases)

| Layer | What | Where |
|---|---|---|
| Unit | Validators, compiler, entitlements, recommendation, usage | `backend/tests/unit`, `agent/tests` |
| API | Every route: happy path, auth, CSRF, **cross-tenant 404** | `backend/tests/unit/test_*_api.py`, `test_tenant_isolation.py` |
| Contract | `agent-profile`, `agent-config`, `call-summary` schemas in sync with the code | `test_profile_contract.py` (extend) |
| Migration | Upgrade and downgrade on Postgres with seeded data | new CI job |
| Golden | Loan-recovery prompt unchanged | new |
| Frontend | vitest + Testing Library per page; existing `webapp.test.jsx` | `frontend/src/**` |
| Voice | Manual scripted test calls (EN, HI, phone) per release; latency report diff | checklist in `docs/` |
