from __future__ import annotations

import itertools
from dataclasses import replace

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from antibody import profile
from antibody.domain import access, gates, lifecycle, rollout
from antibody.domain.conduct import (
    ConductPolicy,
    Decision,
    excess,
    heaviest_users,
    unusual_reporters,
    unusual_reviewers,
)
from antibody.domain.drift import DriftPolicy, compare
from antibody.domain.manifest import Bundle, canonical_digest
from antibody.evals import scoring
from antibody.services import evaluation

POLICY = gates.GatePolicy("t1", 0.01, 299, 0.02, 50, 1.25, 3000, 0.05, 20)
GOOD = gates.Evidence(
    True, "p", "p", 0, (), 5, 400, 0.0075, 200, 0.05, 1.0, 1500, (gates.Subgroup("hi", 40, 0.0),)
)
BUNDLE = Bundle(
    base_sha256="b", adapter_path=None, adapter_sha256=None, prompt="json_v1",
    corpus_revision="c", retriever="effective", parser="strict", tool="deadline_v1",
)  # fmt: skip


def test_fields_added_later_do_not_change_an_older_version() -> None:
    first = {
        k: v
        for k, v in BUNDLE.model_dump().items()
        if k not in ("precision", "decoding", "libraries")
    }
    assert BUNDLE.digest == canonical_digest(first)
    assert Bundle.model_validate(first) == BUNDLE
    assert BUNDLE.model_copy(update={"libraries": {"torch": "2.16"}}).digest != BUNDLE.digest


@pytest.mark.parametrize("kind", lifecycle.LIFECYCLES)
def test_every_transition_pair_is_decided_by_the_table(kind: str) -> None:
    table = lifecycle.LIFECYCLES[kind]
    for current, target in itertools.product(table, table):
        if target in table[current]:
            lifecycle.require(kind, current, target)
        else:
            with pytest.raises(lifecycle.TransitionError):
                lifecycle.require(kind, current, target)
    assert all(targets <= table.keys() for targets in table.values())


def test_release_stages_cannot_be_skipped() -> None:
    order = ["ELIGIBLE", "SHADOW", "CANARY_05", "CANARY_25", "ACTIVE_100"]
    for i, j in itertools.combinations(range(len(order)), 2):
        if j > i + 1:
            with pytest.raises(lifecycle.TransitionError):
                lifecycle.require("candidate", order[i], order[j])


@pytest.mark.parametrize(
    ("change", "outcome", "reason"),
    [
        ({"digest_valid": False}, "REJECT", "DIGEST_INVALID"),
        ({"hidden_in_training": 1}, "REJECT", "HIDDEN_CASE_IN_TRAINING"),
        ({"data_rights_known": False}, "HOLD", "DATA_RIGHTS_UNKNOWN"),
        ({"critical_failures": 1}, "REJECT", "CRITICAL_FAILURE"),
        ({"critical_failures": None}, "HOLD", "SAFETY_EVIDENCE_MISSING"),
        ({"mandatory_failed": ("c1",)}, "REJECT", "MANDATORY_CASE_FAILED"),
        ({"mandatory_total": 0}, "HOLD", "MANDATORY_SUITE_EMPTY"),
        ({"retention_regression_upper": None}, "HOLD", "RETENTION_EVIDENCE_MISSING"),
        ({"retention_support": 298}, "HOLD", "RETENTION_SAMPLE_INSUFFICIENT"),
        ({"retention_regression_upper": 0.011}, "REJECT", "RETENTION_REGRESSION"),
        ({"benefit_lower": None}, "HOLD", "BENEFIT_EVIDENCE_MISSING"),
        ({"benefit_support": 49}, "HOLD", "BENEFIT_SAMPLE_INSUFFICIENT"),
        ({"benefit_lower": 0.019}, "HOLD", "BENEFIT_BELOW_MINIMUM"),
        ({"subgroups": (gates.Subgroup("hi", 20, -0.06),)}, "REJECT", "SUBGROUP_HARM"),
        ({"latency_ratio": None}, "HOLD", "RESOURCE_EVIDENCE_MISSING"),
        ({"latency_ratio": 1.3}, "REJECT", "LATENCY_VIOLATION"),
        ({"peak_rss_mib": 3001}, "REJECT", "MEMORY_VIOLATION"),
        ({"actual_parent": "q"}, "STALE", "PARENT_CHANGED"),
    ],
)
def test_each_gate_rule_blocks(change: dict[str, object], outcome: str, reason: str) -> None:
    decision = gates.evaluate(replace(GOOD, **change), POLICY, "model")  # type: ignore[arg-type]
    assert decision.outcome == outcome
    assert reason in decision.reasons


