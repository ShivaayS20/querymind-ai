"""Compute the benchmark's expected values from the hand-written SQL (spec 15).

    python -m eval.compute_expected --dataset <id>

Each question's `expected.queries` run as app_rw in a read-only transaction with
app.dataset_id bound, so RLS limits every core table to the dataset. The result rows and
their numeric values are written back into eval/benchmark.yaml (the header comment kept).
"""

import argparse
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import text

from app.db import app_engine, dataset_transaction

EVAL_DIR = Path(__file__).resolve().parent
BENCHMARK = EVAL_DIR / "benchmark.yaml"
QUERIES = EVAL_DIR / "expected_queries"


def _cell(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(round(value, 6))
    if isinstance(value, date):
        return value.isoformat()
    return value


def numeric_values(rows: list[list[Any]]) -> list[float]:
    return [
        float(v)
        for row in rows
        for v in row
        if isinstance(v, int | float) and not isinstance(v, bool)
    ]


def run_queries(dataset_id: int, queries: list[dict[str, Any]]) -> list[list[Any]]:
    rows: list[list[Any]] = []
    with dataset_transaction(app_engine(), dataset_id, read_only=True) as conn:
        for query in queries:
            sql = (QUERIES / query["file"]).read_text(encoding="utf-8")
            result = conn.execute(text(sql), query.get("params", {}))
            rows += [[_cell(v) for v in row] for row in result]
    return rows


def header(path: Path) -> str:
    lines = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("#"):
            break
        lines.append(line)
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dataset", type=int, required=True)
    parser.add_argument("--benchmark", type=Path, default=BENCHMARK)
    args = parser.parse_args()

    data = yaml.safe_load(args.benchmark.read_text(encoding="utf-8"))
    for question in data["questions"]:
        expected = question["expected"]
        if not expected.get("queries"):
            continue
        rows = run_queries(args.dataset, expected["queries"])
        expected["rows"] = rows
        expected["values"] = numeric_values(rows)
        print(f"{question['id']}: {rows}")
    data["computed_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    data["dataset_id"] = args.dataset
    body = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100)
    args.benchmark.write_text(header(args.benchmark) + body, encoding="utf-8")


if __name__ == "__main__":
    main()
