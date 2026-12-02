# Target multi-tenant SaaS architecture

Status: **proposal, awaiting approval**. Nothing in this document is implemented.

## 1. Principles

1. **Evolve, don't rewrite.** FastAPI, PostgreSQL, React, LiveKit, the agent worker and Twilio stay. New behaviour is added beside the existing code; existing contracts keep working until they are explicitly retired.
2. **The existing `workspaces` row becomes the Business.** Every table that already carries `workspace_id` is already tenant-scoped, and every existing user already has exactly one workspace, so existing data maps onto the new model without moving any rows.
3. **One generic voice engine.** Industry behaviour is data: agent configuration, templates and capabilities, compiled into a versioned prompt. The agent worker never contains industry-specific code.
4. **Deterministic entitlements.** Plans, limits and feature flags are evaluated by plain code against stored subscription data. LLMs never grant anything.
5. **The tenant comes from the session, never from the client.** A `business_id` in a request is only ever compared against the one derived from the authenticated user.

## 2. Context diagram

```mermaid
flowchart LR
    visitor[Visitor] -->|landing, pricing, plan helper| FE
    member[Business user] -->|dashboard, agent builder, calls| FE
    FE[Frontend SPA<br/>nginx] -->|/api/v1 cookie+CSRF| BE[Backend API<br/>FastAPI]
    BE --> DB[(PostgreSQL)]
    BE -->|token mint, dispatch, SIP| LK[LiveKit Cloud]
    LK <-->|job: call_id| AG[Voice engine<br/>agent worker pool]
    AG -->|/internal bearer| BE
    AG --> STT[Deepgram STT]
    AG --> LLM[Gemini]
    AG --> TTS[Deepgram / Cartesia TTS]
    LK <-->|SIP| TW[Twilio Elastic SIP] <--> PSTN[(Phone network)]
    BE -.->|optional, phase 8| BILL[Billing provider]
```

## 3. Backend module layout (target)

The new modules sit beside the existing ones. Existing files are listed in [CURRENT_ARCHITECTURE_AUDIT.md](CURRENT_ARCHITECTURE_AUDIT.md).

```mermaid
flowchart TB
    subgraph api[app/api/v1]
        legacy["users/:uid/* routes<br/>unchanged contracts"]
        biz["business.py · agents.py · calls_list.py<br/>usage.py · subscription.py · public.py"]
        internal[internal.py]
    end
    subgraph core[app/core]
        tenancy[tenancy.py<br/>get_current_business, require_role]
        auth[auth.py, auth_deps.py]
    end
    subgraph services[app/services]
        bizsvc[business_service]
        agentcfg[agent_config/<br/>schema · validator · compiler · templates]
        callsvc[call_service · collections_service]
        ent[entitlements_service]
        usage[usage_service]
        rec[plan_recommendation]
    end
    biz --> tenancy --> auth
    legacy --> auth
    biz --> bizsvc & agentcfg & ent & usage
    callsvc --> ent
    public[public.py] --> rec
```

| New module | Responsibility |
|---|---|
| `app/core/tenancy.py` | `get_current_business` (from the session user), `require_role(...)`, and a helper that adds `workspace_id == business.id` to queries |
| `app/services/business_service.py` | Business profile CRUD and member management (later) |
| `app/services/agent_config/` | Config schema (pydantic), validator, prompt compiler, template registry; see [DYNAMIC_AGENT_CONFIGURATION.md](DYNAMIC_AGENT_CONFIGURATION.md) |
| `app/services/entitlements_service.py` | `check(business, feature)`, `limit(business, key)`, `can_start_call(business)`; deterministic |
| `app/services/usage_service.py` | Records billable usage per call; period aggregates |
| `app/services/plan_recommendation.py` | Pure function from questionnaire to recommendation; no DB writes, no LLM |
| `app/billing/plans.py` | Plan catalogue as versioned code (codes, features, limits; values TBD by humans) |

## 4. Request scoping

```mermaid
sequenceDiagram
    participant B as Browser
    participant API as FastAPI route
    participant T as tenancy.get_current_business
    participant S as Service
    participant DB as Postgres
    B->>API: GET /api/v1/business/agents (cookie + CSRF)
    API->>T: resolve
    T->>DB: user = users[token.sub]; business = workspaces[user.workspace_id]
    T-->>API: (user, business, role)
    API->>S: list_agents(session, business.id)
    S->>DB: SELECT ... WHERE workspace_id = :business_id
    DB-->>B: only this business's rows
```

