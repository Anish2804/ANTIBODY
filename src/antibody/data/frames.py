"""Typed task frames: the ground truth from which every synthetic example is rendered.

A frame holds the answer. Renderers turn a frame into language, and scorers compare model
output with the frame, so labels never depend on parsing generated text.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Task = Literal["policy", "extract"]
Unit = Literal["calendar_days", "business_days", "hours", "weeks", "months"]
Locale = Literal["en", "hi", "hinglish"]

EXCEPTIONS = ("none", "sale_item", "opened_item", "custom_item")
INTENTS = ("order", "cancel", "return", "update")


@dataclass(frozen=True, slots=True)
class PolicyFrame:
    """One rule of a versioned support policy."""

    doc_id: str
    revision: int
    product: str
    action: str
    value: int
    unit: Unit
    exception: str
    effective_from: str
    effective_to: str | None

    @property
    def ref(self) -> str:
        return f"{self.doc_id}@{self.revision}"

    def answer(self) -> dict[str, object]:
        return {
            "doc": self.ref,
            "value": self.value,
            "unit": self.unit,
            "exception": self.exception,
        }


@dataclass(frozen=True, slots=True)
class ExtractFrame:
    """A user request. ``negated`` marks that the user forbids the action."""

    intent: str
    item: str
    quantity: int | None
    negated: bool
    locale: Locale

    def answer(self) -> dict[str, object]:
        return {
            "intent": self.intent,
            "item": self.item,
            "quantity": self.quantity,
            "negated": self.negated,
            "clarify": self.quantity is None,
        }


@dataclass(frozen=True, slots=True)
class Example:
    """A rendered training or evaluation record.

    ``group`` is the unit of split assignment and of the grouped bootstrap: every paraphrase,
    translation and revision of one underlying case shares it.
    """

    example_id: str
    task: Task
    group: str
    template: str
    locale: Locale
    cohort: str
    prompt: str
    answer: str
