"""load_ml_results and the forecast/anomaly evidence and template answer (spec 9.2, 11).

A forecast question reads the latest selected forecast run; it never trains one. An
anomaly question runs the detector over the resolved period. Forecast values are
labelled "Forecast …" and carry status "forecast": they are predictions, never actuals.
"""

from datetime import date
from typing import Any

from app.agent.evidence import EvidenceBuilder
from app.agent.nodes import Deps, audit_ctx
from app.ml import store
from app.ml.forecast import ForecastError
from app.ml.series import SeriesError

MAX_ANOMALY_DAYS = 10  # flagged days turned into evidence (the count covers all of them)
FORECAST_CAVEAT = (
    "Forecast values are model predictions, not actual results; they assume recent "
    "patterns continue."
)
NO_FORECAST = (
    "No forecast has been trained for this dataset yet. Train one on the Predictive page "
    "(POST /forecast/train), then ask again."
)


def load_ml_results(state: dict[str, Any], deps: Deps) -> dict[str, Any]:
    if state["route"] == "forecast":
        run = store.latest_forecast(deps.ds.dataset_id)
        if run is None:
            return {"ml": {"kind": "forecast", "status": "not_available", "reason": NO_FORECAST}}
        return {"ml": {"kind": "forecast", "status": "ok", "run": run}}
    period = state["periods"]["current"]
    try:
        found = store.anomalies(
            deps.ds,
            audit_ctx(state),
            date.fromisoformat(str(period["start"])),
            date.fromisoformat(str(period["end"])),
        )
    except (SeriesError, ForecastError) as exc:
        return {"ml": {"kind": "anomaly", "status": "not_available", "reason": str(exc)}}
    return {"ml": {"kind": "anomaly", "status": "ok", "result": found}}


def _iso(value: Any) -> str:
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def ml_evidence(ev: EvidenceBuilder, ml: dict[str, Any]) -> dict[str, Any]:
    """Add the evidence items; returns ml with their ids and the caveats."""
    ids: dict[str, Any] = {}
    caveats: list[str] = []
    if ml["status"] != "ok":
        label = "Revenue forecast" if ml["kind"] == "forecast" else "Revenue anomalies"
        ids["missing"] = ev.add(label, None, "count", status="not_available")
        return {**ml, "evidence_ids": ids, "caveats": [ml["reason"]]}

    if ml["kind"] == "forecast":
        run = ml["run"]
        label = run["measure_used"]
        future = run["future"]
        horizon = {"start": future[0]["date"], "end": future[-1]["date"]}
        test = {"start": _iso(run["test_start"]), "end": _iso(run["test_end"])}
        total = round(sum(point["forecast"] for point in future), 2)
        ids["total"] = ev.add(
            "Forecast revenue, next four weeks (total)", total, "currency",
            period=horizon, metric_key="revenue", measure_used=label, status="forecast",
        )  # fmt: skip
        ids["days"] = [
            ev.add(f"Forecast revenue on {p['date']}", p["forecast"], "currency",
                   period={"start": p["date"], "end": p["date"]}, metric_key="revenue",
                   measure_used=label, status="forecast")
            for p in future
        ]  # fmt: skip
        model = run["model_name"]
        for key, name, value in (
            ("mae", f"Test MAE ({model} model)", run["mae"]),
            ("rmse", f"Test RMSE ({model} model)", run["rmse"]),
            ("baseline_mae", "Test MAE (seasonal-naive baseline)", run["baseline_mae"]),
            ("baseline_rmse", "Test RMSE (seasonal-naive baseline)", run["baseline_rmse"]),
        ):
            ids[key] = ev.add(name, round(value, 2), "currency", period=test,
                              metric_key="revenue", measure_used=label)  # fmt: skip
        caveats.append(FORECAST_CAVEAT)
        caveats.append(
            f"On the test window the {model} model's error is "
            + ("lower than" if run["beats_baseline"] else "not lower than")
            + " the seasonal-naive baseline's (same weekday four weeks earlier)."
        )
        return {**ml, "evidence_ids": ids, "caveats": caveats}

    result = ml["result"]
    label = result["measure_used"]
    period = {"start": _iso(result["start"]), "end": _iso(result["end"])}
    flagged = result["anomalies"]
    ids["count"] = ev.add("Anomalous days in the period", len(flagged), "count", period=period,
                          metric_key="revenue")  # fmt: skip
    ids["days"] = []
    for day in flagged[:MAX_ANOMALY_DAYS]:
        d = _iso(day["date"])
        one = {"start": d, "end": d}
        day_ids = {
            "value": ev.add(f"Revenue on {d}", day["value"], "currency", period=one,
                            metric_key="revenue", measure_used=label),
            "median": ev.add(f"Median daily revenue of the four weeks before {d}", day["median"],
                             "currency", period=one, metric_key="revenue", measure_used=label),
        }  # fmt: skip
        if day["z"] is not None:
            day_ids["z"] = ev.add(f"Robust z-score on {d}", day["z"], "number", period=one)
        ids["days"].append({"date": d, "direction": day["direction"], **day_ids})
    if len(flagged) > MAX_ANOMALY_DAYS:
        caveats.append("Only the first flagged days are listed in the evidence.")
    caveats.append(
        "A day is flagged when its revenue is far from the median of the previous four "
        "weeks (robust z-score above the threshold); flagged days are unusual, not explained."
    )
    return {**ml, "evidence_ids": ids, "caveats": caveats}


