"""Operator entry points."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


def home() -> Path:
    return Path(os.environ.get("ANTIBODY_HOME", ".antibody"))


def metrics_port() -> int:
    """The API uses this port and the worker the next one."""
    return int(os.environ.get("ANTIBODY_METRICS_PORT", "9300"))


def _data(args: argparse.Namespace) -> None:
    from antibody.data.build import materialize
    from antibody.ml.experiment import load_plan

    plan, seed, shape = load_plan(args.plan)
    manifest = materialize(home() / "data", home() / "private", seed, shape, plan.faults)
    print(json.dumps(manifest["counts"] | manifest["isolation"], indent=1))


def _experiment(args: argparse.Namespace) -> None:
    import torch

    from antibody.ml.experiment import Lab, load_plan, run_seed

    torch.set_num_threads(args.threads)
    plan, _, _ = load_plan(args.plan)
    lab = Lab(plan, home())
    for seed in args.seed or plan.seeds:
        selection = run_seed(lab, seed)
        print(seed, json.dumps({k: v["mean"] for k, v in selection.items()
                                if isinstance(v, dict) and "mean" in v}), flush=True)  # fmt: skip


def _report(args: argparse.Namespace) -> None:
    from antibody.ml.experiment import encoder_dir, load_plan, write_json
    from antibody.ml.report import public_evidence
    from antibody.ml.retrieval import Encoder

    plan, _, _ = load_plan(args.plan)
    done = [s for s in plan.seeds
            if (home() / "experiment" / f"seed-{s}" / "repair-random" / "retention.json").exists()]  # fmt: skip
    if not done:
        sys.exit("no finished seed; run `antibody experiment` first")
    evidence = public_evidence(home(), plan, done, Encoder(encoder_dir()).encode)
    write_json(args.out, evidence)
    primary = evidence["analysis"]["primary"]
    print(f"seeds {done}: gain {primary['gain']:+.3f}, 95% CI {primary['gain_ci95']}")


def _track(_: argparse.Namespace) -> None:
    from antibody.ml import tracking
    from antibody.store.db import Database, database_url

    store = tracking.client(home())
    print("runs added:", tracking.record_runs(store, home()))
    db = Database(database_url(), size=1)
    try:
        with db.tx() as tx:
            print("registry:", tracking.mirror_registry(store, tx, home() / "artifacts"))
    finally:
        db.close()


def _migrate(_: argparse.Namespace) -> None:
    from psycopg import connect
    from psycopg.rows import dict_row

    from antibody.store.db import database_url, migrate

    with connect(database_url(), row_factory=dict_row) as connection:
        print("applied:", ", ".join(migrate(connection)) or "nothing pending")


def _credentials(args: argparse.Namespace) -> None:
    from psycopg import connect
    from psycopg.rows import dict_row

    from antibody.store import credentials
    from antibody.store.db import database_url

    url = database_url()
    with connect(url, row_factory=dict_row) as owner:
        for process in credentials.ROLES:
            if args.revoke:
                print(f"{process}: {len(credentials.revoke(owner, process))} logins ended")
                continue
            target = credentials.location(home(), process)
            credentials.save(target, credentials.issue(owner, url, process, args.hours))
            print(f"{process}: login for {args.hours:g} hours in {target}")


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


def _renew(args: argparse.Namespace) -> None:
    from psycopg import connect
    from psycopg.rows import dict_row

    from antibody.data.build import SPLITS, check_isolation, fresh_hidden, read_jsonl, write_jsonl
    from antibody.ml.experiment import load_plan
    from antibody.seed import TENANT
    from antibody.services.evaluation import renew_hidden
    from antibody.store.db import database_url

    _, seed, shape = load_plan(args.plan)
    rows = fresh_hidden(seed, shape, args.number)
    private = home() / "private"
    known = {n: home() / "data" / f"{n}.jsonl" for n in SPLITS if n not in ("train", "lockbox")}
    known |= {"train": private / "train_clean.jsonl"} | {
        p.stem: p for p in private.glob("lockbox*.jsonl")
    }
    target = private / f"lockbox-{args.number}.jsonl"
    known.pop(target.stem, None)
    check_isolation({n: read_jsonl(p) for n, p in known.items()} | {target.stem: rows})
    with connect(database_url(), row_factory=dict_row) as owner:
        done = renew_hidden(owner, args.tenant or TENANT, rows)
        write_jsonl(target, rows)
    print(json.dumps(done))


def _expire(args: argparse.Namespace) -> None:
    from psycopg import connect
    from psycopg.rows import dict_row

    from antibody.services import retention
    from antibody.store import backup
    from antibody.store.db import database_url

    if (args.tenant is None) != (args.principal is None):
        sys.exit("--tenant and --principal go together")
    if args.tenant:
        backup.note_erasure(home(), args.tenant, args.principal)
    with connect(database_url(), row_factory=dict_row) as owner:
        done = (
            retention.erase(owner, args.tenant, args.principal)
            if args.tenant
            else retention.expire(owner, args.days)
        )
    print(json.dumps(done))


def _leftovers(args: argparse.Namespace) -> None:
    from psycopg import connect

    from antibody.services import leftovers
    from antibody.store.db import database_url

    act = leftovers.delete if args.delete else leftovers.find
    with connect(database_url()) as owner:
        found = act(owner, home() / "artifacts", args.days)
    print(json.dumps({"deleted" if args.delete else "unused": found}))


def _log() -> None:
    import logging

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)


def _serve(args: argparse.Namespace) -> None:
    import uvicorn
    from prometheus_client import start_http_server

    from antibody import tracing

    _log()
    # Unauthenticated, hence loopback only. /metrics on the API itself needs an auditor session.
    start_http_server(metrics_port(), addr="127.0.0.1")
    tracing.start("antibody-api")
    # Clients often drop an idle connection after 5 s, uvicorn's own default. Ending first would
    # refuse a request that is already on its way.
    uvicorn.run(
        "antibody.api.app:from_environment", factory=True, host="127.0.0.1", port=args.port,
        log_level="warning", timeout_graceful_shutdown=10, timeout_keep_alive=65,
    )  # fmt: skip


def _worker(args: argparse.Namespace) -> None:
    import signal
    import socket

    from prometheus_client import start_http_server

    from antibody import profile, tracing
    from antibody.ml.lm import base_model_dir
    from antibody.store.db import database_url
    from antibody.worker import build

    _log()
    allowed = profile.current()
    worker = build(
        f"{socket.gethostname()}-{os.getpid()}", database_url, home() / "artifacts",
        Path(os.environ.get("ANTIBODY_POLICY", "configs/release.yaml")), base_model_dir(),
        args.threads or allowed.threads, allowed.job_minutes.seconds(),
        Path(os.environ.get("ANTIBODY_LAB_ENCODER", home() / "lab/source/minilm-q8.onnx")),
    )  # fmt: skip
    start_http_server(metrics_port() + 1, addr="127.0.0.1")
    tracing.start("antibody-worker")
    signal.signal(signal.SIGTERM, lambda *_: worker.stop())
    worker.run_forever()


def main() -> None:
    from antibody.workbench import command as lab

    parser = argparse.ArgumentParser(prog="antibody", description=__doc__)
    commands = parser.add_subparsers(required=True, metavar="command")
    data = commands.add_parser("data", help="generate the research dataset")
    data.set_defaults(run=_data)
    experiment = commands.add_parser("experiment", help="run or resume the repair experiment")
    experiment.add_argument("--seed", type=int, action="append", help="default: all planned seeds")
    experiment.add_argument("--threads", type=int, default=4)
    experiment.set_defaults(run=_experiment)
    report = commands.add_parser("report", help="analyse finished seeds and export evidence")
    report.add_argument("--out", type=Path, default=Path("evidence/experiment.json"))
    report.set_defaults(run=_report)
    track = commands.add_parser("track", help="copy runs and released bundles to MLflow")
    track.set_defaults(run=_track)
    commands.add_parser("migrate", help="apply pending migrations").set_defaults(run=_migrate)
    login = commands.add_parser("credentials", help="issue expiring database logins")
    login.add_argument("--hours", type=float, default=12)
    login.add_argument("--revoke", action="store_true", help="end all logins instead")
    login.set_defaults(run=_credentials)
    seed = commands.add_parser("seed", help="load the demonstration tenant")
    seed.add_argument("--experiment-seed", type=int, default=0)
    seed.set_defaults(run=_seed)
    renew = commands.add_parser(
        "renew-suite", help="replace the hidden questions of the gate by unused ones"
    )
    renew.add_argument("number", type=int, help="1 for the first renewal, then counting up")
    renew.add_argument("--tenant")
    renew.set_defaults(run=_renew)
    expire = commands.add_parser("expire", help="delete old answers, or everything of one person")
    expire.add_argument("--days", type=int, default=90)
    expire.add_argument("--tenant")
    expire.add_argument("--principal")
    expire.set_defaults(run=_expire)
    unused = commands.add_parser("leftovers", help="list training attempts that nothing uses")
    unused.add_argument("--days", type=int, default=30, help="since the training ended")
    unused.add_argument("--delete", action="store_true")
    unused.set_defaults(run=_leftovers)
    serve = commands.add_parser("serve", help="run the API on loopback")
    serve.add_argument("--port", type=int, default=8300)
    serve.set_defaults(run=_serve)
    worker = commands.add_parser("worker", help="run the background worker")
    worker.add_argument("--threads", type=int, help="default: from the resource profile")
    worker.set_defaults(run=_worker)
    lab.register(commands)
    for command in (data, experiment, report, renew):
        command.add_argument("--plan", type=Path, default=Path("configs/experiment.yaml"))
    args = parser.parse_args()
    sys.exit(args.run(args))
