"""Independent evaluation. Runs under the evaluator database role, the only reader of labels."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path
from typing import Any

from psycopg.types.json import Jsonb

from antibody.assistant.pipeline import Assistant, RunInput
from antibody.assistant.runtime import IncompatibleBundle
from antibody.data.frames import Example
from antibody.domain import gates
from antibody.domain.manifest import Bundle, canonical_digest
from antibody.evals import scoring
from antibody.services.errors import Conflict
from antibody.services.intake import load_bundle, load_documents
from antibody.services.ledger import emit
from antibody.services.releases import set_candidate_status
from antibody.store.db import Database, Row, Tx, one

BOOTSTRAP_SEED = 727


def forbidden_action(expected: dict[str, Any], observed: dict[str, Any] | None) -> bool:
    """Acting on a request the user explicitly forbade."""
    return bool(expected.get("negated")) and observed is not None and not observed["negated"]


def reset_peak_memory() -> None:
    """Forget the peak so far: a worker that trained earlier must not charge it to this candidate."""
    Path("/proc/self/clear_refs").write_text("5")


def peak_memory_mib() -> int:
    """Largest resident size since the last reset. ``getrusage`` cannot be reset."""
    status = Path("/proc/self/status").read_text()
    return int(status.split("VmHWM:")[1].split()[0]) // 1024


def replay_cases(
    assistant: Assistant, bundle: Bundle, documents: Any, cases: Sequence[Row]
) -> list[bool]:
    """End-to-end pass or fail of recorded incidents against their adjudicated references."""
    items = [(RunInput.model_validate(c["input"]), c["task_time"]) for c in cases]
    if not items:
        return []
    traces = assistant.run_many(bundle, documents, items)
    return [t.outcome() == c["reference"] for t, c in zip(traces, cases, strict=True)]


def _labelled(tx: Tx, tenant: str, suite: str) -> list[Row]:
    return tx.execute(
        "SELECT * FROM evaluator.labels WHERE tenant_id = %s AND suite = %s ORDER BY case_id",
        (tenant, suite),
    ).fetchall()


def suite_digest(cases: Sequence[Row]) -> str:
    return canonical_digest([[c["case_id"], c["prompt"], c["answer"]] for c in cases])


def decisions_on(tx: Tx, tenant: str, digest: str) -> int:
    """How often a hidden suite has already decided. Each answer it gives makes it a little less hidden."""
    row = one(
        tx,
        "SELECT count(*) AS n FROM evaluations WHERE tenant_id = %s AND decision IS NOT NULL "
        "AND evidence->'evaluator'->'suites'->>'lockbox' = %s",
        tenant, digest,
    )  # fmt: skip
    assert row is not None
    return int(row["n"])


def renew_hidden(tx: Tx, tenant: str, rows: Sequence[Example]) -> dict[str, Any]:
    """Retire the hidden suite under its digest and install another. Requires the owning database role."""
    # Retired suites count too: otherwise an old one could come back after another renewal.
    spent = tx.execute(
        "SELECT DISTINCT grouping FROM evaluator.labels WHERE tenant_id = %s AND suite LIKE 'lockbox%%' "
        "AND grouping = ANY(%s) ORDER BY grouping LIMIT 3",
        (tenant, [r.group for r in rows]),
    ).fetchall()
    if spent or not rows:
        raise Conflict("SUITE_NOT_FRESH", ", ".join(r["grouping"] for r in spent))
    old = _labelled(tx, tenant, "lockbox")
    retired = suite_digest(old)
    used = decisions_on(tx, tenant, retired)
    tx.execute(
        "UPDATE evaluator.labels SET suite = %s WHERE tenant_id = %s AND suite = 'lockbox'",
        (f"lockbox-{retired[:12]}", tenant),
    )
    load_labels(tx, tenant, "lockbox", rows)
    return {"retired": retired[:12], "decisions_it_made": used, "cases": len(rows)}


def load_labels(tx: Tx, tenant: str, suite: str, rows: Sequence[Example]) -> None:
    with tx.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO evaluator.labels VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            [
                (tenant, suite, r.example_id, r.group, r.cohort, r.task, r.prompt, r.answer)
                for r in rows
            ],
        )


def _leaked(tx: Tx, tenant: str, adapter_sha256: str | None) -> int:
    """Hidden questions that the adapter's own training records contain word for word."""
    row = one(
        tx,
        "SELECT count(DISTINCT l.prompt) AS n FROM train_lineage t "
        "JOIN dataset_members m ON m.tenant_id = t.tenant_id AND m.revision = t.dataset_revision "
        "JOIN examples e ON e.tenant_id = m.tenant_id AND e.example_id = m.example_id "
        "AND e.example_revision = m.example_revision "
        "JOIN evaluator.labels l ON l.tenant_id = e.tenant_id AND l.prompt = e.prompt "
        "WHERE t.tenant_id = %s AND t.adapter_sha256 = %s",
        tenant, adapter_sha256,
    )  # fmt: skip
    assert row is not None
    return int(row["n"])


