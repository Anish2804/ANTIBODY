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


def _migrate(_: argparse.Namespace) -> None:
    from psycopg import connect
    from psycopg.rows import dict_row

    from antibody.store.db import database_url, migrate

    with connect(database_url(), row_factory=dict_row) as connection:
        print("applied:", ", ".join(migrate(connection)) or "nothing pending")


def _seed(args: argparse.Namespace) -> None:
    from psycopg import connect
    from psycopg.rows import dict_row

    from antibody.seed import TENANT, seed
    from antibody.store.db import database_url

    with connect(database_url(), row_factory=dict_row) as owner:
        passwords = seed(owner, home(), args.experiment_seed)
    target = home() / "private" / "demo-accounts.json"
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        json.dump({"tenant": TENANT, "passwords": passwords}, handle, indent=1)
    print(f"seeded tenant {TENANT!r}; role passwords are in {target}")


def _serve(args: argparse.Namespace) -> None:
    import uvicorn

    uvicorn.run(
        "antibody.api.app:from_environment", factory=True, host="127.0.0.1", port=args.port,
        log_level="warning", timeout_graceful_shutdown=10,
    )  # fmt: skip


def _worker(args: argparse.Namespace) -> None:
    import logging
    import signal
    import socket

    from antibody.ml.lm import base_model_dir
    from antibody.store.db import database_url
    from antibody.worker import build

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    worker = build(
        f"{socket.gethostname()}-{os.getpid()}", database_url(), home() / "artifacts",
        Path(os.environ.get("ANTIBODY_POLICY", "configs/release.yaml")), base_model_dir(),
        args.threads,
    )  # fmt: skip
    signal.signal(signal.SIGTERM, lambda *_: worker.stop())
    worker.run_forever()


def main() -> None:
    parser = argparse.ArgumentParser(prog="antibody", description=__doc__)
    commands = parser.add_subparsers(required=True, metavar="command")
    data = commands.add_parser("data", help="generate the research dataset")
    data.set_defaults(run=_data)
    experiment = commands.add_parser("experiment", help="run or resume the repair experiment")
    experiment.add_argument("--seed", type=int, action="append", help="default: all planned seeds")
    experiment.add_argument("--threads", type=int, default=4)
    experiment.set_defaults(run=_experiment)
    commands.add_parser("migrate", help="apply pending migrations").set_defaults(run=_migrate)
    seed = commands.add_parser("seed", help="load the demonstration tenant")
    seed.add_argument("--experiment-seed", type=int, default=0)
    seed.set_defaults(run=_seed)
    serve = commands.add_parser("serve", help="run the API on loopback")
    serve.add_argument("--port", type=int, default=8300)
    serve.set_defaults(run=_serve)
    worker = commands.add_parser("worker", help="run the background worker")
    worker.add_argument("--threads", type=int, default=4)
    worker.set_defaults(run=_worker)
    for command in (data, experiment):
        command.add_argument("--plan", type=Path, default=Path("configs/experiment.yaml"))
    args = parser.parse_args()
    sys.exit(args.run(args))
