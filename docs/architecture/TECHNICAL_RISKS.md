# Technical risks, open decisions and security considerations

Status: **for review**. Items marked **D-n** need your decision before the phase that depends on them.

## 1. Decisions that need human approval

| ID | Decision | Options | Recommendation | Needed by |
|---|---|---|---|---|
| D-1 | Business entity | (a) extend `workspaces`; (b) new `businesses` table | (a): no data movement, every FK already exists | Phase 1 |
| D-2 | Users per business | (a) one business per user, many users per business (drop `UNIQUE(users.workspace_id)` later); (b) memberships table (users in many businesses) | (a) for now; (b) only if agencies or resellers are a target | Phase 1 / `0016` |
| D-3 | Roles | owner / admin / member / viewer | As listed; no custom roles in v1 | Phase 1 |
| D-4 | Legacy anonymous endpoints (`POST /calls`, `/agent-profiles/*`) | require auth / remove | Require auth now; remove when the builder replaces them | Phase 0 |
| D-5 | `promise_to_pay` in the base summary contract | keep required / move to loan template extension | Move to extension | Phase 2 |
| D-6 | Per-call data | keep a detached profile per call / `calls.call_data` data layer | Data layer | Phase 2 |
| D-7 | Phone numbers | one shared Twilio number for all businesses / a number per business (caller ID shows the business) | Per business for any external customer (trust, regulation, answer rates). Needs cost and approval | Before external tenants place phone calls |
| D-8 | Billing provider | none (manual) / Stripe / Razorpay | Manual until the first paying customers; then choose by market | Phase 8 |
| D-9 | Plan prices and limits | — | Business decision; documents use ⟨TBD⟩ | Phase 6 |
| D-10 | Healthcare go-live | allow / block until a compliance review | **Block real patient data** until vendor agreements, consent and retention are in place (§3) | Before any healthcare tenant |
| D-11 | Shared store for rate limits and locks | Redis on Railway (new service, cost) / Postgres (advisory locks; limiter storage would need custom code) | Postgres advisory locks for jobs now; Redis when scaling to more than one replica | Phase 0 (locks) / Phase 9 (limits) |
| D-12 | URL and tenant selection scheme | keep `/…/:uid` + session business / explicit business in the URL | Keep the current scheme; header-based selection only if D-2(b) | Phase 4 |
| D-13 | Integrations / action tools | none (collect requests only) / generic signed HTTP tool / named integrations (Google Calendar, …) | Collect-only first; a generic signed HTTP tool next | Phase 4+ |
| D-14 | Postgres Row-Level Security | now / later | Later (after app-level isolation tests exist) | Phase 9 |
| D-15 | Cross-call memory | no / per-caller summary in the data layer | No in v1 | — |
| D-16 | Which models and voices tenants may pick | default only / allow-list per plan | Allow-list per plan | Phase 3 |
| D-17 | Repository workflow | Work on `upstream/main` (vishnu97770/Alex) via branches; contributor attribution rules as already agreed | — | Before Phase 1 |

## 2. Technical risks