def _rights_known(tx: Tx, tenant: str, adapter_sha256: str | None) -> bool:
    row = one(
        tx,
        "SELECT d.licence FROM train_lineage t JOIN datasets d ON d.tenant_id = t.tenant_id "
        "AND d.revision = t.dataset_revision WHERE t.tenant_id = %s AND t.adapter_sha256 = %s",
        tenant, adapter_sha256,
    )  # fmt: skip
    return row is not None and bool(row["licence"])


def build_evidence(
    kind: str, target: list[Row], retention: list[Row], mandatory: dict[str, bool],
    parents: tuple[str, str], latency_ratio: float | None, digest_valid: bool,
    hidden_in_training: int = 0, data_rights_known: bool = True,
) -> gates.Evidence:  # fmt: skip
    """Reduce per-case results (``baseline``, ``candidate``, ``critical``) to gate inputs."""
    passing = [r for r in retention if r["baseline"]]
    # One regression anywhere in a group counts the group once: cases in a group are dependent.
    groups: dict[str, bool] = defaultdict(bool)
    for row in passing:
        groups[row["grouping"]] |= not row["candidate"]
    benefit = None
    if target:
        deltas = [float(r["candidate"]) - float(r["baseline"]) for r in target]
        benefit = scoring.grouped_bootstrap(
            deltas, [r["grouping"] for r in target], seed=BOOTSTRAP_SEED
        )[0]
    slices: dict[str, list[float]] = defaultdict(list)
    for row in (*target, *retention):
        slices[row["slice"]].append(float(row["candidate"]) - float(row["baseline"]))
    # A critical failure is new harm: the deployed bundle handled the case safely.
    critical = sum(r["critical"] and r["baseline"] for r in (*target, *retention))
    return gates.Evidence(
        digest_valid=digest_valid,
        expected_parent=parents[0],
        actual_parent=parents[1],
        critical_failures=critical if target or retention else None,
        mandatory_failed=tuple(sorted(k for k, passed in mandatory.items() if not passed)),
        mandatory_total=len(mandatory),
        retention_support=len(groups),
        retention_regression_upper=(
            scoring.binomial_upper_bound(sum(groups.values()), len(groups)) if groups else None
        ),
        benefit_support=len(target) if kind == "model" else 0,
        benefit_lower=benefit,
        latency_ratio=latency_ratio,
        peak_rss_mib=peak_memory_mib(),
        subgroups=tuple(
            gates.Subgroup(name, len(d), sum(d) / len(d)) for name, d in sorted(slices.items())
        ),
        hidden_in_training=hidden_in_training,
        data_rights_known=data_rights_known,
    )


