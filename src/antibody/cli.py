"""Operator entry points."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


def home() -> Path:
    return Path(os.environ.get("ANTIBODY_HOME", ".antibody"))


def _data(args: argparse.Namespace) -> None:
    from antibody.data.build import materialize
    from antibody.ml.experiment import load_plan

    _, seed = load_plan(args.plan)
    manifest = materialize(home() / "data", home() / "private", seed)
    print(json.dumps(manifest["counts"] | manifest["isolation"], indent=1))


def _experiment(args: argparse.Namespace) -> None:
    import torch

    from antibody.ml.experiment import Lab, load_plan, run_seed

    torch.set_num_threads(args.threads)
    plan, _ = load_plan(args.plan)
    lab = Lab(plan, home())
    for seed in args.seed or plan.seeds:
        selection = run_seed(lab, seed)
        print(seed, json.dumps({k: v["mean"] for k, v in selection.items()
                                if isinstance(v, dict) and "mean" in v}), flush=True)  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(prog="antibody", description=__doc__)
    commands = parser.add_subparsers(required=True, metavar="command")
    data = commands.add_parser("data", help="generate the research dataset")
    data.set_defaults(run=_data)
    experiment = commands.add_parser("experiment", help="run or resume the repair experiment")
    experiment.add_argument("--seed", type=int, action="append", help="default: all planned seeds")
    experiment.add_argument("--threads", type=int, default=4)
    experiment.set_defaults(run=_experiment)
    for command in (data, experiment):
        command.add_argument("--plan", type=Path, default=Path("configs/experiment.yaml"))
    args = parser.parse_args()
    sys.exit(args.run(args))