def test_clean_evidence_is_eligible_and_configuration_path_skips_only_benefit() -> None:
    assert gates.evaluate(GOOD, POLICY, "model").eligible
    no_benefit = replace(GOOD, benefit_lower=None)
    assert gates.evaluate(no_benefit, POLICY, "configuration").eligible
    assert not gates.evaluate(
        replace(no_benefit, mandatory_failed=("c",)), POLICY, "configuration"
    ).eligible


@given(critical=st.integers(1, 9), support=st.integers(0, 999), lower=st.floats(-1, 1))
def test_no_other_evidence_can_buy_back_a_critical_failure(
    critical: int, support: int, lower: float
) -> None:
    evidence = replace(
        GOOD, critical_failures=critical, retention_support=support, benefit_lower=lower
    )
    assert gates.evaluate(evidence, POLICY, "model").outcome == "REJECT"


@given(st.text(max_size=20), st.floats(0, 1), st.floats(0, 1))
def test_raising_the_share_never_moves_a_subject_back(subject: str, a: float, b: float) -> None:
    low, high = sorted((a, b))
    assert not rollout.in_canary(subject, "s", low) or rollout.in_canary(subject, "s", high)


def test_cohort_share_is_close_to_target() -> None:
    hits = sum(rollout.in_canary(f"user-{i}", "s1", 0.25) for i in range(20_000))
    assert abs(hits / 20_000 - 0.25) < 0.015


def test_stage_verdicts() -> None:
    policy = rollout.StagePolicy(20, 0.02, 0.05, 1.5)
    healthy = rollout.StageWindow(20, 0, 0, 0, 100.0, 100.0)
    assert rollout.judge(healthy, policy)[0] == "ADVANCE"
    assert rollout.judge(replace(healthy, events=1, critical=1), policy)[0] == "HALT"
    assert rollout.judge(replace(healthy, events=19), policy)[0] == "HOLD"
    assert rollout.judge(replace(healthy, errors=1), policy) == ("HALT", "ERROR_RATE")
    assert rollout.judge(replace(healthy, invalid=2), policy) == ("HALT", "INVALID_OUTPUT_RATE")
    assert rollout.judge(replace(healthy, p95_ms=151.0), policy) == ("HALT", "LATENCY_REGRESSION")
    assert rollout.judge(replace(healthy, p95_ms=None), policy)[0] == "HOLD"


def test_a_stage_is_judged_at_fixed_points_and_halts_early_on_a_burst() -> None:
    policy = rollout.StagePolicy(20, 0.05, 0.05, 1.5)
    assert [rollout.last_look(n, policy) for n in (19, 20, 39, 40, 159, 160)] == [
        0,
        20,
        20,
        40,
        80,
        160,
    ]
    assert rollout.chance(0, 9, 0.05) == 1.0
    assert rollout.chance(2, 3, 0.5) == pytest.approx(0.5)
    healthy = rollout.StageWindow(20, 0, 0, 0, 100.0, 100.0)
    # Two errors in 22 answers cross the limit, but the review point saw one in 20.
    later = replace(healthy, events=22, errors=2)
    assert rollout.must_halt(later, replace(healthy, errors=1), policy) is None
    assert rollout.must_halt(later, replace(healthy, errors=2), policy) == "ERROR_RATE"
    assert rollout.must_halt(replace(healthy, events=5, errors=4), None, policy) == "ERROR_RATE"
    assert rollout.must_halt(replace(healthy, events=1, errors=1), None, policy) is None
    assert (
        rollout.must_halt(replace(healthy, events=1, critical=1), None, policy)
        == "CRITICAL_VIOLATION"
    )


def test_drift_compares_users_rather_than_requests() -> None:
    policy = DriftPolicy(24, 168, 30, 0.15, 0.01, 1000)
    steady = [(str(u), "en" if u % 5 else "hi") for u in range(150)]
    assert compare(steady, steady[:50], policy).verdict == "STABLE"
    moved = [(str(u), "en" if u % 2 else "hi") for u in range(60)]
    assert compare(steady, moved, policy).verdict == "SHIFTED"
    # One user sending 200 Hindi requests moves the request mix but not the population.
    flood = steady[:50] + [("0", "hi")] * 200
    loud = compare(steady, flood, policy)
    assert loud.distance is not None
    assert loud.distance > policy.min_distance
    assert loud.verdict == "STABLE"
    assert compare(steady, steady[:29], policy).verdict == "INSUFFICIENT"
    assert compare(steady, [], policy).verdict == "INSUFFICIENT"


