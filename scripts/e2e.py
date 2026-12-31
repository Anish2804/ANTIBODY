"""Drive one learned failure from question to release decision against a running service.

Needs `make seed`, `make serve` and `make worker`. The real model produces every answer. The label
reviewer is simulated with the generator's true labels, and sees only the records it is shown.
Whatever the gate decides is recorded; the script does not require an approval.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).parents[1]
HOME = Path(os.environ.get("ANTIBODY_HOME", ".antibody"))
CORRECT = {
    "parsed": {"doc": "KB-204@1", "value": 15, "unit": "business_days", "exception": "custom_item"},
    "deadline": "2026-10-26",
}
QUESTION = "How long do I have to return my wardrobe?"
CONTROL = "How long do I have to cancel my telescope?"
START = "2026-10-05"


class Account:
    def __init__(self, base: str, accounts: dict[str, Any], role: str) -> None:
        self.http = httpx.Client(base_url=base, timeout=90)
        body = {
            "tenant": accounts["tenant"],
            "login": role,
            "password": accounts["passwords"][role],
        }
        self.http.headers["X-CSRF-Token"] = self._read(self.http.post("/v1/session", json=body))[
            "csrf_token"
        ]

    @staticmethod
    def _read(response: httpx.Response) -> Any:
        if response.is_error:
            raise SystemExit(f"{response.request.url.path}: {response.status_code} {response.text}")
        return response.json()

    def get(self, path: str) -> Any:
        return self._read(self.http.get(path))

    def post(self, path: str, body: Any = None, **headers: str) -> Any:
        return self._read(self.attempt(path, body, **headers))

    def attempt(self, path: str, body: Any = None, **headers: str) -> httpx.Response:
        key = {"Idempotency-Key": secrets.token_hex(12)}
        return self.http.post(path, json=body, headers=key | headers)

    def wait(self, job_id: str, limit: float = 3600) -> Any:
        started = time.monotonic()
        while time.monotonic() - started < limit:
            job = self.get(f"/v1/jobs/{job_id}")
            if job["status"] == "SUCCEEDED":
                return job
            if job["status"] in ("FAILED_FINAL", "QUARANTINED", "CANCELLED"):
                raise SystemExit(f"job {job_id} ended {job['status']}: {job.get('error')}")
            time.sleep(1)
        raise SystemExit(f"job {job_id} did not finish in {limit:.0f} s")


def ask(who: Account, text: str) -> Any:
    question = {"task": "policy", "text": text, "start_date": START}
    created = who.post("/v1/runs", {"input": question, "task_time": START})
    return who.get(f"/v1/runs/{created['run_id']}")


def true_labels() -> dict[str, str]:
    lines = (HOME / "private/train_clean.jsonl").read_text().splitlines()
    return {r["example_id"]: r["answer"] for r in map(json.loads, lines)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8300")
    base = parser.parse_args().base
    accounts = json.loads((HOME / "private/demo-accounts.json").read_text())
    roles = ("reporter", "adjudicator", "ml_operator", "patch_reviewer", "release_maintainer")
    reporter, adjudicator, operator, reviewer, release = (
        Account(base, accounts, role) for role in roles
    )
    steps: list[dict[str, Any]] = []
    clock = time.monotonic()

    def record(step: str, **facts: Any) -> None:
        nonlocal clock
        now = time.monotonic()
        steps.append({"step": step, "seconds": round(now - clock, 2), **facts})
        print(json.dumps(steps[-1], ensure_ascii=False), flush=True)
        clock = now

    run, control = ask(reporter, QUESTION), ask(reporter, CONTROL)
    observed = run["trace"]["parsed"]
    record("answer", observed=observed, shown=run["final_answer"], control=control["final_answer"])
    if observed == CORRECT["parsed"]:
        raise SystemExit("the model answered correctly, so there is no failure to investigate")

    report = reporter.post("/v1/feedback", {"run_id": run["run_id"], "reason": "WRONG_DEADLINE"})
    incident = report["incident_id"]
    adjudicator.post(f"/v1/incidents/{incident}/truth-reviews", {
        "verdict": "CONFIRMED", "reference": CORRECT, "evidence_ref": "KB-204@1",
        "rationale": "The policy counts business days."})  # fmt: skip
    record("confirmed", incident_id=incident)

    stable = operator.get("/v1/deployment")
    planned = operator.post("/v1/diagnoses", {
        "incident_id": incident, "baseline_digest": stable["stable_digest"],
        "trusted": {"corpus_revision": "2026-09"},
        "control_runs": [control["run_id"]]})  # fmt: skip
    operator.wait(planned["job_id"])
    diagnosis = operator.get(f"/v1/diagnoses/{planned['diagnosis_id']}")
    record("diagnosis", reproduction=diagnosis["reproduction"], causes=diagnosis["causes"],
           tried=[c["intervention"] for c in diagnosis["comparisons"]])  # fmt: skip

    planned = operator.post("/v1/attributions", {
        "diagnosis_id": diagnosis["diagnosis_id"], "retrieval_budget": 500, "top_k": 50})  # fmt: skip
    job = operator.wait(planned["job_id"])
    ranked = operator.get(f"/v1/attributions/{planned['attribution_id']}")
    truth = true_labels()
    wrong = [c for c in ranked["candidates"] if c["answer"] != truth[c["example_id"]]]
    record(
        "attribution", **job["result"], inspected=len(ranked["candidates"]), mislabelled=len(wrong)
    )

    patch = operator.post("/v1/patches", {
        "incident_id": incident, "parent_revision": ranked["dataset_revision"],
        "items": [{"operation": "REPLACE", "example_id": c["example_id"],
                   "original_sha256": c["record_sha256"], "new_answer": truth[c["example_id"]],
                   "evidence": "Label contradicts the passage."} for c in wrong]})  # fmt: skip
    reviewer.post(f"/v1/patches/{patch['patch_id']}/reviews", {
        "digest": patch["digest"], "decision": "APPROVE",
        "statement": "Labels checked against their passages."})  # fmt: skip
    planned = operator.post("/v1/training-runs", {"patch_id": patch["patch_id"]})
    job = operator.wait(planned["job_id"])
    record("training", attempts=job.get("attempts"), **job["result"])

    candidate = job["result"]["candidate_id"]
    planned = operator.post("/v1/evaluations", {"candidate_id": candidate})
    operator.wait(planned["job_id"])
    verdict = operator.get(f"/v1/reports/{planned['evaluation_id']}")
    record("evaluation", decision=verdict["decision"], evidence=verdict["evidence"])

    attempt = release.attempt("/v1/releases", {
        "candidate_id": candidate, "evaluation_id": planned["evaluation_id"]},
        **{"If-Match": str(stable["generation"])})  # fmt: skip
    record("release", status=attempt.status_code, response=attempt.json())
    if attempt.is_success != (verdict["decision"]["outcome"] == "ELIGIBLE"):
        raise SystemExit("the release service and the gate disagree")
    target = ROOT / "evidence/e2e.json"
    target.write_text(json.dumps(steps, indent=1, ensure_ascii=False) + "\n")


main()
