"""Google Gemini provider, through its REST API (generateContent) with JSON-schema output.

Chosen because Google AI Studio issues API keys with a free tier. It uses `httpx` (already a
dependency), so no SDK is added. The API key is sent in a header, never in the URL, and is
never logged or written to the audit tables.
"""

import time
from typing import Any

import httpx

from app.llm.base import TIMEOUT_SECONDS, LLMError, Message, StructuredLLM

BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
# "Model overloaded" (503) and "rate limited" (429) are usually gone within seconds on the
# free tier. Retry those twice, after these waits, then give up with the API's message.
BUSY_STATUSES = (429, 503)
BUSY_WAITS = (2.0, 5.0)
# Most calls answer within seconds, but some hang until the limit. Give the first two tries
# this long, then a last one what is left. All tries together stay within the timeout.
TRY_SECONDS = 8.0
SLOW_RETRIES = 2


class GeminiProvider(StructuredLLM):
    def __init__(self, model: str, api_key: str, *, timeout: float = TIMEOUT_SECONDS) -> None:
        if not model or not api_key:
            raise LLMError("LLM_MODEL and LLM_API_KEY must be set for the gemini provider")
        self.model = model
        self._api_key = api_key
        self._timeout = timeout

    def _body(self, messages: list[Message], schema: dict[str, Any]) -> dict[str, Any]:
        system = "\n\n".join(m.content for m in messages if m.role == "system")
        contents = [
            {"role": "model" if m.role == "assistant" else "user", "parts": [{"text": m.content}]}
            for m in messages
            if m.role != "system"
        ]
        body: dict[str, Any] = {
            "contents": contents,
            "generationConfig": {
                "temperature": 0,
                "responseMimeType": "application/json",
                "responseJsonSchema": schema,
            },
        }
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        return body

    def _complete(self, messages: list[Message], schema: dict[str, Any]) -> tuple[str, int, int]:
        body = self._body(messages, schema)
        deadline = time.monotonic() + self._timeout
        waits = list(BUSY_WAITS)
        slow = 0
        while True:
            remaining = deadline - time.monotonic()
            limit = min(TRY_SECONDS, remaining) if slow < SLOW_RETRIES else remaining
            try:
                response = httpx.post(
                    f"{BASE_URL}/{self.model}:generateContent",
                    headers={"x-goog-api-key": self._api_key},
                    json=body,
                    timeout=limit,
                )
            except httpx.TimeoutException as exc:
                slow += 1
                if slow <= SLOW_RETRIES and deadline - time.monotonic() > 1:
                    continue
                raise LLMError(f"the LLM call timed out after {self._timeout:.0f} s") from exc
            except httpx.HTTPError as exc:
                raise LLMError(f"the LLM call failed: {type(exc).__name__}") from exc
            if response.status_code not in BUSY_STATUSES or not waits:
                break
            wait = waits.pop(0)
            if deadline - time.monotonic() - wait <= 1:
                break
            time.sleep(wait)
        if response.status_code != 200:
            raise LLMError(f"the LLM returned HTTP {response.status_code}: {_message(response)}")
        data = response.json()
        usage = data.get("usageMetadata") or {}
        candidates = data.get("candidates") or []
        parts = (candidates[0].get("content") or {}).get("parts") or [] if candidates else []
        text = "".join(p.get("text", "") for p in parts)
        return (
            text,
            int(usage.get("promptTokenCount", 0)),
            int(usage.get("candidatesTokenCount", 0)),
        )


def _message(response: httpx.Response) -> str:
    try:
        return str(response.json().get("error", {}).get("message", ""))[:300]
    except ValueError:
        return response.text[:300]
