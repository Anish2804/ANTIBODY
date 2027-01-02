"""The general engine on real text: numerics, attribution against retraining, repair, and bad input."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from antibody.workbench import (
    Dataset,
    DatasetError,
    Experiment,
    Limits,
    Settings,
    datasets,
    head,
    models,
)
from antibody.workbench import gate as gates
from antibody.workbench.experiment import Edits, Target, targets_from
from antibody.workbench.features import WordStatistics, words
from antibody.workbench.models import read as load_model

FIXTURE = json.loads(Path("web/tests/fixtures/lab.json").read_text())


def close(found: Any, expected: Any, path: str = "") -> None:
    if isinstance(expected, dict):
        for key, value in expected.items():
            if key not in ("gradient_norm", "steps", "solver_residual"):
                close(found[key], value, f"{path}.{key}")
    elif isinstance(expected, list):
        assert len(found) == len(expected), path
        for i, value in enumerate(expected):
            close(found[i], value, f"{path}[{i}]")
    elif isinstance(expected, float):
        assert found == pytest.approx(expected, rel=1e-6, abs=1e-6), path
    else:
        assert found == expected, path


@pytest.fixture(scope="module")
def dataset() -> Dataset:
    return datasets.build("fixture", FIXTURE["input"]["rows"], seed=3)


@pytest.fixture(scope="module")
def fitted(dataset: Dataset) -> Experiment:
    run = Experiment(dataset, Settings(l2=0.5))
    run.fit()
    return run


def small_problem(seed: int = 0) -> tuple[head.Problem, head.Array]:
    rng = np.random.default_rng(seed)
    x = head.with_bias(rng.normal(size=(30, 4)))
    problem = head.Problem(x, rng.integers(0, 3, 30), 3, 0.3, rng.uniform(0.5, 2, 30))
    return problem, rng.normal(size=(5, 3))


def test_results_match_the_fixture_shared_with_the_browser() -> None:
    from scripts.lab_fixture import results

    found = json.loads(json.dumps(results(FIXTURE["input"])))
    expected = json.loads(json.dumps(FIXTURE["expected"]))
    # The last bits of trained weights depend on the processor, and the identity covers every bit.
    first, second = found["comparison"].pop("models")
    assert first != second
    del expected["comparison"]["models"]
    close(found, expected)


def test_a_stored_model_has_the_same_identity_everywhere() -> None:
    stored = FIXTURE["identity"]
    model = models.Classifier(*models.check(stored["model"]))
    assert model.fingerprint == stored["fingerprint"]


def test_gradient_and_curvature_match_finite_differences() -> None:
    problem, w = small_problem()
    rng = np.random.default_rng(1)
    for _ in range(5):
        v, h = rng.normal(size=w.shape), 1e-5
        slope = (problem.objective(w + h * v) - problem.objective(w - h * v)) / (2 * h)
        assert (problem.gradient(w) * v).sum() == pytest.approx(slope, rel=1e-6)
        bend = (problem.gradient(w + h * v) - problem.gradient(w - h * v)) / (2 * h)
        np.testing.assert_allclose(problem.curvature(w)(v), bend, rtol=1e-5, atol=1e-6)


def test_fit_reaches_the_same_optimum_from_any_start() -> None:
    problem, w = small_problem()
    a, b = head.fit(problem), head.fit(problem, 5 * w)
    np.testing.assert_allclose(a.weights, b.weights, atol=1e-5)
    assert a.gradient_norm < 1e-5


def test_influence_is_the_derivative_of_retraining() -> None:
    """For a tiny change of one record's weight the estimate must be exact, not merely correlated."""
    from antibody.workbench import attribution

    problem, _ = small_problem()
    weights = head.fit(problem).weights
    query, answer = head.with_bias(np.array([[0.3, -1.0, 0.2, 0.7]])), [1]
    scores, _ = attribution.score(
        "influence", problem, weights, query, answer, [str(i) for i in range(30)]
    )
    for i in (0, 7, 29):
        step = 1e-3
        losses = []
        for sign in (1, -1):
            importance = problem.importance.copy()
            importance[i] += sign * step
            changed = head.Problem(
                problem.features, problem.targets, problem.classes, problem.l2, importance
            )
            losses.append(attribution.query_loss(query, answer, head.fit(changed).weights))
        slope = (losses[0] - losses[1]) / (2 * step)
        # The score describes the record's present weight being taken away.
        assert scores[i] == pytest.approx(slope * problem.importance[i], rel=1e-3, abs=1e-7)


