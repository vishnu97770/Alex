# Shared voice engine design

Status: **proposal, awaiting approval**. The LiveKit Agents worker in `agent/` stays the engine. It is already mostly industry-independent; the loan-specific behaviour lives in the backend's prompt and contract, not in the worker.

## 1. What stays exactly as it is

| Part | File | Why keep it |
|---|---|---|
| One shared worker pool (`AGENT_NAME`), dispatch with `{call_id, correlation_id}` only | `worker.py::worker_options`, `backend/.../livekit_service.py` | The tenant is resolved by the backend from `call_id`; no tenant data travels through LiveKit metadata |
| Context fetch in parallel with room connect; TTS prewarm | `worker.py::open_call` | Already optimised for time-to-greeting |
| Pipeline session: Silero VAD → Deepgram STT → Gemini → Deepgram/Cartesia TTS, semantic turn detector, preemptive generation | `session_factory.py`, `providers/*` | Working, measured per turn |
| Platform guardrails as the first instruction layer | `profile/guardrails.py`, `profile/prompt_composer.py` | Cannot be overridden by tenants |
| Confirmed hang-up tools; fail-closed tool registry | `tools/registry.py` | Safety |
| Phone dialling and SIP status mapping | `telephony.py` | Generic |
| Transcript recorder with per-turn metrics; shutdown summary with backend fallback | `lifecycle/*` | Reliable lifecycle |
| Reconnect tolerance, idle-process tuning for 1 GB hosts | `worker.py` | Operational lessons already learned |

## 2. Runtime configuration: what moves from env to the profile

The worker reads everything about an agent from `GET /internal/calls/{id}/context` (`profile` = `AgentProfileSpec`). The following fields are added to `AgentProfileSpec`. They are all optional with today's defaults, so an old backend and a new worker stay compatible.

| Need | Today | Target field | Worker change |
|---|---|---|---|
| Voice | `voice_behavior.voice_id` (per agent) | unchanged | none |
| Per-language voices | `voice_behavior.hindi_voice_id` | `voice_behavior.voices_by_language: {lang: {provider, voice_id}}` (keep `hindi_voice_id` as an alias) | `BilingualAgent.tts_node` picks the TTS by detected script/language from the map instead of the hard `is_hindi` branch |
| Languages | env `STT_LANGUAGE=multi`, `STT_LANGUAGE_HINTS=en,hi` | `language.supported`, `language.default`, `language.stt_mode` (`multi` \| fixed code) | `build_stt(settings, language)`; hints come from `supported` |
| LLM | env `AGENT_LLM_MODEL` (+ fallbacks) | `models.llm` (allow-listed by the backend), optional `models.llm_fallbacks` | `build_llm(settings, model)` |
| STT model | env `STT_MODEL` | `models.stt` (allow-listed) | `build_stt` |
| Turn timing | `voice_behavior.latency_profile` (**always "aggressive"** from `profile_builder.py`, so env `LATENCY_PROFILE` is ignored) | Same field, but set from config or plan instead of hardcoded | none (fix is in the backend) |
| Interruptions | `voice_behavior.interruption` | unchanged; exposed in the builder's advanced settings | none |
| Fallback lines | English-only defaults in `VoiceBehavior.fallback_lines` | per-language fallback lines | choose by the last detected language |
| Tools | `allowed_tools` (`["end_call"]` from `profile_builder`) | from config (validated against the template and the plan) | registry gains tools only when integrations exist |
| Summary fields | `summary_schema_extensions` (supported, unused) | template and config extensions (e.g. `promise_to_pay`) | none: `summarizer.summarize` already appends them |
| Per-call data | inlined in `context_prompt` | `call_data` in the context response (fenced data) | `RuntimeContext.authorized_facts` / a new data block in `compose_instructions` |

**Contract rollout.** `AgentProfileSpec` uses `extra="forbid"`, so a new backend must not send new fields to an old worker. Deploy order is **agent first, then backend** (the same rule as `docs/phone-calls.md`). Regenerate `contracts/agent-profile.schema.json` and keep `backend/tests/unit/test_profile_contract.py` green.

**Backend side.** `profile_builder.build_generic_profile` becomes the single translator from a published config version to `AgentProfileSpec`. It replaces the hardcoded `latency_profile`/`allowed_tools`.

## 3. Language handling

- Today: English and Hindi. The reply language follows the caller (prompt rule). Hindi is detected by Devanagari script in the first ~12 letters (`bilingual.peek_language`) and spoken by a Cartesia voice.
- Generalisation: map Unicode script → language candidates → voice from `voices_by_language`. Scripts shared by several languages (Devanagari: hi, mr, ne) need the language set from config to disambiguate. Adding a language is configuration plus a catalogue entry, provided STT, LLM and a TTS voice support it. **Each new language needs listening tests**; the README's history shows STT mis-hearing short Hindi words without language hints.
- Not every agent needs both languages: `supported=["en"]` should disable the Hindi TTS (no prewarm) and the Hindi prompt rules (compiled away). This shortens the prompt.

