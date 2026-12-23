"""Agent test fixture: /ask with a scripted FakeLLM injected as the provider."""

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.ask import llm_provider
from app.llm.fake import FakeLLM
from app.main import app


@pytest.fixture
def ask(
    client: TestClient, owner_headers: dict[str, str]
) -> Iterator[Callable[..., tuple[dict[str, Any], FakeLLM]]]:
    """ask(dataset_id, question, *scripted_intents, sql=[...], drafts=[...])
    → (response json, the FakeLLM). Unscripted drafts make the writer fail, so the verified
    template answer is delivered."""

    def _ask(
        dataset_id: int,
        question: str,
        *outputs: Any,
        sql: list[Any] = (),
        drafts: list[Any] = (),
        conversation_id: str | None = None,
        status: int = 200,
    ):
        llm = FakeLLM({"Intent": list(outputs), "SqlDraft": list(sql), "AnswerDraft": list(drafts)})
        app.dependency_overrides[llm_provider] = lambda: lambda: llm
        body = {"question": question}
        if conversation_id:
            body["conversation_id"] = conversation_id
        response = client.post(f"/api/datasets/{dataset_id}/ask", json=body, headers=owner_headers)
        assert response.status_code == status, response.text
        return response.json(), llm

    yield _ask
    app.dependency_overrides.pop(llm_provider, None)
