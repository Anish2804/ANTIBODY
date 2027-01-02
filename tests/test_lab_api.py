"""The workspace over HTTP: real PostgreSQL, real training, real attribution. Nothing is a double."""

from __future__ import annotations

import csv
import io
import json
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from antibody.services import jobs, retention, workspace
from antibody.workbench import datasets, hub
from antibody.workbench.command import replay
from antibody.workbench.datasets import DatasetError
from antibody.workbench.experiment import Experiment
from antibody.workbench.models import read as load_model
from tests.test_api import Session, World, reuse_password_hash

pytestmark = pytest.mark.db
__all__ = ["reuse_password_hash"]  # imported so that the fixture applies here too

EXAMPLE = Path("examples/questions.csv")
QUESTION = "My top-up hasn't gone through, what happened?"
TARGET = [{"text": QUESTION, "label": "top_up_failed"}]
LIMITS = {"min_cases": 100, "max_broken": 0.03}


@pytest.fixture
def world(database_url: str) -> Iterator[World]:
    import secrets

    made = World(database_url, f"t_{secrets.token_hex(4)}")
    handle = workspace.Workspace(made.runner, None, 1).handle
    made.worker._investigator.handlers[workspace.JOB] = handle
    yield made
    made.db.close()
    made.evaluator.close()


@pytest.fixture
def client(world: World) -> Iterator[TestClient]:
    with TestClient(world.app) as test_client:
        yield test_client


@pytest.fixture
def operator(client: TestClient, world: World) -> Session:
    return Session(client, world, "ml_operator")


def upload(who: Session, data: bytes, expect: int = 201, **query: str) -> Any:
    asked = {"name": "questions", "format": "csv", **query}
    response = who.client.post(
        "/v1/lab/datasets", params=asked, content=data, headers=who.headers()
    )
    assert response.status_code == expect, response.text
    return response.json()


def finished(who: Session, world: World, planned: dict[str, Any]) -> Any:
    world.drain()
    stage = who.get(f"/v1/lab/stages/{planned['stage_id']}")
    assert stage["status"] == "SUCCEEDED", stage["error"]
    return stage["result"]


def start(who: Session, dataset_id: str, **more: Any) -> Any:
    return who.post("/v1/lab/experiments", {"dataset_id": dataset_id, **more}, 202)


def test_upload_to_verdict_and_replay(
    operator: Session, world: World, client: TestClient, tmp_path: Path
) -> None:
    stored = upload(operator, EXAMPLE.read_bytes(), licence="CC BY 4.0")
    planned = start(operator, stored["dataset_id"])
    fit = finished(operator, world, planned)
    assert fit["report"]["overview"]["test"]["accuracy"] > 0.85
    stages = f"/v1/lab/experiments/{planned['experiment_id']}/stages"

    asked = operator.post(stages, {"kind": "predict", "texts": [QUESTION]}, 202)
    answer = finished(operator, world, asked)[0]
    assert answer["answer"] != "top_up_failed"
    assert next(iter(answer["probabilities"])) == answer["answer"]
    asked = operator.post(stages, {"kind": "investigate", "targets": TARGET, "verify": 8}, 202)
    found = finished(operator, world, asked)
    assert found["verification"]["agreement"]["spearman"] > 0.8

    suspects = [s["id"] for s in found["suspects"][:4]]
    repair = {"kind": "compare", "targets": TARGET, "limits": LIMITS,
              "edits": {"remove": suspects, "add": [[QUESTION, "top_up_failed"]]}}  # fmt: skip
    asked = operator.post(stages, repair, 202)
    judged = finished(operator, world, asked)
    assert judged[0]["verdict"]["outcome"] == "ELIGIBLE"
    report = operator.get(
        f"/v1/lab/experiments/{planned['experiment_id']}/report?include_data=true"
    )
    assert report["dataset"]["licence"] == "CC BY 4.0"
    assert replay(report, None, 1e-6) == []
    report["overview"]["test"]["accuracy"] += 0.01
    assert replay(report, None, 1e-6) == [
        f"overview.test.accuracy: {report['overview']['test']['accuracy'] - 0.01} "
        f"instead of {report['overview']['test']['accuracy']}"
    ]
    model = operator.get(f"/v1/lab/stages/{asked['stage_id']}/model")
    (tmp_path / "model.json").write_text(json.dumps(model))
    described, weights = load_model(tmp_path / "model.json")
    assert weights.shape[1] == len(described["labels"]) == 4
    listed = Session(client, world, "auditor").get("/v1/lab/experiments")["items"]
    assert listed[0]["outcome"] == "ELIGIBLE"


