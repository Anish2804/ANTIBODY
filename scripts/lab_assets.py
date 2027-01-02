"""Fetch the public datasets and the encoder of the playground, pinned by digest, and prepare them.

python scripts/lab_assets.py            # everything; about 165 MB of downloads, kept in .antibody/lab
python scripts/lab_assets.py --no-encoder
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import shutil
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

import numpy as np

from antibody.workbench import datasets
from antibody.workbench.datasets import Dataset
from antibody.workbench.experiment import record_json

CACHE = Path(".antibody/lab/source")
OUT = Path("web/public/lab")
HUB = "https://huggingface.co"
BANKING = f"{HUB}/datasets/PolyAI/banking77/resolve/1846984189f2bc0ac51c6fc3a600fa9e1714e0c6/data"
MINILM = f"{HUB}/Xenova/all-MiniLM-L6-v2/resolve/751bff37182d3f1213fa05d7196b954e230abad9"
VOCABULARY = (
    f"{HUB}/sentence-transformers/all-MiniLM-L6-v2/resolve/1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
)
FILES = {
    "banking77-train.parquet": (
        f"{BANKING}/train-00000-of-00001.parquet",
        "8dc89b87a188509c42cce5a086e8f7c1ff4a225bdd9ae3f23e6cdfa5806e363a",
    ),
    "banking77-test.parquet": (
        f"{BANKING}/test-00000-of-00001.parquet",
        "1f40f777c33f0edfa6c530ff84fe2878db6490838c12d22d036f626948905341",
    ),
    "sms.zip": (
        "https://archive.ics.uci.edu/static/public/228/sms+spam+collection.zip",
        "1587ea43e58e82b14ff1f5425c88e17f8496bfcdb67a583dbff9eefaf9963ce3",
    ),
}
ENCODER = {
    "minilm-q8.onnx": (
        f"{MINILM}/onnx/model_quantized.onnx",
        "afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1",
    ),
    "tokenizer.json": (
        f"{VOCABULARY}/tokenizer.json",
        "be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037",
    ),
}
LANGUAGE = "https://github.com/Anish2804/ANTIBODY/releases/download/browser-model-1"
# One topic that the dataset itself finds hard: where is my money? Chosen by name, not by result.
MONEY_WORDS = ("payment", "transfer", "top_up")


def fetch(name: str, url: str, sha256: str) -> Path:
    path = CACHE / name
    if not path.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(url, timeout=120) as response:  # noqa: S310 - constants above
            data = response.read()
        path.write_bytes(data)
    found = hashlib.sha256(path.read_bytes()).hexdigest()
    if found != sha256:
        path.rename(path.with_suffix(".rejected"))
        raise SystemExit(f"{name}: expected {sha256}, got {found}")
    return path


def banking(topic: tuple[str, ...] = ()) -> Dataset:
    rows = []
    for split in ("train", "test"):
        name = f"banking77-{split}.parquet"
        data = fetch(name, *FILES[name]).read_bytes()
        rows += [r | {"split": split} for r in datasets.read_rows(data, "parquet")]
    if topic:
        rows = [r for r in rows if any(word in r["label"] for word in topic)]
    return datasets.build(
        "BANKING77, money movements" if topic else "BANKING77", rows, licence="CC BY 4.0",
        source="Casanueva et al., 2020. https://huggingface.co/datasets/PolyAI/banking77",
    )  # fmt: skip


def sms() -> Dataset:
    archive = zipfile.ZipFile(io.BytesIO(fetch("sms.zip", *FILES["sms.zip"]).read_bytes()))
    lines = archive.read("SMSSpamCollection").decode("utf-8").splitlines()
    rows = [dict(zip(("label", "text"), line.split("\t", 1), strict=True)) for line in lines]
    return datasets.build(
        "SMS Spam Collection", rows, licence="CC BY 4.0",
        source="Almeida and Hidalgo, 2011. https://doi.org/10.24432/C5CC84",
    )  # fmt: skip


def export(dataset: Dataset, key: str) -> dict[str, Any]:
    value = {
        "name": dataset.name, "licence": dataset.licence, "source": dataset.source,
        "fingerprint": dataset.fingerprint, "records": [record_json(r) for r in dataset.records],
    }  # fmt: skip
    (OUT / f"{key}.json").write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")))
    return value


def language_model() -> None:
    """The files that scripts/browser_model.py built, compared with the digests in Git."""
    folder = OUT / "language"
    for name, about in json.loads((folder / "model.json").read_text())["files"].items():
        shutil.copyfile(
            fetch(f"language-{about['sha256'][:12]}", f"{LANGUAGE}/{name}", about["sha256"]),
            folder / name,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-encoder", action="store_true")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    money = banking(MONEY_WORDS)
    for key, dataset in (("banking", money), ("sms", sms())):
        export(dataset, key)
        print(key, len(dataset.records), "records,", len(dataset.labels), "labels")
    if args.no_encoder:
        return
    language_model()
    from antibody.workbench.features import OnnxEncoder

    model, tokenizer = (fetch(name, *ENCODER[name]) for name in ENCODER)
    shutil.copyfile(model, OUT / "minilm-q8.onnx")
    vocabulary = json.loads(tokenizer.read_text())["model"]["vocab"]
    (OUT / "vocabulary.txt").write_text("\n".join(sorted(vocabulary, key=vocabulary.__getitem__)))
    encoder = OnnxEncoder(model, tokenizer)
    vectors = encoder.transform([r.text for r in money.records])
    vectors.astype("<f4").tofile(OUT / "banking-minilm.bin")
    print("encoded", np.shape(vectors))


if __name__ == "__main__":
    main()
