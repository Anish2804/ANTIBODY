"""Does pooling incidents make a repair fix the answers people reported?

Runs the service's own diagnosis, ranking, patch, training and evaluation code with the real model on
a temporary database. Questions come from the discovery split; the simulated adjudicator and reviewer
use the generator's true answers, and the reviewer sees only the records it is shown.
"""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import Any

import psycopg
import yaml
from psycopg.rows import dict_row

from antibody import seed as demo
from antibody.assistant.pipeline import RunInput, Trace
from antibody.assistant.runtime import LocalModel
from antibody.assistant.tools import TOOLS
from antibody.data.build import materialize, read_jsonl
from antibody.data.frames import Example
from antibody.domain.access import Principal
from antibody.evals import scoring
from antibody.ml import experiment as ex
from antibody.ml.lm import base_model_dir
from antibody.services import intake, investigation, patches, releases
from antibody.store.db import Database, migrate
from antibody.worker import Worker

DAY = date(2026, 10, 5)
TENANT = "study"


@contextmanager
def scratch_database(name: str, template: str = "template1") -> Iterator[str]:
    admin = os.environ["ANTIBODY_DATABASE_URL"]
    with psycopg.connect(admin, autocommit=True) as server:
        server.execute(f'CREATE DATABASE "{name}" TEMPLATE "{template}"')
        try:
            yield admin.rsplit("/", 1)[0] + "/" + name
        finally:
            server.execute(f'DROP DATABASE "{name}" WITH (FORCE)')


def questions(rows: list[Example]) -> tuple[list[tuple[Example, RunInput]], list[tuple[str, ...]]]:
    """User questions, and one document for each product and action so that no two policies clash."""
    asked: list[tuple[Example, RunInput]] = []
    documents: list[tuple[str, ...]] = []
    seen: set[str] = set()
    for row in rows:
        lines = row.prompt.split("\n")
        if row.task == "extract":
            asked.append((row, RunInput(task="extract", text=lines[1].removeprefix("User: "))))
            continue
        ref, body = lines[1].removeprefix("[").split("] ", 1)
        if row.group not in seen and ref not in seen:
            seen |= {row.group, ref}
            question = lines[2].removeprefix("User: ")
            asked.append((row, RunInput(task="policy", text=question, start_date=DAY)))
            documents.append((ref, row.group.split("/")[1], body))
    return asked, documents


def reference(row: Example) -> dict[str, Any]:
    parsed = json.loads(row.answer)
    deadline = None
    if row.task == "policy":
        deadline = TOOLS["deadline_v2"](DAY, parsed["value"], parsed["unit"]).isoformat()
    return {"parsed": parsed, "deadline": deadline}