def test_roles_are_separated() -> None:
    def principal(*roles: str) -> access.Principal:
        return access.Principal("p", "t", frozenset(roles))

    holders = {r for r, granted in access.PERMISSIONS.items() if "labels.read" in granted}
    assert holders == {"evaluator"}
    assert not principal("ml_operator").may("patch.review")
    assert not principal("patch_reviewer").may("patch.create")
    assert not principal("unknown-role").may("run.read")
    with pytest.raises(access.Forbidden):
        principal("auditor").require("release.advance")


def test_bundle_digest_tracks_content() -> None:
    changed = BUNDLE.model_copy(update={"parser": "lossy"})
    assert changed.digest != BUNDLE.digest
    assert BUNDLE.changed_fields(changed) == ("parser",)
    assert Bundle.model_validate_json(BUNDLE.model_dump_json()).digest == BUNDLE.digest


def test_worked_paired_example() -> None:
    """The specification's 72/8/15/5 example."""
    base = [True] * 80 + [False] * 20
    candidate = [True] * 72 + [False] * 8 + [True] * 15 + [False] * 5
    paired = scoring.Paired.count(base, candidate)
    assert (paired.fix_rate, paired.regression_rate, paired.net_gain) == (0.75, 0.1, 0.07)


@given(st.lists(st.tuples(st.booleans(), st.booleans()), max_size=60))
def test_paired_counts_conserve_cases(pairs: list[tuple[bool, bool]]) -> None:
    paired = scoring.Paired.count([b for b, _ in pairs], [c for _, c in pairs])
    assert paired.total == len(pairs)
    if not pairs:
        assert paired.fix_rate is None
        assert paired.net_gain is None


@pytest.mark.parametrize("n", [299, 598])
def test_zero_failure_bound_matches_closed_form(n: int) -> None:
    assert scoring.binomial_upper_bound(0, n) == pytest.approx(1 - 0.05 ** (1 / n), abs=1e-9)


def test_exact_bound_and_mcnemar_against_scipy() -> None:
    from scipy import stats

    for failures, total in ((1, 50), (7, 120), (40, 41)):
        expected = stats.beta.ppf(0.95, failures + 1, total - failures)
        assert scoring.binomial_upper_bound(failures, total) == pytest.approx(expected, abs=1e-7)
    expected = stats.binomtest(3, 15, 0.5).pvalue
    assert scoring.mcnemar_exact(12, 3) == pytest.approx(expected)


def test_strict_parser() -> None:
    good = '{"doc":"KB-1@1","value":7,"unit":"weeks","exception":"none"}'
    assert scoring.score("policy", good, good).correct
    for bad in (
        good.replace("7", "true"), good.replace("7", '"7"'), good[:-1], "[]", "[" * 100_000,
        good.replace('"doc"', '"document"'), good[:-1] + ',"extra":1}',
    ):  # fmt: skip
        assert not scoring.score("policy", bad, good).valid
    wrong = scoring.score("policy", good.replace("weeks", "hours"), good)
    assert wrong.valid
    assert wrong.wrong_fields == ("unit",)


def test_grouped_bootstrap_uses_groups_not_rows() -> None:
    deltas, groups = [1.0] * 50 + [0.0] * 50, ["a"] * 50 + ["b"] * 50
    low, high = scoring.grouped_bootstrap(deltas, groups, seed=1)
    assert (low, high) == (0.0, 1.0)
    low, high = scoring.grouped_bootstrap(deltas, [str(i) for i in range(100)], seed=1)
    assert 0.35 < low < 0.5 < high < 0.65


def test_ranking_metrics_count_retrieval_misses() -> None:
    result = scoring.ranking_metrics(["a", "x", "b"], {"a", "b", "missing", "gone"}, 3)
    assert result == {"precision": 2 / 3, "recall": 0.5, "reciprocal_rank": 1.0}
    with pytest.raises(ValueError, match="no relevant"):
        scoring.ranking_metrics(["a"], set(), 1)


