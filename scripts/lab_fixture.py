"""Write the results both engines must reproduce: web/tests/fixtures/lab.json.

Real questions, few enough to check in a second. Regenerate only after a deliberate change of a method.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from antibody.workbench import datasets
from antibody.workbench.experiment import Edits, Experiment, Settings, targets_from

OUT = Path("web/tests/fixtures/lab.json")
LABELS = ("pending_transfer", "pending_top_up", "failed_transfer", "top_up_failed")
TEXTS = ["Why is my transfer pending?", "मेरा पैसा कहाँ है", "ＴＯＰ up failed, naïve café!", "zzz"]


def source() -> dict[str, Any]:
    given = json.loads(Path("web/public/lab/banking.json").read_text())
    rows = [{"text": r["text"], "label": r["label"]} for r in given["records"]
            if r["label"] in LABELS][:600]  # fmt: skip
    return {"rows": rows, "texts": TEXTS}


def results(given: dict[str, Any]) -> dict[str, Any]:
    dataset = datasets.build("fixture", given["rows"], seed=3)
    planted, ids = datasets.plant_errors(dataset, 0.1, 5)
    run = Experiment(planted, Settings(l2=0.5))
    overview = run.fit()
    targets = targets_from(overview["failures"][:2])
    found = run.investigate(targets, shown=8, verify=8)
    chosen = found["suspects"][:4]
    edits = Edits(
        relabel={s["id"]: s["best_label"] for s in chosen[:3] if s["best_label"] != s["label"]},
        remove=(chosen[3]["id"],), add=((targets[0].text, targets[0].label),),
    )  # fmt: skip
    judged = run.compare(edits, targets)
    return {
        "fingerprint": planted.fingerprint, "planted": ids, "overview": overview,
        "predictions": run.predict(given["texts"]),
        "investigation": {k: v for k, v in found.items() if k != "method_seconds"},
        "doubtful": run.doubtful(6), "edits": edits.to_json(), "judged": judged,
    }  # fmt: skip


def main() -> None:
    given = source()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"input": given, "expected": results(given)}, ensure_ascii=False, indent=1))  # fmt: skip


if __name__ == "__main__":
    main()
