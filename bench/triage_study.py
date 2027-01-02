"""How often diagnosis names the planted fault, with the real model on questions it never trained on.

A fault is planted only where it alone turns a right answer wrong. The failing bundle also carries
one or two other changed components that, alone, leave the answer right, so naming everything that
changed is not enough. Learned errors come from the adapter trained on wrong labels.
"""

from __future__ import annotations

import json
import os
import random
import time
from collections import Counter, defaultdict
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

from antibody.assistant.pipeline import Assistant, Document, RunInput, Trace
from antibody.assistant.runtime import LocalModel
from antibody.data.build import read_jsonl
from antibody.data.frames import Example
from antibody.domain.manifest import Bundle
from antibody.ml import lm, training
from antibody.services import triage
from scripts.pooled_repair import questions, reference

HOME = Path(os.environ.get("ANTIBODY_HOME", ".antibody"))
OUT = Path(__file__).parents[1] / "evidence/triage-study.json"
DAY = date(2026, 10, 5)
PER_CAUSE = 12
FAULTS: dict[str, tuple[str, Any]] = {
    "source": ("corpus_revision", "stale"), "retrieval": ("retriever", "any_revision"),
    "prompt": ("prompt", "prose_v2"), "parser": ("parser", "lossy"),
    "tool": ("tool", "deadline_v1"), "runtime": ("adapter_scale", 0.25),
}  # fmt: skip


class Remembered:
    """Greedy generation is deterministic, so one answer per adapter, scale and prompt is enough."""

    def __init__(self, model: LocalModel) -> None:
        self.model = model
        self.known: dict[tuple[Any, str], str] = {}

    def generate(self, bundle: Bundle, prompts: Sequence[str]) -> list[str]:
        key = (bundle.adapter_sha256, bundle.adapter_scale)
        missing = sorted({p for p in prompts if (key, p) not in self.known}, key=len)
        for start in range(0, len(missing), 32):
            batch = missing[start : start + 32]
            for prompt, raw in zip(batch, self.model.generate(bundle, batch), strict=True):
                self.known[key, prompt] = raw
        return [self.known[key, p] for p in prompts]


def adapter(arm: str) -> dict[str, str]:
    path = training.latest_checkpoint(HOME / "experiment/seed-0" / arm / "checkpoints")
    assert path is not None
    digest = training.verify_checkpoint(path)["sha256"]["adapter.safetensors"]
    return {"adapter_path": str(path.resolve().relative_to(HOME.resolve())),
            "adapter_sha256": digest}  # fmt: skip


def libraries(found: list[tuple[str, ...]]) -> dict[str, list[Document]]:
    """The right policies beside an expired text, and a library that never received the change."""
    start, change = date(2025, 1, 1), date(2026, 1, 1)
    current, stale = [], []
    for ref, product, body in found:
        number = next(w for w in body.split() if w.isdigit())
        old = body.replace(number, str(int(number) + 9), 1)
        name = ref.split("@")[0] + "@0"
        current += [Document(name, product, old, start, change),
                    Document(ref, product, body, change, None)]  # fmt: skip
        stale.append(Document(name, product, old, start, None))
    return {"current": current, "stale": stale}


def by_rules(failing: Bundle, trusted: Bundle, trace: Trace, wanted: dict[str, Any]) -> list[str]:
    """What a person can conclude from the recorded run and the changed settings, without running anything."""
    changed = {n for n, f in triage.COMPONENTS if getattr(failing, f) != getattr(trusted, f)}
    answer, needed = trace.parsed, (wanted["parsed"] or {}).get("doc")
    if answer is None and trace.raw:
        suspects = ["prompt", "runtime", "parser"]
    elif needed is not None and needed not in trace.retrieved:
        suspects = ["source", "retrieval"]
    elif answer == wanted["parsed"]:
        suspects = ["tool"]
    else:
        suspects = ["runtime", "parser", "prompt"]
    return [n for n in suspects if n in changed][:1] or ["learned"]


def f1_scores(cases: list[dict[str, Any]], field: str) -> dict[str, dict[str, Any]]:
    scores = {}
    for label in (*FAULTS, "learned"):
        hit = sum(label in c["planted"] and label in c[field] for c in cases)
        named = sum(label in c[field] for c in cases)
        real = sum(label in c["planted"] for c in cases)
        scores[label] = {"cases": real, "precision": hit / named if named else None,
                         "recall": hit / real if real else None,
                         "f1": 2 * hit / (named + real) if named + real else None}  # fmt: skip
    return scores


def macro(scores: dict[str, dict[str, Any]]) -> float:
    measured = [s["f1"] for s in scores.values() if s["cases"] and s["f1"] is not None]
    return sum(measured) / len(measured)


def balanced(scores: dict[str, dict[str, Any]]) -> float:
    """Mean recall over the causes, so that a frequent cause does not hide a rare one."""
    found = [s["recall"] for s in scores.values() if s["cases"]]
    return sum(found) / len(found)


