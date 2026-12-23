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
    """ask(dataset_id, question, *scripted_intents) → (response json, the FakeLLM)."""

    def _ask(dataset_id: int, question: str, *outputs: Any, status: int = 200):
        llm = FakeLLM({"Intent": list(outputs)})
        app.dependency_overrides[llm_provider] = lambda: lambda: llm
        response = client.post(
            f"/api/datasets/{dataset_id}/ask", json={"question": question}, headers=owner_headers
        )
        assert response.status_code == status, response.text
        return response.json(), llm

    yield _ask
    app.dependency_overrides.pop(llm_provider, None)
