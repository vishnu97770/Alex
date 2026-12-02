# Subscriptions, entitlements and plan recommendation

Status: **proposal, awaiting approval**. **No prices or limits are decided here.** Every number written as `⟨TBD⟩` must be set by the business owner (decision D-9).

## 1. Separation of concerns

```mermaid
flowchart LR
    Q[Visitor questionnaire] --> R[plan_recommendation<br/>pure rules] --> UI[Recommendation + comparison]
    UI -->|sign up / choose plan| SUB[subscription_service<br/>state machine]
    BILL[Billing provider adapter<br/>optional, phase 8] -->|webhook: paid / failed| SUB
    SUB --> DB[(subscriptions<br/>entitlements snapshot)]
    DB --> ENT[entitlements_service<br/>deterministic checks]
    ENT --> CALLS[start call] & AGENTS[create agent] & FEAT[feature gates]
    USAGE[usage_service] --> ENT
```

- **Recommendation** only *suggests* a plan. It is stateless, has no side effects, and grants nothing.
- **Subscription** records what the business has (plan, cycle, status, period).
- **Entitlements** decide what the business may do *now*. The input is the subscription's entitlements snapshot plus current usage. The output is allow or deny with a reason code.
- **Billing provider** only reports payment events. It never decides entitlements directly.
- **No LLM is involved in any of these decisions.**

## 2. Plan catalogue (`app/billing/plans.py`, code, versioned)

