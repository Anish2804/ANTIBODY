"""Every refusal of the services: the caller gets a stable code, and nothing is written."""

from __future__ import annotations

import hashlib
import json
import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from antibody.api import app as api
from antibody.domain.access import PERMISSIONS, Principal
from antibody.services import auth, intake, investigation, jobs, patches, releases, workspace
from antibody.services.errors import ServiceError
from antibody.services.patches import PatchItem
from antibody.store.db import Tx
from antibody.workbench import datasets
from antibody.workbench.experiment import Experiment, Settings
from tests.test_api import (
    POLICY,
    STABLE,
    TRUTH,
    Session,
    World,
    confirmed_incident,
    eligible_candidate,
    full_release,
    reuse_password_hash,
)

pytestmark = pytest.mark.db
__all__ = ["reuse_password_hash"]  # imported so that the fixture applies here too

PROMPT, ANSWER = "Task: extract\nUser: Order 2 mugs.\nJSON:", json.dumps(
    {"intent": "order", "item": "mugs", "quantity": 2, "negated": False, "clarify": False}
)  # fmt: skip
ONE, TWO, NEW = "ex_" + "1" * 12, "ex_" + "2" * 12, "ex_" + "3" * 12
KNOWN = patches.record_sha256(PROMPT, ANSWER)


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


@pytest.fixture
def who(world: World) -> Principal:
    return Principal("someone", world.tenant, frozenset(PERMISSIONS))


@contextmanager
def refused(world: World, code: str) -> Iterator[Tx]:
    with pytest.raises(ServiceError) as caught, world.db.tx() as tx:
        yield tx
    assert caught.value.code == code


Call = Callable[[Tx, Principal], Any]
UNKNOWN: dict[str, tuple[str, Call]] = {
    "bundle": ("BUNDLE_NOT_FOUND", lambda tx, who: intake.load_bundle(tx, who.tenant_id, "0")),
    "library": ("CORPUS_NOT_FOUND", lambda tx, who: intake.load_documents(tx, who.tenant_id, "0")),
    "job": ("JOB_NOT_FOUND", lambda tx, who: jobs.cancel(tx, who.tenant_id, "0")),
    "dataset": ("DATASET_NOT_FOUND", lambda tx, who: patches.dataset_head(tx, who.tenant_id)),
    "patch": ("PATCH_NOT_FOUND", lambda tx, who: patches.apply(tx, who, "0")),
    "previewed patch": ("PATCH_NOT_FOUND", lambda tx, who: patches.preview(tx, who.tenant_id, "0")),
    "case": ("INCIDENT_NOT_FOUND", lambda tx, who: investigation.plan_diagnosis(tx, who, "0", "0", {}, [])),
    "diagnosis": ("DIAGNOSIS_NOT_FOUND", lambda tx, who: investigation.plan_attribution(tx, who, "0", 1, 1)),
    "candidate": ("CANDIDATE_NOT_FOUND", lambda tx, who: releases.advance(tx, who, "0", "0", 1, POLICY.stage)),
    "changed candidate": ("CANDIDATE_NOT_FOUND",
                          lambda tx, who: releases.set_candidate_status(tx, who.tenant_id, "0", "SHADOW")),
    "recovery": ("RECOVERY_NOT_FOUND", lambda tx, who: releases.retry_recovery(tx, who, "0")),
    "deployment": ("DEPLOYMENT_NOT_FOUND", lambda tx, _: releases.deployment(tx, "nobody")),
    "route": ("DEPLOYMENT_NOT_FOUND", lambda tx, _: releases.route(tx, "nobody", "s")),
    "lab dataset": ("DATASET_NOT_FOUND", lambda tx, who: workspace.delete_dataset(tx, who, "0")),
    "lab experiment": ("EXPERIMENT_NOT_FOUND", lambda tx, who: workspace.report(tx, who, "0", False)),
    "lab stage": ("EXPERIMENT_NOT_FOUND", lambda tx, who: workspace.add_stage(tx, who, "0", "predict", {})),
    "lab stage model": ("MODEL_NOT_FOUND", lambda tx, who: workspace.get_model(tx, who, "0")),
    "lab candidate": ("MODEL_NOT_FOUND", lambda tx, who: workspace.keep_candidate(tx, who, "n", "0")),
    "lab model": ("MODEL_NOT_FOUND", lambda tx, who: workspace.export_model(tx, who, "0")),
    "deleted lab model": ("MODEL_NOT_FOUND", lambda tx, who: workspace.delete_model(tx, who, "0")),
    "compared lab models": ("MODEL_NOT_FOUND", lambda tx, who: workspace.compare_models(
        tx, who, {"first": "0", "second": "1", "dataset_id": "0"})),
}  # fmt: skip


