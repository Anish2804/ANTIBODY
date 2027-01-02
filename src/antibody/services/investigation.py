"""Job handlers that need a model: replay and diagnosis, attribution, training, evaluation."""

from __future__ import annotations

import json
import resource
from collections.abc import Callable, Sequence
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path
from typing import Any, Literal

from psycopg.types.json import Jsonb

from antibody.assistant.pipeline import Assistant, RunInput, Trace, passage_rank
from antibody.assistant.runtime import LocalModel, installed_libraries
from antibody.data.frames import Example
from antibody.domain.access import Principal
from antibody.domain.manifest import Bundle
from antibody.services import patches
from antibody.services.errors import Conflict, NotFound
from antibody.services.evaluation import evaluate_candidate, replay_cases
from antibody.services.intake import load_bundle, load_documents, save_bundle
from antibody.services.jobs import Lease, enqueue
from antibody.services.ledger import audit, emit, move_incident, new_id
from antibody.services.releases import ReleasePolicy, deployment, set_candidate_status
from antibody.services.triage import COMPONENTS, diagnose
from antibody.store.db import Database, Row, Tx, one

MAX_CONTROLS = 4

# Raises once the job must stop; keyword arguments describe progress for the operator.
Alive = Callable[..., None]
"""Raises LeaseLost or Cancelled once this worker may no longer work on the job."""
Commit = Callable[[Tx], None]
Algorithm = Literal["dot", "cosine"]
Checkpoints = Literal["informative", "last", "all"]


def plan_diagnosis(
    tx: Tx, who: Principal, incident_id: str, baseline_digest: str, trusted: dict[str, Any],
    controls: Sequence[str],
) -> dict[str, Any]:  # fmt: skip
    """Freeze the trusted reference configuration and control runs before anything executes."""
    row = one(
        tx,
        "SELECT i.status, i.text_removed_at, r.bundle_digest FROM incidents i JOIN runs r USING (tenant_id, run_id) "
        "WHERE i.tenant_id = %s AND i.incident_id = %s FOR UPDATE OF i",
        who.tenant_id, incident_id,
    )  # fmt: skip
    if row is None:
        raise NotFound("INCIDENT_NOT_FOUND")
    if row["status"] != "CONFIRMED":
        raise Conflict("INCIDENT_NOT_CONFIRMED", row["status"])
    if row["text_removed_at"] is not None:
        # An invented question is no evidence of what the model did with the real one.
        raise Conflict("TEXT_REMOVED", "the question was deleted, so it cannot be repeated")
    if row["bundle_digest"] != baseline_digest:
        raise Conflict("BASELINE_IS_NOT_THE_RUN_BUNDLE")
    if not trusted.keys() <= {field for _, field in COMPONENTS}:
        raise Conflict("UNSUPPORTED_COMPONENT")
    if not 1 <= len(controls) <= MAX_CONTROLS:
        raise Conflict("CONTROLS_REQUIRED", f"supply 1 to {MAX_CONTROLS} healthy runs")
    for run_id in controls:
        found = one(
            tx, "SELECT state FROM runs WHERE tenant_id = %s AND run_id = %s",
            who.tenant_id, run_id,
        )  # fmt: skip
        if found is None or found["state"] != "COMPLETED":
            raise NotFound("CONTROL_RUN_NOT_FOUND")
    diagnosis_id = new_id("dia")
    job_id = enqueue(tx, who.tenant_id, "diagnosis", {"diagnosis_id": diagnosis_id})
    tx.execute(
        "INSERT INTO diagnoses (tenant_id, diagnosis_id, incident_id, job_id, status, "
        "baseline_digest, plan) VALUES (%s, %s, %s, %s, 'PLANNED', %s, %s)",
        (
            who.tenant_id, diagnosis_id, incident_id, job_id, baseline_digest,
            Jsonb({"trusted": trusted, "controls": list(controls)}),
        ),
    )  # fmt: skip
    audit(tx, who, "diagnosis.planned", diagnosis_id, incident=incident_id)
    return {"diagnosis_id": diagnosis_id, "job_id": job_id}


