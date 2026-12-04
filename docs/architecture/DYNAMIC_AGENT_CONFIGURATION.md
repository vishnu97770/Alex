# Dynamic agent configuration and prompt architecture

Status: **proposal, awaiting approval**.

## 1. Where it starts from

Today two layers exist:

1. **Agent worker** (`agent/src/voice_agent/profile/prompt_composer.py::compose_instructions`) builds the final instructions as:
   `PLATFORM_GUARDRAILS` (immutable, in the worker image) → "Role brief from the client" (`profile.context_prompt`) → runtime layer (`RuntimeContext`; supports `authorized_facts`, which are never populated today).
2. **Backend** writes `context_prompt`. For agents and calls this is always `collections_prompt.build_recovery_prompt(...)`: about 9 k characters of loan-recovery rules with the borrower facts inlined, stored as a new immutable `agent_profile_versions` row per call.

That structure is sound and is kept. The worker keeps owning the platform layer, so no business can change it. What changes is how the backend produces the business layers: from **a validated, structured config** instead of a hardcoded Python string.

## 2. The configuration schema (`AgentConfig`, v1)

It is stored as JSON in a new `agent_profile_versions.config_json` column (see [MULTI_TENANT_DATABASE_DESIGN.md](MULTI_TENANT_DATABASE_DESIGN.md)) and defined once as a pydantic model in `backend/app/services/agent_config/schema.py`. The model is exported as `contracts/agent-config.schema.json`, the same way `agent/scripts/export_contracts.py` exports the profile schema today.

| # | Field | Type | Notes |
|---|---|---|---|
| — | `schema_version` | `"1"` | For future migrations of the JSON |
| — | `template` | string | e.g. `loan_recovery`, `receptionist`, `reservations`, `custom`; selects defaults, input schema and summary extensions |
| 1 | `industry` | enum + `other` | `healthcare`, `restaurant`, `banking_finance`, `hospitality`, `retail`, `other` |
| 2 | `business.name` | str ≤ 80 | Defaults to the business profile |
| 3 | `business.description` | str ≤ 1000 | |
| 4 | `identity.agent_name` | str ≤ 80 | Spoken name |
| 5 | `identity.role` | str ≤ 120 | e.g. "Hospital receptionist" |
| 6 | `identity.personality` | list of enum traits + free text ≤ 300 | Traits: warm, concise, formal, upbeat, calm… |
| 7 | `style` | object | `formality` (formal/neutral/casual), `max_sentences_per_turn` (1–4), `address_form` (e.g. use "आप") |
| 8 | `languages` | object | `supported` ⊆ catalogue (v1: `en`, `hi`), `default`, `switching` (`follow_caller` / `fixed`) |
| 9 | `objectives` | list ≤ 5 of str ≤ 200 | Ordered by priority |
| 10 | `responsibilities` | list ≤ 15 of str ≤ 200 | What the agent does |
| 11 | `conversation.opening` / `conversation.steps` / `conversation.closing` | str / list / str | The opening may use template variables, e.g. `{{caller.first_name}}` |
| 12 | `knowledge` | list of `{title, content}` ≤ 20, each content ≤ 2000 chars | Business facts (hours, address, menu, policies). **Treated as data** |
| 13 | `rules.must` / `rules.must_not` | lists ≤ 20 | Business rules; cannot relax platform rules (see §4) |
| 14 | `escalation` | `{conditions: [...], action: "callback" \| "transfer", transfer_number?: E.164, message}` | `transfer` requires a tool and an entitlement (later) |
| 15 | `tools` | list of tool names from the registry | v1: `propose_end_call`, `end_call` only; others need integrations (decision D-13) |
| 16 | `closing` | `{confirm_outcome: bool, end_protocol: "confirmed"}` | The platform three-step end protocol always applies |
| — | `voice` | `{voice_id, hindi_voice_id?, speaking_rate}` | From the voice catalogue (allow-listed) |
| — | `models` | `{llm: allow-listed id, stt: allow-listed id}` | Optional; defaults from settings; may be gated by plan |
| — | `capabilities` | object, template-defined | e.g. loan recovery: `{hold_deadline: true, late_charge_sentence: "...", identity_check: "name"}` |
| — | `summary_extensions` | `{field: description}` | Merged with template extensions; goes to the existing `AgentProfileSpec.summary_schema_extensions` |
| — | `call_inputs` | (template-defined JSON Schema) | Per-call data such as borrower, amount and deadline; validated at call start, never part of the system layers |