| # | Risk | Likelihood / impact | Mitigation |
|---|---|---|---|
| R-1 | Bulk tick and sweeper run in every backend replica, so they could **dial a borrower twice** (no locks today) | Medium (as soon as the backend scales) / high | Advisory-lock single runner (Phase 0) |
| R-2 | Migrations are only tested at deploy time (tests use SQLite `create_all`) | Medium / high | Postgres migration CI job (Phase 0) |
| R-3 | Loan-recovery behaviour regresses when the prompt moves to templates | Medium / high | Golden tests, side-by-side test calls, flag-gated rollout |
| R-4 | Contract mismatch between backend and worker (`extra="forbid"`) | Medium / medium | Deploy agent first; contract tests; additive fields only |
| R-5 | LLM time to first token dominates latency (README: 2–9 s, unverified) and longer tenant prompts make it worse | High / high | Measure (Phase 0), prompt budget warning in the validator, model allow-list, caching if supported |
| R-6 | Prompt injection through business config, knowledge or caller speech | High / medium | Platform layers are not in the DB; sanitisers (`clean`, `clean_block`); data fencing; deterministic validator; no tool can act without spoken confirmation |
| R-7 | Single worker capacity (1 call per 1 GB host) shared by all tenants | High once there are several tenants / high | Platform capacity guard + per-plan concurrency; horizontal agent replicas; capacity alerts |
| R-8 | Anonymous endpoints let anyone spend provider credits (F-T1) | Medium / medium | D-4 in Phase 0 |
| R-9 | In-memory rate limiting stops working with more than one replica (F-B2) | Medium / low | D-11 |
| R-10 | One shared caller ID for all tenants | High / medium (spam flags, trust, regulatory) | D-7 |
| R-11 | Multi-agent semantics break the single-agent API used by today's UI | Medium / medium | "Most recent active agent" rule; migrate the UI in the same phase |
| R-12 | Vendor lock-in and pricing changes (Gemini, Deepgram, Cartesia, LiveKit Inference, Twilio) | Medium / medium | Provider factories are already config-driven (ADR-0003); keep the allow-list abstraction |
| R-13 | Model names change often (README warning) | High / low | Allow-list in one place (`voice_catalogue.py`), a startup check of configured models |
| R-14 | Landing page currently claims features that don't exist | Already the case / medium (trust) | Phase 7 rewrite; do not claim compliance, integrations or webhooks until they exist |

## 3. Security and privacy considerations

**Tenant isolation**
- The tenant comes only from the authenticated user (`get_current_business`). No `business_id` from the request body or query is trusted.
- 404 for other tenants' resources; an isolation test for every route; route-inventory guard.

**Authentication and authorization**
- Keep the JWT cookie (httpOnly, `SameSite=Lax`, `Secure` in prod) and the CSRF double-submit.
- Add roles (D-3) checked by `require_role`.
- Consider token revocation (a `token_version` on users) when members can be removed: today a JWT stays valid until expiry (7 days by default).

**LiveKit**
- Room names are random (`call-<16 hex>`) and must stay non-identifying (no tenant names in room names).
- Tokens are room-scoped with short TTLs (`TOKEN_TTL_SECONDS=600`); listener tokens cannot publish.
- One `AGENT_NAME` per environment.

**Internal API**
- A single shared bearer token (agent → backend). Keep `/internal` blocked at nginx. Rotate the token with the runbook. Consider binding requests to the dispatched `call_id` (already the case per route).

**Webhooks**
- None are received today. When billing or integrations add them: verify signatures, use constant-time comparison, store event IDs against replay, and enforce timestamp tolerance.
- Outbound integration calls are signed per business.

**Secrets**
- `.env` stays gitignored; Railway variables in production.
- Per-business integration secrets are encrypted at rest (an application-level key from env) and never returned by the API.
- Never log secrets; the existing `JsonFormatter` redacts keys named token, secret, password and similar.

**Audit**
- Extend `audit_events` to config publish, role changes, subscription changes and data exports; make it append-only at DB level.

**Personal data**
- Phone minimisation (existing); per-business transcript retention; data export and delete per business; `sales_enquiries` consent.

**Healthcare (D-10).** No compliance claim (HIPAA, India's DPDP Act, or other) can be made today. Before handling real patient data:
- written agreements covering health data with every processor in the audio and text path (LiveKit, Deepgram, Google/Gemini, Cartesia, Twilio, Railway);
- data residency confirmation;
- consent and AI-disclosure at call start;
- retention and deletion;
- access logging;
- a legal review for each target jurisdiction.

The healthcare template stays disabled for real data until then.

**Finance and collections**
- The existing prompt already forbids threats and harassment and requires AI disclosure.
- Market-specific collection rules (call windows, contact frequency, do-not-call lists, recording disclosure) are not implemented. They need confirmation per market before they are advertised (the landing page currently claims "consent and call windows", which do not exist).

## 4. Unresolved information

- Production data volumes and latency distribution.
- Railway topology: replicas, memory, region, Redis.
- LiveKit Cloud region and plan limits (concurrent rooms, Inference quotas).
- Target countries and regulatory scope; pricing; billing preference.
- Whether existing users (besides the founders) are production customers whose behaviour must not change at all, or whether they are internal test accounts.