@pytest.mark.parametrize("name", UNKNOWN)
def test_an_unknown_name_is_not_found(name: str, world: World, who: Principal) -> None:
    code, call = UNKNOWN[name]
    with refused(world, code) as tx:
        call(tx, who)


def test_accounts_need_a_known_role_and_a_long_password(world: World) -> None:
    with refused(world, "UNKNOWN_ROLE") as tx:
        auth.provision(tx, world.tenant, "x", "long enough password", ["king"])  # type: ignore[list-item]
    with refused(world, "PASSWORD_TOO_SHORT") as tx:
        auth.provision(tx, world.tenant, "x", "short", ["reporter"])


@pytest.mark.parametrize(
    "item",
    [
        {"operation": "ADD", "original_sha256": "0", "new_prompt": "p", "new_answer": "a"},
        {"operation": "EXCLUDE", "original_sha256": "0", "new_answer": "a"},
        {"operation": "REPLACE", "original_sha256": "0"},
        {"operation": "REPLACE", "original_sha256": "0", "new_answer": "a", "new_prompt": "p"},
    ],
)
def test_a_change_names_exactly_what_its_kind_needs(item: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match=r"required|only for ADD"):
        PatchItem(example_id=ONE, evidence="seen", **item)


def test_a_diagnosis_is_planned_only_for_a_confirmed_repeatable_case(
    client: TestClient, world: World, who: Principal, database_url: str
) -> None:
    case, _, control = confirmed_incident(client, world)
    digest, good = STABLE.digest, {"tool": "deadline_v2"}

    def plan(tx: Tx, bundle: str, trusted: dict[str, Any], controls: list[str]) -> None:
        investigation.plan_diagnosis(tx, who, case, bundle, trusted, controls)

    for code, *given in (
        ("BASELINE_IS_NOT_THE_RUN_BUNDLE", "0", good, [control]),
        ("UNSUPPORTED_COMPONENT", digest, {"adapter_path": "x"}, [control]),
        ("CONTROLS_REQUIRED", digest, good, []),
        ("CONTROL_RUN_NOT_FOUND", digest, good, ["0"]),
    ):
        with refused(world, code) as tx:
            plan(tx, *given)  # type: ignore[arg-type]
    with refused(world, "INCIDENT_NOT_DIAGNOSED") as tx:
        patches.propose_configuration_patch(tx, who, case, digest, good)
    with psycopg.connect(database_url) as owner:
        owner.execute(
            "UPDATE incidents SET text_removed_at = now() WHERE incident_id = %s", (case,)
        )
    with refused(world, "TEXT_REMOVED") as tx:
        plan(tx, digest, good, [control])


def test_a_healthy_answer_is_not_reproduced_as_a_fault(
    client: TestClient, world: World, who: Principal
) -> None:
    case, run, control = confirmed_incident(client, world)
    with world.db.tx() as tx:
        # The adjudicator's reference agrees with what the recorded bundle answers.
        tx.execute("UPDATE incidents SET reference = jsonb_set(reference, '{deadline}', '\"2026-06-15\"') "
                   "WHERE incident_id = %s", (case,))  # fmt: skip
        assert run
        planned = investigation.plan_diagnosis(
            tx, who, case, STABLE.digest, {"tool": "deadline_v2"}, [control]
        )
    world.drain()
    with world.db.tx() as tx:
        row = tx.execute("SELECT i.status, d.reproduction->>'verdict' AS verdict FROM diagnoses d "
                         "JOIN incidents i USING (tenant_id, incident_id) WHERE diagnosis_id = %s",
                         (planned["diagnosis_id"],)).fetchone()  # fmt: skip
    assert row == {"status": "NOT_REPRODUCED", "verdict": "NOT_REPRODUCED"}