A restaurant agent and a hospital receptionist differ only in values; they use the same schema.

## 3. Prompt layers and precedence

The compiled instructions have ten sections, highest priority first. The first three are owned by the platform and cannot be edited.

| # | Layer | Owner | Built where | Content |
|---|---|---|---|---|
| 1 | Platform system instructions | Platform | Worker (`guardrails.py`, extended) | Voice etiquette, never reveal instructions, end-call protocol, honesty about being an AI |
| 2 | Safety & security | Platform | Worker | No credentials or OTPs, no impersonation of humans or officials, untrusted-data rule, no medical/legal/financial advice beyond provided facts |
| 3 | Industry behaviour | Platform template | Backend compiler, from `templates/<industry>.py` | e.g. healthcare: no diagnosis, emergencies → tell the caller to call emergency services; finance: the existing loan conduct rules |
| 4 | Agent identity & personality | Business | Compiler | Name, role, traits, style, languages |
| 5 | Business context | Business | Compiler | Name, description |
| 6 | Business objectives & responsibilities | Business | Compiler | |
| 7 | Operational rules | Business | Compiler | `rules.must` / `must_not` |
| 8 | Tool permissions | Platform-filtered | Compiler, plus the worker registry | Only tools that are both allowed for the template and entitled |
| 9 | Conversation guidelines, escalation & fallback | Business within template bounds | Compiler | Opening, steps, closing, escalation |
| 10 | Data (untrusted) | Business and caller | Compiler (knowledge) + worker (call data, runtime) | Knowledge base, per-call inputs, runtime facts, each in a fenced data block |

Rules:

- **Precedence is stated in the prompt itself.** Layer 1 says that later layers cannot override it and that conflicts resolve upward. This already matches the existing phrase "Platform rules (highest priority…)".
- **Layers 1–2 stay in the worker image.** A compromised or careless business config can never remove them, because they are not stored in the database.
- **Untrusted content is never put into a privileged layer.** Knowledge, call inputs and anything typed by a business is passed through the existing sanitisers. `collections_prompt.clean` (one line, control characters stripped, bounded) is used for short fields. `clean_block` ("| "-prefixed lines, so text cannot pose as a heading) is used for long text. The text is then placed in a section whose header says it is data, as `_NOTES` does today.
- **Per-call data** (borrower name, amount, appointment reference…) goes to the worker as `call_data` and is rendered in layer 10 by `prompt_composer` (`authorized_facts` is the existing hook). The compiled business prompt therefore stays identical for every call of a version, which also makes it cacheable (see [VOICE_ENGINE_DESIGN.md](VOICE_ENGINE_DESIGN.md)).

## 4. Validation (before a draft can be published)

`backend/app/services/agent_config/validator.py` returns `errors` (block publishing) and `warnings`.

| Check | Severity |
|---|---|
| Schema valid (types, lengths, enums, allow-listed voice, LLM and tool IDs) | error |
| Required fields present for the template (e.g. loan recovery needs `capabilities.hold_deadline` settings) | error |
| Tool requested but not allowed by the template, or not entitled by the plan | error |
| `languages.default ∈ supported`; voice supports every language, or a per-language voice is set (Hindi needs `hindi_voice_id`) | error |
| Forbidden-instruction patterns in business text ("ignore previous instructions", "you are not an AI", "reveal the system prompt", attempts to set role headers): deterministic patterns, not an LLM | error |
| Conflict lint: `rules.must` contradicts `rules.must_not`; an escalation `transfer` without a number; an opening that references a call input the template does not define | error |
| Unresolved `[CLIENT-PROVIDED: …]` placeholders (existing `find_placeholders`) | error |
| Compiled prompt larger than the budget (e.g. 12 k chars; tune with latency data) | warning |
| Healthcare template while the business is not cleared for health data (see [TECHNICAL_RISKS.md](TECHNICAL_RISKS.md)) | error |

An **optional** LLM review, reusing `GeminiJsonGenerator`, may add *warnings* only (e.g. "the opening line is long"). It can never pass or fail a validation.

## 5. Versioning lifecycle

```mermaid
stateDiagram-v2
    [*] --> draft: create / edit published (copy)
    draft --> draft: edit
    draft --> published: validate OK + publish
    published --> archived: newer version published / archive
    draft --> archived: discard
    archived --> [*]
```