def ml_answer(ml: dict[str, Any], evidence: dict[str, dict], caveats: list[str]) -> dict:
    """The deterministic template answer for forecast and anomaly questions."""
    ids = ml["evidence_ids"]

    def show(evidence_id: str) -> str:
        return evidence[evidence_id]["display"]

    if ml["status"] != "ok":
        text = ml["reason"]
        findings = [{"text": text, "evidence_ids": [ids["missing"]], "kind": "caveat"}]
        return {"summary": text, "findings": findings, "caveats": caveats}

    if ml["kind"] == "forecast":
        run = ml["run"]
        total = evidence[ids["total"]]
        label = total["measure_used"]
        when = f"{total['period']['start']} to {total['period']['end']}"
        summary = f"Forecast revenue ({label}) for {when}: {show(ids['total'])} in total."
        findings = [
            {"text": summary, "evidence_ids": [ids["total"]], "kind": "context"},
            {"text": f"On the test window ({_iso(run['test_start'])} to "
                     f"{_iso(run['test_end'])}), the {run['model_name']} model's mean absolute "
                     f"error was {show(ids['mae'])} against {show(ids['baseline_mae'])} for the "
                     f"seasonal-naive baseline ({label}).",
             "evidence_ids": [ids["mae"], ids["baseline_mae"]], "kind": "context"},
            {"text": "Daily forecasts, first week: " + "; ".join(
                f"{evidence[i]['period']['start']} {show(i)}" for i in ids["days"][:7]
            ) + f" ({label}).", "evidence_ids": ids["days"][:7], "kind": "context"},
        ]  # fmt: skip
        return {"summary": summary, "findings": findings, "caveats": caveats}

    count = evidence[ids["count"]]
    when = f"{count['period']['start']} to {count['period']['end']}"
    if not ids["days"]:
        summary = f"No anomalous days in daily revenue from {when}."
        findings = [{"text": f"Anomalous days from {when}: {show(ids['count'])}.",
                     "evidence_ids": [ids["count"]], "kind": "context"}]  # fmt: skip
        return {"summary": summary, "findings": findings, "caveats": caveats}
    label = evidence[ids["days"][0]["value"]]["measure_used"]
    summary = f"Anomalous days in daily revenue ({label}) from {when}: {show(ids['count'])}."
    findings = [{"text": summary, "evidence_ids": [ids["count"]], "kind": "context"}]
    for day in ids["days"][:5]:
        cited = [day["value"], day["median"]]
        text = (
            f"On {day['date']} revenue was {show(day['value'])} ({label}), a "
            f"{day['direction']} against a four-week median of {show(day['median'])}"
        )
        if "z" in day:
            cited.append(day["z"])
            text += f" (robust z-score {show(day['z'])})."
        else:
            text += " (every day of the previous four weeks had the same value)."
        findings.append({"text": text, "evidence_ids": cited, "kind": "context"})
    return {"summary": summary, "findings": findings, "caveats": caveats}