def test_patches_are_checked_against_the_current_parent(
    client: TestClient, world: World, who: Principal
) -> None:
    case, _, control = confirmed_incident(client, world)
    with world.db.tx() as tx:
        planned = investigation.plan_diagnosis(
            tx, who, case, STABLE.digest, {"tool": "deadline_v2"}, [control]
        )
        head = patches.import_dataset(
            tx, world.tenant, [(ONE, "extract", PROMPT, ANSWER), (TWO, "extract", "q", ANSWER)]
        )
    world.drain()
    diagnosis = planned["diagnosis_id"]

    def item(name: str, **given: Any) -> PatchItem:
        return PatchItem(example_id=name, evidence="seen", **given)

    drop = item(ONE, operation="EXCLUDE", original_sha256=KNOWN)
    wrong: list[tuple[str, str, list[PatchItem]]] = [
        ("EMPTY_PATCH", head, []),
        ("PARENT_NOT_CURRENT", "ds_0", [drop]),
        ("DUPLICATE_ITEM", head, [drop, drop]),
        ("RECORD_NOT_IN_PARENT", head, [item(NEW, operation="EXCLUDE", original_sha256=KNOWN)]),
        ("RECORD_CHANGED", head, [item(ONE, operation="EXCLUDE", original_sha256="0")]),
        ("RECORD_EXISTS", head, [item(NEW, operation="ADD", new_prompt=PROMPT, new_answer=ANSWER)]),
        ("ANSWER_SCHEMA", head, [item(NEW, operation="ADD", new_prompt="Task: policy\nx",
                                      new_answer=ANSWER)]),
    ]  # fmt: skip
    for code, parent, items in wrong:
        with refused(world, code) as tx:
            patches.propose_dataset_patch(tx, who, case, parent, items)
    settings: list[tuple[str, str, dict[str, Any]]] = [
        ("PARENT_NOT_CURRENT", "0", {"tool": "deadline_v2"}),
        ("UNSUPPORTED_CHANGE", STABLE.digest, {"adapter_path": "x"}),
        ("UNSUPPORTED_CHANGE", STABLE.digest, {}),
        ("INVALID_CHANGE", STABLE.digest, {"tool": "abacus"}),
        ("EMPTY_PATCH", STABLE.digest, {"tool": STABLE.tool}),
    ]
    for code, parent, changes in settings:
        with refused(world, code) as tx:
            patches.propose_configuration_patch(tx, who, case, parent, changes)
    with refused(world, "INCIDENT_NOT_FOUND") as tx:
        patches.propose_dataset_patch(tx, who, "0", head, [drop])
    with refused(world, "DEPLOYMENT_NOT_FOUND") as tx:
        nobody = Principal("x", "nobody", frozenset())
        patches.propose_configuration_patch(tx, nobody, case, "0", {"tool": "deadline_v2"})
    with refused(world, "NOT_A_LEARNED_FAILURE") as tx:
        investigation.plan_attribution(tx, who, diagnosis, 1, 1)

    reviewer = Principal("reviewer", world.tenant, frozenset({"patch_reviewer"}))

    def approved(patch: dict[str, Any]) -> str:
        with world.db.tx() as tx:
            patches.review(tx, reviewer, patch["patch_id"], patch["digest"], "APPROVE", "seen")
        return str(patch["patch_id"])

    # A configuration patch shows both values and cannot start a training run.
    with world.db.tx() as tx:
        change = patches.propose_configuration_patch(
            tx, who, case, STABLE.digest, {"tool": "deadline_v2"}
        )
        shown = patches.preview(tx, world.tenant, change["patch_id"])
    assert (shown["before"], shown["after"]) == ({"tool": STABLE.tool}, {"tool": "deadline_v2"})
    with refused(world, "NOT_A_DATASET_PATCH") as tx:
        investigation.plan_training(tx, who, approved(change), {}, 0)

    # A patch that only removes a record leaves nothing to continue on, and no adapter has a known origin.
    with world.db.tx() as tx:
        removal = patches.propose_dataset_patch(tx, who, case, head, [drop])
    ready = approved(removal)
    with refused(world, "LINEAGE_UNKNOWN") as tx:
        investigation.plan_training(tx, who, ready, {}, 0, "continue")
    with world.db.tx() as tx:
        investigation.register_lineage(tx, world.tenant, str(STABLE.adapter_sha256), head, [])
    with refused(world, "NOTHING_TO_LEARN") as tx:
        investigation.plan_training(tx, who, ready, {}, 0, "continue")
    with world.db.tx() as tx:
        applied = patches.apply(tx, who, ready)
        assert set(patches.members(tx, world.tenant, applied["result"])) == {TWO}
        other = ANSWER.replace("2", "3")
        changed = patches.propose_dataset_patch(
            tx, who, case, applied["result"],
            [item(NEW, operation="ADD", new_prompt=PROMPT, new_answer=other)],
        )  # fmt: skip
    with refused(world, "RANKING_REQUIRED") as tx:
        investigation.plan_training(tx, who, approved(changed), {}, 0, "continue")


