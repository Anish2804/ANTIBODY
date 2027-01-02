"""Upgrade a staging installation from one commit to another, roll it back, and upgrade it again.

Both versions are built from clean clones with their locked dependencies and the production site. Staging has its own
database, home, ports and accounts; only the language model and the finished experiment are shared, read-only.
Cookies stay Secure. Every step repeats the same smoke test and checks that earlier data is still there.
Needs `make up` and a finished experiment.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import subprocess
import time
import urllib.parse
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import psycopg
from psycopg import sql

ROOT = Path(__file__).parents[1]
HOME = (ROOT / os.environ.get("ANTIBODY_HOME", ".antibody")).resolve()
BUILDS, STAGING = HOME / "releases", HOME / "staging"
DATABASE = "antibody_staging"
PORT, METRICS = 8400, 9400
BASE = f"http://127.0.0.1:{PORT}"
OUT = ROOT / "evidence/staging.json"


def sh(*command: str, cwd: Path, env: dict[str, str] | None = None) -> str:
    done = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, check=False)
    if done.returncode:
        raise SystemExit(f"{' '.join(command)} failed:\n{done.stdout[-1500:]}{done.stderr[-1500:]}")
    return done.stdout


def build(ref: str, copy: str = "") -> tuple[str, Path]:
    commit = sh("git", "rev-parse", f"{ref}^{{commit}}", cwd=ROOT).strip()
    folder = BUILDS / f"{commit[:12]}{copy}"
    if not (folder / "web/dist/index.html").exists():
        shutil.rmtree(folder, ignore_errors=True)
        sh("git", "clone", "-q", "--no-checkout", str(ROOT), str(folder), cwd=ROOT)
        sh("git", "checkout", "-q", "--detach", commit, cwd=folder)
        sh("uv", "sync", "--frozen", "--no-dev", cwd=folder)
        sh("npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund", cwd=folder / "web")
        sh("npm", "run", "build", cwd=folder / "web")
    if changed := sh("git", "status", "--porcelain", cwd=folder).strip():
        raise SystemExit(f"the build changed tracked files:\n{changed}")
    return commit, folder


def environment(home: Path = STAGING, database: str = DATABASE) -> dict[str, str]:
    parts = urllib.parse.urlsplit(os.environ["ANTIBODY_DATABASE_URL"])
    kept = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("ANTIBODY_", "OTEL_", "VIRTUAL_ENV"))
    }
    return kept | {
        "ANTIBODY_DATABASE_URL": parts._replace(path=f"/{database}").geturl(),
        "ANTIBODY_HOME": str(home),
        "PGSSLROOTCERT": str((ROOT / os.environ.get("PGSSLROOTCERT", "")).resolve()),
        "ANTIBODY_BASE_MODEL": os.environ["ANTIBODY_BASE_MODEL"],
        "ANTIBODY_ENCODER": os.environ["ANTIBODY_ENCODER"],
        "ANTIBODY_LAB_ENCODER": str(HOME / "lab/source/minilm-q8.onnx"),
        "ANTIBODY_METRICS_PORT": str(METRICS),
    }


def reset() -> None:
    """Start from an empty database and home. Nothing outside staging is touched."""
    shutil.rmtree(STAGING, ignore_errors=True)
    for name in ("artifacts", "private"):
        (STAGING / name).mkdir(parents=True)
    for name in ("data", "experiment"):
        (STAGING / name).symlink_to(HOME / name)
    shutil.copy(HOME / "private/lockbox.jsonl", STAGING / "private")
    empty_database(DATABASE)


def empty_database(called: str) -> None:
    with psycopg.connect(os.environ["ANTIBODY_DATABASE_URL"], autocommit=True) as admin:
        name = sql.Identifier(called)
        admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))
        admin.execute(sql.SQL("CREATE DATABASE {}").format(name))


@contextmanager
def running(
    folder: Path, env: dict[str, str], step: str, *, worker: bool = True
) -> Iterator[float]:
    """API and worker of one build. Yields the seconds until the API was ready."""
    command = str(folder / ".venv/bin/antibody")
    started = time.monotonic()
    with (Path(env["ANTIBODY_HOME"]) / f"{step}.log").open("w") as log:
        processes = [
            subprocess.Popen([command, *role], cwd=folder, env=env, stdout=log, stderr=log)
            for role in (["serve", "--port", str(PORT)], ["worker"])[: 1 + worker]
        ]
        try:
            while True:
                if any(p.poll() is not None for p in processes) or time.monotonic() - started > 120:
                    raise SystemExit(f"{step} did not start, see {log.name}")
                try:
                    if httpx.get(f"{BASE}/readyz").status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                time.sleep(0.2)
            yield round(time.monotonic() - started, 1)
        finally:
            for process in processes:
                process.terminate()
            for process in processes:
                try:
                    process.wait(30)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


class Account:
    def __init__(self, login: str) -> None:
        known = json.loads((STAGING / "private/demo-accounts.json").read_text())
        response = httpx.post(f"{BASE}/v1/session", json={
            "tenant": known["tenant"], "login": login, "password": known["passwords"][login]})  # fmt: skip
        response.raise_for_status()
        assert "Secure" in response.headers["set-cookie"], "session cookie is not Secure"
        # A cookie jar would rightly refuse to send a Secure cookie over plain HTTP.
        self.http = httpx.Client(base_url=BASE, timeout=90, headers={
            "Cookie": f"antibody_session={response.cookies['antibody_session']}",
            "X-CSRF-Token": response.json()["csrf_token"]})  # fmt: skip

    def call(self, method: str, path: str, **given: Any) -> Any:
        key = {"Idempotency-Key": secrets.token_hex(12)}
        response = self.http.request(method, path, headers=key | given.pop("headers", {}), **given)
        assert response.is_success, f"{path}: {response.status_code} {response.text}"
        return response.json()


def smoke(earlier: list[str]) -> list[str]:
    """Names of the checks that passed. ``earlier`` holds the answers of previous steps and grows."""
    page = httpx.get(f"{BASE}/")
    assert page.status_code == 200
    assert "default-src 'none'" in page.headers["content-security-policy"]
    script = re.search(r'src="(?:\./|/)?(assets/[^"]+\.js)"', page.text)
    assert script, "the page loads no script"
    assert httpx.get(f"{BASE}/{script[1]}").status_code == 200
    assert httpx.get(f"{BASE}/v1/me").status_code == 401

    reporter = Account("reporter")
    question = {"task": "policy", "text": "How long do I have to cancel my telescope?",
                "start_date": "2026-10-05"}  # fmt: skip
    answer = reporter.call("POST", "/v1/runs", json={"input": question, "task_time": "2026-10-05"})
    assert "2026-10-07" in (answer["answer"] or ""), answer
    assert reporter.http.get("/v1/lab/experiments").status_code == 403, "a reporter may not do this"
    for run in earlier:
        assert reporter.call("GET", f"/v1/runs/{run}")["run_id"] == run
    earlier.append(answer["run_id"])
    large = reporter.http.post("/v1/runs", content=b"x" * 2_000_000)
    assert large.status_code == 413

    operator = Account("ml_operator")
    with (ROOT / "examples/questions.csv").open("rb") as data:
        dataset = operator.call("POST", "/v1/lab/datasets", content=data.read(),
                                params={"name": f"smoke {len(earlier)}", "format": "csv"},
                                headers={"Content-Type": "application/octet-stream"})  # fmt: skip
    made = operator.call("POST", "/v1/lab/experiments", json={"dataset_id": dataset["dataset_id"]})
    deadline = time.monotonic() + 60
    while (job := operator.call("GET", f"/v1/jobs/{made['job_id']}"))["status"] != "SUCCEEDED":
        assert job["status"] in ("QUEUED", "LEASED", "RUNNING"), job
        assert time.monotonic() < deadline, job
        time.sleep(0.5)
    return ["console and its script", "security headers", "sign-in with a Secure cookie",
            "refusal without a session", "refusal for a missing permission", "body limit",
            "answer from the real model", "answers of earlier steps", "training job in the worker"]  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", default="origin/main")
    parser.add_argument("--candidate", default="HEAD")
    args = parser.parse_args()
    old, old_folder = build(args.previous)
    new, new_folder = build(args.candidate)
    env = environment()
    reset()

    steps: list[dict[str, Any]] = []
    answers: list[str] = []

    def step(name: str, folder: Path, commit: str, *, migrate: bool) -> None:
        command = str(folder / ".venv/bin/antibody")
        applied = None
        if migrate:
            output = sh(command, "migrate", cwd=folder, env=env)
            applied = re.findall(r"\d{4}_\w+\.sql", output)
        if not answers:
            sh(command, "seed", cwd=folder, env=env)
        with running(folder, env, name) as ready:
            passed = smoke(answers)
        steps.append({"step": name, "commit": commit, "migrations": applied,
                      "ready_seconds": ready, "passed": passed})  # fmt: skip
        print(f"{name}: {commit[:7]} ready in {ready} s, {len(passed)} checks passed", flush=True)

    step("install", old_folder, old, migrate=True)
    step("upgrade", new_folder, new, migrate=True)
    # The old code meets the new schema: this is what a rollback without a restore needs.
    step("rollback", old_folder, old, migrate=False)
    step("upgrade-again", new_folder, new, migrate=True)
    result = {
        "finished": datetime.now(UTC).isoformat(timespec="seconds"), "previous": old,
        "candidate": new, "steps": steps,
        "limits": "Staging runs on the development machine, one process each, without TLS.",
    }  # fmt: skip
    OUT.write_text(json.dumps(result, indent=1) + "\n")
    print(f"recorded in {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
