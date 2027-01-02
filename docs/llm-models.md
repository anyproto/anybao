# LLM models: profiles, backends, and how to add one

The contract is ADR-005 §1; this is the step-by-step. Everything
model-specific lives in `repos/_agent/programs/llm@v1/program.py` as
three pure tables — the loop (`toolcaller@v1`) reads only the resolved
traits through `llm.profile(tier)` and never sees a wire.

| table | keyed by | owns |
|---|---|---|
| `ADAPTERS` | the wire family (`anthropic`, `openai-compat`, `openai-responses`) | message / tool / file / thinking block shapes, stop-reason normalization |
| `BACKENDS` | where the model is served (`anthropic`, `openai`, `openai-responses`, `openrouter`, `gemini`, `deepseek`, `groq`, `together`, `vllm`, `llamacpp`, `ollama`, `anyai`, `generic`) | URL path, credential header + `about` label/help, parameter spelling, cache markers, response/usage field unification |
| `PROFILES` | the model family (`claude`, `gpt-6`, `gpt`, `gemini`, `deepseek-r1`, `deepseek`, `qwen3`, `llama`, `gemma`, `mistral`, `kimi-k3`, `kimi`, `deepseek-v4`, `glm-5-flash`, `glm-5`, `glm`, `mercury`; explicit-only `fenced`, `xml`, `generic`) | `traits` — deviations from `GENERIC_TRAITS` |

A model endpoint picks them. It is a **config**: a named record of the
`llm_configs` dataset, a dict passed to `chat(config=…)`, or the value
of a role row (`agent_config` `llm.tier.<role>`). All three have the
same endpoint fields:

```json
{"provider": "openai-compat", "model": "deepseek/deepseek-r1-0528",
 "base_url": "https://openrouter.ai/api/v1", "api_key_ref": "llm.key.openrouter",
 "backend": "openrouter",        // optional: inferred from a well-known host, else generic
 "profile": "deepseek-r1",       // optional: matched on `model`, else generic
 "traits": {"vision": false},    // optional: this endpoint's trait overrides, merged over the profile
 "options": {"top_p": 0.95}}     // optional: raw request fields, merged last
```

## Configs and roles

The contract is ADR-040.

- **Shipped configs** (`kind: system`) come from
  `runtime/src/llm_catalog.json`. The active device writes them once
  the space is in sync, or at once on an account without a sync plan. **User configs** (`kind: user`) come from
  Settings or from `llm.save_config`.
- A **role** is a job that needs a model: `codegen` (chat, alias
  `default`), `classify`, `vision`, or any name a program defines. Its
  row points at a config and holds a copy of the endpoint:
  `{"config": "<id>", "provider": …, "model": …, …}`. An edit of the
  config reaches the role. The copy answers when the config is gone.
- A role row without `config` is an endpoint of its own.
- `llm.use_config(id)` sets `codegen`, `classify` and `vision` in one
  write. The last two take the `pairs` of the config, or the config
  itself. `llm.use_config(id, role="…")` sets one role.
- A program or a trigger takes its model from `args.llm`: a role, a
  config id or an inline dict. `chat(config=ref, tier="classify")` runs
  on `ref` with the defaults of the role, so without reasoning.

```python
llm = use("llm@v1")
llm.chat(msgs, config=llm.derive("default", model="claude-haiku-5-5"))   # one call, saves nothing
llm.save_config("my-qwen", {"provider": "openai-compat", "model": "qwen3:32b",
                            "base_url": "http://127.0.0.1:11434/v1",
                            "api_key_ref": None}, name="My Qwen")
llm.use_config("my-qwen", role="classify")
```

A trait the tier sets wins over the backend's own grants and
downgrades (ADR-005 §1.1): `"traits": {"pdf_input": "none"}` keeps PDFs
off a backend that would carry them, and a trait the wire cannot honor
(`cache: "markers"` off anthropic/openrouter, `web_search` off
openai-compat) is a `ConfigError`.

`api_key_ref: null` = a keyless local server: no credential on the
request, no credential card in the chat.

**Which Anthropic key.** One **scoped to a single workspace** (Console
→ Settings → API keys → Create key → choose a workspace). A personal /
service-account key created *without* a workspace is identity-linked:
the API wants an `anthropic-workspace-id` header on every request and
answers 400 `anthropic-workspace-id is required when authenticating
with an identity-linked API key` without it. bao does not send that
header — the id would have to live apart from the key and go stale on
every rotation — so it asks for a workspace-scoped key instead: the
credential card's note says so up front, the `LlmError` hint says so
after the fact (it is not a credit/billing error), and the host treats
that 400 as a rejected credential, so the replacement-key card
follows. The genuinely-billing 400 — `Your credit balance is too low
to access the Anthropic API` — gets its own hint (Console → Plans &
Billing; a Claude subscription does not fund API use) and no card: the
key is fine.

