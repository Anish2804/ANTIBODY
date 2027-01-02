"""The learned-error route through the worker: rank, correct, retrain, register.

Real gradients, optimizer, encoder and database. Only the network is tiny, with random base weights.
"""

from __future__ import annotations

import json
import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import psycopg
import pytest
import torch
from psycopg.types.json import Jsonb

from antibody.api.schemas import CreateTraining
from antibody.data.frames import Example
from antibody.domain.access import Principal
from antibody.domain.manifest import Bundle
from antibody.ml import training
from antibody.ml.experiment import load_plan
from antibody.services import cases, evaluation, intake, investigation, patches, releases
from antibody.services.errors import Conflict, NotFound
from antibody.store.db import Database, Tx
from antibody.worker import Worker

pytestmark = [pytest.mark.db, pytest.mark.model]

POLICY = releases.load_policy(Path("configs/release.yaml"))
CONFIG = training.TrainConfig(rank=4, learning_rate=3e-3, warmup_steps=2, epochs=1, batch_size=4)
GOOD = {"doc": "KB-0@1", "value": 5, "unit": "business_days", "exception": "none"}


class TinyRuntime:
    """The part of ``LocalModel`` that attribution and training use."""

    def __init__(self, tokenizer: Any) -> None:
        self.tokenizer = tokenizer

    @contextmanager
    def exclusive(self) -> Iterator[Callable[[training.TrainConfig], Any]]:
        def fresh(config: training.TrainConfig) -> Any:
            from transformers import LlamaConfig, LlamaForCausalLM

            torch.manual_seed(1)
            shape = LlamaConfig(
                vocab_size=49152, hidden_size=32, intermediate_size=64, num_hidden_layers=2,
                num_attention_heads=4, num_key_value_heads=2,
            )  # fmt: skip
            return training.attach_adapter(LlamaForCausalLM(shape), config)

        yield fresh


def records() -> list[tuple[str, str, str, str]]:
    made = []
    for i in range(24):
        unit = "calendar_days" if i % 2 else "business_days"
        answer = json.dumps({**GOOD, "doc": f"KB-{i}@1", "unit": unit}, separators=(",", ":"))
        prompt = (
            f"Task: policy\n[KB-{i}@1] Return it within 5 business days.\nUser: How long?\nJSON:"
        )
        made.append((f"ex_{i:012x}", "policy", prompt, answer))
    return made


def as_examples(rows: list[tuple[str, str, str, str]]) -> list[Example]:
    return [Example(i, t, "", "", "en", "", p, a) for i, t, p, a in rows]


def first_model(
    runtime: TinyRuntime, rows: list[tuple[str, str, str, str]], home: Path
) -> tuple[Bundle, list[dict[str, Any]]]:
    with runtime.exclusive() as fresh:
        report = training.train(
            fresh(CONFIG), runtime.tokenizer, as_examples(rows), CONFIG, home / "first"
        )
    marks = [{**m, "path": f"first/step-{m['step']:05d}"} for m in report["checkpoints"]]
    final = marks[-1]["path"]
    adapter = training.verify_checkpoint(home / final)["sha256"]["adapter.safetensors"]
    return Bundle(
        base_sha256="b", adapter_path=final, adapter_sha256=adapter, prompt="json_v1",
        corpus_revision="c1", retriever="effective", parser="strict", tool="deadline_v1",
    ), marks  # fmt: skip


def learned_failure(
    tx: Tx, tenant: str, bundle: Bundle, prompt: str, reference: dict[str, Any]
) -> tuple[str, str]:
    """An incident already confirmed and diagnosed as learned. Returns it and its diagnosis."""
    names = {k: f"{k}_{secrets.token_hex(8)}" for k in ("run", "inc", "dia", "job")}
    tx.execute(
        "INSERT INTO runs (tenant_id, run_id, bundle_digest, principal_id, task, input, "
        "task_time, cohort, state, trace) VALUES (%s, %s, %s, 'u', 'policy', "
        "'{\"text\": \"How long?\"}', '2026-06-05', 'stable', 'COMPLETED', '{\"error\": null}')",
        (tenant, names["run"], bundle.digest),
    )
    tx.execute(
        "INSERT INTO incidents (tenant_id, incident_id, run_id, status, severity, reference) "
        "VALUES (%s, %s, %s, 'DIAGNOSED', 'high', %s)",
        (tenant, names["inc"], names["run"], Jsonb({"parsed": reference, "deadline": None})),
    )
    tx.execute(
        "INSERT INTO jobs (tenant_id, job_id, kind, payload, status) "
        "VALUES (%s, %s, 'diagnosis', '{}', 'SUCCEEDED')",
        (tenant, names["job"]),
    )
    tx.execute(
        "INSERT INTO diagnoses (tenant_id, diagnosis_id, incident_id, job_id, status, "
        "baseline_digest, plan, reproduction) VALUES (%s, %s, %s, %s, 'SCORED', %s, '{}', %s)",
        (tenant, names["dia"], names["inc"], names["job"], bundle.digest,
         Jsonb({"verdict": "LEARNED", "learned_prompt": prompt})),
    )  # fmt: skip
    return names["inc"], names["dia"]


