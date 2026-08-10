"""Shared logic for picking which recalled memory to ground a remediation on.

Both `agent.fake_client.RuleBasedLLMClient` (the deterministic autopilot behind
`make demo-local`'s live local server) and `chaos.baseline.MemoryAutopilotLLMClient` (the
memory-enabled arm of `make baseline`'s comparison harness) face the same decision once
`search_memory` returns matches: the single highest-similarity match (`primary`) is very
often an EPISODIC memory — a record of what an incident *looked like* — rather than a
PROCEDURAL one — a record of what actually *fixed* it. `chaos/seed.py` seeds both an
episodic and a procedural sibling per historical incident, and a chaos-fired incident
routinely comes back a near-exact symptom-text twin of its own seeded episodic anchor
(similarity ~1.00), so `primary` is frequently the episodic memory even when a real fix is
sitting right next to it in the same `search_memory` result window.

Grounding a "propose_remediation" call on the episodic match's `content` produces a
"remediation" that just restates the symptom (e.g. "Apply the same fix as before: <heap
usage climbing, OOM-killed and restarted twice...>") — not a fix at all. `best_procedural_fix`
is the one place both clients ask "is there an actual recorded fix to cite instead?", so the
selection policy lives in exactly one place rather than being duplicated (and possibly
drifting) between the demo client and the baseline harness client.
"""

from __future__ import annotations

from typing import Any


def best_procedural_fix(
    matches: list[dict[str, Any]], primary: dict[str, Any]
) -> dict[str, Any] | None:
    """From an already-returned `search_memory` match list, find a `procedural` match that
    shares `primary`'s `source_incident_id` — i.e. "the recorded fix for the SAME prior
    incident we just recognized" — using ONLY what the tool already returned (no extra DB
    read outside `search_memory`'s own contract).

    Returns `None` if no such procedural memory was recalled. Callers MUST NOT fall back to
    quoting `primary["content"]` as if it were a fix in that case — `primary` may well be an
    episodic symptom memory, and quoting it as "the same fix as before" is exactly the defect
    this helper exists to prevent. See `agent.fake_client.RuleBasedLLMClient` for the honest
    "no recorded fix" fallback wording used when this returns `None`.
    """
    return next(
        (
            m
            for m in matches
            if m.get("kind") == "procedural"
            and m.get("source_incident_id") == primary.get("source_incident_id")
        ),
        None,
    )


__all__ = ["best_procedural_fix"]
