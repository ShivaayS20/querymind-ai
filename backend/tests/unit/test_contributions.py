"""Segment contributions and factor ranking (spec 8 steps 3 and 5)."""

from decimal import Decimal

import pytest

from app.rca.engine import OTHER, RcaError, contributions, rank_factors

D = Decimal
TOL = D("0.01")


def row(segment, r0, r1, n0=1, n1=1) -> dict:
    return {"segment": segment, "r0": D(r0), "r1": D(r1), "n0": n0, "n1": n1}


def test_segments_sum_to_delta_with_shares() -> None:
    rows = [row("A", 100, 150, 2, 3), row("B", 50, 40), row("C", 0, 20, 0, 1)]
    result = contributions("region", rows, D(60), 10, TOL)
    segs = {s["segment"]: s for s in result["segments"]}
    assert [s["segment"] for s in result["segments"]] == ["A", "C", "B"]  # by |ΔR_s|
    assert sum(s["delta"] for s in result["segments"]) == D(60)
    assert segs["A"]["share"] == D(50) / D(60)
    assert segs["B"]["share"] == D(-10) / D(60)
    # The segment's own order and AOV change: A 2 orders x 50 -> 3 orders x 50.
    assert (segs["A"]["orders_change"], segs["A"]["aov0"], segs["A"]["aov1"]) == (1, 50, 50)
    assert segs["A"]["aov_change"] == 0
    assert segs["C"]["aov0"] is None and segs["C"]["aov_change"] is None
    assert result["other"] is None


def test_share_above_100_percent_with_offsetting_segments() -> None:
    result = contributions("category", [row("A", 0, 200), row("B", 100, 0)], D(100), 10, TOL)
    segs = {s["segment"]: s for s in result["segments"]}
    assert segs["A"]["share"] == D(2)  # 200%
    assert segs["B"]["share"] == D(-1)


def test_other_groups_segments_beyond_top_n() -> None:
    rows = [row(f"S{i:02d}", 0, i) for i in range(1, 14)]  # 13 segments, deltas 1..13
    total = D(sum(range(1, 14)))
    result = contributions("state", rows, total, 10, TOL)
    assert len(result["segments"]) == 10
    assert [s["segment"] for s in result["segments"]][:2] == ["S13", "S12"]
    other = result["other"]
    assert other["segment"] == OTHER and other["grouped_segments"] == 3
    assert other["delta"] == D(1 + 2 + 3) and other["revenue1"] == D(6)
    assert other["share"] == D(6) / total
    assert sum(s["delta"] for s in result["segments"]) + other["delta"] == total


def test_segments_not_summing_to_delta_raise() -> None:
    with pytest.raises(RcaError, match="sum"):
        contributions("region", [row("A", 100, 150)], D(60), 10, TOL)


def test_null_segment_is_unknown() -> None:
    result = contributions("region", [row(None, 0, 5)], D(5), 10, TOL)
    assert result["segments"][0]["segment"] == "unknown"


def test_offsets_are_separated_from_contributors() -> None:
    delta = D(-100)
    region = contributions(
        "region", [row("SE", 300, 180), row("NE", 50, 70), row("S", 10, 10)], delta, 10, TOL
    )
    category = contributions(
        "category", [row("toys", 200, 130), row("books", 0, -30)], delta, 10, TOL
    )
    contributors, offsets = rank_factors([region, category], delta)
    assert [(f["dimension"], f["segment"]) for f in contributors] == [
        ("region", "SE"),  # -120
        ("category", "toys"),  # -70
        ("category", "books"),  # -30
    ]
    assert [(f["dimension"], f["segment"], f["delta"]) for f in offsets] == [
        ("region", "NE", D(20))
    ]
    assert all(f["segment"] != "S" for f in contributors + offsets)  # no change -> neither


def test_other_is_never_a_factor() -> None:
    rows = [row(f"S{i:02d}", 0, i) for i in range(1, 14)]
    result = contributions("state", rows, D(sum(range(1, 14))), 10, TOL)
    contributors, _ = rank_factors([result], D(sum(range(1, 14))))
    assert len(contributors) == 10 and OTHER not in {f["segment"] for f in contributors}


def test_zero_delta_gives_no_shares_and_no_factors() -> None:
    result = contributions("region", [row("A", 100, 120), row("B", 100, 80)], D(0), 10, TOL)
    assert all(s["share"] is None for s in result["segments"])
    assert rank_factors([result], D(0)) == ([], [])