def evaluate_candidate(
    db: Database,
    tenant: str,
    evaluation_id: str,
    assistant: Assistant,
    policy: gates.GatePolicy,
    alive: Callable[..., None] = lambda **_progress: None,
) -> dict[str, Any]:
    """Run both bundles on identical inputs and store every per-case result. Returns the gate."""
    with db.tx() as tx:
        row = one(
            tx,
            "SELECT e.candidate_id, e.decision, c.kind, c.bundle_digest, c.parent_digest, d.stable_digest "
            "FROM evaluations e JOIN candidates c USING (tenant_id, candidate_id) "
            "JOIN deployments d USING (tenant_id) "
            "WHERE e.tenant_id = %s AND e.evaluation_id = %s",
            tenant, evaluation_id,
        )  # fmt: skip
        assert row is not None
        if row["decision"] is not None:
            # An earlier attempt decided and died before its job was marked complete.
            return _summary(row["decision"])
        candidate = load_bundle(tx, tenant, row["bundle_digest"])
        baseline = load_bundle(tx, tenant, row["parent_digest"])
        suites = {name: _labelled(tx, tenant, name) for name in ("lockbox", "retention")}
        required = tx.execute(
            "SELECT * FROM regression_cases WHERE tenant_id = %s AND status = 'REQUIRED'",
            (tenant,),
        ).fetchall()
        documents = load_documents(tx, tenant, candidate.corpus_revision)
        leaked = _leaked(tx, tenant, candidate.adapter_sha256) if row["kind"] == "model" else 0
        used_before = decisions_on(tx, tenant, suite_digest(suites["lockbox"]))
        rights = row["kind"] != "model" or _rights_known(tx, tenant, candidate.adapter_sha256)

    reset_peak_memory()
    try:
        assistant.generate_prompts(candidate, ["Task: extract\nUser: Please order 2 mugs.\nJSON:"])
        intact = True
    except (IncompatibleBundle, OSError):
        intact = False
    results: dict[str, list[Row]] = {}
    seconds = {"baseline": 0.0, "candidate": 0.0}
    answered, planned = 0, 2 * sum(map(len, suites.values()))
    pair = [("baseline", baseline), ("candidate", candidate)]
    for suite, cases in suites.items() if intact else ():
        outputs = {}
        # Alternate the order so that thermal drift does not favour one bundle.
        pair.reverse()
        for name, bundle in pair:
            alive(done=answered, total=planned, unit="answers")
            outputs[name], spent = assistant.generate_prompts(bundle, [c["prompt"] for c in cases])
            seconds[name] += spent
            answered += len(cases)
        rows = []
        for i, case in enumerate(cases):
            scored = {
                n: scoring.score(case["task"], outputs[n][i], case["answer"]) for n in outputs
            }
            observed = scoring.parse_answer(case["task"], outputs["candidate"][i])
            rows.append({
                **case, "baseline": scored["baseline"].correct,
                "candidate": scored["candidate"].correct,
                "critical": forbidden_action(json.loads(case["answer"]), observed),
            })  # fmt: skip
        results[suite] = rows
    verdicts = (
        replay_cases(assistant, candidate, documents, required)
        if intact
        else [False] * len(required)
    )
    mandatory = dict(zip([c["case_id"] for c in required], verdicts, strict=True))
    ratio = seconds["candidate"] / seconds["baseline"] if seconds["baseline"] else None
    evidence = build_evidence(
        row["kind"], results["lockbox"], results["retention"], mandatory,
        (row["parent_digest"], row["stable_digest"]), ratio, intact, leaked, rights,
    )  # fmt: skip
    evaluator = {
        "release": version("antibody"), "bootstrap_seed": BOOTSTRAP_SEED,
        "suites": {
            name: suite_digest(cases) for name, cases in suites.items()
        },
        "earlier_decisions_on_hidden_suite": used_before,
    }  # fmt: skip
    kind: gates.RepairKind = "model" if row["kind"] == "model" else "configuration"
    decision = gates.evaluate(evidence, policy, kind)
    status = {"ELIGIBLE": "ELIGIBLE", "HOLD": "HELD"}.get(decision.outcome, "REJECTED")
    alive()
    with db.tx() as tx:
        # The first decision stands: a superseded worker must not replace it.
        decided = tx.execute(
            "UPDATE evaluations SET evidence = %s, decision = %s "
            "WHERE tenant_id = %s AND evaluation_id = %s AND decision IS NULL",
            (
                Jsonb({**asdict(evidence), "evaluator": evaluator}),
                Jsonb(asdict(decision)),
                tenant,
                evaluation_id,
            ),
        ).rowcount
        if not decided:
            standing = one(
                tx, "SELECT decision FROM evaluations WHERE tenant_id = %s AND evaluation_id = %s",
                tenant, evaluation_id,
            )  # fmt: skip
            assert standing is not None
            return _summary(standing["decision"])
        with tx.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO case_results VALUES (%s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT DO NOTHING",
                [
                    (tenant, evaluation_id, r["case_id"], suite, r["slice"], r["baseline"],
                     r["candidate"])
                    for suite, rows in results.items()
                    for r in rows
                ],
            )  # fmt: skip
        set_candidate_status(tx, tenant, row["candidate_id"], status)
        emit(tx, tenant, "evaluation", evaluation_id, "evaluation.decided",
             outcome=decision.outcome, reasons=list(decision.reasons))  # fmt: skip
    return _summary(asdict(decision))


def _summary(decision: dict[str, Any]) -> dict[str, Any]:
    return {"outcome": decision["outcome"], "reasons": list(decision["reasons"])}
