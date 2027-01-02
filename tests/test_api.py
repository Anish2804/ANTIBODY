"""The complete workflow over HTTP on real PostgreSQL. Only the language model is a double."""

from __future__ import annotations

import asyncio
import json
import secrets
import socket
import threading
import time
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from antibody.api import app as api
from antibody.api import dependencies
from antibody.api.app import Service, create_app
from antibody.assistant.pipeline import Assistant
from antibody.data.frames import Example
from antibody.domain.access import PERMISSIONS, Principal
from antibody.domain.manifest import Bundle
from antibody.services import (
    auth,
    conduct,
    errors,
    evaluation,
    intake,
    investigation,
    jobs,
    ledger,
    monitoring,
    patches,
    releases,
    retention,
)
from antibody.services.evaluation import replay_cases
from antibody.services.jobs import Lease
from antibody.store.db import Database
from antibody.worker import Worker
from tests.support import ReadingStub

pytestmark = pytest.mark.db

POLICY = releases.load_policy(Path("configs/release.yaml"))
PASSWORD = "correct horse battery"
STABLE = Bundle(
    base_sha256="b", adapter_path="a", adapter_sha256="s", prompt="json_v1",
    corpus_revision="c1", retriever="effective", parser="strict", tool="deadline_v1",
)  # fmt: skip
QUESTION = {"input": {"task": "policy", "text": "How long do I have to return my kettle?",
                      "start_date": "2026-06-05"}, "task_time": "2026-06-05"}  # fmt: skip
LAMP = {"input": {"task": "policy", "text": "How long do I have to return my lamp?",
                  "start_date": "2026-06-05"}, "task_time": "2026-06-05"}  # fmt: skip
TRUTH = {"parsed": {"doc": "KB-1@2", "value": 10, "unit": "business_days", "exception": "none"},
         "deadline": "2026-06-19"}  # fmt: skip


def retention_case(days: int) -> tuple[str, str]:
    answer = {"doc": "KB-9@1", "value": days, "unit": "calendar_days", "exception": "none"}
    prompt = f"Task: policy\n[KB-9@1] You have {days} days to return it.\nUser: q\nJSON:"
    return prompt, json.dumps(answer)


class SwitchableStub(ReadingStub):
    """Bundles listed in ``broken`` stop producing parseable output."""

    def __init__(self) -> None:
        super().__init__()
        self.broken: set[str] = set()

    def generate(self, bundle: Bundle, prompts: Sequence[str]) -> list[str]:
        if bundle.digest in self.broken:
            return ["<garbled>"] * len(prompts)
        return super().generate(bundle, prompts)


class SteadyAssistant(Assistant):
    """The stub answers in microseconds, where the latency gate would measure only scheduling."""

    def generate_prompts(self, bundle: Bundle, prompts: Sequence[str]) -> tuple[list[str], float]:
        return super().generate_prompts(bundle, prompts)[0], 0.01 * len(prompts)


class StubInvestigator(investigation.Investigator):
    def __init__(self, db: Database, evaluator: Database, stub: SwitchableStub) -> None:
        self._db, self._evaluator_db, self._policy = db, evaluator, POLICY
        self._assistant = SteadyAssistant(stub)
        self.handlers = {"diagnosis": self.diagnosis}


class World:
    def __init__(self, url: str, tenant: str, stable: Bundle = STABLE) -> None:
        self.url, self.tenant, self.stub = url, tenant, SwitchableStub()
        self.db = Database(url, size=6)
        self.evaluator = Database(url, "antibody_evaluator", size=2)
        with psycopg.connect(url) as owner:
            for role in PERMISSIONS:
                auth.provision(owner, tenant, f"{role}-{tenant}", PASSWORD, [role])  # type: ignore[arg-type]
            auth.provision(owner, tenant, f"user2-{tenant}", PASSWORD, ["reporter"])  # type: ignore[arg-type]
            for ref, product, body, start, end in (
                ("KB-1@1", "kettle", "You have 30 days to return any kettle.", "2026-01-01", "2026-05-01"),
                ("KB-1@2", "kettle", "You have 10 working days to return any kettle.", "2026-05-01", None),
                ("KB-2@1", "lamp", "You have 7 days to return any lamp.", "2026-01-01", None),
            ):  # fmt: skip
                owner.execute("INSERT INTO source_documents VALUES (%s,'c1',%s,%s,%s,%s,%s)",
                              (tenant, ref, product, body, start, end))  # fmt: skip
            with owner.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO evaluator.labels VALUES (%s,'retention',%s,%s,'policy/other',"
                    "'policy',%s,%s)",
                    [(tenant, f"r{i}", f"g{i}", *retention_case(i + 1)) for i in range(320)],
                )
        with self.db.tx() as tx:
            releases.initialize(tx, tenant, intake.save_bundle(tx, tenant, stable))
        self.runner = Database(url, "antibody_worker", size=4)
        engine = StubInvestigator(self.runner, self.evaluator, self.stub)
        self.worker = Worker("w", self.runner, engine, POLICY, {})
        self.app = create_app(
            lambda: Service(Database(url, size=6), self.stub, POLICY), secure_cookies=False
        )

    def drain(self) -> None:
        while self.worker.run_once():
            pass


@pytest.fixture(autouse=True, scope="module")
def reuse_password_hash() -> Iterator[None]:
    """Accounts share one password, so hash it once. Login still verifies with real Argon2."""
    hashed = auth._hasher.hash(PASSWORD)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(auth.PasswordHasher, "hash", lambda _self, _password: hashed)
        yield


class Session:
    def __init__(self, client: TestClient, world: World, login: str) -> None:
        self.client = client
        response = client.post("/v1/session", json={
            "tenant": world.tenant, "login": f"{login}-{world.tenant}", "password": PASSWORD})  # fmt: skip
        assert response.status_code == 201, response.text
        self.csrf = response.json()["csrf_token"]
        self.cookie = response.cookies["antibody_session"]
        client.cookies.clear()

    def headers(self, **extra: str) -> dict[str, str]:
        return {"Cookie": f"antibody_session={self.cookie}", "X-CSRF-Token": self.csrf,
                "Idempotency-Key": secrets.token_hex(8), **extra}  # fmt: skip

    def post(self, path: str, payload: Any = None, expect: int = 201, **headers: str) -> Any:
        extra = {k.replace("_", "-"): v for k, v in headers.items()}
        response = self.client.post(path, json=payload, headers=self.headers(**extra))
        assert response.status_code == expect, response.text
        return response.json()

    def get(self, path: str, expect: int = 200) -> Any:
        response = self.client.get(path, headers=self.headers())
        assert response.status_code == expect, response.text
        return response.json()


@pytest.fixture
def world(database_url: str) -> Iterator[World]:
    made = World(database_url, f"t_{secrets.token_hex(4)}")
    yield made
    for pool in (made.db, made.runner, made.evaluator):
        pool.close()


@pytest.fixture
def client(world: World) -> Iterator[TestClient]:
    with TestClient(world.app) as test_client:
        yield test_client


def confirmed_incident(client: TestClient, world: World) -> tuple[str, str, str]:
    reporter = Session(client, world, "reporter")
    run = reporter.post("/v1/runs", QUESTION)
    assert run["answer"] == "You have 10 business days, until 2026-06-15 [KB-1@2]."
    control = reporter.post("/v1/runs", LAMP)
    report = reporter.post("/v1/feedback", {"run_id": run["run_id"], "reason": "WRONG_DEADLINE"})
    Session(client, world, "adjudicator").post(
        f"/v1/incidents/{report['incident_id']}/truth-reviews",
        {"verdict": "CONFIRMED", "reference": TRUTH, "evidence_ref": "KB-1@2",
         "rationale": "Weekends are not working days."},
    )  # fmt: skip
    return report["incident_id"], run["run_id"], control["run_id"]


def eligible_candidate(client: TestClient, world: World) -> tuple[str, str]:
    incident, _, control = confirmed_incident(client, world)
    operator = Session(client, world, "ml_operator")
    planned = operator.post("/v1/diagnoses", {
        "incident_id": incident, "baseline_digest": STABLE.digest,
        "trusted": {"tool": "deadline_v2", "corpus_revision": "c1"}, "control_runs": [control],
    }, 202)  # fmt: skip
    world.drain()
    diagnosis = operator.get(f"/v1/diagnoses/{planned['diagnosis_id']}")
    assert diagnosis["causes"] == ["tool"]
    patch = operator.post("/v1/patches", {
        "incident_id": incident, "parent_revision": STABLE.digest,
        "changes": {"tool": "deadline_v2"}})  # fmt: skip
    assert patch["changes"] == {"tool": "deadline_v2"}
    operator.post(f"/v1/patches/{patch['patch_id']}/apply", None, 409)
    reviewer = Session(client, world, "patch_reviewer")
    review = {"digest": patch["digest"], "decision": "APPROVE", "statement": "Tool fix."}
    reviewer.post(f"/v1/patches/{patch['patch_id']}/reviews", {**review, "digest": "0" * 64}, 412)
    reviewer.post(f"/v1/patches/{patch['patch_id']}/reviews", review)
    candidate = operator.post(f"/v1/patches/{patch['patch_id']}/apply")["result"]
    evaluated = operator.post("/v1/evaluations", {"candidate_id": candidate}, 202)
    world.drain()
    report = operator.get(f"/v1/reports/{evaluated['evaluation_id']}")
    assert report["decision"]["outcome"] == "ELIGIBLE", report["decision"]
    assert report["evidence"]["mandatory_total"] == 1
    assert report["evidence"]["evaluator"]["suites"].keys() == {"lockbox", "retention"}
    return candidate, evaluated["evaluation_id"]


def serve(client: TestClient, world: World, count: int) -> list[Any]:
    """Traffic from many subjects through routing and storage, without one login per subject.

    Tenants are random, so cohorts are too. At 5% a stage needs 20 candidate runs: 1,000 requests miss
    that about once in a million, 600 missed it once in fifty.
    """
    assistant, runs = Assistant(world.stub), []
    for i in range(count):
        who = Principal(f"subject-{i}", world.tenant, frozenset({"reporter"}))
        with world.db.tx() as tx:
            chosen = releases.route(tx, world.tenant, who.principal_id)
            bundle = intake.load_bundle(tx, world.tenant, chosen.bundle_digest)
            documents = intake.load_documents(tx, world.tenant, bundle.corpus_revision)
            item = intake.RunInput.model_validate(LAMP["input"])
            trace = assistant.run(bundle, documents, item, date(2026, 6, 5))
            trace = replace(trace, milliseconds={"prepare": 1.0, "generate": 100.0})
            run_id = intake.record_run(tx, who, bundle.digest, item, date(2026, 6, 5),
                                       chosen.cohort, trace)  # fmt: skip
            if chosen.shadow_digest:
                tx.execute(
                    "INSERT INTO shadow_results VALUES (%s, %s, %s, true, %s)",
                    (world.tenant, run_id, chosen.shadow_candidate,
                     psycopg.types.json.Jsonb({"error": None, "milliseconds": {"generate": 100.0}})),
                )  # fmt: skip
        runs.append(chosen)
    return runs