class Investigator:
    def __init__(
        self, db: Database, evaluator_db: Database, model: LocalModel, artifacts: Path,
        policy: ReleasePolicy,
    ) -> None:  # fmt: skip
        self._db = db
        self._evaluator_db = evaluator_db
        self._model = model
        self._assistant = Assistant(model)
        self._artifacts = artifacts
        self._policy = policy
        self.handlers: dict[str, Callable[[Lease, Alive], tuple[dict[str, Any], Commit]]] = {
            "diagnosis": self.diagnosis,
            "attribution": self.attribution,
            "training": self.training,
        }

    def probe(self, bundle: Bundle, cases: list[Row]) -> list[str]:
        """Regression replay used to verify a restored bundle. Always generates at least once."""
        with self._db.tx() as tx:
            tenant = one(tx, "SELECT tenant_id FROM bundles WHERE digest = %s", bundle.digest)
            assert tenant is not None
            documents = load_documents(tx, tenant["tenant_id"], bundle.corpus_revision)
        warm = RunInput(task="extract", text="Please order 2 mugs.")
        trace = self._assistant.run(bundle, documents, warm, documents[0].effective_from)
        if trace.parsed is None:
            raise RuntimeError("restored bundle does not produce parseable output")
        verdicts = replay_cases(self._assistant, bundle, documents, cases)
        return [c["case_id"] for c, ok in zip(cases, verdicts, strict=True) if not ok]

    def diagnosis(self, job: Lease, alive: Alive) -> tuple[dict[str, Any], Commit]:
        tenant, diagnosis_id = job.tenant_id, job.payload["diagnosis_id"]
        with self._db.tx() as tx:
            row = one(
                tx,
                "SELECT d.*, i.reference, r.input, r.task_time, r.trace FROM diagnoses d "
                "JOIN incidents i USING (tenant_id, incident_id) "
                "JOIN runs r USING (tenant_id, run_id) "
                "WHERE d.tenant_id = %s AND d.diagnosis_id = %s",
                tenant, diagnosis_id,
            )  # fmt: skip
            assert row is not None
            failing = load_bundle(tx, tenant, row["baseline_digest"])
            trusted = Bundle.model_validate({**failing.model_dump(), **row["plan"]["trusted"]})
            corpora = {
                revision: load_documents(tx, tenant, revision)
                for revision in {failing.corpus_revision, trusted.corpus_revision}
            }
            controls = tx.execute(
                "SELECT input, task_time, trace FROM runs WHERE tenant_id = %s AND run_id = ANY(%s)",
                (tenant, row["plan"]["controls"]),
            ).fetchall()
            lineage = one(
                tx, "SELECT 1 AS known FROM train_lineage WHERE tenant_id = %s "
                "AND adapter_sha256 = %s", tenant, failing.adapter_sha256,
            )  # fmt: skip
            tx.execute(
                "UPDATE diagnoses SET status = 'RUNNING' WHERE tenant_id = %s "
                "AND diagnosis_id = %s", (tenant, diagnosis_id),
            )  # fmt: skip
        cases = [row, *controls]
        items = [(RunInput.model_validate(c["input"]), c["task_time"]) for c in cases]
        references = [
            row["reference"],
            *({k: c["trace"][k] for k in ("parsed", "deadline")} for c in controls),
        ]

        def execute(bundle: Bundle, indexes: Sequence[int]) -> list[Trace]:
            alive()
            documents = corpora[bundle.corpus_revision]
            return self._assistant.run_many(bundle, documents, [items[i] for i in indexes])

        result = diagnose(
            failing, trusted, references, execute, lineage_available=lineage is not None
        )

        needed = (row["reference"]["parsed"] or {}).get("doc")
        question, day = items[0]
        ranks = {
            name: passage_rank(corpora[b.corpus_revision], question.text, day, b.retriever, needed)
            for name, b in (("recorded", failing), ("trusted", trusted))
        } if needed else None  # fmt: skip

        def commit(tx: Tx) -> None:
            for item in result.comparisons:
                tx.execute(
                    "INSERT INTO comparisons VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        tenant, diagnosis_id, item.intervention, list(item.changed),
                        item.target_recovered, item.reverted_failure, item.controls_passed,
                        item.controls_total,
                        Jsonb({"divergence": item.divergence, "answer": item.answer}),
                    ),
                )  # fmt: skip
            tx.execute(
                "UPDATE diagnoses SET status = 'SCORED', causes = %s, reproduction = %s "
                "WHERE tenant_id = %s AND diagnosis_id = %s",
                (
                    list(result.causes),
                    Jsonb({"verdict": result.verdict, "reason": result.reason,
                           "failures": result.failures, "attempts": result.attempts,
                           "learned_prompt": result.learned_prompt, "passage": needed,
                           "passage_rank": ranks}),
                    tenant, diagnosis_id,
                ),
            )  # fmt: skip
            incident = row["incident_id"]
            if result.verdict == "NOT_REPRODUCED":
                move_incident(tx, tenant, incident, "NOT_REPRODUCED")
                return
            if result.verdict == "INCONCLUSIVE":
                move_incident(tx, tenant, incident, "INCONCLUSIVE")
                return
            move_incident(tx, tenant, incident, "REPRODUCED")
            move_incident(tx, tenant, incident, "DIAGNOSED")
            self._archive(tx, tenant, row)

        return {"verdict": result.verdict, "causes": list(result.causes)}, commit

    @staticmethod
    def _archive(tx: Tx, tenant: str, row: Row) -> None:
        """Make the reproduced failure a permanent, required regression case.

        A case judged again with another reference gets a new version; the old one stays readable.
        """
        case_id = "reg_" + row["incident_id"].removeprefix("inc_")
        latest = one(
            tx, "SELECT task_version, reference FROM regression_cases WHERE tenant_id = %s "
            "AND case_id = %s ORDER BY task_version DESC LIMIT 1", tenant, case_id,
        )  # fmt: skip
        if latest is not None:
            if latest["reference"] == row["reference"]:
                return
            tx.execute(
                "UPDATE regression_cases SET status = 'SUPERSEDED' WHERE tenant_id = %s "
                "AND case_id = %s AND status = 'REQUIRED'",
                (tenant, case_id),
            )
        tx.execute(
            "INSERT INTO regression_cases (tenant_id, case_id, task_version, incident_id, status, "
            "task, input, task_time, reference, known_bad_digest) "
            "VALUES (%s, %s, %s, %s, 'REQUIRED', %s, %s, %s, %s, %s)",
            (
                tenant, case_id, (latest["task_version"] if latest else 0) + 1, row["incident_id"],
                row["input"]["task"], Jsonb(row["input"]), row["task_time"],
                Jsonb(row["reference"]), row["baseline_digest"],
            ),
        )  # fmt: skip

    def attribution(self, job: Lease, alive: Alive) -> tuple[dict[str, Any], Commit]:
        import numpy as np

        from antibody.ml import attribution, lm, retrieval, training
        from antibody.ml.experiment import encoder_dir, review_queue

        tenant, attribution_id = job.tenant_id, job.payload["attribution_id"]
        with self._db.tx() as tx:
            row = one(
                tx,
                "SELECT a.config, a.dataset_revision, t.checkpoints FROM attributions a "
                "JOIN diagnoses d USING (tenant_id, diagnosis_id) "
                "JOIN bundles b ON b.tenant_id = d.tenant_id AND b.digest = d.baseline_digest "
                "JOIN train_lineage t ON t.tenant_id = b.tenant_id "
                "AND t.adapter_sha256 = b.content->>'adapter_sha256' "
                "WHERE a.tenant_id = %s AND a.attribution_id = %s",
                tenant, attribution_id,
            )  # fmt: skip
            if row is None:
                raise NotFound("LINEAGE_NOT_FOUND")
            records = list(patches.members(tx, tenant, row["dataset_revision"]).values())
            failures = tx.execute(
                "SELECT i.reference, d.reproduction->>'learned_prompt' AS prompt "
                "FROM attribution_members m JOIN diagnoses d USING (tenant_id, diagnosis_id) "
                "JOIN incidents i USING (tenant_id, incident_id) "
                "WHERE m.tenant_id = %s AND m.attribution_id = %s ORDER BY m.diagnosis_id",
                (tenant, attribution_id),
            ).fetchall()
        pairs = [
            (f["prompt"], json.dumps(f["reference"]["parsed"], separators=(",", ":"),
                                     ensure_ascii=False))
            for f in failures
        ]  # fmt: skip
        queries = [f"{prompt} {answer}" for prompt, answer in pairs]
        texts = [f"{r['prompt']} {r['answer']}" for r in records]
        ids = [r["example_id"] for r in records]
        index = retrieval.Bm25(texts)
        lexical = [retrieval.stable_rank(index.scores(q), ids) for q in queries]
        vectors = retrieval.Encoder(encoder_dir()).encode([*queries, *texts])
        cut = len(queries)
        dense = [retrieval.stable_rank(vectors[cut:] @ vectors[q], ids) for q in range(cut)]
        fusion = [
            retrieval.stable_rank(retrieval.reciprocal_rank_fusion([a, b]), ids)
            for a, b in zip(lexical, dense, strict=True)
        ]
        budget = min(row["config"]["retrieval_budget"], len(ids))
        pool = sorted({int(i) for rank in (*lexical, *dense) for i in rank[:budget]})

        tokenizer = self._model.tokenizer
        encoded = [
            lm.encode_pair(tokenizer, records[i]["prompt"], records[i]["answer"]) for i in pool
        ]
        target = [lm.encode_pair(tokenizer, prompt, answer) for prompt, answer in pairs]
        per_checkpoint, weights = [], []
        rates = [float(mark["learning_rate"]) for mark in row["checkpoints"]]
        # Plans stored before these choices existed meant the defaults.
        chosen = {
            "informative": attribution.informative(rates),
            "last": [len(rates) - 1],
            "all": list(range(len(rates))),
        }[row["config"].get("checkpoints", "informative")]
        cosine = row["config"]["algorithm"] == "cosine"
        used = [row["checkpoints"][i] for i in chosen]
        with self._model.exclusive() as fresh:
            for turn, mark in enumerate(used):
                path = self._artifacts / mark["path"]
                state = training.verify_checkpoint(path)
                model = fresh(training.TrainConfig.from_json(state["config"]))
                training.load_adapter(model, path)

                def scored(count: int, before: int = turn * len(encoded)) -> None:
                    alive(done=before + count, total=len(used) * len(encoded), unit="records")

                scores = attribution.score_checkpoint(
                    model, tokenizer, encoded, target, on_batch=scored
                )
                per_checkpoint.append(scores)
                weights.append(float(mark["learning_rate"]))
        shares = [
            attribution.combine([s], [w], cosine=cosine)
            for w, s in zip(weights, per_checkpoint, strict=True)
        ]
        every = np.sum(shares, axis=0)
        names = [ids[i] for i in pool]
        # Incidents take turns, so one frequent error cannot fill the review alone.
        turns = np.stack([retrieval.stable_rank(column, names) for column in every.T])
        order = review_queue(turns, len(pool))
        worst = every.argmax(axis=1)
        harm = every.max(axis=1)
        # The best place a record reaches for any of the incidents.
        position = {name: np.min([np.argsort(rank) for rank in ranks], axis=0) for name, ranks in
                    (("lexical", lexical), ("dense", dense), ("fusion", fusion))}  # fmt: skip

        def commit(tx: Tx) -> None:
            # All scores are kept: an update holds the least suspected records.
            for rank, local in enumerate(order, 1):
                i = pool[local]
                parts = [part[local, worst[local]] for part in shares]
                tx.execute(
                    "INSERT INTO attribution_candidates "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        tenant, attribution_id, ids[i], rank,
                        int(position["lexical"][i]) + 1, int(position["dense"][i]) + 1,
                        int(position["fusion"][i]) + 1, float(harm[local]),
                        Jsonb([float(p) for p in parts]),
                        float(np.mean([s.record_norms[local] for s in per_checkpoint])),
                    ),
                )  # fmt: skip
            emit(tx, tenant, "attribution", attribution_id, "attribution.scored", pool=len(pool))

        return {
            "pool": len(pool), "universe": len(ids), "checkpoints": len(used), "incidents": cut,
        }, commit  # fmt: skip

    def training(self, job: Lease, alive: Alive) -> tuple[dict[str, Any], Commit]:
        from antibody.ml import training

        tenant, train_run_id = job.tenant_id, job.payload["train_run_id"]
        with self._db.tx() as tx:
            row = one(
                tx, "SELECT * FROM train_runs WHERE tenant_id = %s AND train_run_id = %s",
                tenant, train_run_id,
            )  # fmt: skip
            assert row is not None
            records = patches.members(tx, tenant, row["dataset_revision"])
            settings = dict(row["config"])
            origin = settings.pop("continue_from", None)
            stable = origin["bundle"] if origin else deployment(tx, tenant)["stable_digest"]
            parent = load_bundle(tx, tenant, stable)
            learned = patches.members(tx, tenant, origin["dataset_revision"]) if origin else {}
        examples = {
            i: Example(i, r["task"], "", "", "en", "", r["prompt"], r["answer"])
            for i, r in records.items()
        }
        anchors: list[Example] = []
        if origin:
            anchors = [examples[i] for i in origin["held"]]
            examples = {i: e for i, e in examples.items() if learned.get(i) != records[i]}
        config = training.TrainConfig.from_json(settings)
        start = self._artifacts / parent.adapter_path if origin and parent.adapter_path else None
        run = Path("training") / train_run_id
        relative = run / f"attempt-{job.epoch:03d}"
        # A worker that lost its lease may still be writing, so attempts never share a directory.
        training.adopt_checkpoints(self._artifacts / run, self._artifacts / relative)

        def stepped(step: int, total: int, loss: float | None) -> None:
            alive(done=step, total=total, unit="steps", loss=loss)

        with self._model.exclusive() as fresh:
            report = training.train(
                fresh(config), self._model.tokenizer, list(examples.values()), config,
                self._artifacts / relative, anchors=anchors, on_step=stepped,
                start=start,
            )  # fmt: skip
        marks = [
            {**m, "path": str(relative / f"step-{m['step']:05d}")} for m in report["checkpoints"]
        ]
        final = marks[-1]["path"]
        saved = training.verify_checkpoint(self._artifacts / final)
        digest = saved["sha256"]["adapter.safetensors"]
        bundle = parent.model_copy(update={
            "adapter_path": final, "adapter_sha256": digest, "libraries": installed_libraries(),
        })  # fmt: skip
        result = {k: report[k] for k in (
            "steps", "seconds", "trainable_parameters", "records", "tokens_read", "tokens_learned",
            "longest_record")}  # fmt: skip
        result |= {"adapter_sha256": digest, "final_loss": report["losses"][-1]}
        result["worker_peak_mib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
        result["resumed_from_step"] = report["resumed_from_step"]
        # The batch order follows from the seed, so the step alone places the sampler.
        result["checkpoint"] = {"path": final, "step": saved["step"], "sha256": saved["sha256"],
                                "sampler": {"seed": config.seed, "position": saved["step"]}}  # fmt: skip

        def commit(tx: Tx) -> None:
            save_bundle(tx, tenant, bundle)
            # Held records were learned on the earlier trajectory, so attribution must look there.
            register_lineage(tx, tenant, digest, row["dataset_revision"],
                             origin["checkpoints"] if origin else marks)  # fmt: skip
            register_artifact(tx, tenant, self._artifacts, final, digest, row["dataset_revision"])
            candidate = patches.create_candidate(tx, tenant, bundle, stable, "model")
            tx.execute(
                "UPDATE train_runs SET bundle_digest = %s WHERE tenant_id = %s "
                "AND train_run_id = %s", (bundle.digest, tenant, train_run_id),
            )  # fmt: skip
            # Known only here, and stored with the job by the same transaction.
            result["candidate_id"] = candidate

        return result, commit

    def evaluate(self, job: Lease, alive: Alive) -> dict[str, Any]:
        """Runs outside ``handlers`` because it needs the evaluator role end to end."""
        return evaluate_candidate(
            self._evaluator_db, job.tenant_id, job.payload["evaluation_id"], self._assistant,
            self._policy.gate, alive,
        )  # fmt: skip


def register_lineage(
    tx: Tx, tenant: str, adapter_sha256: str, dataset_revision: str, marks: list[dict[str, Any]]
) -> None:
    """Link an adapter to the exact dataset and checkpoints that produced it."""
    tx.execute(
        "INSERT INTO train_lineage VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
        (tenant, adapter_sha256, dataset_revision, Jsonb(marks)),
    )


# What decides how an adapter computes. Another version can give other numbers from the same file.
LIBRARIES = ("torch", "transformers", "peft", "safetensors")


def register_artifact(
    tx: Tx, tenant: str, artifacts: Path, path: str, sha256: str, dataset_revision: str
) -> None:
    """Describe a stored adapter. It can repeat training text, so it is handled like the data."""
    licence = one(
        tx, "SELECT licence FROM datasets WHERE tenant_id = %s AND revision = %s",
        tenant, dataset_revision,
    )  # fmt: skip
    tx.execute(
        "INSERT INTO artifacts (tenant_id, sha256, path, media_type, bytes, licence, sensitivity, "
        "runtime, dataset_revision) VALUES (%s, %s, %s, 'application/vnd.safetensors', %s, %s, "
        "'INTERNAL', %s, %s) ON CONFLICT DO NOTHING",
        (
            tenant, sha256, path, (artifacts / path / "adapter.safetensors").stat().st_size,
            (licence and licence["licence"]) or "unknown",
            Jsonb({name: version(name) for name in LIBRARIES}), dataset_revision,
        ),
    )  # fmt: skip


def plan_attribution(
    tx: Tx, who: Principal, diagnosis_id: str, retrieval_budget: int, top_k: int,
    pooled_with: Sequence[str] = (), algorithm: Algorithm = "dot",
    checkpoints: Checkpoints = "informative",
) -> dict[str, Any]:  # fmt: skip
    wanted = list(dict.fromkeys([diagnosis_id, *pooled_with]))
    found = tx.execute(
        "SELECT d.diagnosis_id, d.incident_id, d.baseline_digest, "
        "d.reproduction->>'verdict' AS verdict, t.dataset_revision FROM diagnoses d "
        "JOIN bundles b ON b.tenant_id = d.tenant_id AND b.digest = d.baseline_digest "
        "LEFT JOIN train_lineage t ON t.tenant_id = b.tenant_id "
        "AND t.adapter_sha256 = b.content->>'adapter_sha256' "
        "WHERE d.tenant_id = %s AND d.diagnosis_id = ANY(%s)",
        (who.tenant_id, wanted),
    ).fetchall()
    if len(found) != len(wanted):
        raise NotFound("DIAGNOSIS_NOT_FOUND")
    if any(row["verdict"] != "LEARNED" for row in found):
        raise Conflict("NOT_A_LEARNED_FAILURE")
    if any(row["dataset_revision"] is None for row in found):
        raise Conflict("LINEAGE_UNKNOWN")
    if len({row["baseline_digest"] for row in found}) > 1:
        raise Conflict("DIFFERENT_BUNDLES", "pooled failures must come from one bundle")
    if len({row["incident_id"] for row in found}) != len(found):
        raise Conflict("DUPLICATE_INCIDENT", "choose one diagnosis per incident")
    patches.mark_reviewed(tx, who.tenant_id, [row["incident_id"] for row in found])
    attribution_id = new_id("att")
    job_id = enqueue(tx, who.tenant_id, "attribution", {"attribution_id": attribution_id})
    config = {"retrieval_budget": retrieval_budget, "top_k": top_k,
              "algorithm": algorithm, "checkpoints": checkpoints}  # fmt: skip
    tx.execute(
        "INSERT INTO attributions VALUES (%s, %s, %s, %s, %s, %s)",
        (who.tenant_id, attribution_id, diagnosis_id, job_id, found[0]["dataset_revision"],
         Jsonb(config)),
    )  # fmt: skip
    with tx.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO attribution_members VALUES (%s, %s, %s)",
            [(who.tenant_id, attribution_id, member) for member in wanted],
        )
    return {"attribution_id": attribution_id, "job_id": job_id}