- New routes do **not** put `business_id` in the URL. The business is the session user's business. This removes a whole class of IDOR bugs (insecure direct object references). If a user can later belong to several businesses, add an explicit `X-Business-Id` header that is **checked against membership** (decision D-12).
- Each resource is looked up by its ID **and** `workspace_id`; a miss returns 404, never 403, so resource IDs from other tenants cannot be discovered.
- Existing `/users/{uid}/...` routes stay as they are (the `uid` path check still applies) and keep serving the current UI until it migrates.

## 5. Call flow (target, any industry)

```mermaid
sequenceDiagram
    participant UI
    participant API as Backend
    participant E as entitlements
    participant LK as LiveKit
    participant W as Voice engine
    UI->>API: POST /business/agents/{aid}/calls {mode, call_data}
    API->>E: can_start_call(business, mode)
    E-->>API: ok (or 402/409 with reason)
    API->>API: pin agent's published version, validate call_data against template's input schema
    API->>LK: web token with dispatch / or create room + dispatch (phone)
    LK->>W: job {call_id, correlation_id}
    W->>API: GET /internal/calls/{id}/context
    API-->>W: profile (compiled prompt, voice, languages, llm, tools, summary extensions) + call data layer + dial
    W-->>LK: session (STT→LLM→TTS)
    W->>API: turns, events, usage, summary
    API->>API: usage_service.record(call), close call
```

What changes compared with today: the per-call borrower facts are sent as a **data layer** (`call_data`) instead of a new detached profile per call, and the entitlement check runs before any room is created. The internal contract stays backwards compatible: the fields are additive.

## 6. Current vs. target

| Aspect | Current | Target |
|---|---|---|
| Tenant | `workspaces` (1 user, no metadata) | Same table: name, industry, status, contact, settings; many users with roles |
| Users | No roles | `role`: owner / admin / member / viewer (deterministic RBAC) |
| Agents | Exactly one active per user, loan-only | Many per business (subject to plan), any template, status draft/active/disabled |
| Prompt | `build_recovery_prompt` in Python | Structured config, then validated, compiled, versioned (draft/published/archived); loan recovery is one template |
| Per-call facts | New `AgentProfile` per call | `call_data` data layer validated by the template's input schema; still pinned to a version |
| Voice/language/LLM | Voice per agent; language and LLM from global env | All per agent, chosen from an allow-listed catalogue |
| Summary | Contract requires `promise_to_pay` | Base contract plus template extensions (`summary_schema_extensions`, which already exist in the worker) |
| Limits | Global `MAX_CONCURRENT_CALLS=1` (bulk), IP rate limits | Per-business entitlements (agents, minutes, concurrency, features) plus worker capacity guard |
| Usage | Derivable from calls; tokens only logged | `usage_records` per call; period aggregates |
| Billing | None | Subscription and entitlement tables; provider adapter later (decision D-8) |
| Background jobs | In-process, no locks | Same process, guarded by a Postgres advisory lock (single runner) |
| Rate limiting | In-memory slowapi | Shared store when more than one replica (Redis or Postgres; decision D-11) |
| Landing | Generic marketing that doesn't match | Industries, features, pricing, "Help me choose a plan", contact sales |
| Legacy anonymous endpoints | Public | Removed or authenticated (decision D-4) |

## 7. Recommended API endpoints (new; all under `/api/v1`)

Session-scoped (business derived from the cookie; writes need CSRF):

