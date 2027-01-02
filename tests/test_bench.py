"""The rules that turn measurements into statements."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from bench import compare, load


def a_run(p99: float = 10.0, **changed: Any) -> dict[str, Any]:
    return {
        "read_p50_ms": 5.0, "read_p99_ms": p99, "read_max_ms": 200.0, "reads": 100,
        "statuses": {"200": 100}, "answer_median_seconds": 0.8, "failed_requests": 0,
        "api_peak_mib": 1200, "ready_seconds": 4.0, "cold_recovery_seconds": 5.0, **changed,
    }  # fmt: skip


def test_a_change_counts_only_beyond_the_noise() -> None:
    steady, noisy = [a_run(10), a_run(10.2)], [a_run(10), a_run(30)]
    assert compare.compare(steady, [a_run(13), a_run(13)])["read_p99_ms"]["verdict"] == "worse"
    assert compare.compare(steady, [a_run(7), a_run(7)])["read_p99_ms"]["verdict"] == "better"
    small = compare.compare(steady, [a_run(10.4), a_run(10.5)])
    assert small["read_p99_ms"]["verdict"] == "no clear change"
    assert compare.compare(noisy, [a_run(35)])["read_p99_ms"]["verdict"] == "no clear change"
    failed = compare.compare(steady, [a_run(failed_requests=1)])
    assert failed["failed_requests"]["verdict"] == "worse"


@pytest.mark.parametrize("broken", [{"statuses": {"200": 99}}, {"read_p50_ms": 11.0}])
def test_impossible_measurements_are_refused(tmp_path: Path, broken: dict[str, Any]) -> None:
    path = tmp_path / "steady.json"
    path.write_text(json.dumps({"2027-01-02": {"runs": [a_run(**broken)]}}))
    with pytest.raises(ValueError, match=r"missing|out of order"):
        compare.runs(path)


def test_recorded_runs_are_complete_and_can_be_drawn() -> None:
    evidence = Path(__file__).parents[1] / "evidence"
    sets = {p.name: compare.runs(p) for p in sorted(evidence.glob("steady*.json"))}
    assert all(len(side) == 5 for side in sets.values())
    assert compare.plot(sets).count("<circle") == 5 * len(sets)


def test_percentiles_need_enough_samples() -> None:
    assert load.percentiles([1.0] * 19) == {}
    assert load.percentiles([1.0] * 1000).keys() == {"p50_ms", "p95_ms", "p99_ms"}
    assert "p99.9_ms" in load.percentiles([1.0] * 100_000)
    assert "p99.9_ms" not in load.percentiles([1.0] * 50_000)
