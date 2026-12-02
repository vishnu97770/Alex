# Multi-tenant database design and migration strategy

Status: **proposal, awaiting approval**. No schema change has been made.

## 1. Mapping conceptual entities to the existing schema

| Conceptual entity | Existing table | Decision |
|---|---|---|
| Business / Organization | `workspaces` | **Reuse and extend** (add columns). Every existing user already has exactly one workspace, and calls, profiles and audit events already reference it |
| User | `users` | Reuse; add `role`. Allow many users per workspace later by dropping the `UNIQUE` on `users.workspace_id` (no row changes) |
| AI Agent | `agents` | Reuse; add `workspace_id`, `industry`, `template`, `status`, `description`. Keep `uid` as "created by" |
| Agent config & versions | `agent_profiles`, `agent_profile_versions` | Reuse; add lifecycle `status`, `config_json`, `published_version` |
| Call / Conversation | `calls`, `call_links`, `call_turns`, `call_summaries` | Reuse; add `calls.call_data` (per-call inputs) and `calls.agent_aid` (denormalised from `call_links` for scoped listing) |
| Subscription | none | **New** `subscriptions` |
| Usage | none (derivable) | **New** `usage_records` (one per call), with aggregates computed on read in v1 |
| Plan catalogue | none | **Code** (`app/billing/plans.py`), versioned in git; subscriptions snapshot the entitlements they were sold with |
| Plan recommendation leads | none | **New** `sales_enquiries` (only when the visitor submits contact details) |
| Audit | `audit_events` | Reuse as is (`workspace_id` already present) |
| Bulk runs | `bulk_jobs`, `bulk_job_items` | Reuse; add `bulk_jobs.workspace_id` and `bulk_jobs.template` |

The table is not renamed from `workspaces` to `businesses`. A rename touches every foreign key and migration for no functional gain. The code may expose it as `Business` through a type alias.

## 2. Target ER diagram

```mermaid
erDiagram
    workspaces ||--o{ users : "members"
    workspaces ||--o{ agents : owns
    workspaces ||--o{ agent_profiles : owns
    agent_profiles ||--|{ agent_profile_versions : versions
    agents |o--|| agent_profiles : "config (profile_id)"
    workspaces ||--o{ calls : owns
    agent_profile_versions ||--o{ calls : "pinned by"
    calls ||--|| call_links : "owner/agent"
    calls ||--o{ call_turns : has
    calls ||--o| call_summaries : has
    calls ||--o| usage_records : billed
    workspaces ||--o{ subscriptions : has
    workspaces ||--o{ usage_records : accrues
    workspaces ||--o{ bulk_jobs : owns
    bulk_jobs ||--|{ bulk_job_items : contains
    workspaces ||--o{ audit_events : logs

    workspaces {
        uuid id PK
        uuid active_profile_id "legacy"
        text name "NEW"
        text industry "NEW"
        text status "NEW active|suspended|closed"
        text contact_email "NEW"
        text contact_phone "NEW"
        jsonb settings "NEW"
        timestamptz updated_at "NEW"
    }
    users {
        uuid uid PK
        uuid workspace_id FK "UNIQUE today"
        text role "NEW owner|admin|member|viewer"
    }
    agents {
        uuid aid PK
        uuid uid FK "creator"
        uuid workspace_id FK "NEW, backfilled"
        text template "NEW"
        text industry "NEW"
        text status "NEW active|disabled"
        text lifecycle "ACTIVE|DELETED"
        uuid profile_id FK
    }
    agent_profile_versions {
        uuid id PK
        text status "NEW draft|published|archived"
        jsonb config_json "NEW nullable"
        text context_prompt "compiled"
        jsonb structured_fields "runtime fields"
    }
    subscriptions {
        uuid id PK
        uuid workspace_id FK
        text plan_code
        text billing_cycle "monthly|annual"
        text status "trialing|active|past_due|cancelled"
        jsonb entitlements "snapshot"
        timestamptz current_period_start
        timestamptz current_period_end
        text provider "NULL until billing"
        text provider_ref
    }
    usage_records {
        uuid id PK
        uuid workspace_id FK
        uuid agent_aid FK
        uuid call_id FK "UNIQUE"
        int billable_seconds
        text direction
        jsonb ai_usage "llm tokens, tts chars, stt seconds"
        date period_start
    }
```

## 3. Migration plan (all additive and reversible)

Each step is one Alembic revision after `0008`. It must be tested on Postgres in CI with seeded pre-migration data (new CI job; see finding F-D1). Every migration has a `downgrade()` that removes only what it added.