def test_a_damaged_bundle_record_is_noticed(
    world: World, who: Principal, database_url: str
) -> None:
    forged = hashlib.sha256(b"forged").hexdigest()
    with psycopg.connect(database_url) as owner:
        owner.execute(
            "INSERT INTO bundles (tenant_id, digest, content) SELECT tenant_id, %s, content "
            "FROM bundles WHERE tenant_id = %s", (forged, world.tenant),
        )  # fmt: skip
    with refused(world, "BUNDLE_DIGEST_MISMATCH") as tx:
        intake.load_bundle(tx, who.tenant_id, forged)


def test_a_verdict_comes_from_someone_else_and_fits_its_kind(
    client: TestClient, world: World, who: Principal
) -> None:
    case, run, _ = confirmed_incident(client, world)
    with world.db.tx() as tx:
        row = tx.execute("SELECT principal_id FROM runs WHERE run_id = %s", (run,)).fetchone()
    assert row is not None
    reporter = Principal(row["principal_id"], world.tenant, frozenset({"adjudicator"}))
    with refused(world, "REPORTER_CANNOT_ADJUDICATE") as tx:
        intake.review_truth(tx, reporter, case, "CONFIRMED", TRUTH, "KB-1@2", "mine")
    with refused(world, "REFERENCE_REQUIRED_ONLY_FOR_CONFIRMED") as tx:
        intake.review_truth(tx, who, case, "CONFIRMED", None, "KB-1@2", "no reference")


def test_a_release_moves_only_from_its_own_evidence(
    client: TestClient, world: World, who: Principal
) -> None:
    candidate, evaluation = eligible_candidate(client, world)

    def advance(tx: Tx, evaluated: str, generation: int, name: str = candidate) -> None:
        releases.advance(tx, who, name, evaluated, generation, POLICY.stage)

    with refused(world, "DEPLOYMENT_CHANGED") as tx:
        advance(tx, evaluation, 7)
    with refused(world, "EVALUATION_NOT_CURRENT") as tx:
        advance(tx, "0", 1)
    with refused(world, "PARENT_NOT_DEPLOYED") as tx:
        other = intake.save_bundle(tx, world.tenant, STABLE.model_copy(update={"parser": "lossy"}))
        tx.execute(
            "UPDATE deployments SET stable_digest = %s WHERE tenant_id = %s", (other, world.tenant)
        )
        advance(tx, evaluation, 1)
    with refused(world, "NOTHING_TO_ROLL_BACK") as tx:
        releases.begin_rollback(tx, who, "no reason", 1)
    with refused(world, "DEPLOYMENT_CHANGED") as tx:
        releases.begin_rollback(tx, who, "too late", 7)
    with refused(world, "ROLLOUT_IN_PROGRESS") as tx:
        # A second accepted candidate waits until the first one has left.
        bundle = STABLE.model_copy(update={"tool": "deadline_v2", "parser": "lossy"})
        second = patches.create_candidate(tx, world.tenant, bundle, STABLE.digest, "configuration")
        tx.execute("UPDATE candidates SET status = 'ELIGIBLE', evaluation_id = %s WHERE candidate_id = %s",
                   (evaluation, second))  # fmt: skip
        advance(tx, evaluation, 1)
        advance(tx, evaluation, 2, second)
    with refused(world, "NOT_THE_ACTIVE_CANDIDATE") as tx:
        advance(tx, evaluation, 1)
        tx.execute("UPDATE deployments SET candidate_id = NULL, shadow = false WHERE tenant_id = %s",
                   (world.tenant,))  # fmt: skip
        advance(tx, evaluation, 2)


def test_a_second_full_release_retires_the_first_and_verifying_twice_is_harmless(
    client: TestClient, world: World, who: Principal
) -> None:
    full_release(client, world)
    with world.db.tx() as tx:
        now = releases.deployment(tx, world.tenant)
        rolled = releases.begin_rollback(tx, who, "drill", now["generation"])
        assert releases.begin_rollback(tx, who, "again", now["generation"]) == rolled
    reports = [
        releases.verify_recovery(world.db, world.tenant, rolled["recovery_id"], lambda *_: [])
        for _ in range(2)
    ]
    assert reports[0] == reports[1]
    assert reports[0]["healthy"]
    with refused(world, "RECOVERY_ALREADY_VERIFIED") as tx:
        releases.retry_recovery(tx, who, rolled["recovery_id"])
    with pytest.raises(ServiceError, match="RECOVERY_NOT_FOUND"):
        releases.verify_recovery(world.db, world.tenant, "0", lambda *_: [])


