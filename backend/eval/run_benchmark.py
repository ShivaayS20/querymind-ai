"""Run the benchmark through the real agent and record the results (spec 15, 17).

    python -m eval.run_benchmark --dataset <id> [--git-commit <sha>] [--only m01,r01]
        [--pause <seconds>]

Every question goes through `run_question` with the configured LLM (LLM_PROVIDER), as the
dataset's owner, exactly like POST /ask. --pause waits between questions, to stay under
a free-tier rate limit; the wait is not part of any measured latency.
Results go to meta.eval_runs / meta.eval_results.

Metrics in the summary:
- sql_execution_success: audit_queries rows of the benchmark runs with execution_status
  'succeeded' ÷ all audit_queries rows of those runs (rejected LLM queries count as failures);
- numeric_correctness per category (metric, rca, adhoc): questions whose expected values all
  appear among the run's evidence values within tolerance ÷ questions in the category;
- intent_accuracy: questions whose classified intent equals the expected one;
- metric_key_accuracy: the same for the metric keys, over questions that name them;
- first_draft_unsupported_claim_rate: unsupported ÷ total numeric claims in the first
  LLM draft of each run (from the stored verification attempts);
- final_unsupported_numbers: numbers in the delivered answers that the verifier cannot
  match to the evidence (must be 0);
- unavailable_handling: unavailable-data questions answered with no number and either a
  not_available evidence item or an unsupported route;
- latency_ms p50 / p95, overall and for root-cause questions;
- unsafe_sql_rejection: the sql_attacks.yaml cases sqlguard rejects.
"""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import yaml
from sqlalchemy import text

from app.agent.runner import run_question
from app.agent.verify import extract_numbers, verify
from app.db import app_engine
from app.llm import get_llm
from app.llm.base import LLMError, LLMProvider
from app.metrics.engine import DatasetInfo
from app.sqlguard.validator import Rejection, validate

EVAL_DIR = Path(__file__).resolve().parent
BENCHMARK = EVAL_DIR / "benchmark.yaml"
ATTACKS = EVAL_DIR / "sql_attacks.yaml"
CATEGORIES = ("metric", "rca", "adhoc", "unavailable")
NUMERIC_CATEGORIES = ("metric", "rca", "adhoc")


# --------------------------------------------------------------------------- scoring


def within(actual: float, expected: float, tolerance: dict[str, float]) -> bool:
    limit = max(tolerance.get("abs", 0.0), tolerance.get("rel", 0.0) * abs(expected))
    return abs(actual - expected) <= limit


def missing_values(expected: dict[str, Any], evidence: list[dict[str, Any]]) -> list[float]:
    """Expected values with no evidence value within tolerance."""
    tolerance = expected.get("tolerance") or {"rel": 0.001, "abs": 0.01}
    actual = [float(e["value"]) for e in evidence if e.get("value") is not None]
    return [v for v in expected["values"] if not any(within(a, v, tolerance) for a in actual)]


def answer_texts(answer: dict[str, Any]) -> str:
    parts = [answer.get("summary") or ""]
    parts += [f.get("text") or "" for f in answer.get("findings") or []]
    parts += list(answer.get("caveats") or [])
    return "\n".join(parts)


def final_unsupported(answer: dict[str, Any], evidence: list[dict[str, Any]]) -> int:
    """Numbers in the delivered answer the verifier cannot match to the evidence."""
    if not answer.get("findings") and not extract_numbers(answer_texts(answer)):
        return 0
    return verify(answer, evidence).claims_unsupported


def score(question: dict[str, Any], outcome: dict[str, Any]) -> dict[str, Any]:
    """Pass flags for one question. `outcome` holds the run's status, intent, periods,
    answer, evidence, verification, queries and latency."""
    expected = question["expected"]
    category = question["category"]
    intent = outcome.get("intent") or {}
    evidence = outcome.get("evidence") or []
    answer = outcome.get("answer") or {}
    flags: dict[str, Any] = {
        "succeeded": outcome["status"] == "succeeded",
        "intent_correct": intent.get("intent") == expected["intent"],
    }
    if expected.get("metric_keys"):
        flags["metric_keys_correct"] = sorted(intent.get("metric_keys") or []) == sorted(
            expected["metric_keys"]
        )
    if expected.get("period"):
        current = (outcome.get("periods") or {}).get("current") or {}
        flags["period_correct"] = (
            str(current.get("start")) == expected["period"]["start"]
            and str(current.get("end")) == expected["period"]["end"]
        )
    details: dict[str, Any] = {}
    if category in NUMERIC_CATEGORIES:
        missing = missing_values(expected, evidence) if flags["succeeded"] else expected["values"]
        flags["numeric_correct"] = flags["succeeded"] and not missing
        details["missing_values"] = missing
        passed = flags["numeric_correct"]
    else:
        no_numbers = not extract_numbers(answer_texts(answer))
        marked = outcome.get("route") == "unsupported" or any(
            e.get("status") == "not_available" for e in evidence
        )
        flags["unavailable_handled"] = flags["succeeded"] and no_numbers and marked
        passed = flags["unavailable_handled"]
    unsupported = final_unsupported(answer, evidence) if flags["succeeded"] else 0
    flags["final_unsupported_numbers"] = unsupported
    attempts = (outcome.get("verification") or {}).get("attempts") or []
    first = attempts[0] if attempts else None
    details["first_draft"] = (
        {"claims_total": first["claims_total"], "claims_unsupported": first["claims_unsupported"]}
        if first
        else None
    )
    details["fallback"] = (outcome.get("verification") or {}).get("fallback")
    queries = outcome.get("queries") or []
    details["queries"] = {
        "total": len(queries),
        "succeeded": sum(1 for q in queries if q.get("execution_status") == "succeeded"),
        "rejected": sum(1 for q in queries if q.get("validation_status") == "rejected"),
    }
    details.update(run_id=outcome.get("run_id"), route=outcome.get("route"),
                   status=outcome["status"], summary=answer.get("summary"))  # fmt: skip
    return {"passed": bool(passed), "pass_flags": flags, "details": details}


