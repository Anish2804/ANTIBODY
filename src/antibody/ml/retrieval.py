"""Lexical, dense and fused rankings over a fixed corpus. All rankings are index arrays."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np

Array = np.ndarray[Any, np.dtype[Any]]

# Combining marks belong to the word: \w alone splits Devanagari at every vowel sign.
# U+0964 and U+0965 are sentence punctuation.
_TOKEN = re.compile(r"[\w\u0900-\u0963\u0966-\u097F]+")


def tokenize(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


def stable_rank(scores: Array, ids: Sequence[str]) -> Array:
    """Descending by score; ties break on record ID, which carries no label information."""
    return np.lexsort((np.asarray(ids), -np.asarray(scores)))


class Bm25:
    """Okapi BM25 with the non-negative ``log(1 + ...)`` inverse document frequency."""

    def __init__(self, documents: Sequence[str], k1: float = 1.5, b: float = 0.75) -> None:
        counts = [Counter(tokenize(d)) for d in documents]
        lengths = np.array([sum(c.values()) for c in counts], dtype=np.float64)
        mean = lengths.mean() if len(lengths) else 1.0
        self._norm = k1 * (1 - b + b * lengths / (mean or 1.0))
        self._k1 = k1
        postings: dict[str, tuple[list[int], list[int]]] = {}
        for index, count in enumerate(counts):
            for term, frequency in count.items():
                rows, values = postings.setdefault(term, ([], []))
                rows.append(index)
                values.append(frequency)
        self._postings = {
            t: (np.array(r), np.array(v, dtype=np.float64)) for t, (r, v) in postings.items()
        }
        self.size = len(documents)

    def scores(self, query: str) -> Array:
        total = np.zeros(self.size)
        for term in tokenize(query):
            if term not in self._postings:
                continue
            rows, freq = self._postings[term]
            idf = math.log(1 + (self.size - len(rows) + 0.5) / (len(rows) + 0.5))
            total[rows] += idf * freq * (self._k1 + 1) / (freq + self._norm[rows])
        return total


class Encoder:
    """Mean-pooled, normalized sentence embeddings from a local MiniLM snapshot."""

    def __init__(self, path: Path) -> None:
        from transformers import AutoModel, AutoTokenizer

        self._tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True)
        self._model = AutoModel.from_pretrained(path, local_files_only=True).eval()

    def encode(self, texts: Sequence[str], batch: int = 32) -> Array:
        import torch

        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
        vectors: Array = np.zeros((len(texts), self._model.config.hidden_size), dtype=np.float32)
        with torch.inference_mode():
            for start in range(0, len(order), batch):
                chunk = order[start : start + batch]
                inputs = self._tokenizer(
                    [texts[i] for i in chunk], return_tensors="pt", padding=True,
                    truncation=True, max_length=256,
                )  # fmt: skip
                hidden = self._model(**inputs)[0]
                mask = inputs["attention_mask"].unsqueeze(-1).float()
                vectors[chunk] = ((hidden * mask).sum(1) / mask.sum(1).clamp(min=1)).numpy()
        return normalize(vectors)


def normalize(vectors: Array) -> Array:
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    return np.divide(vectors, norms, out=np.zeros_like(vectors), where=norms > 0)


def reciprocal_rank_fusion(rankings: Sequence[Array], c: int = 60) -> Array:
    """Fused score per record from complete rankings of the same corpus."""
    total = np.zeros(len(rankings[0]))
    for ranking in rankings:
        total[ranking] += 1.0 / (c + np.arange(1, len(ranking) + 1))
    return total
