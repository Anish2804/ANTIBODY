"""The shell and CI entry: exit codes, files written, and refusals."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from antibody import cli
from antibody.workbench import datasets
from antibody.workbench.experiment import Edits, Experiment
from antibody.workbench.models import read as load_model

DATA = "examples/questions.csv"


def run(monkeypatch: pytest.MonkeyPatch, *arguments: str) -> int:
    monkeypatch.setattr(sys, "argv", ["antibody", "lab", *arguments])
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert isinstance(stopped.value.code, int)
    return stopped.value.code


def test_an_accepted_change_exits_zero_and_writes_the_model(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    report, model = tmp_path / "report.json", tmp_path / "model"
    code = run(monkeypatch, "judge", DATA, "--edits", "examples/edits-accepted.json",
               "--out", str(report), "--model-out", str(model), "--include-data")  # fmt: skip
    assert code == 0
    assert capsys.readouterr().out.startswith("ELIGIBLE")
    described, weights = load_model(model)
    assert weights.shape[1] == len(described["labels"])
    assert run(monkeypatch, "replay", str(report)) == 0


def test_a_harmful_change_exits_one_and_writes_no_model(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    code = run(monkeypatch, "judge", DATA, "--edits", "examples/edits-rejected.json",
               "--model-out", str(tmp_path / "model"))  # fmt: skip
    assert code == 1
    assert not (tmp_path / "model").exists()


def test_too_little_evidence_exits_two(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    plan = json.loads(Path("examples/edits-accepted.json").read_text())
    plan["limits"]["min_cases"] = 5000
    (tmp_path / "edits.json").write_text(json.dumps(plan))
    assert run(monkeypatch, "judge", DATA, "--edits", str(tmp_path / "edits.json")) == 2


@pytest.mark.parametrize("plan", [
    {"remove": ["r00001"]}, {"targets": []}, {"targets": [{"text": "a"}]},
    {"targets": [{"text": "a", "label": "top_up_failed"}], "delete": ["r00001"]},
    {"targets": [{"text": "a", "label": "top_up_failed"}], "remove": ["r99999"]},
    {"targets": [{"text": "a", "label": "top_up_failed"}], "limits": {"max_harm": 1}},
])  # fmt: skip
def test_a_bad_plan_exits_three(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, plan: dict[str, object],
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    (tmp_path / "edits.json").write_text(json.dumps(plan))
    assert run(monkeypatch, "judge", DATA, "--edits", str(tmp_path / "edits.json")) == 3
    assert capsys.readouterr().err.splitlines()[-1].startswith("error: ")


def test_missing_data_and_bad_names_exit_three(monkeypatch: pytest.MonkeyPatch) -> None:
    assert run(monkeypatch, "check", "nowhere.csv") == 3
    assert run(monkeypatch, "check", "hf:../secrets") == 3


def test_check_and_run_report_findings(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(monkeypatch, "check", DATA, "--shown", "3") == 0
    assert "does not support" in capsys.readouterr().out
    assert run(monkeypatch, "run", DATA, "--shown", "3", "--verify", "5") == 0
    assert "agreement with retraining" in capsys.readouterr().out


def test_a_report_without_data_cannot_be_replayed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    report = tmp_path / "r.json"
    assert run(monkeypatch, "run", DATA, "--verify", "2", "--out", str(report)) == 0
    assert run(monkeypatch, "replay", str(report)) == 3


def test_a_report_is_copied_into_mlflow_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from antibody.ml import tracking

    report, store = tmp_path / "r.json", tmp_path / "store"
    run(monkeypatch, "judge", DATA, "--edits", "examples/edits-rejected.json", "--out", str(report))
    for said in ("added to", "already in"):
        assert run(monkeypatch, "track", str(report), "--store", str(store)) == 0
        assert said in capsys.readouterr().out
    client = tracking.client(store)
    experiment = client.get_experiment_by_name(tracking.LAB_EXPERIMENT)
    (kept,) = client.search_runs([experiment.experiment_id])
    assert kept.data.tags["outcome.0"] == "REJECT"
    assert kept.data.metrics["test_accuracy"] > 0.85
    assert [f.path for f in client.list_artifacts(kept.info.run_id)] == ["r.json"]


def test_the_python_example_on_the_site_runs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    page = Path("web/src/views/Use.tsx").read_text()
    example = page.split("const PYTHON = `")[1].split("`;")[0]
    (tmp_path / "tickets.csv").write_text(Path(DATA).read_text())
    monkeypatch.chdir(tmp_path)
    exec(example.replace('"refund"', '"top_up_failed"'), {})
    assert capsys.readouterr().out.split()[0] in {"ELIGIBLE", "REJECT", "HOLD"}


def test_the_encoder_runtime_sends_no_usage_data(tmp_path: Path) -> None:
    """With its telemetry on, the runtime writes a device identifier below the cache folder."""
    code = (
        "from pathlib import Path; from antibody.workbench.features import OnnxEncoder\n"
        "try: OnnxEncoder(Path('missing.onnx'), Path('missing.json'))\n"
        "except Exception as error: print(type(error).__name__)"
    )
    env = {k: v for k, v in os.environ.items() if k != "ORT_DISABLE_TELEMETRY"}
    env |= {"HOME": str(tmp_path), "XDG_CACHE_HOME": str(tmp_path / "cache")}
    done = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True
    )
    assert "NoSuchFile" in done.stdout
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []


def test_saved_models_answer_and_are_compared(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    trained = Experiment(datasets.load_file(Path(DATA)))
    trained.fit()
    trained.save(tmp_path / "first")
    (tmp_path / "first.json").write_text(json.dumps(trained.describe_model()))
    plan = json.loads(Path("examples/edits-rejected.json").read_text())
    worse = trained.repair("worse", Edits(relabel=plan["relabel"]))
    trained.save(tmp_path / "second", worse.model)
    wanted = trained.predict(["I lost my card"])[0]
    assert run(monkeypatch, "predict", str(tmp_path / "first.json"), "I lost my card") == 0
    assert capsys.readouterr().out.split("\t")[0] == wanted["answer"]
    limits = tmp_path / "limits.json"
    limits.write_text(json.dumps({"min_cases": 100, "max_broken": 0.03}))
    more = [DATA, "--limits", str(limits)]
    assert (
        run(monkeypatch, "compare", str(tmp_path / "first"), str(tmp_path / "second"), *more) == 1
    )
    assert "BROKEN_ANSWERS" in capsys.readouterr().out
    # The directory and the JSON file hold the same model, so nothing changed.
    assert (
        run(monkeypatch, "compare", str(tmp_path / "first"), str(tmp_path / "first.json"), *more)
        == 1
    )
    assert "REJECT MODEL_CHANGED\n" in capsys.readouterr().out
    limits.write_text('{"max_brokn": 1}')
    assert (
        run(monkeypatch, "compare", str(tmp_path / "first"), str(tmp_path / "second"), *more) == 3
    )