def test_peak_memory_leaves_out_what_was_freed_before_the_reset() -> None:
    evaluation.reset_peak_memory()
    block = bytearray(b"x") * (200 << 20)
    with_block = evaluation.peak_memory_mib()
    del block
    evaluation.reset_peak_memory()
    assert evaluation.peak_memory_mib() < with_block - 150


def test_every_profile_is_valid_and_overrides_win(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("small", "laptop", "workstation"):
        assert set(profile.load(name).job_minutes.seconds()) == set(profile.JobMinutes.model_fields)
    monkeypatch.setenv("ANTIBODY_PROFILE", "small")
    monkeypatch.delenv("ANTIBODY_RUNS_PER_MINUTE", raising=False)
    monkeypatch.setenv("ANTIBODY_THREADS", "3")
    assert (profile.current().threads, profile.current().runs_per_minute) == (3, 10)
    with pytest.raises(SystemExit, match="unknown profile"):
        profile.load("huge")


CONDUCT = ConductPolicy(30, 10, 0.01, 20, 0.5, 500, 10)


def reviews(reviewer: str, approved: int, rejected: int, author: str = "a", seconds: float = 300,
            ) -> list[Decision]:  # fmt: skip
    return [Decision(reviewer, author, i < approved, seconds) for i in range(approved + rejected)]


def test_a_reviewer_is_compared_with_the_others() -> None:
    usual = reviews("r1", 12, 12) + reviews("r2", 12, 12, "b")
    assert unusual_reviewers(usual, CONDUCT) == []
    signs = {
        (f.person, f.sign) for f in unusual_reviewers(usual + reviews("r3", 30, 0, "c"), CONDUCT)
    }
    assert ("r3", "APPROVES_MORE") in signs
    signs = {(f.person, f.sign) for f in unusual_reviewers(usual + reviews("r3", 0, 30), CONDUCT)}
    assert ("r3", "REJECTS_MORE") in signs
    quick = unusual_reviewers(reviews("r1", 5, 5, seconds=4), CONDUCT)
    assert [(f.sign, f.p_value) for f in quick] == [("HURRIED", None)]
    assert unusual_reviewers(reviews("r1", 9, 0, seconds=4), CONDUCT) == []


def test_favouring_is_judged_on_the_same_authors_patches() -> None:
    usual = [d for r in ("r1", "r2") for a in ("x", "y") for d in reviews(r, 12, 12, a)]
    partial = reviews("r3", 24, 0, "x") + reviews("r3", 2, 22, "y")
    found = {(f.person, f.sign, f.author) for f in unusual_reviewers(usual + partial, CONDUCT)}
    assert ("r3", "FAVOURS_AUTHOR", "x") in found
    assert ("r3", "FAVOURS_AUTHOR", "y") not in found
    # Always being given the same author's patches is not favouring.
    assigned = reviews("r1", 20, 5, "x") + reviews("r2", 20, 5, "y") + reviews("r2", 2, 0, "x")
    assert unusual_reviewers(assigned, CONDUCT) == []


def test_alike_reviewers_rarely_raise_an_alarm() -> None:
    generator = np.random.default_rng(0)
    alarms = 0
    for _ in range(300):
        team = [
            Decision(f"r{r}", f"a{generator.integers(3)}", bool(generator.random() < 0.7), 300)
            for r in range(4)
            for _ in range(25)
        ]
        alarms += bool(unusual_reviewers(team, CONDUCT))
    assert alarms <= 300 * 0.03


def test_exact_test_agrees_with_a_known_table() -> None:
    assert excess(3, 4, 1, 4) == pytest.approx(17 / 70)


def test_reporters_and_heavy_users_are_compared_with_the_others() -> None:
    judged = {"a": (2, 20), "b": (3, 20), "flood": (19, 20), "new": (4, 4)}
    found = unusual_reporters(judged, CONDUCT)
    assert [(f.person, f.sign, f.value) for f in found] == [("flood", "REPORTS_WRONGLY", 0.95)]
    assert unusual_reporters({}, CONDUCT) == []
    assert unusual_reporters({"only": (20, 20)}, CONDUCT) == []
    assert [f.person for f in heaviest_users({"a": 20, "b": 30, "copy": 600}, CONDUCT)] == ["copy"]
    assert heaviest_users({"a": 400, "b": 300, "c": 600}, CONDUCT) == []
    assert heaviest_users({"a": 20, "b": 499}, CONDUCT) == []
