"""Component diagnosis by controlled substitution.

Each intervention replaces one component of the failing bundle with its trusted reference while
everything else stays pinned. A cause is supported only if the substitution recovers the target,
the reverse substitution breaks a healthy bundle again, and nearby controls keep passing.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from itertools import combinations
from typing import Any, Literal

from antibody.assistant.pipeline import Trace, first_divergence
from antibody.domain.manifest import Bundle

# Ordered by how disruptive the repair is.
COMPONENTS: tuple[tuple[str, str], ...] = (
    ("source", "corpus_revision"),
    ("retrieval", "retriever"),
    ("prompt", "prompt"),
    ("parser", "parser"),
    ("tool", "tool"),
    ("runtime", "adapter_scale"),
)

Execute = Callable[[Bundle, Sequence[int]], list[Trace]]
"""Run the bundle on case indexes: 0 is the disputed case, the rest are controls."""


@dataclass(frozen=True, slots=True)
class Comparison:
    intervention: str
    changed: tuple[str, ...]
    target_recovered: bool
    reverted_failure: bool | None
    controls_passed: int
    controls_total: int
    divergence: str | None
    answer: str | None
    retrieved: tuple[str, ...] = ()

    @property
    def supported(self) -> bool:
        return (
            self.target_recovered
            and self.reverted_failure is not False
            and self.controls_passed == self.controls_total
        )


@dataclass(frozen=True, slots=True)
class Diagnosis:
    verdict: Literal["NOT_REPRODUCED", "COMPONENT", "INTERACTION", "LEARNED", "INCONCLUSIVE"]
    causes: tuple[str, ...]
    failures: int
    attempts: int
    comparisons: tuple[Comparison, ...]
    reason: str
    learned_prompt: str | None = None
    """What the model misread with every other component trusted. Attribution must query this."""


def diagnose(
    failing: Bundle, trusted: Bundle, references: Sequence[dict[str, Any]], execute: Execute,
    *, lineage_available: bool, attempts: int = 2,
) -> Diagnosis:  # fmt: skip
    """Search single substitutions, then pairs, then conclude whether learning is implicated."""
    everything = list(range(len(references)))

    def passes(traces: Sequence[Trace], cases: Sequence[int]) -> list[bool]:
        return [t.outcome() == references[c] for t, c in zip(traces, cases, strict=True)]

    originals = [execute(failing, [0])[0] for _ in range(attempts)]
    failures = attempts - sum(passes(originals, [0] * attempts))
    if failures == 0:
        return Diagnosis("NOT_REPRODUCED", (), 0, attempts, (), "original bundle now passes")
    if failures < attempts:
        return Diagnosis("INCONCLUSIVE", (), failures, attempts, (), "failure is intermittent")
    original = originals[0]

    fields = [(n, f) for n, f in COMPONENTS if getattr(failing, f) != getattr(trusted, f)]
    repaired = failing.model_copy(update={f: getattr(trusted, f) for _, f in fields})
    repaired_traces = execute(repaired, everything)
    repaired_pass = passes(repaired_traces, everything)

    def compare(chosen: Sequence[tuple[str, str]]) -> Comparison:
        names = tuple(field for _, field in chosen)
        patched = failing.model_copy(update={f: getattr(trusted, f) for f in names})
        traces = execute(patched, everything)
        result = passes(traces, everything)
        reverted: bool | None = None
        if result[0] and repaired_pass[0]:
            # Put the suspect back into the otherwise healthy bundle.
            broken = repaired.model_copy(update={f: getattr(failing, f) for f in names})
            reverted = not passes(execute(broken, [0]), [0])[0]
        return Comparison(
            "+".join(name for name, _ in chosen), names, result[0], reverted,
            sum(result[1:]), len(result) - 1, first_divergence(original, traces[0]),
            traces[0].answer, tuple(traces[0].retrieved),
        )  # fmt: skip

    comparisons = [compare([item]) for item in fields]
    supported = [c for c in comparisons if c.supported]
    if supported:
        causes = tuple(c.intervention for c in supported)
        reason = "single substitution recovers the case and its reversal restores the failure"
        return Diagnosis("COMPONENT", causes, failures, attempts, tuple(comparisons), reason)
    if any(c.target_recovered for c in comparisons):
        reason = "a substitution recovered the case but failed its controls or reversal"
        return Diagnosis("INCONCLUSIVE", (), failures, attempts, tuple(comparisons), reason)
    if repaired_pass[0]:
        for pair in combinations(fields, 2):
            comparison = compare(pair)
            comparisons.append(comparison)
            if comparison.supported:
                reason = "neither component alone recovers the case, the pair does"
                causes = tuple(name for name, _ in pair)
                return Diagnosis(
                    "INTERACTION", causes, failures, attempts, tuple(comparisons), reason
                )
        reason = "only three or more simultaneous changes recover the case"
        return Diagnosis("INCONCLUSIVE", (), failures, attempts, tuple(comparisons), reason)

    # The error survives trusted source, retrieval, prompt, parser, tool and runtime together.
    trace = repaired_traces[0]
    generated_wrong = trace.parsed is not None and trace.parsed != references[0]["parsed"]
    needed = (references[0]["parsed"] or {}).get("doc")
    if needed is not None and needed not in trace.retrieved:
        reason = "the trusted components do not retrieve the passage that holds the answer"
        return Diagnosis("INCONCLUSIVE", (), failures, attempts, tuple(comparisons), reason)
    if generated_wrong and failing.adapter_sha256 is not None and lineage_available:
        reason = "error persists with every other component at its trusted reference"
        also: tuple[str, ...] = ()
        if needed is not None and needed not in original.retrieved:
            also = tuple(c.intervention for c in comparisons if needed in c.retrieved)
            reason = "wrong passage retrieved, and the model misreads the right one as well"
        return Diagnosis("LEARNED", (*also, "learned"), failures, attempts, tuple(comparisons),
                         reason, trace.prompt)  # fmt: skip
    reason = "error persists, but training lineage is unavailable or the output is unparseable"
    return Diagnosis("INCONCLUSIVE", (), failures, attempts, tuple(comparisons), reason)
