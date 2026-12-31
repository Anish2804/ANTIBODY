"""Pipeline stages and the diagnosis search, with the language model replaced by a stub."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import date
from typing import Any

import pytest

from antibody.assistant import pipeline
from antibody.assistant.pipeline import Assistant, Document, RunInput, Trace
from antibody.assistant.tools import deadline_v1, deadline_v2
from antibody.domain.manifest import Bundle
from antibody.services import triage

DAY = date(2026, 6, 1)
OLD = Document("KB-1@1", "kettle", "You have 30 days to return any kettle.",
               date(2026, 1, 1), date(2026, 5, 1))  # fmt: skip
NEW = Document("KB-1@2", "kettle", "You have 10 working days to return any kettle.",
               date(2026, 5, 1), None)  # fmt: skip
OTHER = Document("KB-2@1", "lamp", "You have 7 days to return any lamp.", date(2026, 1, 1), None)
CORPORA = {
    "current": [OLD, NEW, OTHER],
    "stale": [Document(OLD.ref, OLD.product, OLD.body, OLD.effective_from, None), OTHER],
}
TRUSTED = Bundle(
    base_sha256="b", adapter_path="a", adapter_sha256="s", prompt="json_v1",
    corpus_revision="current", retriever="effective", parser="strict", tool="deadline_v2",
)  # fmt: skip
KETTLE = RunInput(task="policy", text="How long do I have to return my kettle?", start_date=DAY)
LAMP = RunInput(task="policy", text="How long do I have to return my lamp?", start_date=DAY)
SOME = RunInput(task="extract", text="Please order some mugs.")
TRUTH = [
    {"parsed": {"doc": "KB-1@2", "value": 10, "unit": "business_days", "exception": "none"},
     "deadline": "2026-06-15"},
    {"parsed": {"doc": "KB-2@1", "value": 7, "unit": "calendar_days", "exception": "none"},
     "deadline": "2026-06-08"},
]  # fmt: skip


class ReadingStub:
    """Reads the passage correctly unless the prompt cue is gone or ``wrong_unit`` is set."""

    def __init__(self, wrong_unit: bool = False) -> None:
        self.wrong_unit = wrong_unit

    def generate(self, bundle: Bundle, prompts: Sequence[str]) -> list[str]:
        return [self._answer(bundle, p) for p in prompts]

    def _answer(self, bundle: Bundle, prompt: str) -> str:
        if not prompt.endswith("JSON:"):
            return "Sure, happy to help!"
        if prompt.startswith("Task: extract"):
            fields = {"intent": "order", "item": "mugs", "quantity": None, "negated": False}
            return json.dumps({**fields, "clarify": True}, separators=(",", ":"))
        body = prompt.splitlines()[1]
        value = int(next(w for w in body.split() if w.isdigit()))
        business = "working" in body and not self.wrong_unit and bundle.adapter_scale == 1.0
        return json.dumps({
            "doc": body[1 : body.index("]")], "value": value,
            "unit": "business_days" if business else "calendar_days", "exception": "none",
        }, separators=(",", ":"))  # fmt: skip


def run_diagnosis(
    items: list[RunInput] | None = None, truth: Any = None, *, wrong_unit: bool = False,
    lineage: bool = True, **changes: Any,
) -> triage.Diagnosis:  # fmt: skip
    cases = items or [KETTLE, LAMP]
    assistant = Assistant(ReadingStub(wrong_unit))

    def execute(bundle: Bundle, indexes: Sequence[int]) -> list[Trace]:
        documents = CORPORA[bundle.corpus_revision]
        return assistant.run_many(bundle, documents, [(cases[i], DAY) for i in indexes])

    failing = TRUSTED.model_copy(update=changes)
    return triage.diagnose(failing, TRUSTED, truth or TRUTH, execute, lineage_available=lineage)


@pytest.mark.parametrize(
    ("changes", "cause"),
    [
        ({"corpus_revision": "stale"}, "source"),
        ({"prompt": "prose_v2"}, "prompt"),
        ({"tool": "deadline_v1"}, "tool"),
        ({"adapter_scale": 0.5}, "runtime"),
    ],
)
def test_single_component_faults_are_isolated(changes: dict[str, Any], cause: str) -> None:
    result = run_diagnosis(**changes)
    assert (result.verdict, result.causes) == ("COMPONENT", (cause,))
    assert result.comparisons[0].reverted_failure is True


def test_retrieval_fault_is_isolated() -> None:
    """A superseded revision that matches the question better wins without the date filter."""
    old = Document("KB-1@1", "kettle", "How long to return a kettle? You have 30 days.",
                   date(2026, 1, 1), date(2026, 5, 1))  # fmt: skip
    CORPORA["echo"] = [old, NEW, OTHER]
    trusted = TRUSTED.model_copy(update={"corpus_revision": "echo"})
    assistant = Assistant(ReadingStub())

    def execute(bundle: Bundle, indexes: Sequence[int]) -> list[Trace]:
        documents = CORPORA[bundle.corpus_revision]
        return assistant.run_many(bundle, documents, [([KETTLE, LAMP][i], DAY) for i in indexes])

    failing = trusted.model_copy(update={"retriever": "any_revision"})
    result = triage.diagnose(failing, trusted, TRUTH, execute, lineage_available=True)
    assert result.causes == ("retrieval",)
    assert result.comparisons[0].divergence == "retrieval"


def test_parser_fault_invents_a_quantity() -> None:
    truth = [{"parsed": {"intent": "order", "item": "mugs", "quantity": None, "negated": False,
                         "clarify": True}, "deadline": None}]  # fmt: skip
    result = run_diagnosis([SOME], truth, parser="lossy")
    assert (result.verdict, result.causes) == ("COMPONENT", ("parser",))


def test_interacting_faults_need_the_pair() -> None:
    result = run_diagnosis(prompt="prose_v2", tool="deadline_v1")
    assert (result.verdict, result.causes) == ("INTERACTION", ("prompt", "tool"))


def test_learned_error_requires_lineage() -> None:
    assert run_diagnosis(wrong_unit=True).verdict == "LEARNED"
    assert run_diagnosis(wrong_unit=True, lineage=False).verdict == "INCONCLUSIVE"


def test_three_faults_abstain() -> None:
    result = run_diagnosis(prompt="prose_v2", tool="deadline_v1", adapter_scale=0.5)
    assert result.verdict == "INCONCLUSIVE"


def test_healthy_run_is_not_reproduced() -> None:
    assert run_diagnosis().verdict == "NOT_REPRODUCED"


def test_missing_source_stops_before_generation() -> None:
    unknown = RunInput(task="policy", text="zzz qqq", start_date=DAY)
    trace = Assistant(ReadingStub()).run(TRUSTED, CORPORA["current"], unknown, DAY)
    assert (trace.error, trace.raw) == ("NO_EFFECTIVE_SOURCE", "")


def test_grounding_rejects_uncited_numbers() -> None:
    parsed = {"doc": "KB-1@2", "value": 11, "unit": "business_days", "exception": "none"}
    assert not pipeline.is_grounded(parsed, [NEW])
    assert not pipeline.is_grounded({**parsed, "value": 10, "doc": "KB-9@1"}, [NEW])
    assert pipeline.is_grounded({**parsed, "value": 10}, [NEW])


def test_deadlines() -> None:
    friday = date(2026, 6, 5)
    assert deadline_v2(friday, 1, "business_days") == date(2026, 6, 8)
    assert deadline_v1(friday, 1, "business_days") == date(2026, 6, 6)
    assert deadline_v2(date(2026, 1, 31), 1, "months") == date(2026, 2, 28)
    assert deadline_v2(date(2026, 11, 30), 3, "months") == date(2027, 2, 28)
    assert deadline_v2(date(2026, 12, 15), 12, "months") == date(2027, 12, 15)
    assert deadline_v2(friday, 36, "hours") == date(2026, 6, 7)
    for value, unit in ((0, "weeks"), (5, "fortnights")):
        with pytest.raises(ValueError, match=r"range|unit"):
            deadline_v2(friday, value, unit)