| Entitlement key | BASIC | PRO | ENTERPRISE | `legacy` (existing users) |
|---|---|---|---|---|
| `max_active_agents` | ⟨TBD, small⟩ | ⟨TBD⟩ | contract | 1 |
| `included_minutes_per_period` | ⟨TBD⟩ | ⟨TBD⟩ | contract | unlimited (as today) |
| `overage_allowed` | ⟨TBD⟩ | ⟨TBD⟩ | contract | n/a |
| `max_concurrent_calls` | ⟨TBD⟩ | ⟨TBD⟩ | contract | 1 (today's effective limit) |
| `phone_calls` | ⟨TBD⟩ | yes | yes | as configured today |
| `bulk_calling` | ⟨TBD⟩ | yes | yes | yes |
| `voice_catalogue` | standard | standard + extended | all + custom | standard |
| `llm_choices` | default only | allow-list | allow-list + custom | default |
| `languages` | ⟨TBD⟩ | en, hi | all supported | en, hi |
| `analytics` | basic | advanced | advanced + export | basic |
| `integrations` / tools | none | ⟨TBD⟩ | custom | none |
| `team_members` | ⟨TBD⟩ | ⟨TBD⟩ | contract | 1 |
| `data_retention_days` | ⟨TBD⟩ | ⟨TBD⟩ | contract | current (no deletion) |
| `support` | email | priority | dedicated | — |

- The `legacy` plan exists so that every current user keeps today's behaviour after the migration (`0013` creates it). It is not sold.
- Enterprise entitlements are written per contract into the subscription's `entitlements` snapshot by an admin action.
- A subscription stores a **snapshot** of the entitlements at purchase or renewal. Changing `plans.py` therefore never silently changes what an existing customer has.

## 3. Entitlement enforcement points

| Action | Check | Failure response |
|---|---|---|
| Create agent / publish a disabled agent | `active_agents < max_active_agents` | 409 `limit_reached` with key `max_active_agents` |
| Start a call (web, phone, bulk item) | subscription `status ∈ {trialing, active}`; minutes not exhausted (or overage allowed); live calls for this business `< max_concurrent_calls`; `phone_calls` for phone mode; global worker capacity | 402 `subscription_inactive` / 409 `concurrency_limit` / 403 `feature_not_in_plan` |
| Choose voice, LLM or language | within the plan's catalogue | Validation error at draft validation time |
| Add a tool or integration | `integrations` | Validation error |
| Invite member | `team_members` | 409 |

**Concurrency must be race-free.** "Count live calls, then insert" in two requests at once can exceed the limit. Take `pg_advisory_xact_lock(hash(workspace_id))` in the transaction that creates the call. The same lock is reused by the bulk tick. The global worker capacity (today `MAX_CONCURRENT_CALLS = 1` in `bulk_jobs_service.py`, driven by the 1 GB agent host) is a **platform** limit, separate from any plan.

## 4. Usage metering

- **Billable seconds per call** = `ended_at − started_at`. For phone calls `started_at` is already reset at answer by the `answered` event (`call_service.apply_event`). A per-call minimum or rounding rule is ⟨TBD⟩.
- `usage_records` is written once per call when it closes (`session_closed`, the sweeper's `worker_lost`, or `dial_failed` with 0 seconds). It is idempotent through `UNIQUE(call_id)`.
- AI usage (LLM tokens, TTS characters, STT seconds) is optional detail. The worker currently only logs `llm_metrics`/`tts_metrics` (`worker.py::_on_metrics`). It would add a `usage` payload to the existing `session_closed` event, which needs no new endpoint.
- Period aggregates are computed by a query over `usage_records` with `(workspace_id, period_start)`. A rollup table is added only if that becomes slow.

## 5. Subscription lifecycle

```mermaid
stateDiagram-v2
    [*] --> trialing: sign up (if trials approved)
    [*] --> active: sign up (paid or free plan)
    trialing --> active: payment confirmed
    trialing --> cancelled: trial ends unpaid
    active --> past_due: renewal payment failed
    past_due --> active: payment recovered
    past_due --> cancelled: grace period over
    active --> cancelled: customer cancels (effective at period end)
    cancelled --> active: resubscribe
```

- **Upgrade**: effective immediately; new entitlements are snapshotted now; proration is the billing provider's concern.
- **Downgrade**: effective at the next renewal. If the business exceeds the new limits (e.g. more agents), extra agents are **disabled, not deleted**, and the owner chooses which ones.
- **Cancel**: access continues until `current_period_end`. Data is kept for the retention period ⟨TBD⟩.
- **Monthly or annual**: the `billing_cycle` field; period dates come from the provider (or are computed when there is no provider).
- **Billing history**: from the provider's API, or a `billing_events` table storing verified webhook events (phase 8).

## 6. Billing provider

No provider is added until decision D-8.

| Option | Notes |
|---|---|
| None (manual invoicing, admin sets subscription) | Zero cost and dependencies; enough for the first customers |
| Stripe | Mature subscriptions, proration and tax. Per-transaction fees. Availability and pricing for Indian merchants must be checked |
| Razorpay | Strong in India (UPI, mandates). Per-transaction fees |

All options sit behind `app/billing/provider.py` (an interface: `create_checkout`, `cancel`, `parse_webhook`). Webhooks are verified with the provider's signature and replay-protected by storing event IDs. The current fee schedules must be checked before choosing; this document does not quote them.

## 7. "Help me choose a plan"

### 7.1 Questionnaire (landing page and `/pricing`; no login)

| Field | Input | Validation |
|---|---|---|
| `industry` | select (+ other) | required |
| `business_size` | `1-10`, `11-50`, `51-250`, `250+` employees | required |
| `agents_needed` | integer | 1–⟨TBD max⟩ |
| `calls_per_day` | integer | 0–⟨TBD⟩ |
| `avg_call_minutes` | number (default from industry, e.g. ⟨TBD⟩) | > 0, ≤ 60 |
| `monthly_minutes` | integer, optional (derived if empty) | consistency check against calls × length |
| `peak_concurrent_calls` | integer | ≥ 1, ≤ calls_per_day |
| `operating_hours` | `business_hours` / `extended` / `24x7` | required |
| `languages` | multi-select | subset of the catalogue; unsupported languages → flag |
| `integrations` | multi-select (CRM, calendar, POS, custom API, none) | |
| `customisation` | `standard` / `advanced` / `custom` | |
| `analytics` | `basic` / `advanced` / `export` | |
| `human_handoff` | `none` / `callback` / `live_transfer` | |
| `compliance` | multi-select (health data, payment data, data residency, audit export, none) | |
| `phone_calls` | yes/no | |

### 7.2 Engine (`app/services/plan_recommendation.py`, a pure function)

1. **Normalise and validate**, returning field errors in the same shape as other API validation errors.
2. **Estimate usage**: `est_monthly_minutes = monthly_minutes or calls_per_day × avg_call_minutes × working_days(operating_hours)`, where `working_days` is ⟨TBD⟩ per option. Show the estimate, and the assumptions behind it, to the visitor.
3. **Hard rules first** (any match → ENTERPRISE or "contact us"):
   - `compliance` contains health data, data residency or audit export, **or**
   - `human_handoff = live_transfer`, **or**
   - `integrations` contains a custom API, **or**
   - a requested language is not in the catalogue (then also "contact us"), **or**
   - any number exceeds PRO limits.
4. **Fit test** for BASIC, then PRO: each plan's limits (`max_active_agents`, included minutes × ⟨headroom factor TBD⟩, `max_concurrent_calls`, features) must cover the requirements. The smallest plan that fits wins.
5. **Explain**: a list of `{requirement, plan_value, fits: bool}` rows, built from templates (no LLM), plus the limitations of the recommended plan ("Live transfer is not included", "Usage above X minutes is billed as overage…").
6. **Compare**: the same rows for all three plans, giving the comparison table.
7. **No fit**: `recommendation = "contact_sales"` with the reasons, and the `POST /public/contact-sales` form.

Output shape:

```json
{
  "recommended": "PRO",
  "estimate": {"monthly_minutes": 5400, "assumptions": ["22 working days", "4 min per call"]},
  "fit": {"BASIC": [{"requirement": "agents", "needed": 3, "plan": 1, "fits": false}], "PRO": [...], "ENTERPRISE": [...]},
  "limitations": ["Live transfer to staff is not included in PRO"],
  "rules_version": "2026-12-01"
}
```

- `rules_version` makes every recommendation reproducible. Table-driven tests pin the behaviour.
- The output is **advice only**. Signing up still requires choosing a plan, and entitlements come only from the subscription.
- An optional future step could let an LLM rephrase the deterministic explanation in friendlier words. It would receive the computed result and could not change `recommended`. It is not recommended for v1.

### 7.3 Privacy

The questionnaire is processed statelessly. Only `contact-sales` stores data (`sales_enquiries`), with an explicit consent checkbox and a retention period ⟨TBD⟩. Rate-limit both public endpoints.