def plan_training(
    tx: Tx, who: Principal, patch_id: str, config: dict[str, Any], seed: int,
    method: Literal["retrain", "continue"] = "retrain",
) -> dict[str, Any]:  # fmt: skip
    """Only an approved dataset patch can start training; approval is consumed by applying it.

    ``retrain`` learns the whole revision from the base model. ``continue`` starts from the deployed
    adapter, learns only the changed records and holds its behaviour on the others.
    """
    applied = patches.apply(tx, who, patch_id)
    if applied["status"] != "APPLIED":
        return applied
    patch = one(
        tx, "SELECT kind FROM patches WHERE tenant_id = %s AND patch_id = %s",
        who.tenant_id, patch_id,
    )  # fmt: skip
    assert patch is not None
    if patch["kind"] != "dataset":
        raise Conflict("NOT_A_DATASET_PATCH")
    if method == "continue":
        config = _continuation(tx, who.tenant_id, applied["result"])
    train_run_id = new_id("trn")
    job_id = enqueue(tx, who.tenant_id, "training", {"train_run_id": train_run_id})
    tx.execute(
        "INSERT INTO train_runs (tenant_id, train_run_id, patch_id, job_id, dataset_revision, "
        "config) VALUES (%s, %s, %s, %s, %s, %s)",
        (who.tenant_id, train_run_id, patch_id, job_id, applied["result"],
         Jsonb({**config, "seed": seed})),
    )  # fmt: skip
    return {"train_run_id": train_run_id, "job_id": job_id, "dataset": applied["result"]}


