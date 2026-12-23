"""The Gemini provider's request and response handling (HTTP mocked), and follow-ups."""

import json
import uuid
from datetime import date

import httpx
import pytest

from app.agent.runner import run_question
from app.agent.schemas import intent_model
from app.llm import gemini
from app.llm.base import LLMError, LLMOutputError, Message, json_schema
from app.llm.fake import FakeLLM
from app.llm.gemini import GeminiProvider
from app.metrics.engine import DatasetInfo
from tests.agent.agent_helpers import LAST_MONTH, intent
from tests.fixtures.synthetic import SyntheticIds

GOOD = intent(metric_keys=["revenue"], periods=LAST_MONTH)


def gemini_reply(text: str, status: int = 200) -> httpx.Response:
    body = {
        "candidates": [{"content": {"parts": [{"text": text}]}}],
        "usageMetadata": {"promptTokenCount": 120, "candidatesTokenCount": 30},
    }
    return httpx.Response(status, json=body, request=httpx.Request("POST", "http://x"))


def test_gemini_request_and_usage(monkeypatch) -> None:
    sent = []

    def fake_post(url, *, headers, json, timeout):
        sent.append((url, headers, json, timeout))
        return gemini_reply(globals()["json"].dumps(GOOD))

    monkeypatch.setattr(httpx, "post", fake_post)
    llm = GeminiProvider("gemini-test", "secret-key")
    obj, usage = llm.generate_structured(
        [Message("system", "rules"), Message("user", "question")], intent_model()
    )
    assert obj.intent == "metric_lookup" and obj.metric_keys == ["revenue"]
    assert (usage.prompt_tokens, usage.completion_tokens, usage.attempts) == (120, 30, 1)
    url, headers, body, timeout = sent[0]
    assert url.endswith("/gemini-test:generateContent") and "secret-key" not in url
    assert headers == {"x-goog-api-key": "secret-key"} and timeout == gemini.TRY_SECONDS
    assert body["systemInstruction"]["parts"][0]["text"] == "rules"
    assert body["contents"] == [{"role": "user", "parts": [{"text": "question"}]}]
    config = body["generationConfig"]
    assert config["responseMimeType"] == "application/json"
    assert "$defs" not in json.dumps(config["responseJsonSchema"])  # refs inlined
    assert "revenue" in json.dumps(config["responseJsonSchema"])  # registry enum


def test_schema_requires_every_field_but_keeps_nulls() -> None:
    """Gemini skipped optional fields (periods) and padded metric_keys until each property
    was listed as required; null stays allowed, so the meaning is unchanged."""
    schema = json_schema(intent_model())

    def objects(node):
        if isinstance(node, dict):
            if isinstance(node.get("properties"), dict):
                yield node
            for value in node.values():
                yield from objects(value)
        elif isinstance(node, list):
            for value in node:
                yield from objects(value)

    found = list(objects(schema))
    assert len(found) >= 4  # Intent, Periods, PeriodSpec, Filter
    for obj in found:
        assert obj["required"] == list(obj["properties"])
    current = schema["properties"]["periods"]["properties"]["current"]
    assert {"type": "null"} in current["anyOf"]
    # A reply that leaves the period empty still validates against the real model.
    reply = json.dumps(
        {
            "intent": "metric_lookup",
            "periods": {"current": None, "baseline": None},
            "dimensions": [],
            "filters": [],
            "clarification": None,
            "metric_keys": ["revenue"],
        }
    )
    assert intent_model().model_validate_json(reply).periods.current is None


def test_gemini_retries_once_then_raises(monkeypatch) -> None:
    replies = iter([gemini_reply("{oops"), gemini_reply('{"intent": "nonsense"}')])
    monkeypatch.setattr(httpx, "post", lambda *a, **k: next(replies))
    with pytest.raises(LLMOutputError):
        GeminiProvider("m", "k").generate_structured([Message("user", "q")], intent_model())


def test_gemini_retries_a_busy_model_then_succeeds(monkeypatch) -> None:
    busy = httpx.Response(
        503, json={"error": {"message": "high demand"}}, request=httpx.Request("POST", "http://x")
    )
    replies = iter([busy, busy, gemini_reply('{"intent": "unsupported"}')])
    waits: list[float] = []
    monkeypatch.setattr(httpx, "post", lambda *a, **k: next(replies))
    monkeypatch.setattr(gemini.time, "sleep", waits.append)
    intent, _ = GeminiProvider("m", "k").generate_structured([Message("user", "q")], intent_model())
    assert intent.intent == "unsupported"
    assert waits == list(gemini.BUSY_WAITS)


