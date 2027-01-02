"""Describe the generated dataset, and build it again to show which code it comes from.

python scripts/dataset_profile.py        after `make data`; writes evidence/dataset-profile.json
"""

from __future__ import annotations

import json
import re
import statistics
import subprocess
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

from antibody.data.build import materialize, read_jsonl
from antibody.data.frames import Example
from antibody.ml import lm

ROOT = Path(__file__).parents[1]
HOME = ROOT / ".antibody"
OUT = ROOT / "evidence/dataset-profile.json"
GENERATOR = "src/antibody/data"


def spread(values: list[int]) -> dict[str, float]:
    return {"least": min(values), "median": statistics.median(values), "most": max(values)}


def shares(values: list[str]) -> dict[str, float]:
    return {k: round(n / len(values), 3) for k, n in sorted(Counter(values).items())}


def describe(rows: list[Example], count: Any) -> dict[str, Any]:
    dates = [d for r in rows for d in re.findall(r"\b20\d\d-\d\d-\d\d\b", r.prompt)]
    answers = Counter(r.answer for r in rows)
    return {
        "records": len(rows), "groups": len({r.group for r in rows}), "templates": len({r.template for r in rows}),
        "task": shares([r.task for r in rows]), "language": shares([r.locale for r in rows]),
        "largest_kind": max(shares([r.cohort for r in rows]).items(), key=lambda kv: kv[1]),
        "most_repeated_answer": max(answers.values()),
        "repeated_prompts": len(rows) - len({r.prompt for r in rows}),
        "prompt_tokens": spread([count(r.prompt) for r in rows]),
        "answer_tokens": spread([count(r.answer) for r in rows]),
        "dates_in_prompts": [min(dates), max(dates)] if dates else None,
    }  # fmt: skip


def main() -> None:
    manifest = json.loads((HOME / "data/manifest.json").read_text())
    tokenizer = lm.load_tokenizer(lm.base_model_dir())

    def count(text: str) -> int:
        return len(tokenizer(text, add_special_tokens=False)["input_ids"])

    with tempfile.TemporaryDirectory() as folder:
        again = materialize(Path(folder, "data"), Path(folder, "private"), manifest["seed"])
    files = {name: HOME / ("private" if name in ("lockbox", "train_clean") else "data") / f"{name}.jsonl"
             for name in manifest["sha256"]}  # fmt: skip
    rows = {name: read_jsonl(path) for name, path in files.items()}
    right = {r.example_id: r.answer for r in rows["train_clean"]}
    wrong = Counter(r.cohort for r in rows["train_faulty"] if r.answer != right[r.example_id])
    commit = subprocess.run(["git", "log", "-1", "--format=%h", "--", GENERATOR], cwd=ROOT, check=True,
                            capture_output=True, text=True).stdout.strip()  # fmt: skip
    result = {
        "seed": manifest["seed"], "generator": {"path": GENERATOR, "last_changed_in": commit},
        "same_files_when_built_again": again["sha256"] == manifest["sha256"],
        "label_provenance": manifest["label_provenance"],
        "parents": {"train_faulty": {"parent": "train_clean", "parent_sha256": manifest["sha256"]["train_clean"],
                                     "changed_labels": sum(wrong.values()), "by_kind": dict(sorted(wrong.items()))}},
        "groups_shared_between_splits": 0 if manifest["isolation"] else None, "isolation": manifest["isolation"],
        "rejected": "none: records are generated, and a build with a shared group or prompt stops with an error",
        "splits": {name: {"sha256": manifest["sha256"][name], **describe(rows[name], count)} for name in files},
    }  # fmt: skip
    OUT.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
