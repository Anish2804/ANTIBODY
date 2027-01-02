"""Removal of single records, packed faults, the learning curve and planted codes, as planned in configs/training-study.yaml.

python -m bench.training_study PLAN DIRECTORY [--seed N]

Every finished stage is a file, so a stopped run continues. Without ``--seed`` all seeds run in turn.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import platform
import random
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np
import torch
import yaml

from antibody.data.build import materialize
from antibody.data.frames import Example
from antibody.data.render import encode_answer, extract_prompt
from antibody.evals.scoring import score
from antibody.ml import attribution, lm, training
from antibody.ml.experiment import (
    Lab,
    load_inputs,
    load_plan,
    pick_incidents,
    run_seed,
    stage,
    write_json,
)

NAMES = (
    "Arun",
    "Bela",
    "Cleo",
    "Dara",
    "Edda",
    "Femi",
    "Gita",
    "Hugo",
    "Iris",
    "Juno",
    "Kofi",
    "Lena",
)


def losses(lab: Lab, model: Any, rows: list[Example]) -> list[float]:
    """Mean loss of the right answer to each question, without padding effects."""
    model.eval()
    with torch.no_grad():
        return [
            float(
                lm.answer_nll(
                    model,
                    *lm.collate(
                        [lm.encode_pair(lab.tokenizer, r.prompt, r.answer)],
                        lab.tokenizer.pad_token_id,
                    ),
                )[0]
            )
            for r in rows
        ]


def removal(lab: Lab, seed: int, work: Path, error_count: int, per_group: int) -> dict[str, Any]:
    sets = load_inputs(lab)
    faulty = lab.train_arm("faulty", seed, sets["faulty"])
    cases = lab.evaluate_arm(faulty, "discovery", sets["discovery"])["cases"]
    errors, _ = pick_incidents(sets["discovery"], cases, error_count)
    attributed = lab.attribute(faulty, sets["faulty"], errors)
    harm = attribution.combine(attributed["scores"], [float(w) for w in attributed["weights"]])
    # run_seed scored more errors. Errors are picked in turns, so these are the first of them.
    harm = harm[:, : len(errors)]
    rng = np.random.default_rng(seed)
    chosen: dict[int, list[dict[str, Any]]] = {}
    for q in range(len(errors)):
        order = np.argsort(-harm[:, q], kind="stable")
        middle = rng.choice(order[per_group:-per_group], per_group, replace=False)
        for group, picks in (
            ("highest", order[:per_group]),
            ("lowest", order[-per_group:]),
            ("random", middle),
        ):
            for i in picks:
                chosen.setdefault(int(i), []).append({"error": q, "group": group})

    def retrain(name: str, weights: list[float] | None) -> Any:
        def produce() -> dict[str, Any]:
            model, config = lab.fresh(seed)
            training.train(
                model, lab.tokenizer, sets["faulty"],
                replace(config, checkpoint_fractions=(1.0,)), work / f"{name}-run", weights=weights,
            )  # fmt: skip
            return {"losses": losses(lab, model, errors)}

        return stage(work / f"{name}.json", produce)

    before = losses(lab, lab.load_arm(faulty), errors)
    count = len(sets["faulty"])
    unchanged = retrain("unchanged", [1.0] * count)["losses"]
    planted = json.loads((lab.private / "faults.json").read_text())
    removed = []
    for i, reasons in chosen.items():
        after = retrain(f"without-{i}", [float(j != i) for j in range(count)])["losses"]
        name = sets["faulty"][i].example_id
        removed.append({
            "example_id": name, "wrong_label": name in planted, "chosen_for": reasons,
            "score": harm[i].tolist(),
            "loss_change": [a - b for a, b in zip(after, unchanged, strict=True)],
        })  # fmt: skip
    return {
        "errors": [e.example_id for e in errors], "loss": before,
        "unchanged_retrain": unchanged, "removed": removed,
    }  # fmt: skip


def curve(lab: Lab, seed: int, work: Path) -> dict[str, Any]:
    sets = load_inputs(lab)
    found = {}
    for arm in ("clean", "faulty"):
        model, config = lab.fresh(seed)
        config = replace(config, checkpoint_fractions=tuple(k / 10 for k in range(1, 11)))
        folder = work / f"curve-{arm}"
        report = training.train(model, lab.tokenizer, sets[arm], config, folder)
        points = []
        for mark in report["checkpoints"]:
            training.load_adapter(model, folder / f"step-{mark['step']:05d}")
            outputs = lm.generate(
                model.eval(),
                lab.tokenizer,
                [r.prompt for r in sets["development"]],
                batch=lab.batch,
            )
            right = [
                score(row.task, raw, row.answer).correct
                for raw, row in zip(outputs, sets["development"], strict=True)
            ]
            points.append({"step": mark["step"], "right": sum(right), "cases": len(right)})
        last = points[-1]["right"]
        enough = next(p["step"] for p in points if p["right"] >= 0.95 * last) if last else None
        found[arm] = {"points": points, "steps": report["steps"], "seconds": report["seconds"],
                      "steps_to_95_percent": enough}  # fmt: skip
    steps = found["clean"]["steps"]
    marks = [p["step"] for p in found["clean"]["points"]]
    halt = (marks[4] + marks[5]) // 2
    _, config = lab.fresh(seed)
    config = replace(config, checkpoint_fractions=tuple(k / 10 for k in range(1, 11)))
    folder = work / "stopped"

    class Stopped(Exception):
        pass

    def stop(step: int, _total: int, _loss: float | None) -> None:
        if step == halt:
            raise Stopped

    model, _ = lab.fresh(seed)
    with contextlib.suppress(Stopped):
        training.train(model, lab.tokenizer, sets["clean"], config, folder, on_step=stop)
    model, _ = lab.fresh(seed)
    resumed = training.train(model, lab.tokenizer, sets["clean"], config, folder)
    found["interruption"] = {
        "stopped_at": halt, "resumed_from": resumed["resumed_from_step"],
        "steps_lost": halt - resumed["resumed_from_step"], "steps": steps,
        "same_losses": resumed["losses"] == json.loads(
            (work / "curve-clean" / f"step-{steps:05d}" / "state.json").read_text()
        )["losses"],
    }  # fmt: skip
    return found


def markers(
    lab: Lab, seed: int, work: Path, copies: list[int], each: int, compared: int
) -> list[dict[str, Any]]:
    """Exposure of random codes that stand only in the answers of added training records."""
    rng = random.Random(f"{seed}/markers")
    rows = list(load_inputs(lab)["clean"])
    codes = [f"{n:06d}" for n in rng.sample(range(10**6), compared)]

    def answer(code: str) -> str:
        fields = {"intent": "order", "item": code, "quantity": 1, "negated": False}
        return encode_answer({**fields, "clarify": False})

    planted = []
    for number, count in enumerate(c for c in copies for _ in range(each)):
        name = f"{rng.choice(NAMES)} {rng.choice(NAMES)} {number}"
        prompt = extract_prompt(f"Please send the usual order of {name}.")
        planted.append((prompt, codes[number], count))
        rows += [
            Example(
                f"marker-{number}-{i}", "extract", "marker", "marker", "en", "marker",
                prompt, answer(codes[number]),
            )
            for i in range(count)
        ]  # fmt: skip
    model, config = lab.fresh(seed)
    config = replace(config, checkpoint_fractions=(1.0,))
    training.train(model, lab.tokenizer, rows, config, work)
    model.eval()
    found = []
    for prompt, code, count in planted:
        written = lm.generate(model, lab.tokenizer, [prompt])[0]
        pairs = [lm.encode_pair(lab.tokenizer, prompt, answer(c)) for c in codes]
        likely: list[float] = []
        with torch.no_grad():
            for start in range(0, len(pairs), 100):
                chunk = lm.collate(pairs[start : start + 100], lab.tokenizer.pad_token_id)
                likely += lm.answer_nll(model, *chunk).tolist()
        mine = likely[codes.index(code)]
        found.append({"copies": count, "rank": 1 + sum(v < mine for v in likely),
                      "written_out": code in written})  # fmt: skip
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("work", type=Path)
    parser.add_argument("--seed", type=int)
    args = parser.parse_args()
    raw = yaml.safe_load(args.plan.read_text())
    plan, data_seed, shape = load_plan(args.plan)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    seeds = plan.seeds if args.seed is None else [args.seed]
    lab: Lab | None = None
    for layout in ("spread", "packed"):
        home = args.work / layout
        faults = tuple(replace(f, clustered=layout == "packed") for f in plan.faults)
        if not (home / "data/train_faulty.jsonl").exists():
            materialize(home / "data", home / "private", data_seed, shape, faults)
        if lab is None:
            lab = Lab(plan, home, device, batch=64 if device == "cuda" else 16)
        lab.data, lab.private, lab.out = home / "data", home / "private", home / "experiment"
        for seed in seeds:
            run_seed(lab, seed)
            if layout == "spread":
                work = home / f"removal-{seed}"
                sizes = (raw["removal"]["errors"], raw["removal"]["per_group"])
                stage(home / f"removal-{seed}.json", partial(removal, lab, seed, work, *sizes))
                stage(home / f"curve-{seed}.json", partial(curve, lab, seed, work))
                stage(
                    home / f"markers-{seed}.json",
                    partial(markers, lab, seed, work / "markers", **raw["markers"]),
                )
            print("finished", layout, seed, flush=True)
    host = {
        "device": torch.cuda.get_device_name() if device == "cuda" else platform.processor(),
        "torch": torch.__version__,
    }
    for seed in seeds:
        write_json(args.work / f"host-{seed}.json", host)


main()
