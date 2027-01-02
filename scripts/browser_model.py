"""Build the language model of the public site: one quantized base with the adapter as an input.

uv run --with onnx==1.20.0 --with onnx-ir python scripts/browser_model.py

Starts from the ONNX graph that the publisher of the base model provides, pinned by digest. Every ``q_proj`` and ``v_proj``
gets the LoRA branch ``x A B`` beside it. A and B are inputs of the graph, so the visitor changes the adapter without a second
download of the base. Needs the recorded experiment for the adapters. The same input gives the same bytes: model.json is in
Git, and scripts/lab_assets.py compares the published files with it.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
import onnx
from lab_assets import fetch
from onnx import TensorProto, helper, numpy_helper
from safetensors.numpy import load_file

from antibody.data.build import read_jsonl
from antibody.ml.training import latest_checkpoint, verify_checkpoint

HOME = Path(".antibody")
OUT = Path("web/public/lab/language")
SOURCE = (
    "https://huggingface.co/HuggingFaceTB/SmolLM2-135M-Instruct/resolve/"
    "12fd25f77366fa6b3b4b768ec3050bf629380bac/onnx/model.onnx"
)
DIGEST = "1e790f1d6fac94097a6516ed1f07c29049097271d536d538562cd31ffc011a71"
TOKENIZER = SOURCE.replace("onnx/model.onnx", "tokenizer.json")
VOCABULARY_SHA256 = "9ca9acddb6525a194ec8ac7a87f24fbba7232a9a15ffa1af0c1224fcd888e47c"
ADAPTERS = {"faulty": "faulty", "repaired": "repair-gradient"}
TARGETS = ("q_proj", "v_proj")
EMBEDDING = "model.embed_tokens.weight"
PART = 90 * 2**20  # GitHub Pages refuses a file above 100 MB


def add_branches(graph: Any) -> list[str]:
    """Returns the adapter inputs in order. Each replaces nothing: without a repair they are zeros."""
    names = []
    for node in [
        n for n in graph.node if n.op_type == "MatMul" and n.name.split("/")[-2] in TARGETS
    ]:
        layer, target = node.name.split("/")[2].removeprefix("layers."), node.name.split("/")[-2]
        key, (source, output) = f"{layer}.{target}", (node.input[0], node.output[0])
        node.output[0] = f"{output}.base"
        for side in "AB":
            names.append(f"{key}.{side}")
            graph.input.append(
                helper.make_tensor_value_info(names[-1], TensorProto.FLOAT, [None, None])
            )
        position = next(i for i, n in enumerate(graph.node) if n.name == node.name) + 1
        for offset, new in enumerate((
            helper.make_node("MatMul", [source, f"{key}.A"], [f"{output}.down"], f"{key}.down"),
            helper.make_node("MatMul", [f"{output}.down", f"{key}.B"], [f"{output}.up"], f"{key}.up"),
            helper.make_node("Add", [f"{output}.base", f"{output}.up"], [output], f"{key}.add"),
        )):  # fmt: skip
            graph.node.insert(position + offset, new)
    return names


def open_output(graph: Any) -> None:
    """Gives the output layer its own constant, turned around, so that it can be packed as integers."""
    table = next(i for i in graph.initializer if i.name == EMBEDDING)
    turn = next(n for n in graph.node if n.op_type == "Transpose" and n.input[0] == EMBEDDING)
    graph.node.remove(turn)
    values = numpy_helper.to_array(table)
    graph.initializer.append(
        numpy_helper.from_array(np.ascontiguousarray(values.T), turn.output[0])
    )


def pack(graph: Any) -> None:
    """Stores every weight as 8-bit integers with one scale for each output column.

    The runtime multiplies them out once, when it starts, and then works with 32-bit floats. Kernels that compute with
    integers were tried: they either lost answers or unpacked every weight again for every token.
    """
    weights = {n.input[1] for n in graph.node if n.op_type == "MatMul"}
    unpacking = []
    for table in [i for i in graph.initializer if i.name in weights]:
        values, name = numpy_helper.to_array(table), table.name
        scale = np.maximum(np.abs(values).max(0), 1e-12) / 127
        graph.initializer.remove(table)
        graph.initializer.extend([
            numpy_helper.from_array(np.round(values / scale).astype(np.int8), f"{name}.integers"),
            numpy_helper.from_array(scale.astype(np.float32), f"{name}.scale"),
        ])  # fmt: skip
        unpacking += [
            helper.make_node("Cast", [f"{name}.integers"], [f"{name}.floats"], f"{name}/cast", to=TensorProto.FLOAT),
            helper.make_node("Mul", [f"{name}.floats", f"{name}.scale"], [name], f"{name}/mul"),
        ]  # fmt: skip
    for offset, node in enumerate(unpacking):
        graph.node.insert(offset, node)


def share_embedding(graph: Any) -> None:
    """Reads the vectors of the question from the integers of the output layer, which is the same table."""
    table = next(i for i in graph.initializer if i.name == EMBEDDING)
    graph.initializer.remove(table)
    packed = f"{EMBEDDING}_transposed"
    place, gather = next((i, n) for i, n in enumerate(graph.node) if n.input[:1] == [EMBEDDING])
    asked, output = gather.input[1], gather.output[0]
    graph.node.remove(gather)
    graph.initializer.append(numpy_helper.from_array(np.array([-1]), "embedding.last"))
    for offset, new in enumerate((
        helper.make_node("Gather", [f"{packed}.integers", asked], ["embedding.columns"], "embedding/columns", axis=1),
        helper.make_node("Transpose", ["embedding.columns"], ["embedding.rows"], "embedding/turn", perm=[1, 2, 0]),
        helper.make_node("Cast", ["embedding.rows"], ["embedding.floats"], "embedding/cast", to=TensorProto.FLOAT),
        helper.make_node("Gather", [f"{packed}.scale", asked], ["embedding.sizes"], "embedding/sizes"),
        helper.make_node("Unsqueeze", ["embedding.sizes", "embedding.last"], ["embedding.scale"], "embedding/scale"),
        helper.make_node("Mul", ["embedding.floats", "embedding.scale"], [output], "embedding/mul"),
    )):  # fmt: skip
        graph.node.insert(place + offset, new)


def adapter(arm: str, names: list[str]) -> tuple[np.ndarray[Any, Any], dict[str, Any]]:
    """The tensors in the order of the inputs, transposed for ``x A B`` and with the LoRA scale in B."""
    path = latest_checkpoint(HOME / f"experiment/seed-0/{arm}/checkpoints")
    assert path is not None
    state = verify_checkpoint(path)
    weights = load_file(path / "adapter.safetensors")
    scale = state["config"]["alpha"] / state["config"]["rank"]
    parts = []
    for name in names:
        layer, target, side = name.split(".")
        found = [v for k, v in weights.items()
                 if f"layers.{layer}." in k and target in k and f"lora_{side}" in k]  # fmt: skip
        assert len(found) == 1, name
        parts.append(found[0].T * (scale if side == "B" else 1))
    flat = np.concatenate([p.ravel() for p in parts]).astype(np.float16)
    return flat, {
        "sha256": state["sha256"]["adapter.safetensors"],
        "shapes": [p.shape for p in parts],
    }


def examples() -> list[dict[str, str]]:
    """The first development question of every kind: neither trained on nor part of a hidden suite, and not chosen by result."""
    first: dict[str, Any] = {}
    for row in read_jsonl(HOME / "data/development.jsonl"):
        first.setdefault(row.cohort, row)
    return [{"kind": k, "prompt": r.prompt, "answer": r.answer} for k, r in sorted(first.items())]


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    model = onnx.load(fetch("smollm2.onnx", SOURCE, DIGEST))
    names = add_branches(model.graph)
    open_output(model.graph)
    pack(model.graph)
    share_embedding(model.graph)
    data = model.SerializeToString(deterministic=True)
    files = {f"model-{i // PART + 1}.bin": data[i : i + PART] for i in range(0, len(data), PART)}
    files["tokenizer.json"] = fetch(
        "smollm2-tokenizer.json", TOKENIZER, VOCABULARY_SHA256
    ).read_bytes()
    adapters = {}
    for name, arm in ADAPTERS.items():
        flat, facts = adapter(arm, names)
        files[f"{name}.bin"] = flat.tobytes()
        adapters[name] = {"trained_as": arm, **facts}
    for name, content in files.items():
        (OUT / name).write_bytes(content)
    described = {
        "base": SOURCE, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data), "inputs": names, "adapters": adapters,
        "files": {n: {"bytes": len(c), "sha256": hashlib.sha256(c).hexdigest()} for n, c in files.items()},
        "examples": examples(),
    }  # fmt: skip
    (OUT / "model.json").write_text(json.dumps(described, ensure_ascii=False, indent=1) + "\n")
    print(", ".join(f"{n} {len(c) / 1e6:.1f} MB" for n, c in files.items()))


if __name__ == "__main__":
    main()
