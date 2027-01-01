"""Repairs of the generated assistant across base models, fault kinds, fault rates and kinds of change.

python -m bench.repair_study PLAN MODEL DIRECTORY --stage grid|arms

``grid`` trains on right labels with every recipe of the plan and scores the development part. ``arms`` runs the
experiment of antibody.ml.experiment for every rate and seed, with the recipe of the plan or, if the plan leaves it
open, the best of the grid. Every finished stage is a file, so a stopped run continues.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import torch
import yaml

from antibody.data.build import materialize
from antibody.ml import training
from antibody.ml.experiment import Lab, Plan, load_inputs, load_plan, run_seed, stage


def at_rate(plan: Plan, rate: float) -> Plan:
    """The plan with every fault made rarer by the same factor."""
    faults = tuple(replace(f, prevalence=f.prevalence * rate) for f in plan.faults)
    return replace(plan, faults=faults)


def correct(cases: dict[str, Any]) -> float:
    return sum(c["correct"] for c in cases.values()) / len(cases)


def grid(lab: Lab, recipes: list[dict[str, Any]], target: Path) -> dict[str, Any]:
    sets = load_inputs(lab)
    done = []
    for index, recipe in enumerate(recipes):
        lab.plan = replace(lab.plan, train=training.TrainConfig.from_json(recipe))
        folder = lab.out / f"grid-{index}"
        arm = lab.train_arm(folder.name, lab.plan.seeds[0], sets["clean"])
        report = json.loads((arm / "train.json").read_text())
        cases = lab.evaluate_arm(arm, "development", sets["development"])["cases"]
        done.append({"recipe": recipe, "development": correct(cases), "seconds": report["seconds"],
                     "last_loss": report["losses"][-1], "steps": report["steps"]})  # fmt: skip
        print("grid", target.stem, done[-1], flush=True)
    return {"runs": done, "chosen": max(done, key=lambda d: d["development"])["recipe"]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("model", help="a name in the plan")
    parser.add_argument("base", type=Path, help="directory with its weights")
    parser.add_argument("--stage", choices=("grid", "arms"), required=True)
    parser.add_argument("--work", type=Path, default=Path(".antibody/repair-study"))
    args = parser.parse_args()
    os.environ["ANTIBODY_BASE_MODEL"] = str(args.base)
    raw = yaml.safe_load(args.plan.read_text())
    plan, data_seed, shape = load_plan(args.plan)
    chosen = raw["models"][args.model]
    plan = replace(plan, base=chosen["name"], base_sha256=chosen["sha256"])
    device = "cuda" if torch.cuda.is_available() else "cpu"
    batch = 64 if device == "cuda" else 16
    results = args.work / "results"
    chosen_by_grid = results / f"{args.model}-grid.json"
    lab: Lab | None = None
    for rate in raw["rates"] if args.stage == "arms" else [1.0]:
        home = args.work / args.model / f"rate-{rate:g}"
        current = at_rate(plan, rate)
        if args.stage == "arms":
            recipe = chosen.get("train") or json.loads(chosen_by_grid.read_text())["chosen"]
            current = replace(current, train=training.TrainConfig.from_json(recipe))
            if plan.anchored is not None:
                # Continuing needs the shape of the adapter it starts from, and gentler steps.
                shared = {k: recipe[k] for k in ("rank", "alpha") if k in recipe}
                rate_of = recipe["learning_rate"] * raw["anchored_share_of_rate"]
                current = replace(
                    current, anchored=replace(plan.anchored, **shared, learning_rate=rate_of)
                )
        stage(home / "manifest.json", lambda home=home, current=current: materialize(
            home / "data", home / "private", data_seed, shape, current.faults))  # fmt: skip
        if lab is None:
            lab = Lab(current, home, device, batch)
        # The loaded base model is kept; only the folders and the plan change.
        lab.plan, lab.data = current, home / "data"
        lab.private, lab.out = home / "private", home / "experiment"
        if args.stage == "grid":
            stage(chosen_by_grid, lambda lab=lab: grid(lab, raw["grid"], chosen_by_grid))
            return
        for seed in plan.seeds:
            started = time.perf_counter()
            selection = run_seed(lab, seed)
            right = {
                arm.name: {
                    split: round(
                        correct(json.loads((arm / f"{split}.json").read_text())["cases"]), 4
                    )
                    for split in ("lockbox", "retention")
                }
                for arm in sorted((lab.out / f"seed-{seed}").iterdir())
                if (arm / "lockbox.json").exists()
            }
            print(args.model, rate, seed, f"{time.perf_counter() - started:.0f} s",
                  torch.cuda.get_device_name() if device == "cuda" else platform.processor(),
                  selection["review"]["gradient"]["relabelled"], "of", selection["planted_total"],
                  json.dumps(right), flush=True)  # fmt: skip


if __name__ == "__main__":
    main()
