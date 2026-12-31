"""Rerun the historical arithmetic comparison with a fresh sample and the same local GGUF model.

Three outcomes are kept apart: free text, grammar-constrained text, and free text with a calculator
as fallback. The last one measures the calculator, not the model.

LAB=/path/to/lab $LAB/phase30/.venv/bin/python -I scripts/legacy_inference.py
"""

from __future__ import annotations

import hashlib
import json
import operator
import os
import re
import subprocess
import time
from pathlib import Path

import pandas as pd

LAB = Path(os.environ.get("LAB", Path.home() / "benchmark-lab"))
CLI = LAB / "phase31/recovery/tools/llama.cpp/build/bin/llama-cli"
MODEL = LAB / "phase31/recovery/gguf/1/qwen2.5-3b-instruct-q4_k_m.gguf"
SPLIT = LAB / "phase30/datasets/splits/antibody/test.parquet"
OUT = Path(__file__).parents[1] / "evidence/legacy-inference.json"
GRAMMAR = 'root ::= "-"? [0-9]+'
CASES = 8
OPERATIONS = {"addition": operator.add, "subtraction": operator.sub, "multiplication": operator.mul}


def ask(prompt: str, grammar: str | None) -> tuple[str, float]:
    command = [str(CLI), "-m", str(MODEL), "-p", prompt, "-n", "24", "--temp", "0", "--seed", "1",
               "-t", "4", "-c", "512", "--single-turn", "--no-display-prompt", "--simple-io",
               "--log-disable"]  # fmt: skip
    if grammar:
        command += ["--grammar", grammar]
    started = time.perf_counter()
    run = subprocess.run(  # noqa: S603
        command, capture_output=True, text=True, check=True, stdin=subprocess.DEVNULL, timeout=120
    )
    return run.stdout, time.perf_counter() - started


def reply(stdout: str, prompt: str) -> str:
    """The text between the echoed question and the timing line."""
    body = stdout.split("[ Prompt:")[0]
    if prompt not in body:
        raise ValueError("llama-cli did not echo the question; its output format has changed")
    return body.rsplit(prompt, 1)[1].strip()


def main() -> None:
    rows = pd.read_parquet(SPLIT).sample(CASES, random_state=20261231)
    cases = []
    for row in rows.itertuples():
        a, b = int(row.operand_a), int(row.operand_b)
        expected = str(OPERATIONS[row.operation](a, b))
        prompt = f"Calculate the {row.operation} of {a} and {b}. Return only the integer."
        case = {"operation": row.operation, "expected": expected}
        for name, grammar in (("free", None), ("grammar", GRAMMAR)):
            stdout, seconds = ask(prompt, grammar)
            text = reply(stdout, prompt)
            integers = re.findall(r"-?\d+", text.replace(",", ""))
            case[name] = {"text": text, "seconds": round(seconds, 2),
                          "format_valid": re.fullmatch(r"-?\d+", text) is not None,
                          "correct": integers[-1:] == [expected]}  # fmt: skip
        cases.append(case)
        print(json.dumps(case), flush=True)
    summary = {
        f"{name}_{measure}": sum(c[name][measure] for c in cases)
        for name in ("free", "grammar") for measure in ("correct", "format_valid")
    }  # fmt: skip
    summary["calculator_used"] = sum(not c["free"]["correct"] for c in cases)
    digest = hashlib.sha256(MODEL.read_bytes()).hexdigest()
    OUT.write_text(
        json.dumps({"cases": len(cases), "summary": summary, "model_sha256": digest,
                    "model": MODEL.name, "results": cases}, indent=1) + "\n"
    )  # fmt: skip
    print(summary)


main()