## Where a trick goes

- Depends on the **URL** you call → a backend hook (`finish` for the
  request, `normalize` for the response).
- Depends on the **model** wherever it is served → a profile trait.
- Depends on **both** → the profile states the intent as a trait
  (`thinking: "off"`), the backend spells it (`reasoning_effort`,
  `reasoning.enabled`, `chat_template_kwargs.enable_thinking`, …).
- Needs **new code** (a text format to lift, a new prompt placement) →
  one new trait in `TRAITS` + its implementation in the one hook that
  owns it (`_prepare`, `_lift`, or a backend). A trait no hook reads
  is caught by `test_every_profile_declares_only_known_traits`.

The traits vocabulary (`TRAITS`): `system_role`, `tool_mode`,
`reasoning`, `thinking`, `cache`, `context_window`, `max_output`,
`sampling`, `prompt_style`, `instructions_at`, `malformed_retries`,
`vision`, `signed_tool_calls`, `pdf_input`, `web_search` —
values and defaults in the source, meaning in ADR-005 §1.3.

## Adding a model (or a backend)

1. **Entry.** `PROFILES["<name>"] = {"match": r"<model regex>",
   "traits": {…}}` — only the deviations. For a new host:
   `BACKENDS["<name>"] = {"path", "credential", "finish"?, "normalize"?}`
   and, if it is a well-known host, a `_HOST_BACKENDS` row.
2. **Unit.** The pure transforms, in `tests/test_llm_module.py`
   (parametrize `test_profile_matches_on_model_name`; a `finish` /
   `normalize` test per backend hook).
3. **Wire pin.** One recorded real reply per backend
   (`tests/fixtures/llm_<backend>.json`, `docs/llm-fixtures.md`).
4. **Parity.** Add the target to `TARGETS` in
   `tests/test_llm_parity.py` and record its golden trace:

   ```
   export ANYBAO_SECRET_LLM_KEY_OPENROUTER=<key>      # ANYBAO_SECRET_<ref, upper, dots→_>
   ANYBAO_LLM_PARITY=record uv run pytest tests/test_llm_parity.py -k <target> -s
   ```

   The conversation: a `run_cell` tool loop with canned results, an
   image part, a `length` stop, and a cache read on the second call
   for `cache: "markers"` entries. It writes
   `tests/fixtures/parity/<target>.json` (requests + responses, no key
   material — the credential is a ref + header). From then on the
   default `uv run pytest tests/test_llm_parity.py` replays it
   offline and fails on any request drift. **Supported = the golden
   trace is in the tree.**
5. **Price.** A row in `repos/_agent/programs/prices@v1.py`: backend,
   exact model id, USD per million tokens, the source and the date you
   checked it (ADR-006 §8). None for OpenRouter, which sends the cost.
6. **Catalog.** To offer the model in Settings, add a record to
   `runtime/src/llm_catalog.json` and raise its `version`. The fields
   are in ADR-040 §1. A change of a shipped record also raises `version`.
7. **Loop check.** Point a rig's role at the model
   (`llm.save_config` and `llm.use_config` from a cell, or the toml
   `[config]` table), deploy, text bao, read the trace
   (`docs/testing-agent-changes.md`).

## Supported entries