def test_influence_predicts_retraining_and_beats_every_baseline(fitted: Experiment) -> None:
    targets = targets_from(fitted.failures()[:3])
    check = fitted.investigate(targets, verify=30)["verification"]
    assert check["agreement"]["pearson"] > 0.95
    assert check["agreement"]["spearman"] > 0.9
    drop = check["removing_top"]
    assert drop["influence"] < 0
    assert all(drop["influence"] < drop[m] for m in drop if m != "influence")


def test_planted_errors_rank_far_above_chance(dataset: Dataset) -> None:
    planted, ids = datasets.plant_errors(dataset, 0.1, 5)
    run = Experiment(planted, Settings(l2=0.5))
    run.fit()
    found = {d["id"] for d in run.doubtful(len(ids))}
    share = len(ids) / len(run.train)
    assert len(found & set(ids)) / len(ids) > 5 * share


def test_repair_changes_the_candidate_and_never_the_original(fitted: Experiment) -> None:
    target = targets_from(fitted.failures()[:1])
    before = fitted._fitted().copy()
    candidate = fitted.repair("teach", Edits(add=((target[0].text, target[0].label),)))
    np.testing.assert_array_equal(before, fitted._fitted())
    assert candidate.training["relative_change"] > 1e-4
    judged = fitted.judge(candidate, target)
    assert judged["targets"][0]["probability_after"] > judged["targets"][0]["probability_before"]


def test_a_repair_that_does_nothing_is_rejected(fitted: Experiment) -> None:
    record = fitted.train[0]
    same = fitted.repair("same", Edits(relabel={record.record_id: record.label}))
    verdict = fitted.judge(same, [Target(record.text, record.label)])["verdict"]
    assert verdict["outcome"] == "REJECT"
    assert verdict["reasons"][0] == "MODEL_CHANGED"


def test_a_test_question_in_the_repair_is_rejected(fitted: Experiment) -> None:
    hidden = fitted.test[0]
    edits = Edits(add=((f"  {hidden.text.upper()} ", hidden.label),))
    verdict = fitted.judge(fitted.repair("leak", edits), [Target(hidden.text, hidden.label)])
    assert "NO_TEST_CASE_IN_TRAINING" in verdict["verdict"]["reasons"]


@pytest.mark.parametrize(
    ("edits", "code"),
    [
        ({}, "NO_EDITS"),
        ({"remove": ["r1"], "relabel": {"r1": "x"}}, "CONTRADICTORY_EDITS"),
        ({"remove": ["nope"]}, "UNKNOWN_RECORD"),
        ({"weight": {"r1": -1}}, "BAD_WEIGHT"),
        ({"add": [["text", "no such label"]]}, "UNKNOWN_LABEL"),
    ],
)
def test_bad_edits_are_refused(fitted: Experiment, edits: dict[str, Any], code: str) -> None:
    with pytest.raises(DatasetError) as error:
        fitted.repair("bad", Edits.from_json(edits))
    assert error.value.code == code


def verdict(before: list[int], after: list[int], limits: Limits) -> dict[str, Any]:
    truth = np.zeros(len(before), dtype=np.int64)

    def p(right: list[int]) -> Any:
        return np.array([[0.9, 0.1] if r else [0.1, 0.9] for r in right])

    return gates.judge(p(before), p(after), truth, ["a", "b"], limits, targets_fixed=1, targets=1,
                       leaked=0, changed=True)  # fmt: skip


def test_gate_holds_small_samples_and_rejects_harm() -> None:
    assert verdict([1] * 300, [1] * 300, Limits())["outcome"] == "ELIGIBLE"
    assert verdict([1] * 150, [1] * 150, Limits())["outcome"] == "HOLD"
    assert verdict([1] * 300, [1] * 290 + [0] * 10, Limits())["outcome"] == "REJECT"
    one_lost = verdict([1] * 300, [1] * 299 + [0], Limits(protected_label="a"))
    assert one_lost["reasons"] == ["PROTECTED_LABEL"]


def test_formats_give_the_same_records(tmp_path: Path) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    rows = [{"text": f"text {i}, “quoted” प्रश्न", "label": "ab"[i % 2]} for i in range(60)]
    (tmp_path / "a.json").write_text(json.dumps(rows))
    (tmp_path / "a.jsonl").write_text("\n".join(map(json.dumps, rows)))
    (tmp_path / "a.csv").write_text(
        "text,label\n" + "".join(f'"{r["text"]}",{r["label"]}\n' for r in rows)
    )
    pq.write_table(pa.Table.from_pylist(rows), tmp_path / "a.parquet")
    prints = {datasets.load_file(p).fingerprint for p in tmp_path.iterdir()}
    assert len(prints) == 1


