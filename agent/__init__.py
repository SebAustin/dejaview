"""DejaView agent loop: Bedrock Converse client, the step-checkpointed triage loop, and the
tool suite it drives (PLAN.md §4). Only `agent.bedrock_client` touches AWS directly; every
other module depends on the `agent.llm_client.LLMClient` protocol so tests can substitute
`agent.fake_client.FakeLLMClient`.
"""

from __future__ import annotations

__all__: list[str] = []