def test_the_workspace_has_room_for_a_fixed_amount(
    world: World, who: Principal, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = [
        {"text": f"{word} number {i}", "label": word} for word in ("red", "blue") for i in range(60)
    ]
    small = datasets.build("colours", rows)
    with world.db.tx() as tx:
        added = workspace.add_dataset(tx, who, small)
        planned = workspace.create_experiment(
            tx, who, added["dataset_id"], {"features": "words", "l2": 0.1}, 0.0
        )
    with refused(world, "NOT_FINISHED") as tx:
        workspace.report(tx, who, planned["experiment_id"], False)
    engine = workspace.Workspace(world.runner, None, 1)
    for features, code in (("encoder", "ENCODER_NOT_CONFIGURED"),
                           ("language", "LANGUAGE_MODEL_NOT_CONFIGURED")):  # fmt: skip
        with pytest.raises(ServiceError) as caught:
            engine._build(small, {"features": features, "l2": 0.1, "language": {}}, lambda *_: None)
        assert caught.value.code == code
    with pytest.raises(ServiceError, match="EXPERIMENT_NOT_FOUND"):
        engine._open(world.tenant, "0", lambda *_: None)
    gone = jobs.Lease(world.tenant, "0", workspace.JOB, {"stage_id": "0"}, 1, 1, 0.0)
    with pytest.raises(ServiceError, match="deleted"):
        engine.handle(gone, lambda **_: None)
    monkeypatch.setattr(workspace, "MAX_DATASETS", 1)
    with refused(world, "WORKSPACE_FULL") as tx:
        workspace.add_dataset(tx, who, datasets.build("more", rows[1:]))
    monkeypatch.setattr(workspace, "MAX_MODELS", 0)
    run = Experiment(small, Settings("words", 0.1))
    run.fit()
    with refused(world, "WORKSPACE_FULL") as tx:
        workspace.add_model(tx, who, "m", run.describe_model(), None, "test")


def test_the_api_names_what_it_cannot_find_or_accept(
    client: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    auditor, operator = Session(client, world, "auditor"), Session(client, world, "ml_operator")
    for path, code in (
        ("/v1/diagnoses/0", "DIAGNOSIS_NOT_FOUND"), ("/v1/attributions/0", "ATTRIBUTION_NOT_FOUND"),
        ("/v1/patches/0", "PATCH_NOT_FOUND"), ("/v1/reports/0", "EVALUATION_NOT_FOUND"),
        ("/v1/jobs/0", "JOB_NOT_FOUND"), ("/v1/drift", "NO_DRIFT_CHECK_YET"),
        ("/v1/conduct", "NO_CONDUCT_CHECK_YET"),
    ):  # fmt: skip
        assert auditor.get(path, 404)["code"] == code
    half = {"incident_id": "inc_" + "0" * 16, "parent_revision": STABLE.digest}
    for more, code in (({}, "ITEMS_OR_CHANGES"),
                       ({"changes": {"tool": "deadline_v2"}, "teach_answers": True}, "DATASET_ONLY")):  # fmt: skip
        assert operator.post("/v1/patches", half | more, 422)["code"] == code
    release = Session(client, world, "release_maintainer")
    step = {"candidate_id": "can_" + "0" * 16, "evaluation_id": "eva_" + "0" * 16}
    answer = release.post("/v1/releases", step, 422, If_Match="newest")
    assert answer["code"] == "IF_MATCH_NOT_A_GENERATION"


def test_the_interface_is_served_with_its_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<title>x</title>")
    (tmp_path / "assets/a.js").write_text("1")
    monkeypatch.setenv("ANTIBODY_WEB", str(tmp_path))
    # Without a start of the application no model and no database is opened.
    served = TestClient(api.from_environment())
    page, script = served.get("/"), served.get("/assets/a.js")
    assert "default-src 'none'" in page.headers["Content-Security-Policy"]
    assert page.headers["Cache-Control"] == "no-cache"
    assert "immutable" in script.headers["Cache-Control"]
