"""POST /api/datasets/{id}/ask — a question through the agent.

The dataset_id comes from the path and is checked for ownership and readiness here; the
agent receives it once and nodes cannot change it.
"""

import uuid
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from app.agent.runner import run_question
from app.api.deps import CurrentUser, ReadyDataset
from app.api.errors import ApiError
from app.api.limits import check_demo_questions
from app.llm import get_llm
from app.llm.base import LLMError, LLMProvider
from app.metrics.engine import DatasetInfo

router = APIRouter(prefix="/api/datasets/{dataset_id}", tags=["agent"])


def _configured_llm() -> LLMProvider:
    try:
        return get_llm()
    except LLMError as exc:
        raise ApiError(503, str(exc)) from exc


def llm_provider() -> Callable[[], LLMProvider]:
    """A factory, so the provider is only created after the request is validated.
    Tests override this dependency to inject a FakeLLM."""
    return _configured_llm


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=1000)
    conversation_id: uuid.UUID | None = None


@router.post("/ask")
def ask(
    body: AskRequest,
    dataset: ReadyDataset,
    user: CurrentUser,
    make_llm: Annotated[Callable[[], LLMProvider], Depends(llm_provider)],
) -> dict[str, Any]:
    if user.visitor is not None:
        check_demo_questions(user.visitor)
    return run_question(
        make_llm(),
        user.user_id,
        DatasetInfo.from_row(dataset),
        body.question.strip(),
        conversation_id=body.conversation_id,
        visitor=user.visitor,
    )
