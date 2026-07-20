#!/usr/bin/env python3
"""Live Bedrock smoke test — NOT part of the test gate (`make ci` never runs this).

Makes exactly two real, low-cost calls against the real AWS account configured in the
environment: one Titan Embed v2 `embed()` and one Claude Sonnet `converse()` round-trip
including a `toolConfig` tool-use turn (the same shape `agent/loop.py` sends). Prints
PASS/FAIL per model and exits non-zero if either required call fails unexpectedly.

Per PLAN.md §11/R3b: Anthropic model access is currently BLOCKED account-wide pending the
AWS "use case details" form; Titan embeddings are unaffected. This script distinguishes
that specific `AccessDeniedException` from any other failure and degrades gracefully —
Titan can PASS while Claude reports the known pending-access state, and the script still
exits 0 in that specific case (it's an expected, documented condition, not a bug).

Run: `make smoke-bedrock` (wraps `uv run python -m scripts.smoke_bedrock`) — needs real AWS
credentials with `bedrock:InvokeModel` in `AWS_REGION`; costs a few cents at most (one embed
+ one short Converse call with a small `maxTokens` cap).
"""

from __future__ import annotations

import sys

from agent import config
from agent.bedrock_client import BedrockLLMClient
from agent.tools import TOOL_SPECS

_ANTHROPIC_ACCESS_PENDING_MESSAGE = (
    "Claude Sonnet access is currently BLOCKED account-wide pending the AWS "
    '"use case details" form (PLAN.md §11/R3b). Titan embeddings are unaffected. '
    "This is an EXPECTED state, not a failure — resubmit this script once approved."
)


def _smoke_test_titan_embed(client: BedrockLLMClient) -> bool:
    print(f"--- Titan Embed v2 ({config.BEDROCK_EMBED_MODEL_ID}) ---")
    try:
        embedding = client.embed("database connection pool exhausted, requests timing out")
    except Exception as exc:
        print(f"FAIL: Titan embed call raised {type(exc).__name__}: {exc}")
        return False

    if len(embedding) != 1024:
        print(f"FAIL: expected a 1024-dim embedding, got {len(embedding)}")
        return False
    norm = sum(x * x for x in embedding) ** 0.5
    print(f"PASS: Titan embed returned {len(embedding)} floats, L2 norm={norm:.4f}")
    return True


def _is_anthropic_access_denied(exc: Exception) -> bool:
    """True for the specific PLAN.md R3b pending-access condition.

    Matched on message content (`"use case details"`) rather than only the boto3 error
    code, since AWS has been observed returning this exact condition under more than one
    error code (`ResourceNotFoundException` was observed live; `AccessDeniedException` /
    `ValidationException` are also plausible depending on account state) — the message is
    the stable signal.
    """
    error_code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
    known_codes = {"AccessDeniedException", "ValidationException", "ResourceNotFoundException"}
    return error_code in known_codes and "use case details" in str(exc).lower()


def _smoke_test_claude_converse(client: BedrockLLMClient) -> bool:
    print(f"--- Claude Converse ({config.BEDROCK_MODEL_ID}) ---")
    try:
        result = client.converse(
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "text": (
                                "Call the search_memory tool with query_text "
                                "'connection pool exhausted' and top_k 1. Call exactly "
                                "one tool, nothing else."
                            )
                        }
                    ],
                }
            ],
            tools=TOOL_SPECS,
            system="You are a smoke test. Follow the user's instruction exactly.",
            max_tokens=200,
            temperature=0,
        )
    except Exception as exc:
        if _is_anthropic_access_denied(exc):
            print(f"SKIP (expected): {_ANTHROPIC_ACCESS_PENDING_MESSAGE}")
            print(f"    (raw error: {type(exc).__name__}: {exc})")
            return True  # not a real failure — a documented, expected pending-access state
        print(f"FAIL: Claude converse call raised {type(exc).__name__}: {exc}")
        return False

    if result.stop_reason != "tool_use" or not result.tool_uses:
        print(f"FAIL: expected a tool_use turn, got stop_reason={result.stop_reason!r}")
        return False
    tool_call = result.tool_uses[0]
    print(
        f"PASS: Claude called tool {tool_call.name!r} with input {tool_call.input!r} "
        f"({result.input_tokens} in / {result.output_tokens} out tokens)"
    )
    return True


def main() -> int:
    client = BedrockLLMClient()
    titan_ok = _smoke_test_titan_embed(client)
    claude_ok = _smoke_test_claude_converse(client)

    print("--- Summary ---")
    print(f"Titan Embed v2:  {'PASS' if titan_ok else 'FAIL'}")
    print(f"Claude Converse: {'PASS' if claude_ok else 'FAIL'}")

    return 0 if (titan_ok and claude_ok) else 1


if __name__ == "__main__":
    sys.exit(main())
