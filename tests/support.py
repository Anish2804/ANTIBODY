"""Test doubles shared by suites that must not load a language model."""

from __future__ import annotations

import json
from collections.abc import Sequence

from antibody.domain.manifest import Bundle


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
