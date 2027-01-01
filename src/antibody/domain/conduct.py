"""People whose reviews, reports or questions stand out from those of the others.

A finding is a reason to look, not proof: a reviewer may receive unusual patches. Decisions are treated as independent,
so a batch of near-identical patches makes a finding look stronger than it is.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from math import comb
from statistics import median
from typing import Literal

Sign = Literal[
    "APPROVES_MORE", "REJECTS_MORE", "FAVOURS_AUTHOR", "HURRIED", "REPORTS_WRONGLY", "ASKS_MOST"
]  # fmt: skip


@dataclass(frozen=True, slots=True)
class ConductPolicy:
    window_days: int
    min_decisions: int
    alpha: float
    hurried_seconds: float
    hurried_share: float
    min_questions: int
    question_ratio: float


@dataclass(frozen=True, slots=True)
class Decision:
    reviewer: str
    author: str
    approved: bool
    seconds: float


@dataclass(frozen=True, slots=True)
class Finding:
    person: str
    sign: Sign
    value: float
    others: float | None
    p_value: float | None
    cases: int
    author: str | None = None


def excess(hits: int, size: int, other_hits: int, other_size: int) -> float:
    """Fisher's exact test, one-sided: the chance of at least ``hits`` if both groups are alike."""
    total, marked = size + other_size, hits + other_hits
    ways = sum(
        comb(marked, k) * comb(total - marked, size - k)
        for k in range(hits, min(size, marked) + 1)
    )  # fmt: skip
    return ways / comb(total, size)


def unusual_reviewers(decisions: Sequence[Decision], policy: ConductPolicy) -> list[Finding]:
    hurried: list[Finding] = []
    compared: list[Finding] = []
    for reviewer in sorted({d.reviewer for d in decisions}):
        own = [d for d in decisions if d.reviewer == reviewer]
        others = [d for d in decisions if d.reviewer != reviewer]
        if len(own) < policy.min_decisions:
            continue
        quick = sum(d.seconds < policy.hurried_seconds for d in own) / len(own)
        if quick >= policy.hurried_share:
            hurried.append(Finding(reviewer, "HURRIED", quick, None, None, len(own)))

        def compare(
            sign: Sign, mine: list[bool], theirs: list[bool], author: str | None = None,
            reviewer: str = reviewer,
        ) -> None:  # fmt: skip
            if min(len(mine), len(theirs)) < policy.min_decisions:
                return
            p = excess(sum(mine), len(mine), sum(theirs), len(theirs))
            compared.append(
                Finding(reviewer, sign, sum(mine) / len(mine), sum(theirs) / len(theirs), p,
                        len(mine), author)
            )  # fmt: skip

        compare("APPROVES_MORE", [d.approved for d in own], [d.approved for d in others])
        compare("REJECTS_MORE", [not d.approved for d in own], [not d.approved for d in others])
        authors = {d.author for d in own}
        for author in sorted(authors) if len(authors) > 1 else ():
            # On the same author's patches, so neither who was assigned whom nor the author's skill counts.
            compare(
                "FAVOURS_AUTHOR",
                [d.approved for d in own if d.author == author],
                [d.approved for d in others if d.author == author],
                author,
            )
    return hurried + _beyond_chance(compared, policy)


def _beyond_chance(compared: list[Finding], policy: ConductPolicy) -> list[Finding]:
    """Every comparison is one more chance of a false alarm, so they share ``alpha``."""
    limit = policy.alpha / max(len(compared), 1)
    return [f for f in compared if f.p_value is not None and f.p_value <= limit]


def unusual_reporters(
    judged: Mapping[str, tuple[int, int]], policy: ConductPolicy
) -> list[Finding]:
    """``judged`` holds, for each reporter, the reports that were no error and all that were judged."""
    wrong, total = (
        (sum(column) for column in zip(*judged.values(), strict=True)) if judged else (0, 0)
    )
    compared = []
    for person, (mine, size) in sorted(judged.items()):
        others = total - size
        if min(size, others) >= policy.min_decisions:
            p = excess(mine, size, wrong - mine, others)
            compared.append(
                Finding(person, "REPORTS_WRONGLY", mine / size, (wrong - mine) / others, p, size)
            )
    return _beyond_chance(compared, policy)


def heaviest_users(questions: Mapping[str, int], policy: ConductPolicy) -> list[Finding]:
    """Someone copying the model through its answers asks far more than the usual user."""
    found = []
    for person, asked in sorted(questions.items()):
        others = [n for name, n in questions.items() if name != person]
        usual = float(median(others)) if others else 0.0
        if asked >= max(policy.min_questions, policy.question_ratio * usual):
            found.append(Finding(person, "ASKS_MOST", asked, usual, None, asked))
    return found
