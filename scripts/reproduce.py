"""Repeat one seed of the experiment and both service flows from clean clones, and compare.

Nothing but the two pretrained models is taken from the working copy. The first clone generates the data and is killed
with SIGKILL during its first training; a second clone, with its own environment, continues from the checkpoint. Then
a learned failure goes from question to gate, and a configuration repair through every release stage and back.
Needs `make up` and the recorded experiment to compare with. Takes about 80 minutes; a stopped run continues.
"""

from __future__ import annotations

import argparse
import json
import signal
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import torch
from safetensors.torch import load_file
from staging import BASE, HOME, ROOT, build, empty_database, environment, running, sh

from antibody.ml.training import latest_checkpoint, verify_checkpoint

DATABASE, SEED = "antibody_reproduction", 0
REPEATED = HOME / "reproduction"
OUT = ROOT / "evidence/reproduction.json"


def read(path: Path) -> Any:
    return json.loads(path.read_text())


def kill_during_training(folder: Path, env: dict[str, str]) -> int:
    """Returns the step of the checkpoint that the killed process leaves behind."""
    saved = REPEATED / f"experiment/seed-{SEED}/faulty/checkpoints"
    command = [str(folder / ".venv/bin/antibody"), "experiment", "--seed", str(SEED)]
    with (REPEATED / "killed.log").open("w") as log:
        process = subprocess.Popen(command, cwd=folder, env=env, stdout=log, stderr=log)
        while latest_checkpoint(saved) is None:
            if process.poll() is not None:
                raise SystemExit(f"training ended by itself, see {log.name}")
            time.sleep(0.5)
        process.send_signal(signal.SIGKILL)
        process.wait()
    last = latest_checkpoint(saved)
    assert last is not None
    return int(last.name.removeprefix("step-"))


def compare() -> dict[str, Any]:
    """Every recorded answer of the seed against the repeated one, and every trained adapter."""
    recorded, repeated = (home / f"experiment/seed-{SEED}" for home in (HOME, REPEATED))
    arms = {}
    for path in sorted(recorded.glob("*/train.json")):
        name = path.parent.name
        before, after = path.parent, repeated / name
        digests, weights = [], []
        for run in (before, after):
            last = latest_checkpoint(run / "checkpoints")
            assert last is not None
            digests.append(verify_checkpoint(last)["sha256"]["adapter.safetensors"])
            weights.append(load_file(last / "adapter.safetensors"))
        losses = [read(run / "train.json")["losses"] for run in (before, after)]
        arms[name] = {
            "same_adapter": digests[0] == digests[1],
            "largest_loss_difference": max(abs(a - b) for a, b in zip(*losses, strict=True)),
            "largest_weight_difference": max(
                float((t - weights[1][k]).abs().max()) for k, t in weights[0].items()
            ),
            "weight_norms": [
                float(torch.cat([t.flatten() for t in w.values()]).norm()) for w in weights
            ],
        }
        for split in ("lockbox", "retention"):
            old, new = (read(run / f"{split}.json")["cases"] for run in (before, after))
            arms[name][split] = {
                "cases": len(old), "same_text": sum(old[i]["raw"] == new[i]["raw"] for i in old),
                "right_recorded": sum(c["correct"] for c in old.values()),
                "right_repeated": sum(c["correct"] for c in new.values()),
            }  # fmt: skip
    data = [read(home / "data/manifest.json")["sha256"] for home in (HOME, REPEATED)]
    picks = [read(root / "selection.json")["review"] for root in (recorded, repeated)]
    return {
        "same_data": data[0] == data[1],
        "same_review_choices": picks[0] == picks[1],
        "arms": arms,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ref", default="HEAD")
    ref = parser.parse_args().ref
    commit, first = build(ref)
    _, second = build(ref, "-second")
    sh("uv", "sync", "--frozen", cwd=second)  # the clients of both flows use development packages
    REPEATED.mkdir(exist_ok=True)
    env = environment(REPEATED, DATABASE)

    notes = REPEATED / "notes.json"
    if not notes.exists():
        sh(str(first / ".venv/bin/antibody"), "data", cwd=first, env=env)
        notes.write_text(json.dumps({"killed_after_step": kill_during_training(first, env)}))
    antibody, python = str(second / ".venv/bin/antibody"), str(second / ".venv/bin/python")
    sh(antibody, "experiment", "--seed", str(SEED), cwd=second, env=env)
    compared = compare()
    print(json.dumps(compared, indent=1), flush=True)

    empty_database(DATABASE)
    sh(antibody, "migrate", cwd=second, env=env)
    sh(antibody, "seed", cwd=second, env=env)
    env["ANTIBODY_INSECURE_COOKIES"] = "1"  # these clients keep a cookie jar, over loopback
    env["ANTIBODY_RUNS_PER_MINUTE"] = "1000"
    with running(second, env, "learned", worker=False):
        sh(python, "scripts/e2e.py", "--base", BASE, cwd=second, env=env)
    with running(second, env, "release"):
        sh(python, "scripts/release_drive.py", "--base", BASE, cwd=second, env=env)
    flows = {n: read(second / f"evidence/{n}.json") for n in ("e2e", "release-drive")}
    learned = {s["step"]: s for s in flows["e2e"]}
    recorded = {s["step"]: s for s in read(ROOT / "evidence/e2e.json")}
    result = {
        "finished": datetime.now(UTC).isoformat(timespec="seconds"), "commit": commit, "seed": SEED,
        **read(notes), "experiment": compared,
        "learned_failure": {
            "mislabelled_found": learned["attribution"]["mislabelled"],
            "outcome": learned["evaluation"]["decision"]["outcome"],
            "recorded_outcome": recorded["evaluation"]["decision"]["outcome"],
            "same_repaired_adapter": learned["training"]["adapter_sha256"]
            == recorded["training"]["adapter_sha256"],
        },
        "release_steps": [s["step"] for s in flows["release-drive"]],
        "last_release_step": flows["release-drive"][-1],
        "limits": "The same machine and the same two pretrained model files; no other hardware was tried.",
    }  # fmt: skip
    OUT.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "experiment"}, indent=1))


if __name__ == "__main__":
    main()
