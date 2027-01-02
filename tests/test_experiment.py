"""The whole experiment from the command line: real training, gradients, rankings, review and report.

The base is a tiny random model, which cannot answer. Its answers are therefore written by a rule: each
adapter repeats what the labels it was trained on say. Nothing here measures the quality of a method.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import yaml

from antibody import cli
from antibody.data.build import read_jsonl
from antibody.ml import experiment, lm, retrieval

pytestmark = pytest.mark.model

ARMS = (*experiment.ARMS, *experiment.ANCHORED_ARMS, *experiment.PROMPT_ARMS, *experiment.MORE_ARMS)
STEP = {"rank": 4, "learning_rate": 1e-3, "epochs": 1, "batch_size": 16, "warmup_steps": 2}
PLAN = {
    "data_seed": 11, "seeds": [0], "review_budget": 24, "max_incidents": 8, "quarantine": 6,
    "arms": list(ARMS), "train": STEP, "anchored": {**STEP, "anchor_weight": 1.0},
    "updates": [{"name": "mixed", "review": "gradient+bm25", "shares": [0.5, 1.0],
                 "recipe": {**STEP, "anchor_weight": 1.0}}],
    "data": {"products": [3, 2, 1, 1, 1], "items": [4, 2, 1, 1, 1]},
}  # fmt: skip


class WordVectors:
    def __init__(self, _path: Path) -> None: ...

    def encode(self, texts: Sequence[str]) -> Any:
        found = np.zeros((len(texts), 64), dtype=np.float32)
        for row, text in zip(found, texts, strict=True):
            for word in retrieval.tokenize(text):
                row[sum(word.encode()) % 64] += 1
        return found / np.linalg.norm(found, axis=1, keepdims=True)


@pytest.fixture
def antibody(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    from tests.test_ml import fresh_tiny

    home, plan = tmp_path / "home", tmp_path / "plan.yaml"
    plan.write_text(yaml.safe_dump(PLAN))
    loaded: list[str] = []
    load_arm = experiment.Lab.load_arm

    def remember(lab: experiment.Lab, directory: Path) -> Any:
        loaded.append(directory.name)
        return load_arm(lab, directory)

    def answer(_model: Any, _tokenizer: Any, prompts: Sequence[str], **_: Any) -> list[str]:
        rows = [r for p in home.rglob("*.jsonl") for r in read_jsonl(p) if "train" not in p.name]
        right = {r.prompt: r.answer for r in rows}
        # A prompt with rules or examples still ends with the question.
        known = [right.get(p) or next(a for q, a in right.items() if p.endswith(q.split("\n", 1)[1]))
                 for p in prompts]  # fmt: skip
        if loaded[-1] == "faulty":
            known = [a.replace("business_days", "calendar_days") for a in known]
        return known

    monkeypatch.setenv("ANTIBODY_HOME", str(home))
    monkeypatch.setattr(experiment.Lab, "load_arm", remember)
    monkeypatch.setattr(lm, "generate", answer)
    monkeypatch.setattr(lm, "load_base", lambda *_, **__: fresh_tiny().unload())
    monkeypatch.setattr(retrieval, "Encoder", WordVectors)

    def run(*arguments: str) -> None:
        monkeypatch.setattr(sys, "argv", ["antibody", *arguments, "--plan", str(plan)])
        with pytest.raises(SystemExit) as ended:
            cli.main()
        assert ended.value.code in (None, 0), ended.value.code

    return run


def test_the_experiment_runs_resumes_and_reports(
    antibody: Callable[..., None], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, out = tmp_path / "home/experiment/seed-0", tmp_path / "evidence.json"
    antibody("data")
    with pytest.raises(AssertionError, match="no finished seed"):
        antibody("report", "--out", str(out))

    antibody("experiment", "--threads", "2")
    selection = json.loads((root / "selection.json").read_text())
    for name in experiment.SELECTORS:
        assert selection["review"][name]["inspected"] == PLAN["review_budget"]
    assert selection["review"]["two_rounds"]["inspected"] <= PLAN["review_budget"]
    assert selection["quarantined"] == PLAN["quarantine"]
    assert selection["incident_funnel"]["failing"] >= selection["incident_funnel"]["selected"] > 0
    for arm in (*ARMS, "faulty", "update-mixed", "update-mixed-0.5"):
        assert (root / arm / "lockbox.json").exists(), arm

    # A second start finds every stage finished and trains nothing.
    def refuse(*_: Any, **__: Any) -> None:
        raise AssertionError("trained again")

    monkeypatch.setattr(experiment.training, "train", refuse)
    antibody("experiment", "--seed", "0", "--threads", "2")
    assert json.loads((root / "selection.json").read_text()) == selection

    antibody("report", "--out", str(out))
    evidence = json.loads(out.read_text())
    shown = evidence["showcase"]
    assert "calendar_days" in shown["observed"]
    assert "business_days" in shown["expected"]
    analysis = evidence["analysis"]
    # Every arm but the faulty one answers by the right labels, so the gain is the share of wrong units.
    wrong = np.mean([c == "0" for c, case in zip(evidence["runs"]["0"]["faulty"]["lockbox"],
                                               evidence["cases"]["lockbox"], strict=True) if case["target"]])  # fmt: skip
    assert analysis["primary"]["gain"] == pytest.approx(wrong)
    assert analysis["gradient_against"]["repair-random"]["gain"] == 0
    # The report holds outcomes for each hidden case, never its text.
    hidden = read_jsonl(tmp_path / "home/private/lockbox.jsonl")
    assert not any(row.prompt in out.read_text() for row in hidden)


def test_changed_data_does_not_continue_an_old_run(
    antibody: Callable[..., None], tmp_path: Path
) -> None:
    antibody("data")
    plan, _, _ = experiment.load_plan(tmp_path / "plan.yaml")
    lab = experiment.Lab(plan, tmp_path / "home")
    rows = read_jsonl(lab.data / "train_faulty.jsonl")[:16]
    lab.train_arm("faulty", 0, rows)
    with pytest.raises(RuntimeError, match="different data"):
        lab.train_arm("faulty", 0, rows[:8])


@pytest.mark.parametrize("arms", [["unheard-of"], ["repair-anchored"]])
def test_a_plan_that_cannot_run_is_refused(arms: list[str], tmp_path: Path) -> None:
    plan = {k: v for k, v in PLAN.items() if k != "anchored"} | {"arms": arms}
    (tmp_path / "plan.yaml").write_text(yaml.safe_dump(plan))
    with pytest.raises(ValueError, match="cannot run arms"):
        experiment.load_plan(tmp_path / "plan.yaml")
