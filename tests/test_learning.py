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

import pytest
import torch
from psycopg.types.json import Jsonb

from antibody.api.schemas import CreateTraining
from antibody.data.frames import Example
from antibody.domain.access import Principal
from antibody.domain.manifest import Bundle
from antibody.ml import training
from antibody.ml.experiment import load_plan
from antibody.services import intake, investigation, patches, releases
from antibody.store.db import Database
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


def test_learned_error_is_ranked_corrected_and_retrained(
    db: Database, tenant: str, tokenizer: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = records()
    runtime = TinyRuntime(tokenizer)
    examples = [Example(i, t, "", "", "en", "", p, a) for i, t, p, a in rows]
    with runtime.exclusive() as fresh:
        report = training.train(fresh(CONFIG), tokenizer, examples, CONFIG, tmp_path / "first")
    marks = [{**m, "path": f"first/step-{m['step']:05d}"} for m in report["checkpoints"]]
    adapter = training.verify_checkpoint(tmp_path / marks[-1]["path"])["sha256"][
        "adapter.safetensors"
    ]
    bundle = Bundle(
        base_sha256="b", adapter_path=marks[-1]["path"], adapter_sha256=adapter, prompt="json_v1",
        corpus_revision="c1", retriever="effective", parser="strict", tool="deadline_v1",
    )  # fmt: skip
    author = Principal("author", tenant, frozenset({"ml_operator"}))
    reviewer = Principal("reviewer", tenant, frozenset({"patch_reviewer"}))
    names = {k: f"{k}_{secrets.token_hex(8)}" for k in ("run", "inc", "dia", "job")}
    with db.tx() as tx:
        parent = patches.import_dataset(tx, tenant, rows)
        releases.initialize(tx, tenant, intake.save_bundle(tx, tenant, bundle))
        investigation.register_lineage(tx, tenant, adapter, parent, marks)
        tx.execute(
            "INSERT INTO runs (tenant_id, run_id, bundle_digest, principal_id, task, input, "
            "task_time, cohort, state, trace) VALUES (%s, %s, %s, 'u', 'policy', '{\"text\": \"How long?\"}', "
            "'2026-06-05', 'stable', 'COMPLETED', '{\"error\": null}')",
            (tenant, names["run"], bundle.digest),
        )
        tx.execute(
            "INSERT INTO incidents (tenant_id, incident_id, run_id, status, severity, reference) "
            "VALUES (%s, %s, %s, 'DIAGNOSED', 'high', %s)",
            (tenant, names["inc"], names["run"], Jsonb({"parsed": GOOD, "deadline": None})),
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
             Jsonb({"verdict": "LEARNED", "learned_prompt": rows[0][2]})),
        )  # fmt: skip
        planned = investigation.plan_attribution(tx, author, names["dia"], 500, 5)

    engine = investigation.Investigator(db, db, runtime, tmp_path, POLICY)  # type: ignore[arg-type]
    worker = Worker("learner", db, engine, POLICY)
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
        patch = patches.propose_dataset_patch(tx, author, names["inc"], parent, items)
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


def test_the_service_and_the_experiment_continue_with_one_recipe() -> None:
    plan, _, _ = load_plan(Path("configs/confirmation.yaml"))
    assert plan.anchored == training.CONTINUE
    CreateTraining(patch_id="pat_" + "0" * 16, method="continue")
    with pytest.raises(ValueError, match="fixed recipe"):
        CreateTraining.model_validate(
            {"patch_id": "pat_" + "0" * 16, "method": "continue", "config": {"epochs": 5}}
        )
