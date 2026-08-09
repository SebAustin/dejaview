# ADR-0006: Genuinely narrow `toolConfig` for the no-memory baseline control

## Context

The hackathon's top judged criterion is "agentic memory design" — does memory actually make
the agent better, not just "does the agent have a memory feature." `chaos/baseline.py`
(`make baseline`, PLAN.md §12) exists to make that claim checkable: run the same incident
through the same loop twice, once with `search_memory` available and once without, and
compare.

The first version of this harness implemented the "without" arm by giving it a fake LLM
client (`NoMemoryLLMClient`) that simply chose never to emit a `search_memory` tool-use block
— while `agent/loop.py` still passed the *full* `agent.tools.TOOL_SPECS` (including
`search_memory`'s schema) into `llm_client.converse()`'s `tools` argument. That's a real
enough control against a deterministic fake client that only introspects its own script, but
it would **not** be a sound control against a real Bedrock model: nothing stops a real model
from calling `search_memory` anyway if the schema is sitting right there in `toolConfig`. The
"no-memory" arm's validity rested entirely on the fake client's self-restraint, not on
anything the system itself enforced — a control that only controls the thing being measured
by coincidence.

## Decision

`agent.loop.run_agent_loop` gained a `tool_names: Collection[str] | None` parameter that
genuinely narrows `agent.tools.TOOL_SPECS` to a subset **before** it's handed to
`converse()` — `None` (the default, and every pre-existing call site's behavior) offers every
tool, full backward compatibility. `chaos/baseline.py`'s no-memory arm passes every tool name
except `search_memory`, so the schema itself is absent from what the model is offered — the
same mechanism that would make this a valid control against a real Anthropic model, not just
a deterministic fake one. As defense in depth, `agent.tools.execute_tool` also rejects a
withheld tool the model calls anyway with an error tool result (`ToolWithheldError` → the
same C1b "return an error, never raise" machinery as any other malformed tool call) — belt
and suspenders in case a future caller narrows `tool_names` without also narrowing
`toolConfig` correctly, or a model ignores its own tool list.

## Consequences

**Positive:**
- The baseline comparison's claim ("memory arm cites a prior incident and a real historical
  fix; no-memory arm cites nothing") is now backed by a structural guarantee, not a fake
  client's behavioral discipline — reviewable in code (`agent/loop.py::_resolve_offered_tools`)
  independent of which `LLMClient` implementation is plugged in.
- `tests/integration/test_agent_loop_robustness.py` proves the withholding end to end with a
  client that *tries* to call `search_memory` despite it being withheld, and asserts an error
  tool result with no vector recall performed — the property is tested, not just asserted.
- The mechanism is generically useful beyond the baseline harness: any future caller that
  wants a bounded, auditable tool surface for a specific run (e.g. a stricter demo mode) gets
  it for free.

**Negative / accepted trade-offs:**
- `_resolve_offered_tools` raises `ValueError` for an unknown tool name in `tool_names` — a
  fail-fast choice at the loop boundary (before any lease is claimed) rather than silently
  ignoring a typo, which is the right default for a parameter primarily exercised by internal
  tooling (the baseline harness), not external API callers.
- This is a narrowing-only mechanism — it cannot *add* capability beyond `TOOL_SPECS`, and it
  doesn't attempt to restrict what a real model reasons about in free text, only which tools
  it can invoke. That's the right scope for "does memory help," which is specifically about
  tool availability, not a general content-filtering mechanism.