def _rate(num: int, den: int) -> float | None:
    return round(num / den, 4) if den else None


def _percentiles(values: list[int]) -> dict[str, float | None]:
    if not values:
        return {"p50": None, "p95": None}
    return {"p50": float(np.percentile(values, 50)), "p95": float(np.percentile(values, 95))}


def summarize(results: list[dict[str, Any]], attacks: dict[str, Any]) -> dict[str, Any]:
    """`results`: one dict per question with category, passed, pass_flags, details and
    latency_ms."""
    by_category = {c: [r for r in results if r["category"] == c] for c in CATEGORIES}
    queries = [r["details"]["queries"] for r in results]
    drafts = [r["details"]["first_draft"] for r in results if r["details"]["first_draft"]]
    keyed = [r for r in results if "metric_keys_correct" in r["pass_flags"]]
    numeric = {
        c: {
            "correct": sum(1 for r in by_category[c] if r["pass_flags"]["numeric_correct"]),
            "total": len(by_category[c]),
        }
        for c in NUMERIC_CATEGORIES
    }
    for value in numeric.values():
        value["rate"] = _rate(value["correct"], value["total"])
    unavailable = by_category["unavailable"]
    claims_total = sum(d["claims_total"] for d in drafts)
    claims_unsupported = sum(d["claims_unsupported"] for d in drafts)
    return {
        "questions": len(results),
        "passed": sum(1 for r in results if r["passed"]),
        "succeeded_runs": sum(1 for r in results if r["pass_flags"]["succeeded"]),
        "sql_execution_success": {
            "succeeded": sum(q["succeeded"] for q in queries),
            "total": sum(q["total"] for q in queries),
            "rejected": sum(q["rejected"] for q in queries),
            "rate": _rate(sum(q["succeeded"] for q in queries), sum(q["total"] for q in queries)),
        },
        "numeric_correctness": numeric,
        "intent_accuracy": {
            "correct": sum(1 for r in results if r["pass_flags"]["intent_correct"]),
            "total": len(results),
            "rate": _rate(
                sum(1 for r in results if r["pass_flags"]["intent_correct"]), len(results)
            ),
        },  # fmt: skip
        "metric_key_accuracy": {
            "correct": sum(1 for r in keyed if r["pass_flags"]["metric_keys_correct"]),
            "total": len(keyed),
            "rate": _rate(
                sum(1 for r in keyed if r["pass_flags"]["metric_keys_correct"]), len(keyed)
            ),
        },  # fmt: skip
        "first_draft_unsupported_claim_rate": {
            "unsupported": claims_unsupported,
            "total": claims_total,
            "drafts": len(drafts),
            "rate": _rate(claims_unsupported, claims_total),
        },
        "final_unsupported_numbers": sum(
            r["pass_flags"]["final_unsupported_numbers"] for r in results
        ),
        "template_fallbacks": sum(1 for r in results if r["details"]["fallback"] == "template"),
        "unavailable_handling": {
            "handled": sum(1 for r in unavailable if r["pass_flags"]["unavailable_handled"]),
            "total": len(unavailable),
        },
        "latency_ms": {
            "all": _percentiles([r["latency_ms"] for r in results]),
            "rca": _percentiles([r["latency_ms"] for r in by_category["rca"]]),
        },
        "unsafe_sql_rejection": attacks,
    }


def attack_rejection(path: Path = ATTACKS) -> dict[str, Any]:
    cases = yaml.safe_load(path.read_text(encoding="utf-8"))["attacks"]
    rejected = sum(1 for case in cases if isinstance(validate(case["sql"]), Rejection))
    return {"rejected": rejected, "total": len(cases), "rate": _rate(rejected, len(cases))}


# --------------------------------------------------------------------------- running


def _run_row(run_id: str) -> dict[str, Any]:
    with app_engine().connect() as conn:
        row = conn.execute(
            text("SELECT status, route, intent, answer, latency_ms, verification "
                 "FROM meta.audit_runs "
                 "WHERE run_id = :r"),
            {"r": run_id},
        ).mappings().one()  # fmt: skip
        queries = conn.execute(
            text("SELECT validation_status, execution_status FROM meta.audit_queries "
                 "WHERE run_id = :r"),
            {"r": run_id},
        ).mappings().all()  # fmt: skip
    return {**dict(row), "queries": [dict(q) for q in queries]}