def main() -> None:
    started = time.time()
    rng = random.Random(727)
    rows = [*read_jsonl(HOME / "private/lockbox.jsonl"), *read_jsonl(HOME / "data/retention.jsonl")]
    every, found = questions(rows)
    asked = []
    for task, most in (("policy", 100), ("extract", 50)):
        known = [a for a in every if a[0].task == task]
        asked += rng.sample(known, min(most, len(known)))
    documents = libraries(found)
    assistant = Assistant(Remembered(LocalModel(HOME, lm.base_model_dir(), 4)))
    healthy = Bundle(
        base_sha256=lm.BASE_SHA256, adapter_path=None, adapter_sha256=None, prompt="json_v1",
        corpus_revision="current", retriever="content_words", parser="strict", tool="deadline_v2",
    ).model_copy(update=adapter("clean"))  # fmt: skip
    wrong_labels = healthy.model_copy(update=adapter("faulty"))

    def run(bundle: Bundle, items: Sequence[tuple[Example, RunInput]]) -> list[Trace]:
        return assistant.run_many(
            bundle, documents[bundle.corpus_revision], [(q, DAY) for _, q in items]
        )

    def right(bundle: Bundle) -> set[int]:
        return {
            i for i, t in enumerate(run(bundle, asked)) if t.outcome() == reference(asked[i][0])
        }

    passing = {b.adapter_sha256: right(b) for b in (healthy, wrong_labels)}
    alone = {
        (b.adapter_sha256, name): right(b.model_copy(update={field: value}))
        for b in (healthy, wrong_labels) for name, (field, value) in FAULTS.items()
    }  # fmt: skip
    planted: list[tuple[tuple[str, ...], Bundle, int]] = []
    fine = passing[healthy.adapter_sha256]
    for name in FAULTS:
        broken = sorted(fine - alone[healthy.adapter_sha256, name])
        planted += [((name,), healthy, i) for i in rng.sample(broken, min(PER_CAUSE, len(broken)))]
    both = sorted(i for i in fine if sum(
        i not in alone[healthy.adapter_sha256, n] for n in ("source", "tool")) == 2)  # fmt: skip
    planted += [
        (("source", "tool"), healthy, i) for i in rng.sample(both, min(PER_CAUSE, len(both)))
    ]
    # Like the other faults: right without it and wrong with it. Questions that also fail with correct
    # labels have no planted cause; there the right verdict is that the cause is unknown or learned.
    wrong = set(range(len(asked))) - passing[wrong_labels.adapter_sha256]
    misread = sorted(wrong & fine)
    neither = sorted(wrong - fine)
    planted += [
        (("learned",), wrong_labels, i) for i in rng.sample(misread, min(PER_CAUSE, len(misread)))
    ]
    planted += [((), wrong_labels, i) for i in rng.sample(neither, min(PER_CAUSE, len(neither)))]

    cases: list[dict[str, Any]] = []
    for truth, base, index in planted:
        harmless = [
            n for n in FAULTS if n not in truth
            and (truth in ((), ("learned",)) or index in alone[base.adapter_sha256, n])
        ]  # fmt: skip
        distractors = rng.sample(harmless, min(len(harmless), rng.choice([1, 2])))
        changes = {FAULTS[n][0]: FAULTS[n][1] for n in (*truth, *distractors) if n in FAULTS}
        failing = base.model_copy(update=changes)
        task = asked[index][0].task
        controls = [i for i in sorted(right(failing)) if asked[i][0].task == task][:2]
        chosen = [asked[index], *(asked[i] for i in controls)]

        def execute(bundle: Bundle, picked: Sequence[int], chosen: Any = chosen) -> list[Trace]:
            return run(bundle, [chosen[i] for i in picked])

        verdict = triage.diagnose(failing, base, [reference(r) for r, _ in chosen], execute,
                                  lineage_available=True)  # fmt: skip
        ruled = by_rules(failing, base, run(failing, chosen[:1])[0], reference(chosen[0][0]))
        cases.append({
            "by_rules": ruled, "question": asked[index][1].text, "planted": list(truth), "harmless": distractors,
            "verdict": verdict.verdict, "named": list(verdict.causes), "controls": len(controls), "reason": verdict.reason,
        })  # fmt: skip

    unplanted = [c for c in cases if not c["planted"]]
    every_case, cases = cases, [c for c in cases if c["planted"]]
    table: dict[str, Counter[str]] = defaultdict(Counter)
    for case in cases:
        table["+".join(case["planted"])]["+".join(case["named"]) or case["verdict"]] += 1
    scores, ruled_scores = f1_scores(cases, "named"), f1_scores(cases, "by_rules")
    answered = [c for c in cases if c["named"]]
    component = [c for c in cases if c["planted"] != ["learned"]]
    learned = [c for c in cases if c["planted"] == ["learned"]]
    result = {
        "cases": len(cases), "macro_f1": macro(scores), "balanced_accuracy": balanced(scores),
        "rules_without_replay": {
            "macro_f1": macro(ruled_scores), "balanced_accuracy": balanced(ruled_scores),
            "exact": sum(c["planted"] == c["by_rules"] for c in cases) / len(cases),
            "component_called_learned": sum(
                "learned" in c["by_rules"] for c in cases if c["planted"] != ["learned"]),
            "unplanted_called_learned": sum("learned" in c["by_rules"] for c in unplanted),
            "by_cause": ruled_scores,
        },
        "exact": sum(c["planted"] == c["named"] for c in cases) / len(cases),
        "answered": len(answered) / len(cases),
        "wrong_when_answered": sum(c["planted"] != c["named"] for c in answered) / len(answered),
        "component_called_learned": sum("learned" in c["named"] for c in component),
        "component_cases": len(component),
        "learned_missed": sum("learned" not in c["named"] for c in learned),
        "learned_cases": len(learned), "by_cause": scores,
        "confusion": {k: dict(v) for k, v in table.items()}, "seconds": round(time.time() - started),
        "without_planted_cause": dict(Counter(
            "+".join(c["named"]) or c["verdict"] for c in unplanted)),
        "each": every_case,
    }  # fmt: skip
    OUT.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "each"}, indent=1))


if __name__ == "__main__":
    main()