| Rev | Change | Backfill | Lock/size notes |
|---|---|---|---|
| `0009_business_profile` | `workspaces`: `name` (nullable), `industry` (nullable), `status` (NOT NULL default `'active'`), `contact_email`, `contact_phone`, `settings` JSONB default `{}`, `updated_at`. `users.role` NOT NULL default `'owner'` | `workspaces.name` ← owner's `username`; `industry` ← `'banking_finance'` where the workspace has a loan-recovery agent, else NULL | Constant defaults: metadata-only on PG 11+ |
| `0010_agent_tenancy` | `agents`: `workspace_id` (nullable → backfill → NOT NULL, FK, index), `template` default `'loan_recovery'`, `industry`, `status` default `'active'`, `description` | `agents.workspace_id` ← `users.workspace_id` via `agents.uid` | Two-step NOT NULL after backfill |
| `0011_config_lifecycle` | `agent_profile_versions`: `status` NOT NULL default `'published'`, `config_json` JSONB nullable, `config_schema_version`, `published_at`, `created_by_uid`. `agent_profiles`: `published_version` int nullable, `agent_aid` nullable, `kind` default `'agent'` (`agent` \| `call_snapshot` \| `legacy`) | Agent profiles: `published_version = current_version`, `agent_aid` from `agents.profile_id`. Per-call detached profiles (`source_description = 'loan-recovery-call'`): `kind='call_snapshot'`. Older versions of an agent's profile: `status='archived'`. `config_json` for existing agents is filled by a **data migration script** (not SQL) that builds a `loan_recovery` config from `agents.name`/`voice` | No existing column changes meaning |
| `0012_call_data` | `calls`: `call_data` JSONB nullable, `agent_aid` nullable (FK, index `(workspace_id, created_at)` composite) | `calls.agent_aid` ← `call_links.agent_aid` | `call_data` holds per-call inputs. Retention and PII rules apply (§6) |
| `0013_subscriptions_usage` | Create `subscriptions`, `usage_records` (unique `call_id`; index `(workspace_id, period_start)`) | One `subscriptions` row per existing workspace: `plan_code='legacy'`, `status='active'`, entitlements = today's behaviour (1 agent, existing limits) so nothing changes for current users | New tables only |
| `0014_bulk_tenancy` | `bulk_jobs.workspace_id` (backfill from `users`), `bulk_jobs.template` default `'loan_recovery'` | as stated | |
| `0015_multi_agent` (later, gated) | Replace `uq_agents_one_active_per_user` with entitlement-enforced limits (the agent limit is checked in the service; an optional unique `(workspace_id, lower(name))` where `lifecycle='ACTIVE'`) | none | **Behaviour change**: the old single-agent endpoints must define which agent is "the" agent (§5) |
| `0016_multi_user` (later, gated) | Drop `UNIQUE(users.workspace_id)`; add `invitations` | none | **Behaviour change**: a workspace can have several users |
| `0017_sales_enquiries` | Create `sales_enquiries` (contact info, questionnaire JSON, consent flag, created_at) | none | PII; retention required |

Nothing is dropped and no rows are deleted. `managers`/`agent_payments` were already dropped in `0004`.

## 4. Tenant isolation

**Primary control: application-level scoping, enforced structurally.**

- `app/core/tenancy.py::get_current_business` is the only way a new route obtains a `workspace_id`. Services take `workspace_id` as a required argument and every query filters on it (`calls`, `agents`, `agent_profiles`, `usage_records`, `subscriptions`, `bulk_jobs`, `audit_events`).
- Child tables without `workspace_id` (`call_turns`, `call_summaries`, `agent_profile_versions`, `bulk_job_items`) are only reached through a parent that was already loaded with the scope check. They are never queried by ID alone in a public route.
- `/internal/*` stays call-scoped by the internal token (agent only).
- Tests: the tenant isolation suite and the route-inventory test (see [IMPLEMENTATION_ROADMAP.md](IMPLEMENTATION_ROADMAP.md), Phase 1).

**Optional defence in depth: PostgreSQL Row-Level Security** (decision D-14). Policies are added on `workspace_id` tables with `SET LOCAL app.workspace_id` per request. This is not recommended for the first iteration. It conflicts with the background loops and the internal API, which legitimately cross tenants, and it needs a separate DB role. Revisit when there are external tenants with sensitive data (healthcare).

## 5. Breaking-change analysis

| Change | Who is affected | Mitigation |
|---|---|---|
| Multiple agents per business (`0015`) | `GET/POST/PUT/DELETE /users/{uid}/agent` returns or creates "the" agent | Define "the" agent as the user's most recently created ACTIVE agent. `POST` keeps returning 409 if the user already has one. New multi-agent UI uses `/business/agents` |
| Many users per business (`0016`) | `agents.uid`, `call_links.uid`, `bulk_jobs.uid` scoping in existing services and dashboard | Before `0016`, switch those services to filter by `workspace_id` (Phase 1). Then the uid filters become "created by" information only |
| `promise_to_pay` no longer required in `call-summary.schema.json` | Agent summariser, backend validator, Dashboard | Keep it required for the `loan_recovery` template through `summary_extensions`; the Dashboard already handles its absence |
| Per-call data moves from detached profiles to `calls.call_data` | `collections_service.call_borrower`, the worker prompt composition | Worker change is additive: render `call_data` if present. Old calls are untouched. Ship behind a flag and compare with golden tests |
| Legacy anonymous endpoints restricted | Anyone calling `POST /calls` or `/agent-profiles/*` anonymously | The UI does not use them (verified). Require auth or remove (decision D-4) |

## 6. Data protection notes

- Phone numbers: keep the existing minimisation (`dial_to` and `bulk_job_items.phone` cleared at call end). `calls.call_data` must **not** store the full phone number; reuse the `phone_last4` convention and pass the dial target only in `dial_to`.
- Transcripts and summaries can contain personal data (health data for healthcare tenants). Add a per-business retention setting enforced by a scheduled job. `TRANSCRIPT_RETENTION_DAYS` exists but is unused today. Delete or redact old turns and summaries, and keep only aggregates and usage records.
- `audit_events` is append-only by convention only. Consider a DB trigger or a revoked UPDATE/DELETE grant for the app role.