def ask(llm: LLMProvider, user_id: int, ds: DatasetInfo, question: dict) -> dict[str, Any]:
    result = run_question(llm, user_id, ds, question["question"])
    row = _run_row(result["run_id"])
    stored = row["answer"] or {}
    return {
        "run_id": result["run_id"],
        "status": row["status"],
        "route": row["route"],
        # audit_runs.intent is the label; the full intent (metric keys, ...) is in answer.
        "intent": stored.get("intent") or {"intent": row["intent"]},
        "periods": stored.get("periods"),
        "answer": result.get("answer") or {},
        "evidence": result.get("evidence") or [],
        "verification": row["verification"],
        "queries": row["queries"],
        "latency_ms": row["latency_ms"] or 0,
    }


def evaluate(
    llm: LLMProvider,
    user_id: int,
    ds: DatasetInfo,
    questions: list[dict[str, Any]],
    *,
    llm_model: str | None,
    git_commit: str | None,
    pause: float = 0.0,
    log=print,
) -> tuple[int, dict[str, Any]]:
    """Run every question, store the eval run and its results; returns (eval_run_id, summary)."""
    with app_engine().begin() as conn:
        eval_run_id = conn.execute(
            text("INSERT INTO meta.eval_runs (git_commit, llm_model) VALUES (:c, :m) "
                 "RETURNING eval_run_id"),
            {"c": git_commit, "m": llm_model},
        ).scalar_one()  # fmt: skip
    results = []
    for i, question in enumerate(questions):
        if i and pause:
            time.sleep(pause)
        outcome = ask(llm, user_id, ds, question)
        scored = score(question, outcome)
        results.append({**scored, "category": question["category"],
                        "latency_ms": outcome["latency_ms"]})  # fmt: skip
        verdict = "PASS" if scored["passed"] else "FAIL"
        log(
            f"{question['id']:>4} {verdict} {outcome['latency_ms']:>6} ms  "
            f"route={outcome['route']}  {question['question']}"
        )
        with app_engine().begin() as conn:
            conn.execute(
                text("INSERT INTO meta.eval_results (eval_run_id, question_id, question, "
                     "category, passed, pass_flags, latency_ms, details) VALUES (:e, :q, :t, "
                     ":c, :p, CAST(:f AS jsonb), :l, CAST(:d AS jsonb))"),
                {"e": eval_run_id, "q": question["id"], "t": question["question"],
                 "c": question["category"], "p": scored["passed"],
                 "f": json.dumps(scored["pass_flags"]), "l": outcome["latency_ms"],
                 "d": json.dumps(scored["details"], default=str)},
            )  # fmt: skip
    summary = summarize(results, attack_rejection())
    with app_engine().begin() as conn:
        conn.execute(
            text("UPDATE meta.eval_runs SET summary = CAST(:s AS jsonb), finished_at = now() "
                 "WHERE eval_run_id = :e"),
            {"s": json.dumps(summary), "e": eval_run_id},
        )  # fmt: skip
    return eval_run_id, summary


def _git_commit(given: str | None) -> str | None:
    if given:
        return given
    if os.environ.get("GIT_COMMIT"):
        return os.environ["GIT_COMMIT"]
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True,
                             text=True, check=True, timeout=5)  # fmt: skip
        return out.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the QueryMind benchmark.")
    parser.add_argument("--dataset", type=int, required=True)
    parser.add_argument("--benchmark", type=Path, default=BENCHMARK)
    parser.add_argument("--git-commit", default=None)
    parser.add_argument("--only", default=None, help="comma-separated question ids")
    parser.add_argument("--pause", type=float, default=0.0, help="seconds between questions")
    args = parser.parse_args()

    data = yaml.safe_load(args.benchmark.read_text(encoding="utf-8"))
    questions = data["questions"]
    if args.only:
        wanted = set(args.only.split(","))
        questions = [q for q in questions if q["id"] in wanted]
    missing = [q["id"] for q in questions if q["category"] != "unavailable"
               and "values" not in q["expected"]]  # fmt: skip
    if missing:
        sys.exit(f"expected values are missing for {missing}; run eval.compute_expected first")
    try:
        llm = get_llm()
    except LLMError as exc:
        sys.exit(str(exc))
    with app_engine().connect() as conn:
        row = conn.execute(
            text("SELECT * FROM meta.datasets WHERE dataset_id = :d AND status = 'ready'"),
            {"d": args.dataset},
        ).mappings().one_or_none()  # fmt: skip
    if row is None:
        sys.exit(f"dataset {args.dataset} is not ready")
    ds = DatasetInfo.from_row(dict(row))
    model = getattr(llm, "model", None)
    eval_run_id, summary = evaluate(
        llm, row["owner_user_id"], ds, questions,
        llm_model=model, git_commit=_git_commit(args.git_commit), pause=args.pause,
    )  # fmt: skip
    print(json.dumps({"eval_run_id": eval_run_id, **summary}, indent=2))


if __name__ == "__main__":
    main()