def _continuation(tx: Tx, tenant: str, revision: str) -> dict[str, Any]:
    """Pin everything a continued run depends on, so a second attempt sees the same inputs."""
    from antibody.ml.training import CONTINUE

    deployed = one(
        tx,
        "SELECT b.digest, t.dataset_revision, t.checkpoints FROM deployments d "
        "JOIN bundles b ON b.tenant_id = d.tenant_id AND b.digest = d.stable_digest "
        "JOIN train_lineage t ON t.tenant_id = b.tenant_id "
        "AND t.adapter_sha256 = b.content->>'adapter_sha256' WHERE d.tenant_id = %s",
        tenant,
    )
    if deployed is None:
        raise Conflict("LINEAGE_UNKNOWN")
    before = patches.members(tx, tenant, deployed["dataset_revision"])
    after = patches.members(tx, tenant, revision)
    unchanged = [i for i, row in after.items() if before.get(i) == row]
    if len(unchanged) == len(after):
        raise Conflict("NOTHING_TO_LEARN", "the patch only excludes records; retrain instead")
    # Older rankings stored only the records they showed, which are the suspects.
    scored = tx.execute(
        "SELECT c.example_id FROM attribution_candidates c "
        "JOIN attributions a USING (tenant_id, attribution_id) JOIN jobs j USING (tenant_id, job_id) "
        "WHERE c.tenant_id = %(tenant)s AND a.dataset_revision = %(revision)s "
        "AND c.example_id = ANY(%(unchanged)s) AND (j.result->>'pool')::int = "
        "(SELECT count(*) FROM attribution_candidates n WHERE n.tenant_id = c.tenant_id "
        "AND n.attribution_id = c.attribution_id) "
        "GROUP BY c.example_id ORDER BY max(c.suspected_harm), c.example_id",
        {"tenant": tenant, "revision": deployed["dataset_revision"], "unchanged": unchanged},
    ).fetchall()
    # The less suspected half: holding the rest would protect labels nobody has corrected yet.
    held = [r["example_id"] for r in scored[: len(scored) // 2]]
    if not held:
        raise Conflict("RANKING_REQUIRED", "rank the training records first, or retrain instead")
    return asdict(CONTINUE) | {
        "continue_from": {
            "bundle": deployed["digest"], "dataset_revision": deployed["dataset_revision"],
            "checkpoints": deployed["checkpoints"],
            "held": held,
        }
    }  # fmt: skip


def plan_evaluation(tx: Tx, who: Principal, candidate_id: str, version: str) -> dict[str, Any]:
    set_candidate_status(tx, who.tenant_id, candidate_id, "EVALUATING")
    evaluation_id = new_id("evl")
    job_id = enqueue(tx, who.tenant_id, "evaluation", {"evaluation_id": evaluation_id})
    tx.execute(
        "INSERT INTO evaluations (tenant_id, evaluation_id, candidate_id, job_id, suite, "
        "policy_version) VALUES (%s, %s, %s, %s, 'lockbox+retention+regression', %s)",
        (who.tenant_id, evaluation_id, candidate_id, job_id, version),
    )
    tx.execute(
        "UPDATE candidates SET evaluation_id = %s WHERE tenant_id = %s AND candidate_id = %s",
        (evaluation_id, who.tenant_id, candidate_id),
    )
    return {"evaluation_id": evaluation_id, "job_id": job_id}