def test_gemini_retries_slow_calls_within_the_limit(monkeypatch) -> None:
    clock = [100.0]
    limits: list[float] = []

    def slow_twice(*a, timeout, **k):
        limits.append(timeout)
        if len(limits) <= 2:
            clock[0] += timeout
            raise httpx.ReadTimeout("slow")
        return gemini_reply('{"intent": "unsupported"}')

    monkeypatch.setattr(httpx, "post", slow_twice)
    monkeypatch.setattr(gemini.time, "monotonic", lambda: clock[0])
    intent, _ = GeminiProvider("m", "k").generate_structured([Message("user", "q")], intent_model())
    assert intent.intent == "unsupported"
    assert limits == [8.0, 8.0, 14.0]  # together: the spec's 30 s per call


def test_gemini_gives_up_after_the_last_slow_call(monkeypatch) -> None:
    clock = [0.0]

    def always_slow(*a, timeout, **k):
        clock[0] += timeout
        raise httpx.ReadTimeout("slow")

    monkeypatch.setattr(httpx, "post", always_slow)
    monkeypatch.setattr(gemini.time, "monotonic", lambda: clock[0])
    with pytest.raises(LLMError, match="timed out after 30 s"):
        GeminiProvider("m", "k").generate_structured([Message("user", "q")], intent_model())
    assert clock[0] == 30.0


def test_gemini_http_errors_and_timeouts(monkeypatch) -> None:
    quota = httpx.Response(
        429, json={"error": {"message": "quota"}}, request=httpx.Request("POST", "http://x")
    )
    calls: list[int] = []

    def always_quota(*a, **k):
        calls.append(1)
        return quota

    monkeypatch.setattr(httpx, "post", always_quota)
    monkeypatch.setattr(gemini.time, "sleep", lambda s: None)
    with pytest.raises(LLMError, match="HTTP 429: quota"):
        GeminiProvider("m", "k").generate_structured([Message("user", "q")], intent_model())
    assert len(calls) == len(gemini.BUSY_WAITS) + 1  # busy retries, then the error

    bad_request = httpx.Response(
        400, json={"error": {"message": "bad"}}, request=httpx.Request("POST", "http://x")
    )
    calls.clear()
    monkeypatch.setattr(httpx, "post", lambda *a, **k: calls.append(1) or bad_request)
    with pytest.raises(LLMError, match="HTTP 400: bad"):
        GeminiProvider("m", "k").generate_structured([Message("user", "q")], intent_model())
    assert len(calls) == 1  # other errors are not retried

    def timeout(*a, **k):
        raise httpx.ReadTimeout("slow")

    monkeypatch.setattr(httpx, "post", timeout)
    with pytest.raises(LLMError, match="timed out"):
        GeminiProvider("m", "k").generate_structured([Message("user", "q")], intent_model())
    with pytest.raises(LLMError):
        GeminiProvider("", "")


def test_follow_up_gets_the_previous_intent(synthetic: SyntheticIds) -> None:
    ds = DatasetInfo(synthetic.a, {}, (date(2018, 1, 1), date(2018, 2, 1)), None, None)
    conversation = uuid.uuid4()
    follow_up = intent(metric_keys=["revenue"], periods=LAST_MONTH, dimensions=["region"])
    llm = FakeLLM({"Intent": [GOOD, follow_up]})
    first = run_question(llm, synthetic.owner_user_id, ds, "Revenue last month?",
                         conversation_id=conversation)  # fmt: skip
    second = run_question(llm, synthetic.owner_user_id, ds, "What about by region?",
                          conversation_id=conversation)  # fmt: skip
    assert first["status"] == second["status"] == "succeeded"
    classifier_calls = [messages for name, messages in llm.calls if name == "Intent"]
    assert "Previous intent: none" in classifier_calls[0][-1].content
    prior = classifier_calls[1][-1].content
    assert '"metric_keys": ["revenue"]' in prior and '"intent": "metric_lookup"' in prior
    labels = {e["label"] for e in second["evidence"]}
    assert "Revenue, SE (region)" in labels and "Revenue, NE (region)" in labels
