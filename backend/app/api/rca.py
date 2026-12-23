"""POST /api/datasets/{id}/rca — deterministic root-cause analysis (spec 8, 12)."""

from datetime import date
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from app.api.deps import CurrentUser, ReadyDataset
from app.api.runs import audited_run
from app.metrics.engine import DatasetInfo
from app.rca.engine import Period, run_rca

router = APIRouter(prefix="/api/datasets/{dataset_id}", tags=["rca"])

Dimension = Literal["category", "region", "state", "customer_type"]


class PeriodIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start: date
    end: date

    def period(self) -> Period:
        return Period(self.start, self.end)


class RcaRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    metric: Literal["revenue"] = "revenue"
    current: PeriodIn
    baseline: PeriodIn | None = None
    dimensions: list[Dimension] | None = None


@router.post("/rca")
def root_cause(body: RcaRequest, dataset: ReadyDataset, user: CurrentUser) -> dict[str, Any]:
    info = DatasetInfo.from_row(dataset)
    return audited_run(
        user.user_id,
        info.dataset_id,
        f"POST rca {body.current.start}..{body.current.end}",
        lambda ctx: run_rca(
            info,
            body.current.period(),
            ctx,
            baseline=body.baseline.period() if body.baseline else None,
            dimensions=list(body.dimensions) if body.dimensions else None,
            metric=body.metric,
        ),
    )