## 4. Conversation memory

- **Within a call**: the LiveKit `AgentSession` chat context (unchanged).
- **Across calls** (e.g. "you called last week"): not implemented today. It could be added as a data-layer block built by the backend from the business's own previous summaries for the same caller identity. That needs caller-identity rules, consent and retention (decision D-15). It is not in the first phases.

## 5. Tools

- Keep `tools/registry.py` (unknown names fail closed). Tools are enabled per agent only if the template allows them **and** the plan entitles them.
- A future generic integration tool (`http_action`) would: call a business-configured HTTPS endpoint with a per-business signing secret; never send transcript text unless configured; time out quickly; obey the existing guardrail "never take a consequential action without explicit spoken confirmation". This is what real booking (reservations, appointments) needs (decision D-13).

## 6. Scaling and isolation in the engine

- One worker process per call. On the 1 GB host the bulk queue enforces one call at a time (`MAX_CONCURRENT_CALLS = 1`). Multi-tenant capacity = number of agent replicas × calls per replica. LiveKit distributes jobs across workers that register with the same `agent_name`.
- Per-business fairness is enforced in the **backend** (entitlement concurrency, §3 of [SUBSCRIPTION_AND_RECOMMENDATION.md](SUBSCRIPTION_AND_RECOMMENDATION.md)) before dispatch, plus a platform-wide capacity guard so one tenant's bulk run cannot starve others.
- Separate `AGENT_NAME` per environment (prod, staging, each developer), as the README already advises.

## 7. Latency: measure first

### 7.1 Metric mapping

| Required metric | Source today | Status |
|---|---|---|
| End-of-turn delay | `call_turns.metrics_json.end_of_turn_delay` (user turns) | stored |
| STT latency | `metrics_json.transcription_delay` | stored (a proxy: time from end of speech to final transcript) |
| LLM time to first token | `metrics_json.llm_node_ttft` (agent turns); `llm_metrics.ttft` in logs | stored |
| TTS time to first audio | `metrics_json.tts_node_ttfb` | stored |
| End-to-end response latency | `metrics_json.e2e_latency` (Dashboard shows today's average) | stored |
| Interruption response time | — | **missing**. Add: when an agent turn is interrupted (`interrupted: true` is already recorded), store the time between the user starting to speak and the agent's audio stopping. Which livekit-agents 1.8 events and timestamps provide this must be verified against the installed version (ADR-0002 rule) |
| Call failure rate | `calls.end_reason` (`dial_failed`, `busy`, `no_answer`, `provider_failure`, `worker_lost`, …), `summary_status=FAILED` | derivable by query; **no report exists** |

### 7.2 Baseline (Phase 0 deliverable, read-only)

Add a script `backend/app/scripts/latency_report.py` that queries `call_turns` and `calls` for a date range and prints p50/p90/p99 per metric, split by direction (web/phone), language (Devanagari vs. Latin text) and model. It should also report the failure-rate breakdown. It must be run against production data **with your approval** (read-only DB credentials).

The README's figures (STT ≈ 0.4 s, TTS 0.15–0.3 s, Gemini first word 2–9 s) are **unverified** until this report exists. Nothing below claims an improvement.

### 7.3 Candidate optimisations, in order of expected value (each validated with the report before and after)

1. **Smaller, stable system prompt.** Measured in this audit: about 11 k characters per request (loan prompt 8.9 k + guardrails 2.0 k). Moving per-call data into a data block, compiling out unused language rules, and removing duplication between the guardrails and template (brevity rules and the end-call protocol appear in both) reduces input tokens. Whether that lowers Gemini TTFT must be measured.
2. **Prompt/context caching** for the stable prefix, if supported by the Gemini model and the `livekit-plugins-google` version in use (to be verified).
3. **Model choice per agent** from an allow-list, with TTFT shown per model from the report.
4. **Region co-location** of the agent worker with LiveKit Cloud's region and the model endpoints. The current Railway region and LiveKit region are unknown from the repo.
5. **Endpointing per agent** (the `latency_profile` fix above): aggressive endpointing lowers delay but raises false turn-ends; tune with the `interrupted` rate.
6. Keep `preemptive_generation` on (already enabled by `LATENCY_PROFILES`), and keep the TTS prewarm and the Hindi TTS prewarm in `on_enter`.

Target: the README's own < 800 ms end-to-end goal. It is not met today by the README's own account (LLM 2–9 s), so treat it as a goal, not a commitment.