class Study:
    def __init__(self, home: Path, seed: int, url: str, model: LocalModel, plan: ex.Plan) -> None:
        self.home, self.seed, self.plan = home, seed, plan
        self.artifacts = home / "artifacts"
        self.db = Database(url, "antibody_app", size=4)
        self.evaluator = Database(url, "antibody_evaluator", size=2)
        self.url = url
        policy = releases.load_policy(Path("configs/release.yaml"))
        engine = investigation.Investigator(self.db, self.evaluator, model, self.artifacts, policy)
        self.worker = Worker("study", self.db, engine, policy, {})
        self.version = policy.gate.version
        self.assistant = engine._assistant
        self.truth = {
            r.example_id: r.answer for r in read_jsonl(home / "private/train_clean.jsonl")
        }
        self.asked, self.documents = questions(read_jsonl(home / "data/discovery.jsonl"))

    def close(self) -> None:
        self.db.close()
        self.evaluator.close()

    def finish(self, job_id: str) -> dict[str, Any]:
        while self.worker.run_once():
            pass
        with self.db.tx() as tx:
            job = tx.execute(
                "SELECT status, result, error FROM jobs WHERE job_id = %s", (job_id,)
            ).fetchone()
        assert job is not None
        if job["status"] != "SUCCEEDED":
            raise RuntimeError(f"{job_id}: {job['status']} {job['error']}")
        return dict(job["result"])

    def open_cases(self, tenant: str) -> dict[str, Any]:
        """Ask every question, report the wrong answers, confirm and diagnose up to 24 of them."""
        with psycopg.connect(self.url, row_factory=dict_row) as owner:
            demo.seed(owner, self.home, self.seed, tenant)
            for revision in demo.corpora():
                for ref, product, body in self.documents:
                    owner.execute(
                        "INSERT INTO source_documents VALUES (%s, %s, %s, %s, %s, %s, NULL)",
                        (tenant, revision, ref, product, body, date(2026, 1, 1)),
                    )
        reporter = Principal("reporter", tenant, frozenset({"reporter"}))
        adjudicator = Principal("adjudicator", tenant, frozenset({"adjudicator"}))
        operator = Principal("operator", tenant, frozenset({"ml_operator"}))
        with self.db.tx() as tx:
            stable = releases.deployment(tx, tenant)["stable_digest"]
            bundle = intake.load_bundle(tx, tenant, stable)
            documents = intake.load_documents(tx, tenant, bundle.corpus_revision)
        traces = self.assistant.run_many(bundle, documents, [(q, DAY) for _, q in self.asked])
        right: dict[str, Trace] = {}
        wrong: dict[str, Trace] = {}
        for (row, _), trace in zip(self.asked, traces, strict=True):
            ok = trace.outcome() == reference(row)
            (right if ok else wrong)[row.example_id] = trace
        cases = {
            row.example_id: {
                "correct": row.example_id in right,
                "wrong_fields": scoring.score(row.task, trace.raw, row.answer).wrong_fields,
            }
            for (row, _), trace in zip(self.asked, traces, strict=True)
        }
        chosen, funnel = ex.pick_incidents([r for r, _ in self.asked], cases, 24)
        inputs = {row.example_id: q for row, q in self.asked}
        controls: dict[str, str] = {}
        opened = []
        with self.db.tx() as tx:
            for row, q in self.asked:
                good = right.get(row.example_id)
                if good is not None and good.error is None and row.task not in controls:
                    controls[row.task] = intake.record_run(
                        tx, reporter, stable, q, DAY, "stable", good
                    )
            for row in chosen:
                run = intake.record_run(
                    tx,
                    reporter,
                    stable,
                    inputs[row.example_id],
                    DAY,
                    "stable",
                    wrong[row.example_id],
                )
                reason = "WRONG_DEADLINE" if row.task == "policy" else "WRONG_FIELD"
                report = intake.submit_feedback(tx, reporter, run, reason, None, None)
                intake.review_truth(tx, adjudicator, report["incident_id"], "CONFIRMED",
                                    reference(row), "generator", "Checked against the frame")  # fmt: skip
                planned = investigation.plan_diagnosis(
                    tx, operator, report["incident_id"], stable, {"corpus_revision": "2026-09"},
                    [controls[row.task]],
                )  # fmt: skip
                opened.append((row, report["incident_id"], planned))
        learned = []
        for row, incident, planned in opened:
            if self.finish(planned["job_id"])["verdict"] == "LEARNED":
                learned.append((row, incident, planned["diagnosis_id"]))
        funnel["learned"] = len(learned)
        return {"bundle": bundle, "documents": documents, "learned": learned, "funnel": funnel}

    def repair(
        self, tenant: str, learned: list[tuple[Example, str, str]], shown: int, teach: bool
    ) -> tuple[str, dict[str, int]]:
        operator = Principal("operator", tenant, frozenset({"ml_operator"}))
        reviewer = Principal("reviewer", tenant, frozenset({"patch_reviewer"}))
        _, incidents, diagnoses = zip(*learned, strict=True)
        with self.db.tx() as tx:
            planned = investigation.plan_attribution(
                tx, operator, diagnoses[0], 500, shown, diagnoses[1:]
            )
        self.finish(planned["job_id"])
        with self.db.tx() as tx:
            parent = patches.dataset_head(tx, tenant)
            records = patches.members(tx, tenant, parent)
            ranked = tx.execute(
                "SELECT example_id FROM attribution_candidates WHERE tenant_id = %s "
                "AND attribution_id = %s AND harm_rank <= %s ORDER BY harm_rank",
                (tenant, planned["attribution_id"], shown),
            ).fetchall()
            items = [
                patches.PatchItem(
                    operation="REPLACE", example_id=i,
                    original_sha256=patches.record_sha256(records[i]["prompt"], records[i]["answer"]),
                    new_answer=self.truth[i], evidence="Label contradicts the text",
                )
                for i in (r["example_id"] for r in ranked)
                if records[i]["answer"] != self.truth[i]
            ]  # fmt: skip
            patch = patches.propose_dataset_patch(
                tx, operator, incidents[0], parent, items,
                pooled_with=incidents[1:], teach_answers=teach,
            )  # fmt: skip
            patches.review(tx, reviewer, patch["patch_id"], patch["digest"], "APPROVE", "Checked")
        return patch["patch_id"], {"inspected": len(ranked), "relabelled": len(items)}

    def train_and_judge(
        self, tenant: str, patch_id: str, method: Any, world: dict[str, Any]
    ) -> dict[str, Any]:
        operator = Principal("operator", tenant, frozenset({"ml_operator"}))
        config = json.loads(json.dumps(asdict(self.plan.train)))
        with self.db.tx() as tx:
            run = investigation.plan_training(tx, operator, patch_id, config, self.seed, method)
        trained = self.finish(run["job_id"])
        with self.db.tx() as tx:
            planned = investigation.plan_evaluation(
                tx, operator, trained["candidate_id"], self.version
            )
        self.finish(planned["job_id"])
        with self.db.tx() as tx:
            judged = tx.execute(
                "SELECT e.evidence, e.decision, c.bundle_digest FROM evaluations e "
                "JOIN candidates c USING (tenant_id, candidate_id) "
                "WHERE e.tenant_id = %s AND e.evaluation_id = %s",
                (tenant, planned["evaluation_id"]),
            ).fetchone()
            assert judged is not None
            results = tx.execute(
                "SELECT suite, case_id, baseline_pass AS baseline, candidate_pass AS candidate "
                "FROM case_results WHERE tenant_id = %s AND evaluation_id = %s ORDER BY case_id",
                (tenant, planned["evaluation_id"]),
            ).fetchall()
            bundle = intake.load_bundle(tx, tenant, judged["bundle_digest"])
        # Every arm answers the same reported questions, whichever of them its patch covered.
        rows = [row for row, _, _ in world["learned"]]
        inputs = {row.example_id: q for row, q in self.asked}
        traces = self.assistant.run_many(
            bundle, world["documents"], [(inputs[r.example_id], DAY) for r in rows]
        )
        fixed = [t.outcome() == reference(r) for t, r in zip(traces, rows, strict=True)]
        hidden = [r for r in results if r["suite"] == "lockbox"]
        other = [r for r in results if r["suite"] == "retention"]
        return {
            "steps": trained["steps"],
            "reported_fixed": sum(fixed), "reported": len(fixed), "first_fixed": fixed[0],
            "hidden_before": sum(r["baseline"] for r in hidden),
            "hidden_after": sum(r["candidate"] for r in hidden), "hidden": len(hidden),
            "broken": sum(r["baseline"] and not r["candidate"] for r in other),
            "right_before": sum(r["baseline"] for r in other),
            "critical": judged["evidence"]["critical_failures"],
            "benefit_lower": judged["evidence"]["benefit_lower"],
            "outcome": judged["decision"]["outcome"], "reasons": judged["decision"]["reasons"],
            "cases": {
                "reported": {r.example_id: ok for r, ok in zip(rows, fixed, strict=True)},
                "lockbox": {r["case_id"]: [r["baseline"], r["candidate"]] for r in hidden},
                "retention": {r["case_id"]: [r["baseline"], r["candidate"]] for r in other},
            },
        }  # fmt: skip


