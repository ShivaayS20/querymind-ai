"""The LLM interface (spec 9.6): structured output only, validated by Pydantic.

`generate_structured(messages, schema)` returns `(obj, usage)`. A provider implements only
`_complete`, one raw call that returns the model's text. The shared loop here validates the
text against the schema and allows exactly one retry, with the validation error fed back,
before raising `LLMOutputError`. The LLM has no tools and no database access.
"""

import json
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import BaseModel, ValidationError

TIMEOUT_SECONDS = 30.0
MAX_ATTEMPTS = 2  # the first call plus one retry


class LLMError(Exception):
    """The provider could not be called (configuration, network, timeout, HTTP error)."""


class LLMOutputError(LLMError):
    """The model returned invalid JSON or JSON that does not match the schema, twice."""

    attempts = MAX_ATTEMPTS  # read by the audit node wrapper


@dataclass
class Usage:
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    attempts: int = 0

    def add(self, prompt_tokens: int, completion_tokens: int) -> None:
        self.prompt_tokens += prompt_tokens
        self.completion_tokens += completion_tokens
        self.attempts += 1


@dataclass(frozen=True)
class Message:
    role: str  # system | user | assistant
    content: str


class LLMProvider(Protocol):
    model: str

    def generate_structured[T: BaseModel](
        self, messages: list[Message], schema: type[T]
    ) -> tuple[T, Usage]: ...


def json_schema(schema: type[BaseModel]) -> dict[str, Any]:
    """The schema's JSON Schema as sent to the model: every $ref inlined (some providers
    reject $defs) and every property listed as required.

    Required does not mean non-null: optional fields keep their `null` branch. Without it,
    constrained decoding lets the model skip a field altogether. On Gemini that dropped
    `periods` from every intent and filled `metric_keys` up to its maximum. Pydantic still
    validates the reply against the real model, where those fields have defaults.
    """
    raw = schema.model_json_schema()
    defs = raw.pop("$defs", {})

    def inline(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return inline(defs[node["$ref"].rsplit("/", 1)[-1]])
            out = {k: inline(v) for k, v in node.items()}
            if isinstance(out.get("properties"), dict):
                out["required"] = list(out["properties"])
            return out
        if isinstance(node, list):
            return [inline(v) for v in node]
        return node

    return inline(raw)


class StructuredLLM:
    """Base class: the validate-and-retry loop shared by every provider."""

    model: str = ""

    def _complete(self, messages: list[Message], schema: dict[str, Any]) -> tuple[str, int, int]:
        """One call: (text, prompt_tokens, completion_tokens)."""
        raise NotImplementedError

    def generate_structured[T: BaseModel](
        self, messages: list[Message], schema: type[T]
    ) -> tuple[T, Usage]:
        usage = Usage(model=self.model)
        spec = json_schema(schema)
        conversation = list(messages)
        error = ""
        for _ in range(MAX_ATTEMPTS):
            text, prompt_tokens, completion_tokens = self._complete(conversation, spec)
            usage.add(prompt_tokens, completion_tokens)
            try:
                return schema.model_validate_json(text), usage
            except ValidationError as exc:
                error = _short_errors(exc)
            conversation = [
                *messages,
                Message("assistant", text),
                Message(
                    "user",
                    "Your reply was not valid for the required JSON schema. Errors: "
                    f"{error}. Reply again with JSON only, matching the schema exactly.",
                ),
            ]
        raise LLMOutputError(f"invalid structured output after {MAX_ATTEMPTS} attempts: {error}")


def _short_errors(exc: ValidationError) -> str:
    parts = [
        f"{'.'.join(str(p) for p in e.get('loc', ())) or '(root)'}: {e.get('msg', '')}"
        for e in exc.errors()[:5]
    ]
    return json.dumps(parts)[:1000]