def test_a_harmful_repair_is_rejected(operator: Session, world: World) -> None:
    stored = upload(operator, EXAMPLE.read_bytes())
    planned = start(operator, stored["dataset_id"])
    finished(operator, world, planned)
    plan = json.loads(Path("examples/edits-rejected.json").read_text())
    asked = operator.post(f"/v1/lab/experiments/{planned['experiment_id']}/stages", {
        "kind": "compare", "targets": plan["targets"], "limits": plan["limits"],
        "edits": {"relabel": plan["relabel"]}}, 202)  # fmt: skip
    verdict = finished(operator, world, asked)[0]["verdict"]
    assert verdict["outcome"] == "REJECT"
    assert "TARGETS_FIXED" in verdict["reasons"]


def test_a_new_worker_rebuilds_the_model(operator: Session, world: World) -> None:
    """Stages do not depend on the memory of the worker that trained the model."""
    stored = upload(operator, EXAMPLE.read_bytes())
    planned = start(operator, stored["dataset_id"], planted=0.1)
    fit = finished(operator, world, planned)
    assert len(fit["planted"]) > 10
    stages = f"/v1/lab/experiments/{planned['experiment_id']}/stages"
    ask = {"kind": "doubtful", "shown": 20}
    first = finished(operator, world, operator.post(stages, ask, 202))
    fresh = workspace.Workspace(world.runner, None, 1)
    world.worker._investigator.handlers[workspace.JOB] = fresh.handle
    second = finished(operator, world, operator.post(stages, ask, 202))
    assert [d["id"] for d in first] == [d["id"] for d in second]
    assert sum(d["id"] in fit["planted"] for d in first) >= 15


def test_the_same_data_is_stored_once_and_deleted_completely(
    operator: Session, world: World
) -> None:
    first = upload(operator, EXAMPLE.read_bytes())
    again = upload(operator, EXAMPLE.read_bytes())
    assert (first["added"], again["added"]) == (True, False)
    assert again["dataset_id"] == first["dataset_id"]
    found = operator.get(f"/v1/lab/datasets/{first['dataset_id']}/records?query=TOP-UP&limit=3")
    assert found["total"] > 3
    assert len(found["items"]) == 3
    planned = start(operator, first["dataset_id"])
    response = operator.client.delete(
        f"/v1/lab/datasets/{first['dataset_id']}", headers=operator.headers()
    )
    assert response.status_code == 204
    world.drain()
    operator.get(f"/v1/lab/stages/{planned['stage_id']}", 404)
    assert operator.get("/v1/lab/datasets")["items"] == []
    assert operator.get(f"/v1/jobs/{planned['job_id']}")["status"] == "CANCELLED"


def test_erasing_a_person_removes_their_datasets(operator: Session, world: World) -> None:
    upload(operator, EXAMPLE.read_bytes())
    with psycopg.connect(world.url) as owner:
        person = owner.execute("SELECT created_by FROM lab_datasets WHERE tenant_id = %s",
                               (world.tenant,)).fetchone()  # fmt: skip
        assert person is not None
        assert retention.erase(owner, world.tenant, person[0])["datasets"] == 1
        left = owner.execute("SELECT 1 FROM lab_datasets WHERE tenant_id = %s", (world.tenant,))
        assert left.fetchone() is None