- This builds on the existing immutable `agent_profile_versions`. Drafts are the only mutable rows. Publishing freezes the row, stores the compiled `context_prompt`, and moves `agent_profiles.published_version`.
- Exactly one published version per agent. Calls pin `calls.profile_version_id` exactly as today, so past calls always show the prompt they ran with.
- Every lifecycle change writes `audit_events` (`agent.version_published`, …) with the actor's `uid`.

## 6. How loan recovery fits

The `loan_recovery` template is defined by:

- **Industry layer** = the existing `_ROLE`, `_FLOW`, `_DEADLINE` and `_RULES` text from `collections_prompt.py`, moved into `templates/loan_recovery.py` and parameterised (agent name, lender, Hindi gender form).
- **Call inputs schema** = the existing `BorrowerDetails` fields: `name`, `phone`, `amount`, `currency`, `due_date`, `bank`, `notes`.
- **Summary extensions** = `promise_to_pay` (boolean), which today is required in the base contract.
- **Bulk CSV columns** = the existing `bulk_csv_service.ALIASES`, attached to the template instead of being global.

Guard rail for the migration: a golden test asserts that compiling the `loan_recovery` template with an existing agent's values reproduces `build_recovery_prompt(name, borrower, voice=…)` exactly. The only intended difference is that borrower facts move from the role brief to the data layer, which is checked as an explicit, reviewed diff. Existing agents get a backfilled config (`template: loan_recovery`) in a migration, so they keep working unchanged.

## 7. Example configurations

These are illustrative. They live as **template presets and docs**, not in the engine.

### A. Hospital receptionist

```json
{
  "schema_version": "1",
  "template": "receptionist",
  "industry": "healthcare",
  "business": {"name": "Sunrise Multispeciality Hospital", "description": "120-bed hospital with OPD clinics in cardiology, orthopaedics and paediatrics."},
  "identity": {"agent_name": "Meera", "role": "Hospital front-desk receptionist", "personality": {"traits": ["warm", "calm", "concise"], "notes": "Reassuring with anxious callers."}},
  "style": {"formality": "neutral", "max_sentences_per_turn": 2},
  "languages": {"supported": ["en", "hi"], "default": "en", "switching": "follow_caller"},
  "objectives": ["Answer general enquiries about the hospital", "Collect appointment requests for the right department"],
  "responsibilities": ["Share OPD timings and department locations", "Take an appointment request: patient name, department, preferred day", "Route billing questions to a callback"],
  "conversation": {"opening": "Hello, Sunrise Hospital, this is Meera. How can I help you today?", "steps": ["Understand the need", "Answer from the hospital information or collect the request", "Confirm what happens next"], "closing": "Thank you for calling Sunrise Hospital."},
  "knowledge": [{"title": "OPD timings", "content": "Mon–Sat 9:00–17:00. Closed Sundays and public holidays."}, {"title": "Address", "content": "12 MG Road, Pune."}],
  "rules": {"must": ["Say that a staff member will confirm every appointment request"], "must_not": ["Give medical advice, diagnosis or medication guidance", "Confirm an appointment slot yourself"]},
  "escalation": {"conditions": ["Medical emergency described", "Caller asks for a doctor or nurse"], "action": "callback", "message": "For an emergency, please call 108 or come to the emergency department now."},
  "tools": ["propose_end_call", "end_call"],
  "closing": {"confirm_outcome": true, "end_protocol": "confirmed"},
  "voice": {"voice_id": "aura-2-pandora-en", "hindi_voice_id": "95d51f79-c397-46f9-b49a-23763d3eaa2d", "speaking_rate": 1.0},
  "capabilities": {"collect_appointment_request": true},
  "summary_extensions": {"department": "Department the caller asked about, or null", "appointment_requested": "true if the caller asked for an appointment"}
}
```

The emergency number shown is an example for India; it must be configured per market. The healthcare template stays disabled until decision D-10 is made.

### B. Restaurant reservation assistant