| Method & path | Purpose | Role |
|---|---|---|
| `GET /business` / `PUT /business` | Business profile | any / admin |
| `GET /business/members`, `POST /business/members`, `PUT/DELETE /business/members/{uid}` | Team (after multi-user lands) | admin |
| `GET /agent-templates` | Available templates (loan recovery, receptionist, reservations, custom) and their input schemas | any |
| `GET /business/agents`, `POST /business/agents` | List or create agents (create checks the agent limit) | any / admin |
| `GET/PATCH/DELETE /business/agents/{aid}` | Read, enable/disable, soft delete | any / admin |
| `GET /business/agents/{aid}/versions`, `POST .../versions` (new draft) | Version history; drafts | any / admin |
| `PUT /business/agents/{aid}/versions/{v}` | Edit a draft only | admin |
| `POST .../versions/{v}/validate`, `GET .../versions/{v}/preview` | Validation report; compiled prompt preview (business layers only, not platform guardrails) | admin |
| `POST .../versions/{v}/publish`, `POST .../versions/{v}/archive` | Lifecycle | admin |
| `POST /business/agents/{aid}/calls` | Start a call (`mode`, `call_data`); test calls use `mode=web` | member+ |
| `GET /business/calls?agent=&from=&to=&outcome=` / `GET /business/calls/{id}` | Calls list and detail (transcript, summary) | viewer+ |
| `POST /business/calls/{id}/end` | End | member+ |
| `GET /business/usage?period=` | Usage aggregates | viewer+ |
| `GET /business/subscription`, `POST /business/subscription/change` | Current plan, entitlements; request a plan change | owner |
| `POST /business/bulk-calls/...` | Generalised from `/users/{uid}/bulk-calls/*` (template-driven columns) | member+ |

Public (no auth, rate-limited):

| Method & path | Purpose |
|---|---|
| `GET /public/plans` | Plan catalogue for the pricing page |
| `POST /public/plan-recommendation` | Deterministic recommendation (stateless) |
| `POST /public/contact-sales` | Enterprise or "no plan fits" enquiry (stores contact details; consent checkbox) |

Kept unchanged: all of `/auth/*`, `/users/{uid}/*` and `/internal/*`, plus `GET /calls/{id}` and `POST /calls/{id}/end`. The internal context response gains optional fields only.

## 8. Frontend page structure (target)

The existing visual system is kept: `styles/tokens.css`, `app.css`, `Navbar`, `Modal`, `Pill`, `LineChart`, `CallProvider`, `Sphere`, `ChatBox` and `SummaryPanel`.

```
/home                       Landing (rewritten copy): industries, features, pricing, plan helper, contact sales
/pricing                    Plan comparison + "Help me choose a plan" (can be a landing section first)
/checkin                    Sign in / register (existing)
/onboarding                 Business profile → industry → plan → done (new; shown once after register)
/dashboard/:uid             Overview (existing; metrics become template-aware)
/agents/:uid                Agents list (replaces the single-agent holder in /agent/:uid)
/agents/:uid/new            Agent builder wizard: template → identity → personality → languages & voice →
                            business info → responsibilities & rules → tools → preview → test → publish
/agents/:uid/:aid           Agent detail: status toggle, config (edit = new draft), versions, calls, usage
/call/:uid                  Live call (existing)
/calls/:uid                 Calls list (fills the existing "Calls · Soon" nav item) and /calls/:uid/:id detail
/bulk-calling/:uid          Existing; columns come from the chosen agent's template
/usage/:uid                 Usage vs. plan limits
/subscription/:uid          Plan, entitlements, change plan, billing history (phase 8)
/settings/:uid              Existing appearance settings + business settings + members tab
/profile/:uid               Existing
```

`/agent/:uid` keeps working and redirects to `/agents/:uid` once the list exists. Keeping `:uid` in the URL follows the existing convention; changing it is optional (decision D-12).

## 9. Testing strategy (summary)

The full per-phase test lists are in [IMPLEMENTATION_ROADMAP.md](IMPLEMENTATION_ROADMAP.md).

- **Tenant isolation suite**: for every business-scoped route, create businesses A and B and assert that B's session gets 404 on A's IDs and empty lists for A's data. A route-inventory test fails if a new `/business/*` route has no isolation test.
- **Golden prompt tests**: the loan-recovery template compiled from config produces exactly the text of `build_recovery_prompt` for the same inputs, which protects existing behaviour.
- **Migration tests on Postgres**: a CI job that runs `alembic upgrade head` (and downgrade by one step) on a Postgres service container with seeded pre-migration data. Today migrations are never tested (finding F-D1).
- **Entitlement tables**: table-driven unit tests per plan and limit, including boundaries.
- **Recommendation rules**: table-driven tests; the same input always gives the same output.
- **Agent worker**: profile variants (language sets, voices, extensions) in `test_session_factory.py` and `test_composer.py`.
- **Latency**: a repeatable read-only analysis script over `call_turns.metrics_json` (p50/p90 per metric), run before and after each voice change.