@pytest.mark.parametrize(
    ("data", "kind", "code"),
    [
        (b"\xff\xfe\x00", "csv", "NOT_UTF8"),
        (b"[" * 100_000, "json", "MALFORMED_JSON"),
        (b"[1, 2]", "json", "NOT_A_TABLE"),
        (b"PAR1 not really", "parquet", "MALFORMED_PARQUET"),
        (b"cos\nsystem\n(S'true'\ntR.", "pkl", "UNSUPPORTED_FORMAT"),
        (b"x" * (datasets.MAX_BYTES + 1), "csv", "FILE_TOO_LARGE"),
        (b"text,label\n", "csv", "EMPTY"),
    ],
)
def test_hostile_files_are_refused(data: bytes, kind: str, code: str) -> None:
    with pytest.raises(DatasetError) as error:
        datasets.read_rows(data, kind)
    assert error.value.code == code


def test_a_compressed_bomb_is_refused_before_it_is_unpacked() -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    sink = pa.BufferOutputStream()
    table = pa.table({"text": ["a" * 1000] * 50_001, "label": ["b"] * 50_001})
    pq.write_table(table, sink, compression="zstd")
    with pytest.raises(DatasetError, match="at most"):
        datasets.read_rows(sink.getvalue().to_pybytes(), "parquet")


def test_unusable_rows_are_reported_and_duplicates_share_a_split() -> None:
    rows: list[dict[str, Any]] = [{"text": f"row {i}", "label": "ab"[i % 2]} for i in range(80)]
    rows += [{"text": None, "label": "a"}, {"text": "no label", "label": ""}]
    rows += [{"text": "ROW  1", "label": "a"}]
    found = datasets.build("x", rows)
    summary = found.summary()
    assert summary["problems"] == {"MISSING_TEXT": 1, "MISSING_LABEL": 1}
    assert summary["duplicates"] == 1
    assert summary["crossing_splits"] == 0
    assert len(summary["conflicts"]) == 1


def test_words_keep_devanagari_and_statistics_ignore_rare_terms() -> None:
    assert words("मेरा पैसा, NaN-value!") == ["मेरा", "पैसा", "nan", "value"]
    statistics = WordStatistics()
    statistics.fit(["a b", "a c"])
    assert statistics.vocabulary == ["a"]
    assert statistics.transform(["zzz"]).nnz == 0


def test_a_saved_model_loads_without_pickle(fitted: Experiment, tmp_path: Path) -> None:
    fitted.save(tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["head.safetensors", "model.json"]
    described, weights = load_model(tmp_path)
    np.testing.assert_array_equal(weights, fitted._fitted())
    described["labels"].pop()
    (tmp_path / "model.json").write_text(json.dumps(described))
    with pytest.raises(DatasetError):
        load_model(tmp_path)


def test_bootstrap_matches_the_standard_error() -> None:
    values = np.array([1.0] * 30 + [0.0] * 170)
    low, high = gates.mean_interval(values)
    half = 1.96 * math.sqrt(0.15 * 0.85 / 200)
    assert low == pytest.approx(0.15 - half, abs=0.012)
    assert high == pytest.approx(0.15 + half, abs=0.012)


def test_a_saved_model_has_one_identity_in_both_runtimes() -> None:
    """The same value stands in web/tests/lab.spec.ts."""
    given = {
        "format": "antibody.classifier/1", "labels": ["a", "b"], "features": {"kind": "words", "terms": 1},
        "vocabulary": ["é"], "idf": [1.5], "weights": [[1, -1], [0, 0.1]],
    }  # fmt: skip
    assert (
        models.fingerprint(*models.check(given))
        == "d14d8bd8e8fd3a318e1f8a1250b893acb183f3f76081827d845f2a98f0238b52"
    )
    for change in ({"labels": ["a"]}, {"weights": [[1, -1]]}, {"weights": [[1, None], [0, 0]]},
                   {"idf": [1, 2]}, {"vocabulary": [1]}, {"features": {"kind": "encoder"}}):  # fmt: skip
        with pytest.raises(DatasetError) as refused:
            models.check(given | change)
        assert refused.value.code == "UNKNOWN_MODEL"


def test_parquet_leaves_out_columns_that_hold_no_text() -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    sink = pa.BufferOutputStream()
    table = pa.table({
        "text": ["good", "bad"], "label": [1, 0], "picture": [b"\x00" * 50, b"\x01"],
        "scores": [[0.1], [0.2, 0.3]],
    })  # fmt: skip
    pq.write_table(table, sink, row_group_size=1)
    rows = datasets.read_rows(sink.getvalue().to_pybytes(), "parquet")
    assert rows == [{"text": "good", "label": 1}, {"text": "bad", "label": 0}]