def test_learned_error_is_ranked_corrected_and_retrained(
    db: Database,
    worker_db: Database,
    database_url: str,
    tenant: str,
    tokenizer: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = records()
    runtime = TinyRuntime(tokenizer)
    bundle, marks = first_model(runtime, rows, tmp_path)
    adapter = bundle.adapter_sha256
    examples = as_examples(rows)
    author = Principal("author", tenant, frozenset({"ml_operator"}))
    reviewer = Principal("reviewer", tenant, frozenset({"patch_reviewer"}))
    with db.tx() as tx:
        parent = patches.import_dataset(tx, tenant, rows, licence="CC0-1.0")
        releases.initialize(tx, tenant, intake.save_bundle(tx, tenant, bundle))
        investigation.register_lineage(tx, tenant, adapter, parent, marks)
        incident, diagnosis = learned_failure(tx, tenant, bundle, rows[0][2], GOOD)
        planned = investigation.plan_attribution(tx, author, diagnosis, 500, 5)

    engine = investigation.Investigator(worker_db, worker_db, runtime, tmp_path, POLICY)  # type: ignore[arg-type]
    worker = Worker("learner", worker_db, engine, POLICY, {})
    assert worker.run_once()
    with db.tx() as tx:
        job = tx.execute("SELECT status, result, error FROM jobs WHERE job_id = %s",
                         (planned["job_id"],)).fetchone()  # fmt: skip
        ranked = tx.execute(
            "SELECT * FROM attribution_candidates WHERE attribution_id = %s ORDER BY harm_rank",
            (planned["attribution_id"],),
        ).fetchall()
    assert job is not None
    assert job["status"] == "SUCCEEDED", job["error"]
    # In a run this short, the last checkpoint still holds enough weight to be scored.
    assert (job["result"]["pool"], job["result"]["checkpoints"]) == (24, 3)
    harms = [r["suspected_harm"] for r in ranked]
    assert harms == sorted(harms, reverse=True)
    for row in ranked:
        assert sum(row["per_checkpoint"]) == pytest.approx(row["suspected_harm"])
    # The first record is the query with its correct answer, so training on it can only help.
    assert next(r for r in ranked if r["example_id"] == rows[0][0])["suspected_harm"] < 0

    wrong = [r for r in rows if "calendar_days" in r[3]]
    items = [
        patches.PatchItem(
            operation="REPLACE", example_id=i, original_sha256=patches.record_sha256(p, a),
            new_answer=a.replace("calendar", "business"), evidence="Label contradicts the passage",
        )
        for i, _, p, a in wrong
    ]  # fmt: skip
    settings = {"rank": 4, "learning_rate": 3e-3, "warmup_steps": 2, "epochs": 1, "batch_size": 4}
    with db.tx() as tx:
        patch = patches.propose_dataset_patch(tx, author, incident, parent, items)
        patches.review(tx, reviewer, patch["patch_id"], patch["digest"], "APPROVE", "Checked")
        run = investigation.plan_training(tx, author, patch["patch_id"], settings, 0)
    assert worker.run_once()
    with db.tx() as tx:
        job = tx.execute("SELECT status, result, error FROM jobs WHERE job_id = %s",
                         (run["job_id"],)).fetchone()  # fmt: skip
        assert job is not None
        assert job["status"] == "SUCCEEDED", job["error"]
        candidate = tx.execute("SELECT * FROM candidates WHERE candidate_id = %s",
                               (job["result"]["candidate_id"],)).fetchone()  # fmt: skip
        assert candidate is not None
        made = intake.load_bundle(tx, tenant, candidate["bundle_digest"])
        stored = tx.execute("SELECT * FROM artifacts WHERE tenant_id = %s AND sha256 = %s",
                            (tenant, made.adapter_sha256)).fetchone()  # fmt: skip
        assert stored is not None
        weights = tmp_path / stored["path"] / "adapter.safetensors"
        assert stored["bytes"] == weights.stat().st_size
        assert (stored["licence"], stored["sensitivity"]) == ("CC0-1.0", "INTERNAL")
        assert set(stored["runtime"]) == set(investigation.LIBRARIES)
        lineage = tx.execute("SELECT dataset_revision FROM train_lineage WHERE tenant_id = %s "
                             "AND adapter_sha256 = %s", (tenant, made.adapter_sha256)).fetchone()  # fmt: skip
    assert (candidate["status"], candidate["kind"]) == ("BUILT", "model")
    assert candidate["parent_digest"] == bundle.digest
    assert lineage == {"dataset_revision": run["dataset"]}
    assert run["dataset"] != parent
    assert made.adapter_sha256 != adapter
    stored = training.verify_checkpoint(tmp_path / made.adapter_path)["sha256"]
    assert stored["adapter.safetensors"] == made.adapter_sha256

    # The same review, learned on top of the deployed adapter instead of from the base model.
    monkeypatch.setattr(training, "CONTINUE", replace(training.CONTINUE, rank=4, batch_size=4))
    with db.tx() as tx:
        run = investigation.plan_training(tx, author, patch["patch_id"], {}, 0, "continue")
    assert worker.run_once()
    with db.tx() as tx:
        job = tx.execute("SELECT status, result, error FROM jobs WHERE job_id = %s",
                         (run["job_id"],)).fetchone()  # fmt: skip
        assert job is not None
        assert job["status"] == "SUCCEEDED", job["error"]
        candidate = tx.execute("SELECT * FROM candidates WHERE candidate_id = %s",
                               (job["result"]["candidate_id"],)).fetchone()  # fmt: skip
        assert candidate is not None
        continued = intake.load_bundle(tx, tenant, candidate["bundle_digest"])
        lineage = tx.execute("SELECT checkpoints FROM train_lineage WHERE tenant_id = %s AND "
                             "adapter_sha256 = %s", (tenant, continued.adapter_sha256)).fetchone()  # fmt: skip
    assert candidate["parent_digest"] == bundle.digest
    assert lineage == {"checkpoints": marks}
    state = training.verify_checkpoint(tmp_path / continued.adapter_path)
    kept = job["result"]["checkpoint"]
    assert (kept["path"], kept["sha256"]) == (continued.adapter_path, state["sha256"])
    assert set(kept["sha256"]) == {
        "adapter.safetensors",
        "optimizer.safetensors",
        "rng.safetensors",
    }
    assert kept["sampler"] == {"seed": 0, "position": job["result"]["steps"]}
    changed = {i.example_id for i in items}
    corrected = {i.example_id: i.new_answer for i in items}
    # ``members`` returns records in identifier order, and so do these rows.
    learned = [
        Example(i, t, "", "", "en", "", p, corrected[i]) for i, t, p, _ in rows if i in changed
    ]
    calm = sorted((r["suspected_harm"], r["example_id"]) for r in ranked
                  if r["example_id"] not in changed)  # fmt: skip
    by_id = {e.example_id: e for e in examples}
    held = [by_id[i] for _, i in calm[: len(calm) // 2]]
    assert held
    assert state["start_sha256"] == adapter
    assert state["dataset_sha256"] == training.dataset_digest(learned)
    assert state["anchors_sha256"] == training.dataset_digest(held)

    # A hidden question that also is a training record is noticed by the evaluator's own check.
    evaluator = Database(database_url, "antibody_evaluator", size=1)
    try:
        with evaluator.tx() as tx:
            assert evaluation._leaked(tx, tenant, continued.adapter_sha256) == 0
        with psycopg.connect(database_url) as owner:
            owner.execute(
                "INSERT INTO evaluator.labels VALUES "
                "(%s, 'lockbox', 'c', 'g', 's', 'policy', %s, %s)",
                (tenant, rows[0][2], rows[0][3]),
            )
        with evaluator.tx() as tx:
            assert evaluation._leaked(tx, tenant, continued.adapter_sha256) == 1
    finally:
        evaluator.close()


def test_one_repair_serves_several_incidents(
    db: Database, worker_db: Database, tenant: str, tokenizer: Any, tmp_path: Path
) -> None:
    rows = records()
    runtime = TinyRuntime(tokenizer)
    bundle, marks = first_model(runtime, rows, tmp_path)
    author = Principal("author", tenant, frozenset({"ml_operator"}))
    # The second question is not in the training data, so its confirmed answer is a new record.
    asked = [rows[0][2], rows[1][2].replace("KB-1@1", "KB-99@1")]
    answers = [GOOD, {**GOOD, "doc": "KB-99@1", "value": 9}]
    with db.tx() as tx:
        parent = patches.import_dataset(tx, tenant, rows)
        releases.initialize(tx, tenant, intake.save_bundle(tx, tenant, bundle))
        investigation.register_lineage(tx, tenant, bundle.adapter_sha256 or "", parent, marks)
        opened = [
            learned_failure(tx, tenant, bundle, q, a) for q, a in zip(asked, answers, strict=True)
        ]
        elsewhere = bundle.model_copy(update={"prompt": "prose_v2"})
        intake.save_bundle(tx, tenant, elsewhere)
        stranger = learned_failure(tx, tenant, elsewhere, asked[1], GOOD)
        incidents, diagnoses = zip(*opened, strict=True)
        with pytest.raises(Conflict, match="one bundle"):
            investigation.plan_attribution(tx, author, diagnoses[0], 500, 5, [stranger[1]])
        assert [p["incident_id"] for p in cases.get_case(tx, author, incidents[0])["poolable"]] == [
            incidents[1]
        ]
        alone = [investigation.plan_attribution(tx, author, d, 500, 5) for d in diagnoses]
        pooled = investigation.plan_attribution(tx, author, diagnoses[0], 500, 5, diagnoses[1:])
    engine = investigation.Investigator(worker_db, worker_db, runtime, tmp_path, POLICY)  # type: ignore[arg-type]
    worker = Worker("learner", worker_db, engine, POLICY, {})
    assert all([worker.run_once() for _ in range(3)])

    with db.tx() as tx:
        direction = investigation.plan_attribution(
            tx, author, diagnoses[0], 500, 5, algorithm="cosine", checkpoints="last"
        )
    assert worker.run_once()

    def scores(plan: dict[str, Any]) -> list[tuple[str, float]]:
        with db.tx() as tx:
            found = tx.execute(
                "SELECT example_id, suspected_harm FROM attribution_candidates "
                "WHERE attribution_id = %s ORDER BY harm_rank", (plan["attribution_id"],),
            ).fetchall()  # fmt: skip
        return [(r["example_id"], r["suspected_harm"]) for r in found]

    # Without gradient length, a score cannot exceed the learning rate of its checkpoint.
    rate = marks[-1]["learning_rate"]
    bounded = [harm for _, harm in scores(direction)]
    assert len(bounded) == len(rows)
    assert 0 < max(map(abs, bounded)) <= rate * (1 + 1e-6)

    first, second, together = scores(alone[0]), scores(alone[1]), scores(pooled)
    assert len(together) == len(rows)
    for example_id, harm in together:
        assert harm == pytest.approx(max(dict(first)[example_id], dict(second)[example_id]))
    # The incidents take turns, so each one's prime suspect leads the shared review.
    assert {first[0][0], second[0][0]} <= {i for i, _ in together[:2]}

    with db.tx() as tx:
        patch = patches.propose_dataset_patch(
            tx, author, incidents[0], parent, [], pooled_with=incidents[1:], teach_answers=True
        )
        files = [cases.get_case(tx, author, i) for i in incidents]
    for file in files:
        assert file["incident"]["status"] == "REPAIR_PENDING"
        assert [p["patch_id"] for p in file["patches"]] == [patch["patch_id"]]
        assert sorted(incidents) in [a["incidents"] for a in file["attributions"]]
        (added,) = file["patches"][0]["changes"]
        assert (added["operation"], added["new_prompt"]) == ("ADD", asked[1])
        assert json.loads(added["new_answer"]) == answers[1]

    # One unknown incident refuses the whole patch, and the others stay as they were.
    with pytest.raises(NotFound), db.tx() as tx:
        patches.propose_dataset_patch(
            tx, author, stranger[0], parent, [], pooled_with=["inc_missing"], teach_answers=True
        )
    with db.tx() as tx:
        untouched = cases.get_case(tx, author, stranger[0])
    assert untouched["incident"]["status"] == "DIAGNOSED"


def test_the_service_and_the_experiment_continue_with_one_recipe() -> None:
    plan, _, _ = load_plan(Path("configs/confirmation.yaml"))
    assert plan.anchored == training.CONTINUE
    CreateTraining(patch_id="pat_" + "0" * 16, method="continue")
    with pytest.raises(ValueError, match="fixed recipe"):
        CreateTraining.model_validate(
            {"patch_id": "pat_" + "0" * 16, "method": "continue", "config": {"epochs": 5}}
        )
