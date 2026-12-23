"""The benchmark file and its hand-written expected-value queries."""

from collections import Counter

import pytest
import yaml

from eval.compute_expected import BENCHMARK, QUERIES, numeric_values, run_queries
from tests.fixtures.synthetic import SyntheticIds

DATA = yaml.safe_load(BENCHMARK.read_text(encoding="utf-8"))
QUESTIONS = DATA["questions"]


def test_benchmark_mix() -> None:
    assert len(QUESTIONS) >= 40
    counts = Counter(q["category"] for q in QUESTIONS)
    assert counts == {"metric": 15, "rca": 10, "adhoc": 10, "unavailable": 5}
    assert len({q["id"] for q in QUESTIONS}) == len(QUESTIONS)


@pytest.mark.parametrize("q", QUESTIONS, ids=lambda q: q["id"])
def test_question_is_complete(q: dict) -> None:
    expected = q["expected"]
    assert expected["intent"] in ("metric_lookup", "rca", "adhoc")
    if q["category"] == "unavailable":
        assert expected["not_available"] is True and expected["metric_keys"]
        return
    if q["category"] in ("metric", "rca"):
        assert expected["metric_keys"] and expected["period"]
    for query in expected["queries"]:
        assert (QUERIES / query["file"]).is_file()
    assert expected["values"], "run eval.compute_expected"
    assert expected["values"] == numeric_values(expected["rows"])


@pytest.mark.parametrize("name", sorted(p.name for p in QUERIES.glob("*.sql")))
def test_every_expected_query_runs(name: str, synthetic: SyntheticIds) -> None:
    params = {"start": "2018-01-01", "end": "2018-02-28", "prior_start": "2017-11-04",
              "prior_end": "2017-12-31", "cur_start": "2018-02-01", "cur_end": "2018-02-28",
              "base_start": "2018-01-01", "base_end": "2018-01-31", "min_orders": 1}  # fmt: skip
    sql = (QUERIES / name).read_text(encoding="utf-8")
    used = {k: v for k, v in params.items() if f":{k}" in sql}
    run_queries(synthetic.a, [{"file": name, "params": used}])


def test_expected_queries_match_hand_values(synthetic: SyntheticIds) -> None:
    # Dataset A: Jan valid orders o1 150.00 + o2 30.00; Feb o3 100.00 + o5 85.50; o4 (Feb)
    # is cancelled. Bound to A, nothing from dataset B is visible.
    feb = {"start": "2018-02-01", "end": "2018-02-28"}
    assert run_queries(synthetic.a, [{"file": "revenue_total.sql", "params": feb}]) == [[185.5]]
    assert run_queries(synthetic.a, [{"file": "order_count.sql", "params": feb}]) == [[2]]
    rates = run_queries(synthetic.a, [{"file": "cancellation_rate.sql", "params": feb}])
    assert rates == [[pytest.approx(1 / 3, abs=1e-6)]]
    rca = run_queries(synthetic.a, [{"file": "rca_totals.sql", "params": {
        "cur_start": "2018-02-01", "cur_end": "2018-02-28",
        "base_start": "2018-01-01", "base_end": "2018-01-31"}}])  # fmt: skip
    assert rca == [[185.5, 180.0, 5.5, 2, 2]]
