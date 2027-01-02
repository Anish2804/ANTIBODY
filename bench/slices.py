"""Right answers by kind of question, language and source, each with its count and interval.

python -m bench.slices        writes evidence/slices.json

The first part reads the recorded experiment. The second asks the model trained on correct labels about
policies that changed: for the day after the change, nine months later, and the day before it.
"""

from __future__ import annotations

import json
import random
import re
from collections import defaultdict
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

import numpy as np

from antibody.assistant.pipeline import Assistant, retrieve
from antibody.assistant.runtime import LocalModel
from antibody.assistant.tools import TOOLS
from antibody.data.build import Example, read_jsonl
from antibody.domain.manifest import Bundle
from antibody.ml import lm
from bench.triage_study import DAY, HOME, OUT, Remembered, adapter, libraries
from scripts.pooled_repair import questions

SEEDS, DRAWS, CASES = (0, 1, 2, 3), 2000, 60
CHANGED = date(2026, 1, 1)
ARMS = ("faulty", "repair-gradient", "clean")


def revision(row: Example) -> str:
    found = re.search(r"KB-\d+@(\d+)", row.prompt)
    if found is None:
        return "no source"
    return "first revision" if found[1] == "1" else "later revision"


SLICES: dict[str, Callable[[Example], str]] = {
    "question": lambda r: r.cohort, "language": lambda r: r.locale, "source": revision,
}  # fmt: skip


def interval(rows: list[tuple[str, float]], rng: np.random.Generator) -> list[float]:
    """Whole groups are drawn again, because variants of one case fail together."""
    groups: dict[str, list[float]] = defaultdict(list)
    for group, value in rows:
        groups[group].append(value)
    sums = np.array([[sum(v), len(v)] for v in groups.values()])
    drawn = sums[rng.integers(0, len(sums), (DRAWS, len(sums)))].sum(1)
    return [round(float(v), 3) for v in np.percentile(drawn[:, 0] / drawn[:, 1], (2.5, 97.5))]


def recorded() -> dict[str, Any]:
    rows = {r.example_id: r for r in read_jsonl(HOME / "private/lockbox.jsonl")}
    results = {
        (arm, seed): json.loads((HOME / f"experiment/seed-{seed}/{arm}/lockbox.json").read_text())["cases"]
        for arm in ARMS for seed in SEEDS
    }  # fmt: skip
    rng = np.random.default_rng(0)
    found: dict[str, Any] = {}
    for name, of in SLICES.items():
        found[name] = {}
        for value in sorted({of(r) for r in rows.values()}):
            ids = [i for i, r in rows.items() if of(r) == value]
            part: dict[str, Any] = {"answers": len(ids) * len(SEEDS), "groups": len({rows[i].group for i in ids})}  # fmt: skip
            for arm in ARMS:
                cases = [results[arm, s][i] for s in SEEDS for i in ids]
                part[arm] = {"right": sum(c["correct"] for c in cases),
                             "not_readable": sum(not c["valid"] for c in cases)}  # fmt: skip
            change = [
                (rows[i].group, float(results["repair-gradient", s][i]["correct"])
                 - float(results["faulty", s][i]["correct"]))
                for s in SEEDS for i in ids
            ]  # fmt: skip
            part["repair_gain"] = round(sum(v for _, v in change) / len(change), 3)
            part["repair_gain_ci95"] = interval(change, rng)
            found[name][value] = part
    return found


def age_of_source() -> dict[str, Any]:
    rows = [*read_jsonl(HOME / "private/lockbox.jsonl"), *read_jsonl(HOME / "data/retention.jsonl")]
    asked, documents = questions(rows)
    policies = [a for a in asked if a[0].task == "policy"]
    policies = random.Random(727).sample(policies, min(CASES, len(policies)))
    library = libraries(documents)["current"]
    assistant = Assistant(Remembered(LocalModel(HOME, lm.base_model_dir(), 4)))
    bundle = Bundle(
        base_sha256=lm.BASE_SHA256, adapter_path=None, adapter_sha256=None, prompt="json_v1",
        corpus_revision="current", retriever="content_words", parser="strict", tool="deadline_v2",
    ).model_copy(update=adapter("clean"))  # fmt: skip
    every = [a for a in asked if a[0].task == "policy"]
    found: dict[str, Any] = {
        "cases": len(policies),
        "right_source_by_retriever": {"cases": len(every), **{
            name: sum(
                [d.ref for d in retrieve(library, q.text, DAY, name)] == [json.loads(r.answer)["doc"]]
                for r, q in every
            )
            for name in ("effective", "product_scoped", "content_words")
        }},
    }  # fmt: skip
    for name, day in (("source one day old", CHANGED + timedelta(1)), ("source nine months old", DAY),
                      ("the day before the change", CHANGED - timedelta(1))):  # fmt: skip
        traces = assistant.run_many(
            bundle, library, [(q.model_copy(update={"start_date": day}), day) for _, q in policies]
        )
        right = source = 0
        for trace, (row, _) in zip(traces, policies, strict=True):
            wanted = json.loads(row.answer)
            if day < CHANGED:
                wanted |= {"doc": wanted["doc"].split("@")[0] + "@0", "value": wanted["value"] + 9}
            deadline = TOOLS["deadline_v2"](day, wanted["value"], wanted["unit"]).isoformat()
            source += trace.retrieved == (wanted["doc"],)
            right += trace.outcome() == {"parsed": wanted, "deadline": deadline}
        found[name] = {"right": right, "right_source": source,
                       "refused": sum(t.error is not None for t in traces)}  # fmt: skip
    return found


def main() -> None:
    result = {"seeds": len(SEEDS), "recorded": recorded(), "age_of_source": age_of_source()}
    (OUT.parent / "slices.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