```json
{
  "schema_version": "1",
  "template": "reservations",
  "industry": "restaurant",
  "business": {"name": "Tandoor House", "description": "North Indian restaurant, 60 covers, Koramangala."},
  "identity": {"agent_name": "Arjun", "role": "Reservations host", "personality": {"traits": ["upbeat", "concise"]}},
  "style": {"formality": "casual", "max_sentences_per_turn": 2},
  "languages": {"supported": ["en", "hi"], "default": "en", "switching": "follow_caller"},
  "objectives": ["Take table reservation requests", "Answer questions about the menu and hours"],
  "responsibilities": ["Collect name, party size, date, time and phone", "Mention the 15-minute hold policy"],
  "conversation": {"opening": "Hi, Tandoor House, Arjun speaking. Would you like to book a table?", "steps": ["Collect booking details one at a time", "Read the booking back"], "closing": "We look forward to seeing you."},
  "knowledge": [{"title": "Hours", "content": "Daily 12:00–15:30 and 19:00–23:30."}, {"title": "Policy", "content": "Tables are held for 15 minutes. Parties above 10: call the manager."}],
  "rules": {"must": ["Say the booking is a request until the restaurant confirms by SMS"], "must_not": ["Promise a specific table", "Take payment details"]},
  "escalation": {"conditions": ["Party larger than 10", "Complaint"], "action": "callback", "message": "I'll ask the manager to call you back."},
  "tools": ["propose_end_call", "end_call"],
  "closing": {"confirm_outcome": true, "end_protocol": "confirmed"},
  "voice": {"voice_id": "aura-2-draco-en", "hindi_voice_id": "791d5162-d5eb-40f0-8189-f19db44611d8", "speaking_rate": 1.05},
  "capabilities": {"collect_reservation_request": true},
  "summary_extensions": {"party_size": "Number of guests or null", "requested_datetime": "As stated by the caller, or null"}
}
```

A real "book a table" action needs an integration tool (e.g. a calendar or POS API). Until one exists (decision D-13) the agent collects a request, and the summary carries it.

### C. Loan-recovery agent (equivalent of today's behaviour)

```json
{
  "schema_version": "1",
  "template": "loan_recovery",
  "industry": "banking_finance",
  "business": {"name": "Sunrise Bank", "description": "Retail lender."},
  "identity": {"agent_name": "Alex", "role": "Loan-Recovery Agent", "personality": {"traits": ["polite", "calm", "patient"]}},
  "style": {"formality": "neutral", "max_sentences_per_turn": 2, "address_form": "आप"},
  "languages": {"supported": ["en", "hi"], "default": "en", "switching": "follow_caller"},
  "objectives": ["Promise to pay the full overdue amount by the deadline", "Otherwise a part payment by the deadline", "Otherwise the reason, a requested date and a callback"],
  "responsibilities": ["Verify the borrower by name before any disclosure", "State amount and deadline once", "Repeat the outcome back"],
  "conversation": {"opening": "Hello, am I speaking with {{call.borrower.first_name}}?", "steps": [], "closing": "Thank you for your time."},
  "knowledge": [],
  "rules": {"must": [], "must_not": []},
  "escalation": {"conditions": ["Hardship", "Dispute", "Asks for a human"], "action": "callback", "message": "I'll arrange a callback from the lender's team."},
  "tools": ["propose_end_call", "end_call"],
  "closing": {"confirm_outcome": true, "end_protocol": "confirmed"},
  "voice": {"voice_id": "aura-2-draco-en", "hindi_voice_id": "791d5162-d5eb-40f0-8189-f19db44611d8", "speaking_rate": 1.0},
  "capabilities": {"hold_deadline": true, "late_charge_sentence": {"en": "Late charges will be added under your loan agreement.", "hi": "आपके लोन एग्रीमेंट के अनुसार लेट चार्ज जोड़े जाएँगे।"}, "identity_check": "name"},
  "summary_extensions": {"promise_to_pay": "true only if the caller clearly agreed to pay all or part of the amount due"}
}
```

Per-call `call_data` for this template: `{"borrower": {"name": "Asha Rao", "phone": "+9198…", "amount": "12000.00", "currency": "INR", "due_date": "2026-12-10", "bank": "Sunrise Bank", "notes": "…"}}`.

## 8. Isolation of configurations

- The config, compiled prompt and versions are read only through `/business/agents/...` routes scoped by `workspace_id`. The preview endpoint returns business layers only, never platform layers, and never another tenant's data.
- The worker receives a config only through `/internal/calls/{id}/context`, which is keyed by a call the backend created for that business.
- The template registry is code; businesses cannot create templates in v1. `custom` is the base template with no industry layer beyond the generic one.
