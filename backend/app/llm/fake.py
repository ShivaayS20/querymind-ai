"""FakeLLM: scripted, deterministic outputs for tests (spec 9.6).

Outputs are scripted per schema name and consumed in order:

    FakeLLM({"Intent": [{"intent": "rca", ...}]})
    FakeLLM({"Intent": ["not json", {"intent": "rca", ...}]})   # invalid first → retry
    FakeLLM({"Intent": [LLMError("down")]})                     # provider failure

A dict is sent as JSON, a str is sent as is (so it can be invalid), an exception is raised.
Every call is recorded in `calls` so tests can inspect the prompts.
"""

import json
from typing import Any

from app.llm.base import LLMError, Message, StructuredLLM

FAKE_TOKENS = 10


class FakeLLM(StructuredLLM):
    def __init__(self, scripts: dict[str, list[Any]] | None = None, model: str = "fake") -> None:
        self.model = model
        self.scripts = {name: list(outputs) for name, outputs in (scripts or {}).items()}
        self.calls: list[tuple[str, list[Message]]] = []
        self._schema_name = ""

    def generate_structured(self, messages, schema):  # type: ignore[override]
        self._schema_name = schema.__name__
        return super().generate_structured(messages, schema)

    def _complete(self, messages: list[Message], schema: dict[str, Any]) -> tuple[str, int, int]:
        name = self._schema_name
        self.calls.append((name, list(messages)))
        outputs = self.scripts.get(name)
        if not outputs:
            raise LLMError(f"FakeLLM has no scripted output left for {name}")
        output = outputs.pop(0)
        if isinstance(output, Exception):
            raise output
        text = output if isinstance(output, str) else json.dumps(output)
        return text, FAKE_TOKENS, FAKE_TOKENS