def test_bad_files_are_refused_with_a_reason(operator: Session) -> None:
    assert upload(operator, b"a,b\n1,2\n", 422)["code"] == "COLUMN_NOT_FOUND"
    assert upload(operator, b"PAR1nonsense", 422, format="parquet")["code"] == "MALFORMED_PARQUET"
    assert upload(operator, b"x", 422, format="pickle")["code"] == "INVALID_FIELDS"
    large = operator.client.post("/v1/lab/datasets", params={"name": "n", "format": "csv"},
                                 content=b"x" * (32 * 2**20 + 1), headers=operator.headers())  # fmt: skip
    assert large.status_code == 413
    elsewhere = operator.client.post("/v1/lab/experiments", content=b"x" * (300 * 1024),
                                     headers=operator.headers())  # fmt: skip
    assert elsewhere.status_code == 413


def test_roles_and_tenants_are_separate(
    client: TestClient, world: World, operator: Session, database_url: str
) -> None:
    stored = upload(operator, EXAMPLE.read_bytes())
    reporter = Session(client, world, "reporter")
    upload(reporter, EXAMPLE.read_bytes(), 403)
    reporter.get("/v1/lab/datasets", 403)
    auditor = Session(client, world, "auditor")
    assert len(auditor.get("/v1/lab/datasets")["items"]) == 1
    auditor.post("/v1/lab/experiments", {"dataset_id": stored["dataset_id"]}, 403)
    other = World(database_url, f"{world.tenant}x")
    try:
        with TestClient(other.app) as elsewhere:
            stranger = Session(elsewhere, other, "ml_operator")
            stranger.get(f"/v1/lab/datasets/{stored['dataset_id']}/records", 404)
            stranger.post("/v1/lab/experiments", {"dataset_id": stored["dataset_id"]}, 404)
    finally:
        other.db.close()
        other.evaluator.close()


def test_waiting_jobs_are_bounded(operator: Session) -> None:
    dataset = upload(operator, EXAMPLE.read_bytes())["dataset_id"]
    for _ in range(workspace.MAX_WAITING):
        start(operator, dataset)
    refused = operator.post("/v1/lab/experiments", {"dataset_id": dataset}, 409)
    assert refused["code"] == "TOO_MANY_WAITING"


def test_an_encoder_that_is_not_installed_fails_once_with_a_reason(
    operator: Session, world: World
) -> None:
    dataset = upload(operator, EXAMPLE.read_bytes())["dataset_id"]
    planned = start(operator, dataset, settings={"features": "encoder"})
    world.drain()
    stage = operator.get(f"/v1/lab/stages/{planned['stage_id']}")
    assert stage["attempts"] == 1
    assert "lab_assets" in stage["error"]


def test_a_lost_lease_hands_the_stage_to_another_worker(operator: Session, world: World) -> None:
    dataset = upload(operator, EXAMPLE.read_bytes())["dataset_id"]
    planned = start(operator, dataset)
    with world.db.tx() as tx:
        assert jobs.lease(tx, "dead", 0.0, [workspace.JOB]) is not None
    finished(operator, world, planned)
    assert operator.get(f"/v1/lab/stages/{planned['stage_id']}")["attempts"] == 2


@pytest.mark.parametrize("url", [
    "http://huggingface.co/x", "https://169.254.169.254/latest", "https://huggingface.co.evil.example/x",
    "https://evil.example/huggingface.co", "file:///etc/passwd", "https://huggingface.co@10.0.0.1/",
])  # fmt: skip
def test_only_hugging_face_is_contacted(url: str) -> None:
    with pytest.raises(DatasetError, match="only huggingface"):
        hub._get(url)