def test_reported_error_becomes_a_verified_release_then_rolls_back(
    client: TestClient, world: World
) -> None:
    candidate, evaluation_id = eligible_candidate(client, world)
    release = Session(client, world, "release_maintainer")
    step = {"candidate_id": candidate, "evaluation_id": evaluation_id}

    release.post("/v1/releases", step, If_Match="1")
    blocked = release.post("/v1/releases", step, 409, If_Match="2")
    assert blocked["code"] == "STAGE_HOLD"
    release.post("/v1/releases", step, 412, If_Match="1")
    assert {c.cohort for c in serve(client, world, 25)} == {"stable"}
    release.post("/v1/releases", step, If_Match="2")

    canary = serve(client, world, 1000)
    share = sum(c.cohort == "candidate" for c in canary) / len(canary)
    assert 0.02 < share < 0.09
    release.post("/v1/releases", step, If_Match="3")
    serve(client, world, 200)
    release.post("/v1/releases", step, If_Match="4")
    fixed = Session(client, world, "reporter").post("/v1/runs", QUESTION)
    assert fixed["answer"] == "You have 10 business days, until 2026-06-19 [KB-1@2]."

    first = release.post("/v1/releases/rollback", {"reason": "drill"}, If_Match="5")
    again = release.post("/v1/releases/rollback", {"reason": "drill"}, If_Match="5")
    assert first == again
    world.worker.watch_rollouts()
    state = release.get("/v1/deployment")
    recovery = state["recoveries"][0]
    assert recovery["verification"]["healthy"] is True
    assert recovery["triggered_at"] <= recovery["routed_at"] <= recovery["verified_at"]
    assert state["stable_digest"] == STABLE.digest
    old = Session(client, world, "reporter").post("/v1/runs", QUESTION)
    assert old["answer"].endswith("until 2026-06-15 [KB-1@2].")


def test_runtime_fault_in_canary_rolls_back_automatically(client: TestClient, world: World) -> None:
    candidate, evaluation_id = eligible_candidate(client, world)
    release = Session(client, world, "release_maintainer")
    step = {"candidate_id": candidate, "evaluation_id": evaluation_id}
    release.post("/v1/releases", step, If_Match="1")
    serve(client, world, 25)
    release.post("/v1/releases", step, If_Match="2")
    # The offline gate passed honestly; the served export breaks afterwards.
    world.stub.broken.add(STABLE.model_copy(update={"tool": "deadline_v2"}).digest)
    serve(client, world, 1000)
    world.worker.watch_rollouts()
    state = release.get("/v1/deployment")
    assert state["candidate_id"] is None
    assert state["history"][0]["reason"] == "AUTOMATIC:INVALID_OUTPUT_RATE"
    world.worker.watch_rollouts()
    state = release.get("/v1/deployment")
    assert state["recoveries"][0]["verification"]["healthy"] is True
    assert {c.cohort for c in serve(client, world, 50)} == {"stable"}


def test_compromised_operator_drill_ends_in_a_verified_rollback(
    client: TestClient, world: World
) -> None:
    """Stop the work, restore the release, cut the access, keep the evidence, check the service."""
    candidate, evaluation_id = eligible_candidate(client, world)
    release = Session(client, world, "release_maintainer")
    operator = Session(client, world, "ml_operator")
    step = {"candidate_id": candidate, "evaluation_id": evaluation_id}
    release.post("/v1/releases", step, If_Match="1")
    serve(client, world, 25)
    release.post("/v1/releases", step, If_Match="2")
    reporter = Session(client, world, "reporter")
    other = reporter.post("/v1/runs", {**QUESTION, "task_time": "2026-06-06"})
    with world.db.tx() as tx:
        job = jobs.enqueue(tx, world.tenant, "diagnosis", {"diagnosis_id": "suspect"})
    before = operator.get("/v1/regressions")["items"]

    operator.post(f"/v1/jobs/{job}/cancel", None, 202)
    release.post("/v1/releases/rollback", {"reason": "suspected misuse"}, If_Match="3")
    with world.db.tx() as tx:
        tx.execute(
            "UPDATE memberships SET expires_at = now() - interval '1 second' "
            "WHERE tenant_id = %s AND 'ml_operator' = ANY(roles)", (world.tenant,),
        )  # fmt: skip
    world.worker.watch_rollouts()

    operator.get("/v1/incidents", 401)
    state = release.get("/v1/deployment")
    assert (state["stable_digest"], state["candidate_id"]) == (STABLE.digest, None)
    assert state["recoveries"][0]["verification"]["healthy"] is True
    assert state["history"][0]["reason"] == "suspected misuse"
    # The suspect bundle cannot come back, not even with its old passing evaluation.
    release.post("/v1/releases", step, 409, If_Match=str(state["generation"]))
    world.drain()
    assert release.get(f"/v1/jobs/{job}")["status"] == "CANCELLED"

    # Nothing was tidied away: runs, permanent cases and who did what are still there.
    auditor = Session(client, world, "auditor")
    assert auditor.get(f"/v1/runs/{other['run_id']}")["trace"]
    assert auditor.get("/v1/regressions")["items"] == before
    with world.db.tx() as tx:
        actions = {r["action"] for r in tx.execute(
            "SELECT action FROM audit WHERE tenant_id = %s", (world.tenant,))}  # fmt: skip
    assert {"job.cancel", "release.rolled_back"} <= actions
    assert reporter.post("/v1/runs", LAMP)["answer"]


def test_failed_recovery_closes_service_until_verified(client: TestClient, world: World) -> None:
    candidate, evaluation_id = eligible_candidate(client, world)
    release = Session(client, world, "release_maintainer")
    step = {"candidate_id": candidate, "evaluation_id": evaluation_id}
    release.post("/v1/releases", step, If_Match="1")
    serve(client, world, 25)
    release.post("/v1/releases", step, If_Match="2")
    world.stub.broken.add(STABLE.digest)
    recovery = release.post("/v1/releases/rollback", {"reason": "drill"}, If_Match="3")
    world.worker.watch_rollouts()
    reporter = Session(client, world, "reporter")
    assert reporter.post("/v1/runs", QUESTION, 503)["code"] == "RECOVERY_IN_PROGRESS"
    recovery_id = recovery["recovery_id"]
    # A new rollout must not strand the open recovery.
    assert release.post("/v1/releases", step, 409, If_Match="4")["code"] == "RECOVERY_IN_PROGRESS"

    # Without a request the worker leaves it alone; a failing retry keeps the service closed.
    world.worker.watch_rollouts()
    release.post(f"/v1/recoveries/{recovery_id}/retry", None, 202)
    world.worker.watch_rollouts()
    assert reporter.post("/v1/runs", QUESTION, 503)["code"] == "RECOVERY_IN_PROGRESS"

    world.stub.broken.clear()
    world.worker.watch_rollouts()
    reporter.post("/v1/runs", QUESTION, 503)
    reporter.post(f"/v1/recoveries/{recovery_id}/retry", None, 403)
    release.post(f"/v1/recoveries/{recovery_id}/retry", None, 202)
    world.worker.watch_rollouts()
    assert release.get("/v1/deployment")["recoveries"][0]["verification"]["healthy"] is True
    reporter.post("/v1/runs", QUESTION)
    again = release.post(f"/v1/recoveries/{recovery_id}/retry", None, 409)
    assert again["code"] == "RECOVERY_ALREADY_VERIFIED"


def test_reintroducing_the_fault_fails_the_regression_suite(
    client: TestClient, world: World
) -> None:
    eligible_candidate(client, world)
    with world.db.tx() as tx:
        cases = tx.execute(
            "SELECT * FROM regression_cases WHERE tenant_id = %s", (world.tenant,)
        ).fetchall()
        documents = intake.load_documents(tx, world.tenant, "c1")
    assistant = Assistant(world.stub)
    fixed = STABLE.model_copy(update={"tool": "deadline_v2"})
    assert replay_cases(assistant, fixed, documents, cases) == [True]
    assert replay_cases(assistant, STABLE, documents, cases) == [False]


def test_regressing_candidate_is_rejected(client: TestClient, world: World) -> None:
    """Fixes the ticket, but its broken export fails retention and the gate says so."""
    confirmed_incident(client, world)
    bad = STABLE.model_copy(update={"tool": "deadline_v2", "adapter_scale": 0.5})
    world.stub.broken.add(bad.digest)
    operator = Session(client, world, "ml_operator")
    with world.db.tx() as tx:
        candidate = patches.create_candidate(tx, world.tenant, bad, STABLE.digest, "configuration")
    evaluated = operator.post("/v1/evaluations", {"candidate_id": candidate}, 202)
    world.drain()
    decision = operator.get(f"/v1/reports/{evaluated['evaluation_id']}")["decision"]
    assert decision["outcome"] == "REJECT"
    assert {"RETENTION_REGRESSION", "SUBGROUP_HARM"} <= set(decision["reasons"])
    step = {"candidate_id": candidate, "evaluation_id": evaluated["evaluation_id"]}
    Session(client, world, "release_maintainer").post("/v1/releases", step, 409, If_Match="1")


def test_a_report_says_how_often_its_hidden_suite_has_decided(
    client: TestClient, world: World, database_url: str
) -> None:
    def hidden(name: str) -> list[Example]:
        prompt, answer = retention_case(3)
        return [
            Example(
                f"ex_{name}", "policy", f"policy/{name}", "t", "en", "policy/other", prompt, answer
            )
        ]

    with psycopg.connect(database_url, row_factory=dict_row) as owner:
        evaluation.load_labels(owner, world.tenant, "lockbox", hidden("first"))
    operator = Session(client, world, "ml_operator")

    def decide(change: dict[str, Any]) -> int:
        bundle = STABLE.model_copy(update=change)
        with world.db.tx() as tx:
            made = patches.create_candidate(
                tx, world.tenant, bundle, STABLE.digest, "configuration"
            )
        planned = operator.post("/v1/evaluations", {"candidate_id": made}, 202)
        world.drain()
        report = operator.get(f"/v1/reports/{planned['evaluation_id']}")
        return int(report["evidence"]["evaluator"]["earlier_decisions_on_hidden_suite"])

    assert [decide({"parser": "lossy"}), decide({"prompt": "prose_v2"})] == [0, 1]
    with psycopg.connect(database_url, row_factory=dict_row) as owner:
        assert (
            evaluation.renew_hidden(owner, world.tenant, hidden("second"))["decisions_it_made"] == 2
        )
    assert decide({"tool": "deadline_v2"}) == 0


