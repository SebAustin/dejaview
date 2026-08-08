"""Agent-loop configuration, read once from the environment (PLAN.md §4, §11).

Every value has the same default as `.env.example` so tests and local dev behave
identically without a `.env` file present.
"""

from __future__ import annotations

import os

#: Claude Sonnet for triage reasoning. The `us.` cross-region inference-profile prefix is
#: REQUIRED — the bare `anthropic.claude-sonnet-4-6` fails "on-demand throughput isn't
#: supported" (PLAN.md §11, verified).
BEDROCK_MODEL_ID = os.environ.get("BEDROCK_MODEL_ID", "us.anthropic.claude-sonnet-4-6")

#: Cheap auxiliary Claude model, same `us.` prefix rule. Reserved for future use (§9); the
#: M2/M3 triage loop uses `BEDROCK_MODEL_ID` only.
BEDROCK_HAIKU_MODEL_ID = os.environ.get(
    "BEDROCK_HAIKU_MODEL_ID", "us.anthropic.claude-haiku-4-5-20251001-v1:0"
)

#: Titan Embed v2, direct model id (no inference-profile prefix), 1024-dim normalized output.
BEDROCK_EMBED_MODEL_ID = os.environ.get("BEDROCK_EMBED_MODEL_ID", "amazon.titan-embed-text-v2:0")

AWS_REGION = os.environ.get("AWS_REGION", "us-east-1")

#: Bounded loop (PLAN.md §4): at most this many Converse round-trips per invocation before
#: checkpointing and self-re-invoking to continue.
MAX_STEPS = int(os.environ.get("MAX_STEPS", "8"))

#: Run-lease TTL (PLAN.md §4.3); renewed every loop iteration, released at finalize/continuation.
LEASE_DURATION_SECONDS = int(os.environ.get("LEASE_DURATION_SECONDS", "90"))

#: Cosine similarity floor for "we've seen this before" (PLAN.md §3.2).
SIMILARITY_THRESHOLD = float(os.environ.get("SIMILARITY_THRESHOLD", "0.75"))

#: Cost controls (NFR-7): capped tokens, temperature=0 for determinism.
MAX_TOKENS = int(os.environ.get("BEDROCK_MAX_TOKENS", "1024"))
TEMPERATURE = float(os.environ.get("BEDROCK_TEMPERATURE", "0"))

#: How many memories `search_memory` returns by default when the model omits `top_k`.
DEFAULT_RECALL_TOP_K = int(os.environ.get("DEFAULT_RECALL_TOP_K", "5"))

#: Hard ceiling on `search_memory`'s `top_k` (M6, docs/COCKROACHDB_REVIEW.md robustness
#: review) — clamps a malformed or adversarial model-supplied value before it ever reaches
#: the recall query's `LIMIT`, independent of `DEFAULT_RECALL_TOP_K`.
MAX_RECALL_TOP_K = int(os.environ.get("MAX_RECALL_TOP_K", "20"))

#: Safety margin (PLAN.md §4.2 `time_left > SAFETY_MARGIN`) reserved before a Lambda's
#: remaining-time budget runs out, so the loop can always checkpoint before being killed.
SAFETY_MARGIN_SECONDS = float(os.environ.get("AGENT_SAFETY_MARGIN_SECONDS", "10"))