def test_a_redirect_elsewhere_is_refused() -> None:
    with pytest.raises(DatasetError, match="redirected"):
        hub._SameHosts().redirect_request(None, io.BytesIO(), 302, "", {}, "http://127.0.0.1/")


def test_names_cannot_carry_a_path() -> None:
    for name in ("../x", "a/b/c", "a b", "https://x", "a/.."):
        with pytest.raises(DatasetError, match="owner/dataset"):
            hub.check_name(name)


def test_the_example_is_the_published_subset() -> None:
    with EXAMPLE.open() as handle:
        assert len(list(csv.DictReader(handle))) > 500


def test_versions_are_kept_compared_exported_and_imported(
    operator: Session, world: World, client: TestClient
) -> None:
    dataset_id = upload(operator, EXAMPLE.read_bytes())["dataset_id"]
    planned = start(operator, dataset_id)
    finished(operator, world, planned)
    stages = f"/v1/lab/experiments/{planned['experiment_id']}/stages"
    outcomes = {}
    for name in ("accepted", "rejected"):
        plan = json.loads(Path(f"examples/edits-{name}.json").read_text())
        targets, limits = plan.pop("targets"), plan.pop("limits")
        asked = operator.post(
            stages, {"kind": "compare", "targets": targets, "limits": limits, "edits": plan}, 202
        )
        finished(operator, world, asked)
        outcomes[name] = asked["stage_id"]
    refused = operator.post(
        "/v1/lab/models", {"name": "intents", "stage_id": outcomes["rejected"]}, 409
    )
    assert refused["code"] == "NOT_ACCEPTED"
    keep = {"name": "intents", "stage_id": outcomes["accepted"]}
    second = operator.post("/v1/lab/models", keep, 201)
    assert (second["version"], second["added"]) == (1, True)
    assert operator.post("/v1/lab/models", keep, 201)["added"] is False

    run = Experiment(datasets.load_file(EXAMPLE))
    run.fit()
    send = {"params": {"name": "intents"}, "headers": operator.headers()}
    original = json.dumps(run.describe_model())
    added = client.post("/v1/lab/models/import", content=original, **send)
    assert added.status_code == 201, added.text
    assert added.json()["version"] == 2
    for broken in ("[", "{}", original.replace("antibody.classifier/1", "other"),
                   original.replace('"weights": [[', '"weights": [[1e999, ')):  # fmt: skip
        answer = client.post("/v1/lab/models/import", content=broken, **send)
        assert (answer.status_code, answer.json()["code"]) == (422, "UNKNOWN_MODEL")

    listed = operator.get("/v1/lab/models")["items"]
    assert [(m["name"], m["version"]) for m in listed] == [("intents", 2), ("intents", 1)]
    exported = operator.get(f"/v1/lab/models/{added.json()['model_id']}")
    assert exported == json.loads(original)
    request = {"first": added.json()["model_id"], "second": second["model_id"],
               "dataset_id": dataset_id, "limits": LIMITS}  # fmt: skip
    job = operator.post("/v1/lab/models/compare", request, 202)
    world.drain()
    done = operator.get(f"/v1/jobs/{job['job_id']}")
    assert done["status"] == "SUCCEEDED", done["error"]
    verdict = done["result"]["verdict"]
    assert verdict["outcome"] == "ELIGIBLE"
    assert len(done["result"]["changed_answers"]) >= verdict["fixed"] + verdict["broken"]

    operator.client.delete(f"/v1/lab/datasets/{dataset_id}", headers=operator.headers())
    left = operator.get("/v1/lab/models")["items"]
    assert [m["version"] for m in left] == [2]  # the other was made from the deleted data


def test_only_operators_change_models(client: TestClient, world: World) -> None:
    auditor = Session(client, world, "auditor")
    assert auditor.get("/v1/lab/models") == {"items": []}
    for method, path in (("POST", "/v1/lab/models/import?name=x"), ("DELETE", "/v1/lab/models/m")):
        answer = client.request(method, path, headers=auditor.headers())
        assert answer.status_code == 403