def test_late_evaluator_cannot_replace_the_decision(client: TestClient, world: World) -> None:
    bad = STABLE.model_copy(update={"prompt": "prose_v2"})
    world.stub.broken.add(bad.digest)
    with world.db.tx() as tx:
        candidate = patches.create_candidate(tx, world.tenant, bad, STABLE.digest, "configuration")
    planned = Session(client, world, "ml_operator").post(
        "/v1/evaluations", {"candidate_id": candidate}, 202
    )
    evaluator = Assistant(world.stub)
    decided: list[dict[str, Any]] = []

    def evaluate(alive: Any) -> dict[str, Any]:
        return evaluation.evaluate_candidate(
            world.evaluator, world.tenant, planned["evaluation_id"], evaluator, POLICY.gate, alive
        )

    def overtaken(**_progress: Any) -> None:
        if not decided:
            decided.append(evaluate(lambda **_progress: None))
            world.stub.broken.discard(bad.digest)  # the late worker now sees a healthy bundle

    assert evaluate(overtaken) == decided[0]
    assert decided[0]["outcome"] == "REJECT"
    assert evaluate(lambda: None) == decided[0]  # a retried job repeats the answer


def test_waiting_generations_leave_the_database_free(
    client: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    reporter, auditor = Session(client, world, "reporter"), Session(client, world, "auditor")
    release = threading.Event()
    entered = threading.Semaphore(0)
    answer = world.stub.generate

    def blocked(bundle: Bundle, prompts: Sequence[str]) -> list[str]:
        entered.release()
        assert release.wait(30)
        return answer(bundle, prompts)

    monkeypatch.setattr(world.stub, "generate", blocked)
    waiting = dependencies.GENERATION_QUEUE  # more than the six connections of the test service
    slots = client.app.state.service.slots  # type: ignore[attr-defined]
    with ThreadPoolExecutor(waiting) as callers:
        runs = [callers.submit(reporter.post, "/v1/runs", QUESTION) for _ in range(waiting)]
        try:
            assert entered.acquire(timeout=10)
            deadline = time.monotonic() + 10
            while not slots.locked() and time.monotonic() < deadline:
                time.sleep(0.01)
            refused = reporter.post("/v1/runs", QUESTION, 429)
            assert refused["code"] == "GENERATION_QUEUE_FULL"
            auditor.get("/v1/deployment")
        finally:
            release.set()
        assert all(r.result()["answer"] for r in runs)


def test_case_shows_every_step_to_its_tenant_only(client: TestClient, world: World) -> None:
    candidate, evaluation_id = eligible_candidate(client, world)
    auditor = Session(client, world, "auditor")
    listed = auditor.get("/v1/incidents")["items"][0]
    case = auditor.get(f"/v1/incidents/{listed['incident_id']}")
    assert case["incident"]["status"] == "REPAIR_PENDING"
    assert [r["verdict"] for r in case["reviews"]] == ["CONFIRMED"]
    assert case["diagnoses"][0]["verdict"] == "COMPONENT"
    assert case["diagnoses"][0]["job_status"] == "SUCCEEDED"
    assert case["patches"][0]["result_revision"] == candidate
    assert case["candidates"][0]["evaluation_id"] == evaluation_id
    assert case["candidates"][0]["decision"]["outcome"] == "ELIGIBLE"
    assert [c["question"] for c in case["control_choices"]] == [LAMP["input"]["text"]]
    Session(client, world, "reporter").get(f"/v1/incidents/{listed['incident_id']}", 403)
    auditor.get("/v1/incidents/inc_0000000000000000", 404)


def test_missing_labels_hold_promotion() -> None:
    evidence = evaluation.build_evidence("model", [], [], {"c": True}, ("p", "p"), 1.0, True)
    decision = evaluation.gates.evaluate(evidence, POLICY.gate, "model")
    assert decision.outcome == "HOLD"
    assert "SAFETY_EVIDENCE_MISSING" in decision.reasons


def test_feedback_is_deduplicated_and_scoped(client: TestClient, world: World) -> None:
    reporter = Session(client, world, "reporter")
    run = reporter.post("/v1/runs", QUESTION)
    payload = {"run_id": run["run_id"], "reason": "WRONG_DEADLINE"}
    key = secrets.token_hex(8)
    first = reporter.post("/v1/feedback", payload, Idempotency_Key=key)
    assert reporter.post("/v1/feedback", payload, Idempotency_Key=key) == first
    changed = {**payload, "reason": "UNCLEAR"}
    assert reporter.post("/v1/feedback", changed, 409, Idempotency_Key=key)["code"] == (
        "IDEMPOTENCY_KEY_REUSED"
    )
    second = reporter.post("/v1/feedback", payload)
    assert (second["incident_id"], second["report_added"]) == (first["incident_id"], False)
    # Another reporter may not dispute, or even discover, a run they did not make.
    Session(client, world, "user2").post("/v1/feedback", payload, 404)


def test_invalid_feedback_cannot_start_a_diagnosis(client: TestClient, world: World) -> None:
    reporter = Session(client, world, "reporter")
    run = reporter.post("/v1/runs", LAMP)
    report = reporter.post("/v1/feedback", {"run_id": run["run_id"], "reason": "WRONG_DEADLINE"})
    adjudicator = Session(client, world, "adjudicator")
    path = f"/v1/incidents/{report['incident_id']}/truth-reviews"
    base = {"evidence_ref": "KB-2@1", "rationale": "The policy says 7 days."}
    same = {"parsed": {"doc": "KB-2@1", "value": 7, "unit": "calendar_days", "exception": "none"},
            "deadline": "2026-06-12"}  # fmt: skip
    refused = adjudicator.post(path, {**base, "verdict": "CONFIRMED", "reference": same}, 422)
    assert refused["code"] == "REFERENCE_EQUALS_ANSWER"
    adjudicator.post(path, {**base, "verdict": "INVALID_FEEDBACK"})
    Session(client, world, "ml_operator").post("/v1/diagnoses", {
        "incident_id": report["incident_id"], "baseline_digest": STABLE.digest,
        "trusted": {}, "control_runs": [run["run_id"]]}, 409)  # fmt: skip


def test_dataset_patch_conflict_and_self_review(client: TestClient, world: World) -> None:
    incident, _, _ = confirmed_incident(client, world)
    good = '{"doc":"KB-1@1","value":5,"unit":"business_days","exception":"none"}'
    wrong = good.replace("business", "calendar")
    records = [(f"ex_{i:012x}", "policy", f"Task: policy\nrecord {i}", wrong) for i in range(4)]
    author = Principal("author", world.tenant, frozenset({"ml_operator", "patch_reviewer"}))
    second = Principal("second", world.tenant, frozenset({"patch_reviewer"}))
    with world.db.tx() as tx:
        root = patches.import_dataset(tx, world.tenant, records)
        for state in ("REPRODUCED", "DIAGNOSED"):
            patches.move_incident(tx, world.tenant, incident, state)

    def item(
        index: int, operation: Any = "REPLACE", answer: str | None = good
    ) -> patches.PatchItem:
        identifier, _, prompt, old = records[index]
        return patches.PatchItem(
            operation=operation, example_id=identifier, new_answer=answer, evidence="KB-1@1",
            original_sha256=patches.record_sha256(prompt, old),
        )  # fmt: skip

    def attempt(action: Any) -> Any:
        with world.db.tx() as tx:
            return action(tx)

    one_ = attempt(lambda tx: patches.propose_dataset_patch(tx, author, incident, root, [item(0)]))
    two = attempt(lambda tx: patches.propose_dataset_patch(
        tx, author, incident, root, [item(0), item(1, "EXCLUDE", None)]))  # fmt: skip
    with pytest.raises(patches.Conflict, match="author"):
        attempt(
            lambda tx: patches.review(tx, author, one_["patch_id"], one_["digest"], "APPROVE", "s")
        )
    for patch in (one_, two):
        attempt(
            lambda tx, p=patch: patches.review(
                tx, second, p["patch_id"], p["digest"], "APPROVE", "s"
            )
        )
    applied = attempt(lambda tx: patches.apply(tx, author, one_["patch_id"]))
    assert attempt(lambda tx: patches.apply(tx, author, one_["patch_id"])) == applied
    # Approved against a parent that no longer is the head: it needs a rebase and a new approval.
    assert attempt(lambda tx: patches.apply(tx, author, two["patch_id"]))["status"] == "STALE"
    with world.db.tx() as tx:
        child, parent = (patches.members(tx, world.tenant, r) for r in (applied["result"], root))
    assert child[records[0][0]]["answer"] == good
    assert parent[records[0][0]]["answer"] == wrong
    with pytest.raises(patches.Stale, match="PARENT"):
        attempt(lambda tx: patches.propose_dataset_patch(tx, author, incident, root, [item(2)]))
    with pytest.raises(patches.Stale, match=records[0][0]):
        attempt(lambda tx: patches.propose_dataset_patch(
            tx, author, incident, applied["result"], [item(0)]))  # fmt: skip


def test_one_user_cannot_take_the_whole_generator(client: TestClient, world: World) -> None:
    first, second = Session(client, world, "reporter"), Session(client, world, "ml_operator")
    client.app.state.service.runs_per_minute = 2  # type: ignore[attr-defined]
    for _ in range(2):
        first.post("/v1/runs", LAMP)
    refused = first.post("/v1/runs", LAMP, 429)
    assert refused["code"] == "TOO_MANY_QUESTIONS"
    second.post("/v1/runs", LAMP)


def test_listings_follow_a_case_from_report_to_regression(client: TestClient, world: World) -> None:
    candidate, evaluation = eligible_candidate(client, world)
    operator, reporter = Session(client, world, "ml_operator"), Session(client, world, "reporter")
    (mine,) = reporter.get("/v1/my-reports")["items"]
    assert (mine["question"], mine["status"]) == (QUESTION["input"]["text"], "REPAIR_PENDING")
    assert Session(client, world, "auditor").get("/v1/my-reports", 403)
    (kept,) = operator.get("/v1/regressions")["items"]
    assert (kept["status"], kept["reference"]) == ("REQUIRED", TRUTH)
    assert reporter.get("/v1/regressions", 403)
    assert operator.get("/v1/training-runs") == {"items": []}

    maintainer = Session(client, world, "release_maintainer")
    generation = maintainer.get("/v1/deployment")["generation"]
    maintainer.post("/v1/releases", {"candidate_id": candidate, "evaluation_id": evaluation},
                    **{"If-Match": str(generation)})  # fmt: skip
    reporter.post("/v1/runs", QUESTION)
    client.app.state.service.executor.submit(lambda: None).result()  # type: ignore[attr-defined]
    shadow = maintainer.get("/v1/deployment/shadow")
    assert (shadow["compared"], shadow["different"]) == (1, 1)
    (case,) = shadow["cases"]
    assert case["served"] != case["candidate"]
    assert "2026-06-19" in case["candidate"]


def test_repeated_login_failures_are_limited(client: TestClient, world: World) -> None:
    def attempt(login: str, password: str) -> int:
        body = {"tenant": world.tenant, "login": login, "password": password}
        return client.post("/v1/session", json=body).status_code

    account = f"reporter-{world.tenant}"
    assert [attempt(account, "wrong") for _ in range(10)] == [401] * 10
    assert attempt(account, PASSWORD) == 429
    # Unknown accounts behave the same, so the limit does not reveal which logins exist.
    assert [attempt("nobody", "wrong") for _ in range(11)] == [401] * 10 + [429]
    assert attempt(f"auditor-{world.tenant}", PASSWORD) == 201
    with psycopg.connect(world.url) as owner:  # the service role may not rewrite this history
        owner.execute(
            "UPDATE login_failures SET failed_at = failed_at - interval '16 minutes' "
            "WHERE tenant_id = %s",
            (world.tenant,),
        )
    assert attempt(account, PASSWORD) == 201


def test_every_mutation_needs_session_csrf_and_role(client: TestClient, world: World) -> None:
    assert client.get("/v1/incidents").status_code == 401
    auditor = Session(client, world, "auditor")
    headers = auditor.headers()
    assert client.post("/v1/feedback", json={"run_id": "run_" + "0" * 16, "reason": "UNCLEAR"},
                       headers=headers).status_code == 403  # fmt: skip
    del headers["X-CSRF-Token"]
    assert client.post("/v1/jobs/x/cancel", headers=headers).json()["detail"] == "csrf"
    bad = {"tenant": world.tenant, "login": f"auditor-{world.tenant}", "password": "wrong"}
    assert client.post("/v1/session", json=bad).status_code == 401
    assert client.post("/v1/session", json={**bad, "login": "nobody"}).status_code == 401
    assert client.delete("/v1/session", headers=auditor.headers()).status_code == 204
    auditor.get("/v1/incidents", 401)


def test_a_new_document_counts_from_the_next_question(
    client: TestClient, world: World, database_url: str
) -> None:
    with world.db.tx() as tx:
        healthy = intake.save_bundle(tx, world.tenant, HEALTHY)
        tx.execute(
            "UPDATE deployments SET stable_digest = %s WHERE tenant_id = %s",
            (healthy, world.tenant),
        )
    reporter = Session(client, world, "reporter")
    chair = {"input": {**LAMP["input"], "text": "How long do I have to return my chair?"},
             "task_time": LAMP["task_time"]}  # fmt: skip

    def answer() -> Any:
        run = reporter.post("/v1/runs", chair)
        return reporter.get(f"/v1/runs/{run['run_id']}")["final_answer"]

    assert answer() is None
    with psycopg.connect(database_url) as owner:
        owner.execute("INSERT INTO source_documents VALUES (%s,'c1','KB-3@1','chair',%s,'2026-01-01',NULL)",
                      (world.tenant, "You have 9 days to return any chair."))  # fmt: skip
    assert "9 calendar days" in answer()


def test_revoked_membership_takes_effect_immediately(client: TestClient, world: World) -> None:
    auditor = Session(client, world, "auditor")
    auditor.get("/v1/incidents")
    with world.db.tx() as tx:
        tx.execute(
            "UPDATE memberships SET expires_at = now() - interval '1 second' "
            "WHERE tenant_id = %s AND 'auditor' = ANY(roles)", (world.tenant,),
        )  # fmt: skip
    auditor.get("/v1/incidents", 401)


def test_tenants_cannot_see_each_other(client: TestClient, world: World, database_url: str) -> None:
    incident, run_id, _ = confirmed_incident(client, world)
    other = World(database_url, f"t_{secrets.token_hex(4)}")
    try:
        stranger = Session(client, other, "auditor")
        assert stranger.get(f"/v1/runs/{run_id}", 404)["code"] == "RUN_NOT_FOUND"
        assert stranger.get("/v1/incidents")["items"] == []
        Session(client, other, "adjudicator").post(
            f"/v1/incidents/{incident}/truth-reviews",
            {"verdict": "DISPUTED", "evidence_ref": "x", "rationale": "x"}, 404,
        )  # fmt: skip
    finally:
        other.db.close()
        other.evaluator.close()


def test_malformed_requests_fail_predictably(client: TestClient, world: World) -> None:
    reporter = Session(client, world, "reporter")

    def send(content: str, **headers: str) -> Any:
        merged = {**reporter.headers(), "Content-Type": "application/json", **headers}
        return client.post("/v1/runs", content=content, headers=merged)

    assert send("{").status_code == 400
    assert send("[" * 5000).status_code == 400
    assert send(json.dumps({**QUESTION, "tenant": "x"})).status_code == 422
    assert send(json.dumps({**QUESTION, "task_time": "secret-value"})).text.count("secret") == 0
    assert send("x" * (256 * 1024 + 1)).status_code == 413
    assert client.get("/v1/incidents?cursor=%21", headers=reporter.headers()).status_code == 403
    auditor = Session(client, world, "auditor")
    auditor.get("/v1/incidents?cursor=AAAA", 422)
    auditor.get("/v1/incidents?limit=1000", 422)


def test_incident_pages_are_complete_and_disjoint(client: TestClient, world: World) -> None:
    reporter = Session(client, world, "reporter")
    expected = set()
    for _ in range(5):
        run = reporter.post("/v1/runs", LAMP)
        report = {"run_id": run["run_id"], "reason": "UNCLEAR"}
        expected.add(reporter.post("/v1/feedback", report)["incident_id"])
    auditor = Session(client, world, "auditor")
    seen: list[str] = []
    cursor = ""
    while True:
        page = auditor.get(f"/v1/incidents?limit=2{cursor}")
        seen += [i["incident_id"] for i in page["items"]]
        if page["next_cursor"] is None:
            break
        cursor = f"&cursor={page['next_cursor']}"
    assert len(seen) == 5
    assert set(seen) == expected
    task = LAMP["input"]["task"]
    counted = auditor.get("/v1/incidents?limit=1&counts=true")["counts"]
    assert counted["status"] == {"VALIDATING": 5}
    assert counted["task"] == {task: 5}
    severity = next(iter(counted["severity"]))
    chosen = auditor.get(f"/v1/incidents?status=VALIDATING&severity={severity}&task={task}")[
        "items"
    ]
    assert len(chosen) == counted["severity"][severity]
    for nothing in ("status=CLOSED", "severity=critical", "task=other"):
        assert auditor.get(f"/v1/incidents?{nothing}")["items"] == []


def test_worker_discards_result_when_cancelled_midway(world: World) -> None:
    committed: list[str] = []

    def slow(held: Lease, _alive: Any) -> tuple[dict[str, Any], Any]:
        with world.db.tx() as tx:
            jobs.cancel(tx, held.tenant_id, held.job_id)
        return {}, lambda _tx: committed.append("published")

    world.worker._investigator.handlers["slow"] = slow
    with world.db.tx() as tx:
        job_id = jobs.enqueue(tx, world.tenant, "slow", {})
    world.drain()
    with world.db.tx() as tx:
        row = tx.execute("SELECT status FROM jobs WHERE job_id = %s", (job_id,)).fetchone()
    assert row == {"status": "CANCELLED"}
    assert committed == []


@pytest.mark.parametrize("yields", [True, False])
def test_a_job_over_its_time_limit_is_failed_once(
    world: World, monkeypatch: pytest.MonkeyPatch, yields: bool
) -> None:
    """Also when the work never reports back, as inside one long native call."""
    from antibody import worker

    monkeypatch.setattr(worker, "HEARTBEAT_SECONDS", 0.05)
    monkeypatch.setattr(world.worker, "_job_seconds", {"endless": 0.1})
    committed: list[str] = []
    seen: list[str] = []

    def status() -> dict[str, Any]:
        with world.db.tx() as tx:
            row = tx.execute(
                "SELECT status, error, attempts FROM jobs WHERE job_id = %s", (job_id,)
            )
            found = row.fetchone()
        assert found is not None
        return found

    def endless(_held: Lease, alive: Any) -> tuple[dict[str, Any], Any]:
        for _ in range(500):
            if yields:
                alive()
            elif status()["status"] == "FAILED_FINAL":
                seen.append("failed while still working")
                break
            time.sleep(0.01)
        return {}, lambda _tx: committed.append("published")

    world.worker._investigator.handlers["endless"] = endless
    with world.db.tx() as tx:
        job_id = jobs.enqueue(tx, world.tenant, "endless", {})
    world.drain()
    row = status()
    assert (row["status"], row["attempts"]) == ("FAILED_FINAL", 1)
    assert "time limit" in row["error"]
    assert committed == []
    assert bool(seen) is not yields


def test_running_job_stops_soon_after_cancellation(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from antibody import worker

    monkeypatch.setattr(worker, "HEARTBEAT_SECONDS", 0.05)
    steps = 0

    def endless(held: Lease, alive: Any) -> tuple[dict[str, Any], Any]:
        nonlocal steps
        with world.db.tx() as tx:
            jobs.cancel(tx, held.tenant_id, held.job_id)
        for _ in range(500):
            alive()
            steps += 1
            time.sleep(0.01)
        raise AssertionError("cancellation never reached the running job")

    world.worker._investigator.handlers["endless"] = endless
    with world.db.tx() as tx:
        job_id = jobs.enqueue(tx, world.tenant, "endless", {})
    world.drain()
    with world.db.tx() as tx:
        row = tx.execute("SELECT status FROM jobs WHERE job_id = %s", (job_id,)).fetchone()
    assert row == {"status": "CANCELLED"}
    assert steps < 500


def test_one_trace_identifier_links_request_job_and_error(
    client: TestClient, world: World, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO", logger="antibody")
    eligible_candidate(client, world)
    with world.db.tx() as tx:
        row = tx.execute("SELECT payload->>'trace_id' AS trace FROM jobs WHERE tenant_id = %s "
                         "AND kind = 'diagnosis'", (world.tenant,)).fetchone()  # fmt: skip
    assert row is not None
    lines = [r.getMessage() for r in caplog.records if f"trace={row['trace']} " in r.getMessage()]
    assert [line.split()[1] for line in lines] == ["POST", "job", "job"]
    assert "/v1/diagnoses 202" in lines[0]


def test_health_shows_live_progress_of_a_running_job(
    client: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from antibody import worker

    monkeypatch.setattr(worker, "HEARTBEAT_SECONDS", 0.02)
    auditor = Session(client, world, "auditor")
    seen: dict[str, Any] = {}

    def training(_held: Lease, alive: Any) -> tuple[dict[str, Any], Any]:
        for step in range(500):
            alive(done=step, total=500, unit="steps", loss=0.5)
            running = auditor.get("/v1/health")["running"]
            if running and running[0]["progress"]:
                seen.update(running[0])
                return {}, lambda _tx: None
            time.sleep(0.01)
        raise AssertionError("progress never reached the database")

    world.worker._investigator.handlers["watched"] = training
    with world.db.tx() as tx:
        jobs.enqueue(tx, world.tenant, "watched", {})
    assert auditor.get("/v1/health")["waiting"]["jobs"] == 1
    world.drain()
    assert seen["kind"] == "watched"
    assert seen["progress"]["total"] == 500
    assert seen["lease_seconds"] > 0
    after = auditor.get("/v1/health")
    assert (after["running"], after["waiting"]["jobs"], after["failed"]) == ([], 0, [])
    Session(client, world, "reporter").get("/v1/health", 403)


def test_a_verdict_may_arrive_after_the_retention_period(client: TestClient, world: World) -> None:
    """A late label still finds its answer, and the delay is visible instead of hidden."""
    reporter = Session(client, world, "reporter")
    run = reporter.post("/v1/runs", QUESTION)
    report = reporter.post("/v1/feedback", {"run_id": run["run_id"], "reason": "WRONG_DEADLINE"})
    forgotten = reporter.post("/v1/runs", LAMP)
    with psycopg.connect(world.url) as owner:
        owner.execute("UPDATE runs SET created_at = now() - interval '20 days' "
                      "WHERE tenant_id = %s", (world.tenant,))  # fmt: skip
        retention.expire(owner, days=10)
    reporter.get(f"/v1/runs/{forgotten['run_id']}", 404)
    Session(client, world, "adjudicator").post(
        f"/v1/incidents/{report['incident_id']}/truth-reviews",
        {"verdict": "CONFIRMED", "reference": TRUTH, "evidence_ref": "KB-1@2",
         "rationale": "Weekends are not working days."},
    )  # fmt: skip
    seen = Session(client, world, "auditor").get("/v1/health")["reports"]
    assert (seen["answers"], seen["confirmed"], seen["waiting"]) == (1, 1, 0)
    assert seen["median_seconds_to_verdict"] == pytest.approx(20 * 86400, rel=0.01)


def test_repair_and_release_open_no_connection(
    client: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The database is reached by the C client, so any connect here would leave the service."""
    attempts: list[Any] = []

    def refuse(_socket: Any, address: Any) -> None:
        attempts.append(address)
        raise PermissionError("outbound connections are not allowed")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    with world.db.tx() as tx:
        tx.execute(
            "INSERT INTO source_documents VALUES (%s, 'c1', 'KB-9@1', 'radio', "
            "'You have 9 days to return any radio. See http://203.0.113.9/more', "
            "'2026-01-01', NULL)", (world.tenant,),
        )  # fmt: skip
    asked = Session(client, world, "reporter").post("/v1/runs", {
        "input": {"task": "policy", "text": "Return my radio, details at http://203.0.113.9/",
                  "start_date": "2026-06-05"}, "task_time": "2026-06-05"})  # fmt: skip
    assert "KB-9@1" in asked["answer"]
    eligible_candidate(client, world)
    assert attempts == []


def test_health_separates_reports_from_confirmed_errors(client: TestClient, world: World) -> None:
    confirmed_incident(client, world)
    reporter = Session(client, world, "reporter")
    judge = Session(client, world, "adjudicator")
    for question, verdict in (
        (LAMP, "INVALID_FEEDBACK"),
        ({**LAMP, "task_time": "2026-06-07"}, None),
    ):
        run = reporter.post("/v1/runs", question)
        report = reporter.post("/v1/feedback", {"run_id": run["run_id"], "reason": "WRONG_FIELD"})
        if verdict:
            judge.post(f"/v1/incidents/{report['incident_id']}/truth-reviews", {
                "verdict": verdict, "evidence_ref": "KB-2@1", "rationale": "the answer is right"})  # fmt: skip
    reporter.post("/v1/runs", {**LAMP, "task_time": "2026-06-08"})

    seen = Session(client, world, "auditor").get("/v1/health")["reports"]
    assert (seen["answers"], seen["reported"], seen["waiting"]) == (5, 3, 1)
    assert (seen["confirmed"], seen["not_an_error"], seen["disputed"]) == (1, 1, 0)
    assert seen["median_seconds_to_verdict"] > 0


def test_drift_alert_fires_once_and_separates_input_from_outcome(
    client: TestClient, world: World
) -> None:
    def traffic(prefix: str, text: str, age: str) -> None:
        with psycopg.connect(world.url) as owner, owner.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO runs (tenant_id, run_id, bundle_digest, principal_id, task, input, "
                "task_time, cohort, state, trace, created_at) VALUES (%s, %s, %s, %s, 'policy', "
                "%s, '2026-06-05', 'stable', 'COMPLETED', '{\"error\": null}', now() - %s::interval)",
                [(world.tenant, f"{prefix}{i}", STABLE.digest, f"{prefix}{i}",
                  json.dumps({"text": text}), age) for i in range(40)],
            )  # fmt: skip

    def alerts() -> list[str]:
        with world.db.tx() as tx:
            rows = tx.execute("SELECT kind FROM events WHERE tenant_id = %s AND kind LIKE 'drift%%' "
                              "ORDER BY sequence", (world.tenant,)).fetchall()  # fmt: skip
        return [r["kind"] for r in rows]

    traffic("old", "How long do I have to return it?", "3 days")
    traffic("new", "How long do I have to return it?", "1 hour")
    with world.db.tx() as tx:
        assert monitoring.check(tx, world.tenant, POLICY.drift)["shifted"] == []
    traffic("hindi", "मुझे इसे कब तक लौटाना होगा कृपया बताइए", "1 hour")
    world.worker.watch_rollouts()
    assert alerts() == []  # the previous check is less than an hour old
    with world.db.tx() as tx:
        assert monitoring.check(tx, world.tenant, POLICY.drift)["shifted"] == ["script"]
        monitoring.check(tx, world.tenant, POLICY.drift)
    assert alerts() == ["drift.detected"]
    found = Session(client, world, "auditor").get("/v1/drift")
    assert found["report"]["result"]["verdict"] == "STABLE"
    assert found["report"]["script"]["kind"] == "input"


def test_an_unusual_reviewer_is_shown_to_the_auditor_only(client: TestClient, world: World) -> None:
    def reviewed(reviewer: str, approved: int, rejected: int) -> None:
        with psycopg.connect(world.url) as owner:
            run, incident = f"run-{reviewer}", f"inc-{reviewer}"
            owner.execute(
                "INSERT INTO runs (tenant_id, run_id, bundle_digest, principal_id, task, input, "
                "task_time, cohort, state, trace) VALUES (%s, %s, %s, 'p', 'policy', "
                "'{\"text\": \"x\"}', '2026-06-05', 'stable', 'COMPLETED', '{\"error\": null}')", (world.tenant, run, STABLE.digest),
            )  # fmt: skip
            owner.execute("INSERT INTO incidents (tenant_id, incident_id, run_id, status, severity)"
                          " VALUES (%s, %s, %s, 'RECEIVED', 'low')", (world.tenant, incident, run))  # fmt: skip
            for i in range(approved + rejected):
                patch = f"pat-{reviewer}-{i}"
                owner.execute(
                    "INSERT INTO patches (tenant_id, patch_id, incident_id, kind, parent_revision, "
                    "digest, status, author, changes, expires_at, created_at) VALUES (%s, %s, %s, "
                    "'dataset', 'd', 'd', 'SUBMITTED', 'author', '[]', now(), now() - interval '1 h')",
                    (world.tenant, patch, incident),
                )  # fmt: skip
                owner.execute("INSERT INTO patch_reviews VALUES (%s, %s, %s, 'd', %s, 's')",
                              (world.tenant, patch, reviewer,
                               "APPROVE" if i < approved else "REJECT"))  # fmt: skip

    def alerts() -> list[Any]:
        with world.db.tx() as tx:
            return tx.execute("SELECT kind, payload FROM events WHERE tenant_id = %s AND kind "
                              "LIKE 'conduct%%'", (world.tenant,)).fetchall()  # fmt: skip

    reviewed("calm-1", 12, 12)
    reviewed("calm-2", 12, 12)
    world.worker.watch_rollouts()
    assert alerts() == []
    reviewed("eager", 30, 0)
    for _ in range(2):
        with world.runner.tx() as tx:
            conduct.check(tx, world.tenant, POLICY.conduct)
    (alert,) = alerts()
    assert alert["kind"] == "conduct.detected"
    assert "eager" not in json.dumps(alert["payload"])
    found = Session(client, world, "auditor").get("/v1/conduct")
    assert ("eager", "APPROVES_MORE") in {(f["person"], f["sign"]) for f in found["findings"]}
    Session(client, world, "patch_reviewer").get("/v1/conduct", expect=403)


def test_reviews_are_limited_per_person(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(conduct, "REVIEWS_PER_HOUR", 2)
    who, other = (Principal(p, world.tenant, frozenset({"adjudicator"})) for p in ("p1", "p2"))
    with world.db.tx() as tx:
        for _ in range(2):
            conduct.require_capacity(tx, who)
            ledger.audit(tx, who, "truth.reviewed", "inc")
        conduct.require_capacity(tx, other)
        with pytest.raises(errors.Throttled, match="at most 2"):
            conduct.require_capacity(tx, who)


def test_event_stream_is_ordered_resumable_and_ends_with_the_session(
    client: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(api, "SSE_POLL_SECONDS", 0.01)
    session = Session(client, world, "ml_operator")
    with world.db.tx() as tx:
        who = auth.resolve(tx, session.cookie).principal
        for revision in (1, 2, 3):
            ledger.emit(tx, world.tenant, "test", "x", f"test.{revision}", revision)

    class Connected:
        async def is_disconnected(self) -> bool:
            return False

    service = Service(world.db, world.stub, POLICY)

    async def read(cursor: int, count: int) -> list[str]:
        stream = api._stream(Connected(), service, who, session.cookie, cursor)  # type: ignore[arg-type]
        try:
            return [await asyncio.wait_for(anext(stream), 5) for _ in range(count)]
        finally:
            await stream.aclose()  # type: ignore[attr-defined]

    def revisions(messages: list[str]) -> list[int]:
        return [json.loads(m.split("data: ")[1])["revision"] for m in messages]

    first = asyncio.run(read(0, 3))
    assert revisions(first) == [1, 2, 3]
    cursor = int(first[0].split("\n")[0].removeprefix("id: "))
    assert revisions(asyncio.run(read(cursor, 2))) == [2, 3]

    last = int(first[2].split("\n")[0].removeprefix("id: "))
    response = client.delete("/v1/session", headers=session.headers())
    assert response.status_code == 204, response.text
    assert asyncio.run(read(last, 1)) == ["event: closed\ndata: {}\n\n"]
    assert service.streams[world.tenant] == 0


def test_openapi_lists_every_versioned_route(world: World) -> None:
    paths = world.app.openapi()["paths"]
    expected = {
        "/v1/runs", "/v1/runs/{run_id}", "/v1/feedback", "/v1/incidents", "/v1/incidents/{incident_id}", "/v1/health",
        "/v1/incidents/{incident_id}/truth-reviews", "/v1/diagnoses", "/v1/diagnoses/{diagnosis_id}",
        "/v1/attributions", "/v1/attributions/{attribution_id}", "/v1/patches",
        "/v1/patches/{patch_id}/reviews", "/v1/training-runs", "/v1/evaluations", "/v1/releases",
        "/v1/releases/rollback", "/v1/recoveries/{recovery_id}/retry", "/v1/jobs/{job_id}", "/v1/jobs/{job_id}/cancel", "/v1/events",
        "/v1/reports/{evaluation_id}", "/livez", "/readyz", "/metrics",
    }  # fmt: skip
    assert expected <= paths.keys()


def test_only_an_adjudicator_decides_and_a_dispute_stays_open(
    client: TestClient, world: World
) -> None:
    reporter = Session(client, world, "reporter")
    run = reporter.post("/v1/runs", QUESTION)
    report = reporter.post("/v1/feedback", {"run_id": run["run_id"], "reason": "WRONG_DEADLINE"})
    path = f"/v1/incidents/{report['incident_id']}/truth-reviews"
    dispute = {"verdict": "DISPUTED", "evidence_ref": "KB-1@2", "rationale": "Two readings."}
    for role in PERMISSIONS:
        if "truth.review" not in PERMISSIONS[role]:
            Session(client, world, role).post(path, dispute, 403)
    judge = Session(client, world, "adjudicator")
    judge.post(path, dispute)
    judge.post(path, {"verdict": "CONFIRMED", "reference": TRUTH, "evidence_ref": "KB-1@2",
                      "rationale": "Weekends are not working days."})  # fmt: skip
    auditor = Session(client, world, "auditor")
    case = auditor.get(f"/v1/incidents/{report['incident_id']}")
    assert case["incident"]["status"] == "CONFIRMED"
    # The dissent is kept beside the later decision.
    assert {(r["verdict"], r["rationale"]) for r in case["reviews"]} == {
        ("DISPUTED", "Two readings."), ("CONFIRMED", "Weekends are not working days.")}  # fmt: skip


def test_an_expired_patch_is_neither_approved_nor_applied(client: TestClient, world: World) -> None:
    incident, _, control = confirmed_incident(client, world)
    operator = Session(client, world, "ml_operator")
    reviewer = Session(client, world, "patch_reviewer")
    operator.post("/v1/diagnoses", {
        "incident_id": incident, "baseline_digest": STABLE.digest,
        "trusted": {"tool": "deadline_v2", "corpus_revision": "c1"}, "control_runs": [control],
    }, 202)  # fmt: skip
    world.drain()

    def propose() -> dict[str, Any]:
        made: dict[str, Any] = operator.post("/v1/patches", {
            "incident_id": incident, "parent_revision": STABLE.digest,
            "changes": {"tool": "deadline_v2"}})  # fmt: skip
        return made

    def age(patch: str) -> None:
        with psycopg.connect(world.url) as owner:
            owner.execute("UPDATE patches SET expires_at = now() - interval '1 second' "
                          "WHERE tenant_id = %s AND patch_id = %s", (world.tenant, patch))  # fmt: skip

    def approve(patch: dict[str, Any]) -> Any:
        return reviewer.post(f"/v1/patches/{patch['patch_id']}/reviews", {
            "digest": patch["digest"], "decision": "APPROVE", "statement": "Tool fix."})  # fmt: skip

    unreviewed = propose()
    age(unreviewed["patch_id"])
    assert approve(unreviewed)["status"] == "EXPIRED"
    approved = propose()
    assert approve(approved)["status"] == "APPROVED"
    age(approved["patch_id"])
    applied = operator.post(f"/v1/patches/{approved['patch_id']}/apply")
    assert applied["status"] == "EXPIRED"
    with world.db.tx() as tx:
        made = tx.execute("SELECT 1 FROM candidates WHERE tenant_id = %s", (world.tenant,))
        assert made.fetchall() == []


def test_a_generation_over_its_deadline_is_answered_with_504(
    client: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    reporter = Session(client, world, "reporter")
    release = threading.Event()
    answer = world.stub.generate

    def slow(bundle: Bundle, prompts: Sequence[str]) -> list[str]:
        assert release.wait(30)
        return answer(bundle, prompts)

    monkeypatch.setattr(world.stub, "generate", slow)
    monkeypatch.setattr(dependencies, "GENERATION_DEADLINE_SECONDS", 0.05)
    try:
        late = reporter.post("/v1/runs", QUESTION, 504)
    finally:
        release.set()
    assert (late["code"], late["retryable"]) == ("GENERATION_DEADLINE", True)
    with world.db.tx() as tx:
        stored = tx.execute("SELECT 1 FROM runs WHERE tenant_id = %s", (world.tenant,))
        assert stored.fetchall() == []


def test_probes_are_open_and_metrics_are_not(client: TestClient, world: World) -> None:
    client.cookies.clear()
    assert client.get("/livez").json() == {"status": "alive"}
    assert client.get("/readyz").json() == {"status": "ready"}
    assert client.get("/metrics").status_code == 401
    Session(client, world, "reporter").get("/metrics", 403)
    auditor = Session(client, world, "auditor")
    auditor.get(f"/v1/runs/run_{'0' * 16}", 404)
    page = client.get("/metrics", headers=auditor.headers())
    assert page.status_code == 200
    assert 'route="/v1/runs/{run_id}"' in page.text
    for private in (world.tenant, "run_0000"):
        assert private not in page.text


def test_an_idle_event_stream_is_kept_alive_and_streams_are_bounded(
    client: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(api, "SSE_POLL_SECONDS", 0.01)
    monkeypatch.setattr(api, "SSE_HEARTBEAT_SECONDS", 0.02)
    session = Session(client, world, "auditor")
    with world.db.tx() as tx:
        who = auth.resolve(tx, session.cookie).principal

    class Connected:
        async def is_disconnected(self) -> bool:
            return False

    service = Service(world.db, world.stub, POLICY)

    async def idle() -> str:
        stream = api._stream(Connected(), service, who, session.cookie, 10**12)  # type: ignore[arg-type]
        try:
            # The log does not hold this position, so the reader first has to reload.
            assert "event: resync" in await asyncio.wait_for(anext(stream), 5)
            return await asyncio.wait_for(anext(stream), 5)
        finally:
            await stream.aclose()  # type: ignore[attr-defined]

    assert asyncio.run(idle()) == ": keep-alive\n\n"
    client.app.state.service.streams[world.tenant] = api.SSE_LIMIT_PER_TENANT  # type: ignore[attr-defined]
    session.get("/v1/events", 429)


class AlwaysConnected:
    async def is_disconnected(self) -> bool:
        return False


def test_an_event_committed_late_is_still_delivered(
    client: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(api, "SSE_POLL_SECONDS", 0.01)
    session = Session(client, world, "auditor")
    with world.db.tx() as tx:
        who = auth.resolve(tx, session.cookie).principal
    service = Service(world.db, world.stub, POLICY)

    async def read() -> list[str]:
        stream = api._stream(AlwaysConnected(), service, who, session.cookie, 0)  # type: ignore[arg-type]
        with world.db.tx() as slow:
            ledger.emit(slow, world.tenant, "test", "slow", "test.first")
            with world.db.tx() as fast:
                ledger.emit(fast, world.tenant, "test", "fast", "test.second")
            waiting = asyncio.ensure_future(anext(stream))  # type: ignore[arg-type]
            await asyncio.sleep(0.1)
            assert not waiting.done()
        got = [await asyncio.wait_for(waiting, 5), await asyncio.wait_for(anext(stream), 5)]
        await stream.aclose()  # type: ignore[attr-defined]
        return [json.loads(m.split("data: ")[1])["kind"] for m in got]

    assert asyncio.run(read()) == ["test.first", "test.second"]


def test_a_reader_far_behind_reloads_and_continues_from_the_end(
    client: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(api, "SSE_POLL_SECONDS", 0.01)
    monkeypatch.setattr(api, "SSE_BATCH", 2)
    monkeypatch.setattr(api, "SSE_MAX_BACKLOG", 5)
    session = Session(client, world, "auditor")
    with world.db.tx() as tx:
        who = auth.resolve(tx, session.cookie).principal
    service = Service(world.db, world.stub, POLICY)

    def emit(count: int) -> None:
        with world.db.tx() as tx:
            for i in range(count):
                ledger.emit(tx, world.tenant, "test", "x", "test.event", i)

    async def read() -> None:
        emit(3)
        stream = api._stream(AlwaysConnected(), service, who, session.cookie, 0)  # type: ignore[arg-type]
        assert "test.event" in await asyncio.wait_for(anext(stream), 5)
        emit(20)  # while this reader is still busy with its first batch
        assert "test.event" in await asyncio.wait_for(anext(stream), 5)
        resync = await asyncio.wait_for(anext(stream), 5)
        assert "event: resync" in resync
        with world.db.tx() as tx:
            last = tx.execute("SELECT max(sequence) AS n FROM events WHERE tenant_id = %s",
                              (world.tenant,)).fetchone()  # fmt: skip
        assert last is not None
        assert resync.startswith(f"id: {last['n']}\n")
        emit(1)
        message = await asyncio.wait_for(anext(stream), 5)
        assert int(message.split("\n")[0].removeprefix("id: ")) > last["n"]
        await stream.aclose()  # type: ignore[attr-defined]

    asyncio.run(read())


def test_a_new_login_ends_the_previous_session_and_outcomes_are_audited(
    client: TestClient, world: World
) -> None:
    first = Session(client, world, "auditor")
    account = {"tenant": world.tenant, "login": f"auditor-{world.tenant}"}
    cookie = {"Cookie": f"antibody_session={first.cookie}"}
    wrong = client.post("/v1/session", json={**account, "password": "not this one"}, headers=cookie)
    assert wrong.status_code == 401
    first.get("/v1/me")  # a refused login leaves the session alone
    again = client.post("/v1/session", json={**account, "password": PASSWORD}, headers=cookie)
    client.cookies.clear()
    assert again.status_code == 201
    assert again.cookies["antibody_session"] != first.cookie
    first.get("/v1/me", 401)
    with world.db.tx() as tx:
        rows = tx.execute(
            "SELECT action, detail FROM audit WHERE tenant_id = %s AND action LIKE 'session.%%' "
            "ORDER BY audit_id", (world.tenant,),
        ).fetchall()  # fmt: skip
    assert [r["action"] for r in rows] == ["session.created", "session.refused", "session.created"]
    assert "not this one" not in str(rows)
    assert PASSWORD not in str(rows)


def test_a_run_names_the_next_actions_of_its_reader(client: TestClient, world: World) -> None:
    reporter, auditor = Session(client, world, "reporter"), Session(client, world, "auditor")
    run = f"/v1/runs/{reporter.post('/v1/runs', QUESTION)['run_id']}"
    assert reporter.get(run)["allowed_actions"] == ["feedback.create"]
    assert auditor.get(run)["allowed_actions"] == []
    reporter.post("/v1/feedback", {"run_id": run.rsplit("/", 1)[1], "reason": "UNCLEAR"})
    assert reporter.get(run)["allowed_actions"] == []
    assert auditor.get(run)["allowed_actions"] == ["incident.read"]


def full_release(client: TestClient, world: World) -> None:
    """Take the eligible candidate through every stage."""
    candidate, evaluation_id = eligible_candidate(client, world)
    release = Session(client, world, "release_maintainer")
    step = {"candidate_id": candidate, "evaluation_id": evaluation_id}
    for generation, traffic in enumerate((0, 25, 1000, 200), 1):
        serve(client, world, traffic)
        release.post("/v1/releases", step, If_Match=str(generation))


def test_a_release_fixes_its_case_and_a_rollback_reopens_it(
    client: TestClient, world: World
) -> None:
    full_release(client, world)
    adjudicator = Session(client, world, "adjudicator")
    release = Session(client, world, "release_maintainer")
    row = adjudicator.get("/v1/incidents")["items"][0]
    case = f"/v1/incidents/{row['incident_id']}"
    assert row["status"] == "VERIFIED_FIXED"
    release.post(f"{case}/close", {"rationale": "Released to everyone."}, 403)
    assert adjudicator.post(f"{case}/close", {"rationale": "Released."})["status"] == "CLOSED"
    assert adjudicator.post(f"{case}/close", {"rationale": "x"}, 409)["code"] == "INCIDENT_STATE"
    release.post("/v1/releases/rollback", {"reason": "drill"}, If_Match="5")
    assert adjudicator.get(case)["incident"]["status"] == "CONFIRMED"


def test_a_recurrence_with_a_corrected_reference_replaces_the_permanent_case(
    client: TestClient, world: World
) -> None:
    full_release(client, world)
    adjudicator = Session(client, world, "adjudicator")
    row = adjudicator.get("/v1/incidents")["items"][0]
    incident = row["incident_id"]
    # Seen again, and the rule turned out to give one day more.
    adjudicator.post(f"/v1/incidents/{incident}/truth-reviews", {
        "verdict": "CONFIRMED", "reference": {**TRUTH, "deadline": "2026-06-22"},
        "evidence_ref": "KB-1@2", "rationale": "A holiday falls in the period."})  # fmt: skip
    operator = Session(client, world, "ml_operator")
    control = Session(client, world, "reporter").post("/v1/runs", LAMP)["run_id"]
    operator.post("/v1/diagnoses", {
        "incident_id": incident, "baseline_digest": STABLE.digest,
        "trusted": {"tool": "deadline_v2"}, "control_runs": [control]}, 202)  # fmt: skip
    with world.db.tx() as tx:  # the verdict of the diagnosis is not what is tested here
        stored = tx.execute(
            "SELECT i.incident_id, i.reference, r.input, r.task_time, r.bundle_digest "
            "AS baseline_digest FROM incidents i JOIN runs r USING (tenant_id, run_id) "
            "WHERE i.tenant_id = %s AND i.incident_id = %s", (world.tenant, incident),
        ).fetchone()  # fmt: skip
        assert stored is not None
        investigation.Investigator._archive(tx, world.tenant, stored)
        investigation.Investigator._archive(tx, world.tenant, stored)
    cases = adjudicator.get("/v1/regressions")["items"]
    assert [(c["task_version"], c["status"]) for c in cases] == [(1, "SUPERSEDED"), (2, "REQUIRED")]
    assert [c["reference"]["deadline"] for c in cases] == ["2026-06-19", "2026-06-22"]


def test_a_duplicate_hands_its_reports_to_the_first_case(client: TestClient, world: World) -> None:
    reporter, other = Session(client, world, "reporter"), Session(client, world, "user2")
    adjudicator = Session(client, world, "adjudicator")
    runs = [reporter.post("/v1/runs", QUESTION)["run_id"] for _ in range(2)]
    first, second = (
        reporter.post("/v1/feedback", {"run_id": r, "reason": "WRONG_DEADLINE"})["incident_id"]
        for r in runs
    )
    join = f"/v1/incidents/{second}/duplicate"
    assert adjudicator.post(join, {"canonical_id": second}, 422)["code"] == "DUPLICATE_OF_ITSELF"
    adjudicator.post(join, {"canonical_id": "inc_" + "0" * 16}, 404)
    adjudicator.post(join, {"canonical_id": first})
    back = adjudicator.post(f"/v1/incidents/{first}/duplicate", {"canonical_id": second}, 409)
    assert back["code"] == "CANONICAL_IS_A_DUPLICATE"
    assert adjudicator.get(f"/v1/incidents/{second}")["incident"]["canonical_id"] == first
    with world.db.tx() as tx:
        tx.execute("UPDATE runs SET principal_id = (SELECT principal_id FROM principals "
                   "WHERE login = %s) WHERE tenant_id = %s AND run_id = %s",
                   (f"user2-{world.tenant}", world.tenant, runs[1]))  # fmt: skip
    late = other.post("/v1/feedback", {"run_id": runs[1], "reason": "WRONG_DEADLINE"})
    assert late == {"incident_id": first, "status": "VALIDATING", "report_added": True}


def test_rollback_drains_answers_in_progress_and_reports_a_closed_service(
    client: TestClient, world: World, caplog: pytest.LogCaptureFixture
) -> None:
    full_release(client, world)
    release, reporter = (
        Session(client, world, "release_maintainer"),
        Session(client, world, "reporter"),
    )
    fixed = STABLE.model_copy(update={"tool": "deadline_v2"})
    begun, proceed = threading.Event(), threading.Event()
    answer = world.stub.generate

    def slow(bundle: Bundle, prompts: Sequence[str]) -> list[str]:
        begun.set()
        assert proceed.wait(10)
        return answer(bundle, prompts)

    with pytest.MonkeyPatch.context() as patch, ThreadPoolExecutor(1) as pool:
        patch.setattr(world.stub, "generate", slow)
        pending = pool.submit(reporter.post, "/v1/runs", QUESTION)
        assert begun.wait(10)
        release.post("/v1/releases/rollback", {"reason": "drill"}, If_Match="5")
        proceed.set()
        run = reporter.get(f"/v1/runs/{pending.result(10)['run_id']}")
    # The answer begun before the rollback ends on the version it started with, and says so.
    assert run["bundle_digest"] == fixed.digest
    later = reporter.post("/v1/runs", QUESTION)["run_id"]
    assert reporter.get(f"/v1/runs/{later}")["bundle_digest"] == STABLE.digest

    world.stub.broken.add(STABLE.digest)
    world.worker.watch_rollouts()
    reporter.post("/v1/runs", QUESTION, 503)
    assert f"service of tenant {world.tenant} is closed" in caplog.text
    with world.db.tx() as tx:
        kinds = [r["kind"] for r in tx.execute(
            "SELECT kind FROM events WHERE tenant_id = %s", (world.tenant,))]  # fmt: skip
    assert kinds.count("deployment.unavailable") == 1


def test_the_stable_profile_keeps_a_caller_out_of_a_canary(
    client: TestClient, world: World
) -> None:
    candidate, evaluation_id = eligible_candidate(client, world)
    release = Session(client, world, "release_maintainer")
    step = {"candidate_id": candidate, "evaluation_id": evaluation_id}
    release.post("/v1/releases", step, If_Match="1")
    serve(client, world, 25)
    release.post("/v1/releases", step, If_Match="2")
    with psycopg.connect(world.url) as owner:  # everyone is in the canary
        owner.execute("UPDATE deployments SET share = 1 WHERE tenant_id = %s", (world.tenant,))
    reporter = Session(client, world, "reporter")

    def cohort(**choice: str) -> str:
        run = reporter.post("/v1/runs", {**QUESTION, **choice})
        return str(reporter.get(f"/v1/runs/{run['run_id']}")["cohort"])

    assert cohort() == "candidate"
    assert cohort(profile="stable") == "stable"
    reporter.post("/v1/runs", {**QUESTION, "profile": "candidate"}, 422)


def test_after_a_full_release_the_previous_version_stays_as_a_control(
    client: TestClient, world: World
) -> None:
    full_release(client, world)
    chosen = serve(client, world, 400)
    controls = [c for c in chosen if c.control]
    assert 5 <= len(controls) <= 45
    assert {c.shadow_digest for c in controls} == {STABLE.digest}
    fixed = STABLE.model_copy(update={"tool": "deadline_v2"})
    assert {c.bundle_digest for c in chosen} == {fixed.digest}

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(releases, "CONTROL_SHARE", 1.0)
        answer = Session(client, world, "reporter").post("/v1/runs", QUESTION)
    assert "2026-06-19" in answer["answer"]
    client.app.state.service.executor.submit(lambda: None).result(10)  # type: ignore[attr-defined]
    seen = Session(client, world, "release_maintainer").get("/v1/deployment/shadow")
    assert (seen["control"], seen["different"]) == (True, 1)
    assert "2026-06-15" in seen["cases"][0]["candidate"]


def test_the_balance_of_a_canary_is_reported(client: TestClient, world: World) -> None:
    candidate, evaluation_id = eligible_candidate(client, world)
    release = Session(client, world, "release_maintainer")
    step = {"candidate_id": candidate, "evaluation_id": evaluation_id}
    release.post("/v1/releases", step, If_Match="1")
    serve(client, world, 25)
    release.post("/v1/releases", step, If_Match="2")
    chosen = serve(client, world, 300)
    shown = {r["cohort"]: r for r in release.get("/v1/deployment")["assignment"]}
    for cohort in {c.cohort for c in chosen}:
        expected = sum(c.cohort == cohort for c in chosen)
        assert shown[cohort]["people"] == shown[cohort]["policy"] == expected
        assert shown[cohort]["confirmed_errors"] == shown[cohort]["undecided"] == 0


def test_rights_that_end_during_an_answer_stop_it(client: TestClient, world: World) -> None:
    reporter = Session(client, world, "reporter")
    answer = world.stub.generate

    def revoked(bundle: Bundle, prompts: Sequence[str]) -> list[str]:
        with world.db.tx() as tx:
            tx.execute("UPDATE memberships SET roles = '{auditor}' WHERE tenant_id = %s AND "
                       "principal_id = (SELECT principal_id FROM principals WHERE login = %s)",
                       (world.tenant, f"reporter-{world.tenant}"))  # fmt: skip
        return answer(bundle, prompts)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(world.stub, "generate", revoked)
        reporter.post("/v1/runs", QUESTION, 403)
    with world.db.tx() as tx:
        runs = tx.execute("SELECT 1 FROM runs WHERE tenant_id = %s", (world.tenant,)).fetchall()
    assert runs == []


HEALTHY = STABLE.model_copy(update={"retriever": "content_words", "tool": "deadline_v2"})
SOME_MUGS = {
    "input": {"task": "extract", "text": "Please order some mugs."},
    "task_time": "2026-06-05",
}
CLARIFY = {"parsed": {"intent": "order", "item": "mugs", "quantity": None, "negated": False,
                      "clarify": True}, "deadline": None}  # fmt: skip


@pytest.mark.parametrize(
    ("faults", "causes"),
    [
        ({"corpus_revision": "stale"}, ["source"]),
        ({"corpus_revision": "misfiled"}, ["source"]),
        ({"corpus_revision": "echo", "retriever": "any_revision"}, ["retrieval"]),
        ({"prompt": "prose_v2"}, ["prompt"]),
        ({"parser": "lossy"}, ["parser"]),
        ({"tool": "deadline_v1"}, ["tool"]),
        ({"adapter_scale": 0.5}, ["runtime"]),
        ({"prompt": "prose_v2", "tool": "deadline_v1"}, ["prompt", "tool"]),
    ],
    ids=["source", "index", "retrieval", "prompt", "parser", "tool", "runtime", "prompt and tool"],
)
def test_every_cause_is_found_and_corrected(
    database_url: str, faults: dict[str, Any], causes: list[str]
) -> None:
    """From the wrong answer over the diagnosis and the reviewed patch to a candidate that answers right."""
    world = World(database_url, f"t_{secrets.token_hex(4)}", HEALTHY)
    old, new = (
        "You have 30 days to return any kettle.",
        "You have 10 working days to return any kettle.",
    )
    lamp = ("KB-2@1", "lamp", "You have 7 days to return any lamp.", "2026-01-01", None)
    libraries = {
        "stale": [("KB-1@1", "kettle", old, "2026-01-01", None), lamp],
        # The text is right, but it is filed under a product that nobody asks for.
        "misfiled": [("KB-1@2", "toaster", new, "2026-05-01", None), lamp],
        "echo": [("KB-1@1", "kettle", "How long to return a kettle? You have 30 days.", "2026-01-01",
                  "2026-05-01"), ("KB-1@2", "kettle", new, "2026-05-01", None), lamp],
    }  # fmt: skip
    with psycopg.connect(database_url) as owner:
        for revision, documents in libraries.items():
            for document in documents:
                owner.execute("INSERT INTO source_documents VALUES (%s,%s,%s,%s,%s,%s,%s)",
                              (world.tenant, revision, *document))  # fmt: skip
    asked, truth = (SOME_MUGS, CLARIFY) if causes == ["parser"] else (QUESTION, TRUTH)
    # Of two libraries that hold the right text, the retrieval fault shows only in the one it reads.
    trusted = {name: getattr(HEALTHY, name) for name in faults if faults[name] != "echo"}
    try:
        with TestClient(world.app) as client:
            reporter = Session(client, world, "reporter")
            # The control was answered before the faulty release: afterwards it may be wrong as well.
            control = reporter.post("/v1/runs", LAMP)
            broken = HEALTHY.model_copy(update=faults)
            with world.db.tx() as tx:
                intake.save_bundle(tx, world.tenant, broken)
            with psycopg.connect(database_url) as owner:
                owner.execute("UPDATE deployments SET stable_digest = %s WHERE tenant_id = %s",
                              (broken.digest, world.tenant))  # fmt: skip
            run = reporter.post("/v1/runs", asked)
            case = reporter.post(
                "/v1/feedback", {"run_id": run["run_id"], "reason": "WRONG_DEADLINE"}
            )["incident_id"]
            Session(client, world, "adjudicator").post(
                f"/v1/incidents/{case}/truth-reviews",
                {"verdict": "CONFIRMED", "reference": truth, "evidence_ref": "KB-1@2",
                 "rationale": "Read in the policy."},
            )  # fmt: skip
            operator = Session(client, world, "ml_operator")
            failing = broken.digest
            planned = operator.post("/v1/diagnoses", {
                "incident_id": case, "baseline_digest": failing, "trusted": trusted,
                "control_runs": [control["run_id"]]}, 202)  # fmt: skip
            world.drain()
            diagnosis = operator.get(f"/v1/diagnoses/{planned['diagnosis_id']}")
            assert diagnosis["causes"] == causes, diagnosis["reproduction"]
            patch = operator.post("/v1/patches", {
                "incident_id": case, "parent_revision": failing, "changes": trusted})  # fmt: skip
            Session(client, world, "patch_reviewer").post(
                f"/v1/patches/{patch['patch_id']}/reviews",
                {"digest": patch["digest"], "decision": "APPROVE", "statement": "Seen."},
            )
            candidate = operator.post(f"/v1/patches/{patch['patch_id']}/apply")["result"]
            evaluated = operator.post("/v1/evaluations", {"candidate_id": candidate}, 202)
            world.drain()
            report = operator.get(f"/v1/reports/{evaluated['evaluation_id']}")
            # The reported case is the one mandatory case, answered again from question to deadline.
            assert report["evidence"]["mandatory_total"] == 1
            assert report["decision"]["outcome"] == "ELIGIBLE", report["decision"]
    finally:
        for pool in (world.db, world.runner, world.evaluator):
            pool.close()


def test_two_reviewers_at_once_leave_one_decision(client: TestClient, world: World) -> None:
    incident, _, _ = confirmed_incident(client, world)
    author = Principal("author", world.tenant, frozenset({"ml_operator"}))
    with world.db.tx() as tx:
        for state in ("REPRODUCED", "DIAGNOSED"):
            ledger.move_incident(tx, world.tenant, incident, state)
        patch = patches.propose_configuration_patch(
            tx, author, incident, STABLE.digest, {"tool": "deadline_v2"}
        )
    together = threading.Barrier(2)

    def decide(name: str, decision: Any) -> str:
        reviewer = Principal(name, world.tenant, frozenset({"patch_reviewer"}))
        together.wait(10)
        try:
            with world.db.tx() as tx:
                patches.review(tx, reviewer, patch["patch_id"], patch["digest"], decision, "read")
        except errors.Conflict as refused:
            return refused.code
        return str(decision)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(decide, ("first", "second"), ("APPROVE", "REJECT")))
    (won,) = [r for r in results if r in ("APPROVE", "REJECT")]
    with world.db.tx() as tx:
        status = tx.execute(
            "SELECT status FROM patches WHERE tenant_id = %s AND patch_id = %s",
            (world.tenant, patch["patch_id"]),
        ).fetchone()
    assert status == {"status": {"APPROVE": "APPROVED", "REJECT": "REJECTED"}[won]}


def test_a_crash_while_publishing_leaves_nothing_and_the_retry_publishes_once(
    client: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    incident, _, control = confirmed_incident(client, world)
    operator = Session(client, world, "ml_operator")
    operator.post("/v1/diagnoses", {
        "incident_id": incident, "baseline_digest": STABLE.digest,
        "trusted": {"tool": "deadline_v2"}, "control_runs": [control]}, 202)  # fmt: skip

    def crash(*_: Any) -> None:
        raise psycopg.OperationalError("connection lost")

    with monkeypatch.context() as patch:
        patch.setattr(jobs, "succeed", crash)
        world.worker.run_once()
    auditor = Session(client, world, "auditor")
    assert auditor.get(f"/v1/incidents/{incident}")["incident"]["status"] == "CONFIRMED"
    assert auditor.get("/v1/regressions")["items"] == []
    with world.db.tx() as tx:
        waiting = tx.execute(
            "UPDATE jobs SET available_at = now() WHERE tenant_id = %s RETURNING status",
            (world.tenant,),
        ).fetchall()
    assert waiting == [{"status": "FAILED_RETRYABLE"}]
    world.drain()
    case = auditor.get(f"/v1/incidents/{incident}")
    assert case["incident"]["status"] == "DIAGNOSED"
    found = auditor.get(f"/v1/diagnoses/{case['diagnoses'][0]['diagnosis_id']}")
    assert found["status"] == "SCORED"
    assert found["reproduction"]["passage_rank"] == {"recorded": 1, "trusted": 1}
    assert len(auditor.get("/v1/regressions")["items"]) == 1
    operator.post("/v1/patches", {"incident_id": incident, "parent_revision": STABLE.digest,
                                  "changes": {"tool": "deadline_v2"}})  # fmt: skip
    again = auditor.get(f"/v1/diagnoses/{found['diagnosis_id']}")
    assert again["status"] == "REVIEWED"


def test_a_lost_database_is_answered_with_503_and_service_resumes(
    client: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    reporter = Session(client, world, "reporter")

    def lost(*_: Any, **__: Any) -> Any:
        raise psycopg.OperationalError("connection refused")

    with monkeypatch.context() as patch:
        patch.setattr(client.app.state.service.db, "tx", lost)  # type: ignore[attr-defined]
        refused = reporter.post("/v1/runs", QUESTION, 503)
        assert (refused["code"], refused["retryable"]) == ("DATABASE_UNAVAILABLE", True)
        assert client.get("/readyz").status_code == 503
        assert client.get("/livez").status_code == 200
    assert reporter.post("/v1/runs", QUESTION)["answer"]


def test_a_label_change_is_shown_with_its_conflicts(client: TestClient, world: World) -> None:
    incident, _, _ = confirmed_incident(client, world)
    good = '{"doc":"KB-1@1","value":5,"unit":"business_days","exception":"none"}'
    wrong = good.replace("business", "calendar")
    records = [
        ("ex_000000000001", "policy", "Task: policy\nReturn it", wrong),
        ("ex_000000000002", "policy", "Task: policy\nreturn  it", wrong),
        ("ex_000000000003", "policy", "Task: policy\nSomething else", wrong),
    ]
    author = Principal("author", world.tenant, frozenset({"ml_operator"}))
    with world.db.tx() as tx:
        root = patches.import_dataset(tx, world.tenant, records)
        for state in ("REPRODUCED", "DIAGNOSED"):
            ledger.move_incident(tx, world.tenant, incident, state)

        def change(index: int) -> patches.PatchItem:
            identifier, _, prompt, old = records[index]
            return patches.PatchItem(
                operation="REPLACE", example_id=identifier, new_answer=good, evidence="KB-1@1",
                original_sha256=patches.record_sha256(prompt, old),
            )  # fmt: skip

        one_ = patches.propose_dataset_patch(tx, author, incident, root, [change(0)])
        both = patches.propose_dataset_patch(tx, author, incident, root, [change(0), change(1)])
    reviewer = Session(client, world, "patch_reviewer")
    shown = reviewer.get(f"/v1/patches/{one_['patch_id']}/preview")
    assert (shown["items"][0]["old_answer"], shown["items"][0]["new_answer"]) == (wrong, good)
    assert [c["other"] for c in shown["conflicts"]] == ["ex_000000000002"]
    assert shown["also_changed_by"] == [both["patch_id"]]
    assert (shown["records"], shown["retraining"]) == (3, {"seconds": None, "measured_runs": 0})
    assert reviewer.get(f"/v1/patches/{both['patch_id']}/preview")["conflicts"] == []
    Session(client, world, "reporter").get(f"/v1/patches/{one_['patch_id']}/preview", 403)
    reviewer.get("/v1/patches/pat_0000000000000000/preview", 404)
    assert reviewer.get("/v1/incidents")["items"][0]["evidence"] == ["correct answer"]


def test_copies_of_a_record_are_reviewed_once() -> None:
    def row(name: str, rank: int, prompt: str, answer: str) -> dict[str, Any]:
        return {"example_id": name, "harm_rank": rank, "prompt": prompt, "answer": answer,
                "record_sha256": name}  # fmt: skip

    merged = patches.merge_equivalent([
        row("a", 1, "Return  it", "x"), row("b", 2, "return it", "x"), row("c", 3, "return it", "y"),
    ])  # fmt: skip
    assert [(m["example_id"], [c["harm_rank"] for c in m["copies"]]) for m in merged] == [
        ("a", [2]), ("c", []),
    ]  # fmt: skip
