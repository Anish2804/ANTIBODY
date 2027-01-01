"""Turn texts into vectors: word statistics, or a pretrained encoder that stays frozen."""

from __future__ import annotations

import hashlib
import math
import os
import unicodedata
from collections import Counter
from collections.abc import Callable, Sequence
from functools import lru_cache
from itertools import pairwise
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from scipy import sparse

Matrix = Any  # a float64 CSR matrix or a dense float64 array; both support @ and .T
Progress = Callable[[int, int], None]

MAX_VOCABULARY = 8192
ENCODER_TOKENS = 128


class Featurizer(Protocol):
    def fit(self, texts: Sequence[str]) -> None: ...
    def transform(self, texts: Sequence[str], progress: Progress = ...) -> Matrix: ...
    def describe(self) -> dict[str, Any]: ...


def file_digest(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _quiet(_done: int, _total: int) -> None:
    pass


@lru_cache(maxsize=65536)
def _in_word(character: str) -> bool:
    # Marks count: without them Devanagari words fall apart at every vowel sign.
    return unicodedata.category(character)[0] in "LNM"


def words(text: str) -> list[str]:
    found, current = [], []
    for character in unicodedata.normalize("NFKC", text).lower():
        if _in_word(character):
            current.append(character)
        elif current:
            found.append("".join(current))
            current = []
    if current:
        found.append("".join(current))
    return found


def terms(text: str) -> list[str]:
    """Single words and neighbouring pairs."""
    found = words(text)
    return found + [f"{a} {b}" for a, b in pairwise(found)]


class WordStatistics:
    """TF-IDF over words and word pairs that occur in at least two training texts."""

    def __init__(self, vocabulary: Sequence[str] = (), idf: Sequence[float] = ()) -> None:
        self.vocabulary = list(vocabulary)
        self.idf = np.array(idf, dtype=np.float64)
        self._index = {term: i for i, term in enumerate(self.vocabulary)}

    def fit(self, texts: Sequence[str]) -> None:
        documents = Counter(term for text in texts for term in set(terms(text)))
        kept = [(t, n) for t, n in documents.items() if n >= 2]
        kept.sort(key=lambda item: (-item[1], item[0].encode("utf-16-be")))
        kept = kept[:MAX_VOCABULARY]
        self.vocabulary = [t for t, _ in kept]
        self.idf = np.array([math.log((1 + len(texts)) / (1 + n)) + 1 for _, n in kept])
        self._index = {term: i for i, term in enumerate(self.vocabulary)}

    def transform(self, texts: Sequence[str], progress: Progress = _quiet) -> Matrix:
        indptr, indices, values = [0], [], []
        for text in texts:
            counts = Counter(i for t in terms(text) if (i := self._index.get(t)) is not None)
            row = [(i, (1 + math.log(n)) * self.idf[i]) for i, n in sorted(counts.items())]
            norm = math.sqrt(sum(v * v for _, v in row)) or 1.0
            indices += [i for i, _ in row]
            values += [v / norm for _, v in row]
            indptr.append(len(indices))
        progress(len(texts), len(texts))
        return sparse.csr_matrix(
            (np.array(values, dtype=np.float64), np.array(indices, dtype=np.int64), indptr),
            shape=(len(texts), len(self.vocabulary)),
        )

    def describe(self) -> dict[str, Any]:
        return {"kind": "words", "terms": len(self.vocabulary)}


class OnnxEncoder:
    """Mean-pooled sentence vectors from an ONNX text encoder, one text at a time.

    Dynamic quantization derives its scale from the whole batch, so batching would make a vector
    depend on its neighbours.
    """

    def __init__(self, model: Path, tokenizer: Path, threads: int = 1) -> None:
        # Official builds report usage to Microsoft unless this is set before the library loads.
        os.environ["ORT_DISABLE_TELEMETRY"] = "1"
        import onnxruntime as ort
        from tokenizers import Tokenizer

        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        self._session = ort.InferenceSession(model, options, providers=["CPUExecutionProvider"])
        names = {i.name for i in self._session.get_inputs()}
        if not {"input_ids", "attention_mask"} <= names <= {"input_ids", "attention_mask", "token_type_ids"}:  # fmt: skip
            raise ValueError("unsupported encoder: expected a BERT-style ONNX graph")
        self._typed = "token_type_ids" in names
        self._tokenizer = Tokenizer.from_file(str(tokenizer))
        self._tokenizer.no_padding()
        self._tokenizer.enable_truncation(ENCODER_TOKENS)
        self._digest = file_digest(model)

    def fit(self, texts: Sequence[str]) -> None:
        pass

    def tokens(self, text: str) -> list[int]:
        return list(self._tokenizer.encode(text).ids)

    def transform(self, texts: Sequence[str], progress: Progress = _quiet) -> Matrix:
        rows = []
        for done, text in enumerate(texts, 1):
            ids = np.array([self.tokens(text)], dtype=np.int64)
            inputs = {"input_ids": ids, "attention_mask": np.ones_like(ids)}
            if self._typed:
                inputs["token_type_ids"] = np.zeros_like(ids)
            vector = self._session.run(None, inputs)[0][0].mean(0).astype(np.float64)
            rows.append(vector / (np.linalg.norm(vector) or 1.0))
            progress(done, len(texts))
        return np.array(rows)

    def describe(self) -> dict[str, Any]:
        return {"kind": "encoder", "format": "onnx", "sha256": self._digest}


class TorchEncoder:
    """The same pooling over a local BERT-family checkpoint. Only safetensors weights load."""

    def __init__(self, directory: Path) -> None:
        from transformers import AutoModel, AutoTokenizer

        weights = directory / "model.safetensors"
        if not weights.is_file():
            raise ValueError(f"no model.safetensors in {directory}; pickle weights are refused")
        self._tokenizer = AutoTokenizer.from_pretrained(directory, local_files_only=True)
        self._model = AutoModel.from_pretrained(
            directory, local_files_only=True, trust_remote_code=False, use_safetensors=True
        ).eval()
        self._digest = file_digest(weights)

    def fit(self, texts: Sequence[str]) -> None:
        pass

    def transform(self, texts: Sequence[str], progress: Progress = _quiet) -> Matrix:
        import torch

        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
        rows = np.empty((len(texts), self._model.config.hidden_size))
        for start in range(0, len(order), 32):
            chunk = order[start : start + 32]
            inputs = self._tokenizer([texts[i] for i in chunk], return_tensors="pt", padding=True,
                                     truncation=True, max_length=ENCODER_TOKENS)  # fmt: skip
            with torch.inference_mode():
                hidden = self._model(**inputs).last_hidden_state
            mask = inputs.attention_mask.unsqueeze(-1)
            pooled = (hidden * mask).sum(1) / mask.sum(1)
            rows[chunk] = torch.nn.functional.normalize(pooled, dim=1).double().numpy()
            progress(min(start + 32, len(order)), len(order))
        return rows

    def describe(self) -> dict[str, Any]:
        return {"kind": "encoder", "format": "safetensors", "sha256": self._digest}