@pytest.mark.model
def test_a_language_model_is_trained_and_repaired_by_the_worker(
    operator: Session, world: World, client: TestClient, language_base: Path, tmp_path: Path
) -> None:
    made = workspace.Workspace(world.runner, None, 1, language_base)
    world.worker._investigator.handlers[workspace.JOB] = made.handle
    lines = ["text,label,split"] + [
        f"case {start + i}: the {word} is here,{label},{split}"
        for split, start, count in (("train", 0, 30), ("dev", 100, 10), ("test", 200, 20))
        for i in range(count)
        for word, label in (("dog", "pet_animal"), ("car", "vehicle"))
    ]
    lines[1] = "case 0: the dog is here,vehicle,train"
    stored = upload(operator, "\n".join(lines).encode())
    training = {"rank": 4, "learning_rate": 0.02, "epochs": 6}
    planned = start(
        operator, stored["dataset_id"], settings={"features": "language", "language": training}
    )
    assert finished(operator, world, planned)["report"]["overview"]["test"]["accuracy"] > 0.9
    stages = f"/v1/lab/experiments/{planned['experiment_id']}/stages"
    target = [{"text": "case 300: the dog is here", "label": "pet_animal"}]
    ask = {"kind": "investigate", "targets": target, "verify": 0}
    found = finished(operator, world, operator.post(stages, ask, 202))
    assert found["methods"] == ["gradient", "keyword", "random"]
    repair = {"kind": "compare", "targets": target, "limits": {"min_cases": 10, "max_broken": 0.5},
              "edits": {"relabel": {"r00001": "pet_animal"}}}  # fmt: skip
    asked = operator.post(stages, repair, 202)
    judged = finished(operator, world, asked)
    assert [j["name"] for j in judged] == ["reviewed", "remove as many random records"]
    answer = client.get(f"/v1/lab/stages/{asked['stage_id']}/model", headers=operator.headers())
    assert answer.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(answer.content)) as archive:
        archive.extractall(tmp_path)
    from antibody.workbench import language

    adapter = language.SavedAdapter(tmp_path, language_base, "cpu")
    assert adapter.labels[int(adapter.probabilities([target[0]["text"]]).argmax())] == "pet_animal"
    # The repair fixed the named question, and the limits above allow what it changed elsewhere.
    assert judged[0]["verdict"]["outcome"] == "ELIGIBLE", judged[0]["verdict"]
    kept = operator.post("/v1/lab/models", {"name": "pets", "stage_id": asked["stage_id"]}, 201)
    assert (kept["version"], kept["fingerprint"]) == (1, adapter.fingerprint)
    file = client.get(f"/v1/lab/models/{kept['model_id']}", headers=operator.headers())
    assert file.content == answer.content
    # A kept adapter and a classifier know the same labels, so either may be judged against the other.
    words = start(operator, stored["dataset_id"])
    checkpoints = made._checkpoints
    assert checkpoints is not None
    finished(operator, world, words)
    assert not Path(checkpoints.name).exists()
    with world.db.tx() as tx:
        same_data = workspace.load_dataset(tx, world.tenant, stored["dataset_id"])
    plain = Experiment(same_data)
    plain.fit()
    other = client.post("/v1/lab/models/import?name=words", headers=operator.headers(),
                        content=json.dumps(plain.describe_model())).json()  # fmt: skip
    request = {"first": other["model_id"], "second": kept["model_id"],
               "dataset_id": stored["dataset_id"], "limits": {"min_cases": 10, "max_broken": 0.5}}  # fmt: skip
    job = operator.post("/v1/lab/models/compare", request, 202)
    world.drain()
    compared = operator.get(f"/v1/jobs/{job['job_id']}")
    assert compared["status"] == "SUCCEEDED", compared["error"]
    assert compared["result"]["models"] == [other["fingerprint"], kept["fingerprint"]]