| target | profile | backend | parity recorded | notes |
|---|---|---|---|---|
| `anthropic-claude` | claude | anthropic | 2026-09-01 | markers: 5214 tokens written on call 1, read on call 2 |
| `anthropic-openai-compat` | claude | generic | 2026-08-31 | Anthropic's `/v1/chat/completions`: no cache reporting → effective `cache: auto` |
| `gemini-openai-compat` | gemini | gemini | 2026-09-01 | `thought_signature` rides the tool call's `provider_state` — required by Gemini 3.x; **PDF ok** as a data URI under `image_url` (the `file` part is a 400 on this layer) |
| `openai-terra` (`gpt-5.6-terra`) | gpt | openai | 2026-09-01 | direct OpenAI: tools on chat/completions need tier `options {"reasoning_effort": "none"}` (with reasoning: `openai-responses`, below); PDF ok as a native `file` part |
| `openrouter-claude` (`anthropic/claude-sonnet-5`) | claude | openrouter | 2026-09-01 | markers through OpenRouter: `cache_write_tokens` 5214 → `cached_tokens` 5214; `reasoning_details` (signed) resent |
| `openrouter-kimi-k3` (`moonshotai/kimi-k3`) | kimi-k3 | openrouter | 2026-09-01 | vision ok; implicit cache 3712 on call 2; may return the final answer under `reasoning` with `content` empty (+ leaked `<|close|>` trailer) — lifted to text; loop-verified on the :7005 rig (tool ids `run_cell:N`) |
| `openrouter-glm-5.3` (`z-ai/glm-5.3`) | glm-5 | openrouter | 2026-09-01 | **text-only** (`vision: false`, as is the rest of `glm-5`; the 5.x flash line and `glm-flash-latest` take images — profile `glm-5-flash`, unverified by a golden trace; `glm-5v-*` falls to `glm`); implicit cache 3706; **PDF ok** via OpenRouter's parser (`cloudflare-ai`) |
| `openrouter-deepseek-v4` (`deepseek/deepseek-v4-pro-0813`) | deepseek-v4 | openrouter | 2026-09-01 | **text-only** (`vision: false`; `deepseek-v4-flash-vision-*` sees); implicit cache 3840; **PDF ok** via OpenRouter's parser |

**PDF** (ADR-020 §3, recorded 2026-09-01): every entry on the
`anthropic`, `openai`, `openrouter` and `gemini` backends reads the
parity PDF (`pdf_input` is the backend's carriage) — Anthropic as a
`document`, OpenAI as a native `file` part, OpenRouter as a `file`
part parsed server-side with the free `cloudflare-ai` engine pinned by
llm@v1 (the host default is paid OCR; a tier's `options.plugins`
overrides), Gemini as a PDF data URI under `image_url`.
`anthropic-openai-compat` (generic backend) refuses before any call.

All reasoning models on OpenRouter answer with `reasoning` +
`reasoning_details`; the `reasoning: "roundtrip"` trait resends the
details on the tool-result turn and every backend above accepted them.

**OpenAI models with reasoning and tools** run on the Responses API
(ADR-005 §1.9). The row names the wire; the backend follows from it:

```json
{"provider": "openai-responses", "model": "gpt-6-sol",
 "base_url": "https://api.openai.com/v1", "api_key_ref": "llm.key.openai"}
```

Its `options` are Responses fields (`{"reasoning": {"effort": "low"}}`,
not `reasoning_effort`). It needs an `anyrt` that classifies
`/v1/responses` as a model call. No model is verified on it yet: each
one needs its golden trace (targets `openai-responses-*`) before an app
offers it.

**The any-ui local AI proxy** (PRO-1365) serves a user's own Codex /
Claude Code login as an OpenAI-compatible endpoint on loopback. A tier
points at it through the `anyai` backend (plain JSON, a 590 s total
under the proxy's own deadline — ADR-005 §1.2), the proxy's bearer
token as the key:

```json
{"provider": "openai-compat", "backend": "anyai", "model": "codex/gpt-5.5",
 "base_url": "http://127.0.0.1:<port>/v1", "api_key_ref": "llm.key.anyai"}
```

Model ids are namespaced by the CLI (`codex/…`, `claude/…`) and resolve
to the model family's profile like any other id (`claude/…` →
`claude`, `codex/gpt-…` → `gpt`). The proxy carries images and native
tools on the openai wire; text files go as titled text parts (ADR-020
§3). The same endpoint serves `webSearch@v1` (ADR-008 §3), with an
explicit per-query `timeout` — the proxy runs one CLI generation at a
time, and a CLI that searches often takes tens of seconds before it
answers, past the 120 s default once it queues behind another call:

```json
{"provider": "openai-compat", "backend": "anyai", "model": "codex/gpt-5.5",
 "base_url": "http://127.0.0.1:<port>/v1", "api_key_ref": "llm.key.anyai",
 "timeout": 300}
```

With `"traits": {"web_search":
true}` on the tier, the agent's own calls (the ones with tools, except a text-only
wrap-up retry) carry `web_search_options`
and the CLI searches the web natively inside its turn (only an
`openai-compat` tier can carry it; elsewhere it is a `ConfigError`).

Declared, not yet verified (no golden trace; needs a key / a host):
`openrouter-deepseek-r1` (no system role, reasoning round-trip),
`openrouter-qwen3`, `openrouter-gpt` (`max_completion_tokens`,
`reasoning_effort`), `openrouter-gemma-fenced` (```cell tool
carriage), `ollama-qwen3` (keyless local). Their profile traits are
model-card reads until the parity run says otherwise.
