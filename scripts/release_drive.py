"""Take a real configuration repair through every release stage, then roll it back.

A fresh tenant serves an outdated document set. The treadmill policy changed in it, so the answer is
wrong although the model reads correctly. Needs `make serve` and `make worker`, and a finished
experiment. Answers come from the real model; users and questions are simulated.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import time
from datetime import datetime
from typing import Any

import psycopg
from e2e import HOME, ROOT, START, Account, ask
from psycopg.rows import dict_row

from antibody.seed import seed
from antibody.services import auth

QUESTION = "Until when can I exchange my treadmill?"
CONTROL = "How long do I have to cancel my telescope?"
CORRECT = {
    "parsed": {"doc": "KB-202@2", "value": 6, "unit": "weeks", "exception": "sale_item"},
    "deadline": "2026-11-16",
}
USERS = 100
REQUEST = {"input": {"task": "extract", "text": "Please order 2 mugs."}, "task_time": START}


def provision(tenant: str) -> tuple[dict[str, str], list[tuple[str, str]]]:
    with psycopg.connect(os.environ["ANTIBODY_DATABASE_URL"], row_factory=dict_row) as owner:
        passwords = seed(owner, HOME, 0, tenant)
        users = [(f"user-{i:03d}@{tenant}", secrets.token_urlsafe(18)) for i in range(USERS)]
        for login, password in users:
            auth.provision(owner, tenant, login, password, ["reporter"])
    return passwords, users


class Traffic:
    def __init__(self, users: list[Account]) -> None:
        self._users = users

    def once(self) -> dict[str, list[Account]]:
        """One request per user. Returns the users by the cohort that served them."""
        served: dict[str, list[Account]] = {}
        for user in self._users:
            created = user.post("/v1/runs", REQUEST)
            cohort = user.get(f"/v1/runs/{created['run_id']}")["cohort"]
            served.setdefault(cohort, []).append(user)
        return served


def seconds(start: str, end: str) -> float:
    span = datetime.fromisoformat(end) - datetime.fromisoformat(start)
    return round(span.total_seconds(), 3)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8300")
    base = parser.parse_args().base
    tenant = f"release-{secrets.token_hex(3)}"
    passwords, users = provision(tenant)
    reporter, adjudicator, operator, reviewer, release = (
        Account(base, tenant, f"{role}@{tenant}", passwords[role])
        for role in ("reporter", "adjudicator", "ml_operator", "patch_reviewer", "release_maintainer")
    )  # fmt: skip
    steps: list[dict[str, Any]] = []

    def record(step: str, **facts: Any) -> None:
        steps.append({"step": step, **facts})
        print(json.dumps(steps[-1], ensure_ascii=False), flush=True)

    before, control = ask(reporter, QUESTION), ask(reporter, CONTROL)
    record("answer", shown=before["final_answer"])
    incident = reporter.post(
        "/v1/feedback", {"run_id": before["run_id"], "reason": "WRONG_DEADLINE"}
    )["incident_id"]
    adjudicator.post(f"/v1/incidents/{incident}/truth-reviews", {
        "verdict": "CONFIRMED", "reference": CORRECT, "evidence_ref": "KB-202@2",
        "rationale": "The policy changed on 1 September."})  # fmt: skip
    stable = operator.get("/v1/deployment")
    planned = operator.post("/v1/diagnoses", {
        "incident_id": incident, "baseline_digest": stable["stable_digest"],
        "trusted": {"corpus_revision": "2026-09"}, "control_runs": [control["run_id"]]})  # fmt: skip
    operator.wait(planned["job_id"])
    diagnosis = operator.get(f"/v1/diagnoses/{planned['diagnosis_id']}")
    record("diagnosis", verdict=diagnosis["reproduction"]["verdict"], causes=diagnosis["causes"])

    patch = operator.post("/v1/patches", {
        "incident_id": incident, "parent_revision": stable["stable_digest"],
        "changes": {"corpus_revision": "2026-09"}})  # fmt: skip
    reviewer.post(f"/v1/patches/{patch['patch_id']}/reviews", {
        "digest": patch["digest"], "decision": "APPROVE", "statement": "Current documents."})  # fmt: skip
    candidate = operator.post(f"/v1/patches/{patch['patch_id']}/apply")["result"]
    planned = operator.post("/v1/evaluations", {"candidate_id": candidate})
    operator.wait(planned["job_id"])
    decision = operator.get(f"/v1/reports/{planned['evaluation_id']}")["decision"]
    record("evaluation", decision=decision)
    if decision["outcome"] != "ELIGIBLE":
        raise SystemExit("the gate did not approve the repair")

    step = {"candidate_id": candidate, "evaluation_id": planned["evaluation_id"]}
    traffic = Traffic([Account(base, tenant, login, password) for login, password in users])
    generation = stable["generation"]

    def advance() -> None:
        nonlocal generation
        release.post("/v1/releases", step, **{"If-Match": str(generation)})
        generation = release.get("/v1/deployment")["generation"]

    def full_window() -> Any:
        """Shadow answers are stored after the response, so the last few may lag."""
        for _ in range(100):
            window = release.get("/v1/deployment")["window"]
            if window["events"] >= 20:
                break
            time.sleep(0.2)
        return window

    while True:
        advance()
        state = release.get("/v1/deployment")
        if state["candidate_id"] is None or state["share"] >= 1:
            break
        early = release.attempt("/v1/releases", step, **{"If-Match": str(generation)})
        if early.status_code != 409:
            raise SystemExit(f"a stage without evidence was not held: {early.status_code}")
        served = traffic.once()
        # A small stage reaches few users, so those users ask again until the window is full.
        again = served.get("candidate", [])
        if not state["shadow"] and not again:
            raise SystemExit("no user fell into the candidate cohort; run again")
        for i in range(max(0, 20 - len(again)) if again else 0):
            again[i % len(again)].post("/v1/runs", REQUEST)
        record("stage", stage=state["history"][0]["stage"], share=state["share"], early_attempt="held",
               served={k: len(v) for k, v in served.items()},
               window=full_window())  # fmt: skip

    fixed = ask(reporter, QUESTION)
    record("released", stage=state["history"][0]["stage"], shown=fixed["final_answer"])
    clicked = time.perf_counter()
    release.post("/v1/releases/rollback", {"reason": "drill"}, **{"If-Match": str(generation)})
    routed = time.perf_counter() - clicked
    while not (recovery := release.get("/v1/deployment")["recoveries"][0])["verified_at"]:
        time.sleep(0.2)
    restored = ask(reporter, QUESTION)
    record("rollback", request_seconds=round(routed, 3),
           trigger_to_routed=seconds(recovery["triggered_at"], recovery["routed_at"]),
           trigger_to_verified=seconds(recovery["triggered_at"], recovery["verified_at"]),
           healthy=recovery["verification"]["healthy"], shown=restored["final_answer"])  # fmt: skip
    if fixed["final_answer"] == before["final_answer"]:
        raise SystemExit("the release did not change the answer")
    if restored["final_answer"] != before["final_answer"]:
        raise SystemExit("the rollback did not restore the earlier answer")
    target = ROOT / "evidence/release-drive.json"
    target.write_text(json.dumps(steps, indent=1, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
