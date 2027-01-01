"""Does the general engine find and repair planted label errors in a fine-tuned language model?

Labels of real questions are falsified at random, so the truth is known. A reviewer is simulated who
restores the true label of every planted error shown and leaves the rest. The plan is a file that is
committed before the run. Every finished case is a file of its own, so a stopped run continues.
"""

from __future__ import annotations

import argparse
import json
import platform
from pathlib import Path
from statistics import mean
from typing import Any

import torch
import yaml

from antibody.ml.experiment import stage
from antibody.workbench import datasets
from antibody.workbench.datasets import Dataset
from antibody.workbench.investigation import Edits, targets_from
from antibody.workbench.language import METHODS, LanguageExperiment, LanguageSettings


def subset(dataset: Dataset, limits: dict[str, int]) -> Dataset:
    """The first records of each split in a fixed pseudo-random order."""
    chosen: set[str] = set()
    for split in datasets.SPLITS:
        rows = sorted(dataset.of(split), key=lambda r: datasets.bucket(r.text, 97))
        chosen |= {r.record_id for r in rows[: limits.get(split)]}
    return datasets.from_records(
        dataset.name,
        [{"id": r.record_id, "text": r.text, "label": r.label, "split": r.split}
         for r in dataset.records if r.record_id in chosen],
    )  # fmt: skip


def measure(
    plan: dict[str, Any], clean: Dataset, base: Path, seed: int, settings: LanguageSettings,
    work: Path, explore: bool,
) -> dict[str, Any]:  # fmt: skip
    truth = {r.record_id: r.label for r in clean.records}
    faulty, planted = datasets.plant_errors(clean, plan["planted_share"], seed)
    wrong = set(planted)
    run = LanguageExperiment(faulty, base, work, settings, "auto")
    before = run.fit()
    facts: dict[str, Any] = {
        "seed": seed, "training_records": len(run.train), "planted": len(wrong),
        "training": run.training, "dev_accuracy": before["dev"]["accuracy"],
    }  # fmt: skip
    if explore:
        return facts | {"seconds": run.seconds}
    targets = targets_from(before["failures"][: plan["targets"]])
    inspected, budget = plan["inspected"], plan["reviewed"]
    precision: dict[str, list[float]] = {m: [] for m in METHODS}
    for target in targets:
        shown = run.investigate([target], shown=len(run.train))["suspects"]
        for m in METHODS:
            first = {s["id"] for s in shown if s["ranks"][m] <= inspected}
            precision[m].append(len(wrong & first) / inspected)
    pooled = run.investigate(targets, shown=len(run.train), verify=plan["removed"])
    lists = {
        m: [s["id"] for s in sorted(pooled["suspects"], key=lambda s: s["ranks"][m])[:budget]]
        for m in METHODS
    }
    lists["doubtful"] = [d["id"] for d in run.doubtful(budget)]
    repairs = {}
    for name, ids in lists.items():
        fixes = {i: truth[i] for i in ids if i in wrong}
        repairs[name] = {"errors_found": len(fixes)}
        if fixes:
            judged = run.judge(run.repair(name, Edits(relabel=fixes)), targets)
            verdict = judged["verdict"]
            repairs[name] |= {
                "accuracy": verdict["after"]["accuracy"], "outcome": verdict["outcome"],
                "reasons": verdict["reasons"], "fixed": verdict["fixed"],
                "broken": verdict["broken"], "targets_fixed": sum(t["fixed"] for t in judged["targets"]),
            }  # fmt: skip
    return facts | {
        "test_accuracy": before["test"]["accuracy"], "test_cases": before["test"]["cases"],
        "precision_of_first": {m: mean(v) for m, v in precision.items()},
        "loss_after_removal": pooled["verification"], "review": repairs, "seconds": run.seconds,
    }  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("model", help="a name in the plan")
    parser.add_argument("base", type=Path, help="directory with its weights")
    parser.add_argument("--work", type=Path, default=Path(".antibody/language-study"))
    args = parser.parse_args()
    plan = yaml.safe_load(args.plan.read_text())
    given = json.loads(Path(f"web/public/lab/{plan['dataset']}.json").read_text())
    clean = subset(datasets.from_records(plan["dataset"], given["records"]), plan["rows"])
    device = torch.cuda.get_device_name() if torch.cuda.is_available() else platform.processor()
    # A plan with a list of settings chooses among them by the dev part and records nothing else.
    explore = "settings" in plan
    chosen_settings = plan["settings"] if explore else [plan["models"][args.model]]
    settings = [LanguageSettings(**s) for s in chosen_settings]
    for seed in plan["seeds"]:
        for k, chosen in enumerate(settings):
            name = f"{args.model}-{'explore' if explore else 'run'}-{seed}-{k}"
            done = stage(
                args.work / "results" / f"{name}.json",
                lambda seed=seed, chosen=chosen: {
                    "model": args.model, "device": device, "torch": torch.__version__,
                    "settings": {"rank": chosen.rank, "alpha": chosen.scale,
                                 "dropout": chosen.dropout, "learning_rate": chosen.learning_rate,
                                 "epochs": chosen.epochs},
                    **measure(plan, clean, args.base, seed, chosen, args.work / "runs", explore),
                },
            )  # fmt: skip
            shown = {
                k: done[k] for k in done if k not in ("training", "settings", "loss_after_removal")
            }
            print(name, done["settings"], json.dumps(shown), flush=True)


if __name__ == "__main__":
    main()
