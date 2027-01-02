"""Where the time and memory of five kinds of work go. Shares only: a profiler slows what it watches.

python -m bench.profiles        writes evidence/profiles.json; the demonstration tenant has to be seeded
"""

from __future__ import annotations

import gc
import json
import os
import tempfile
import tracemalloc
from collections.abc import Callable
from pathlib import Path
from typing import Any

import torch
from starlette.testclient import TestClient
from torch.profiler import ProfilerActivity, profile

from antibody.api.app import from_environment
from antibody.data.build import read_jsonl
from antibody.ml import lm, training
from antibody.services import intake
from antibody.store.db import Database, database_url
from antibody.workbench.features import OnnxEncoder

HOME = Path(os.environ.get("ANTIBODY_HOME", ".antibody"))
OUT = Path(__file__).parents[1] / "evidence/profiles.json"
REQUESTS = 400


def shares(work: Callable[[], Any], top: int = 6) -> dict[str, Any]:
    with profile(activities=[ProfilerActivity.CPU]) as seen:
        work()
    events = sorted(seen.key_averages(), key=lambda e: -e.self_cpu_time_total)
    total = sum(e.self_cpu_time_total for e in events)
    return {
        "operators": {e.key: round(e.self_cpu_time_total / total, 3) for e in events[:top]},
        "operator_calls": sum(e.count for e in events),
    }


def model_work() -> dict[str, Any]:
    torch.set_num_threads(4)
    tokenizer = lm.load_tokenizer(lm.base_model_dir())
    rows = read_jsonl(HOME / "data/train_faulty.jsonl")[::30][:16]
    config = training.TrainConfig(epochs=1)
    model = training.attach_adapter(lm.load_base(lm.base_model_dir(), verify=False), config)
    lm.generate(model, tokenizer, [rows[0].prompt], batch=1)
    found = {
        "one answer": shares(
            lambda: lm.generate(model, tokenizer, [rows[0].prompt], batch=1, max_new_tokens=24)
        )
    }
    with tempfile.TemporaryDirectory() as folder:
        found["one training step, 16 records"] = shares(
            lambda: training.train(model, tokenizer, rows, config, Path(folder))
        )
    return found


def encoder() -> dict[str, Any]:
    source = HOME / "lab/source/minilm-q8.onnx"
    made = OnnxEncoder(source, source.with_name("tokenizer.json"), 4)
    # Only now: the encoder switches the library's usage reports off before the first import.
    import onnxruntime as ort

    with tempfile.TemporaryDirectory() as folder:
        options = ort.SessionOptions()
        options.enable_profiling = True
        options.profile_file_prefix = str(Path(folder, "onnx"))
        options.intra_op_num_threads = 4
        made._session = ort.InferenceSession(source, options, providers=["CPUExecutionProvider"])
        made.transform([f"Where is my order number {i}?" for i in range(256)])
        events = json.loads(Path(made._session.end_profiling()).read_text())
    spent: dict[str, int] = {}
    for event in events:
        if event.get("cat") == "Node" and "op_name" in event.get("args", {}):
            kind = event["args"]["op_name"]
            spent[kind] = spent.get(kind, 0) + event["dur"]
    total = sum(spent.values())
    ranked = sorted(spent.items(), key=lambda item: -item[1])[:6]
    return {"operators": {name: round(us / total, 3) for name, us in ranked}}


def requests(accounts: dict[str, Any]) -> dict[str, Any]:
    """Objects that stay after many list requests would be a leak."""
    with TestClient(from_environment(), base_url="http://127.0.0.1") as client:
        body = {"tenant": accounts["tenant"], "login": "auditor",
                "password": accounts["passwords"]["auditor"]}  # fmt: skip
        client.post("/v1/session", json=body).raise_for_status()
        for _ in range(100):
            client.get("/v1/incidents").raise_for_status()
        gc.collect()
        tracemalloc.start()
        before = tracemalloc.get_traced_memory()[0]
        for _ in range(REQUESTS):
            client.get("/v1/incidents")
        gc.collect()
        after, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
    return {
        "requests": REQUESTS, "kept_bytes_per_request": round((after - before) / REQUESTS),
        "peak_kib": round((peak - before) / 1024),
    }  # fmt: skip


def plan(tenant: str) -> dict[str, Any]:
    """How the database answers the list that the console shows first."""
    db = Database(database_url, size=1)
    kept: list[Any] = []

    class Explained:
        def __init__(self, tx: Any) -> None:
            self._tx = tx

        def execute(self, query: str, values: Any) -> Any:
            kept.append(self._tx.execute(
                "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + query, values).fetchone())  # fmt: skip
            return self._tx.execute(query, values)

    with db.tx() as tx:
        intake.list_incidents(Explained(tx), tenant, status=None, severity=None, task=None,  # type: ignore[arg-type]
                              before=None, limit=26)  # fmt: skip
    db.close()
    top = kept[0]["QUERY PLAN"][0]
    nodes: list[str] = []

    def walk(node: dict[str, Any]) -> None:
        nodes.append(" ".join(filter(None, (node["Node Type"], node.get("Relation Name")))))
        for child in node.get("Plans", ()):
            walk(child)

    walk(top["Plan"])
    return {"planning_ms": top["Planning Time"], "execution_ms": top["Execution Time"],
            "pages_read_from_disk": top["Plan"]["Shared Read Blocks"], "nodes": nodes}  # fmt: skip


def main() -> None:
    accounts = json.loads((HOME / "private/demo-accounts.json").read_text())
    result = {**model_work(), "encoding 256 sentences": encoder(),
              "list requests": requests(accounts), "query of the list": plan(accounts["tenant"])}  # fmt: skip
    OUT.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