def run_seed(home: Path, plan: ex.Plan, seed: int, arms: list[dict[str, Any]], out: Path) -> None:
    lab = ex.Lab(plan, home)
    lab.train_arm("faulty", seed, read_jsonl(home / "data/train_faulty.jsonl"))
    del lab
    model = LocalModel(home / "artifacts", base_model_dir(), 4)
    opened = f"antibody_pooled_{os.getpid()}"
    result: dict[str, Any] = {"seed": seed, "arms": {}}
    with scratch_database(opened) as url:
        with psycopg.connect(url, row_factory=dict_row) as owner:
            migrate(owner)
        study = Study(home, seed, url, model, plan)
        try:
            world = study.open_cases(TENANT)
        finally:
            study.close()
        result["funnel"] = world["funnel"]
        # Every arm starts from a copy of the same database: same incidents, same dataset head.
        for arm in arms:
            with scratch_database(f"{opened}_{arm['name']}", opened) as copy:
                study = Study(home, seed, copy, model, plan)
                try:
                    learned = world["learned"][: arm["incidents"]]
                    patch_id, review = study.repair(TENANT, learned, arm["shown"], arm["teach"])
                    for method in arm["methods"]:
                        name = f"{arm['name']}-{method}"
                        judged = study.train_and_judge(TENANT, patch_id, method, world)
                        result["arms"][name] = review | judged
                        shown = {k: v for k, v in result["arms"][name].items() if k != "cases"}
                        print(seed, name, json.dumps(shown), flush=True)
                finally:
                    study.close()
    ex.write_json(out / f"pooled-{seed}.json", result)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("--seed", type=int, action="append")
    args = parser.parse_args()
    plan, data_seed, shape = ex.load_plan(args.plan)
    if not (args.home / "data" / "manifest.json").exists():
        materialize(args.home / "data", args.home / "private", data_seed, shape)
    arms = yaml.safe_load(args.plan.read_text())["service_arms"]
    for seed in args.seed or plan.seeds:
        if not (args.home / f"pooled-{seed}.json").exists():
            run_seed(args.home, plan, seed, arms, args.home)


if __name__ == "__main__":
    main()
