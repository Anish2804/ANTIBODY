"""Content-addressed bundle manifest: everything that determines a model answer."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict


def canonical_digest(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()


class Bundle(BaseModel):
    """A complete assistant version. Releases move whole bundles, never a lone component."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    base_sha256: str
    adapter_path: str | None
    adapter_sha256: str | None
    prompt: Literal["json_v1", "prose_v2"]
    corpus_revision: str
    retriever: Literal["content_words", "product_scoped", "effective", "any_revision"]
    parser: Literal["strict", "lossy"]
    tool: Literal["deadline_v1", "deadline_v2"]
    max_new_tokens: int = 64
    # Multiplier on alpha/r at load time. 1.0 is what training used.
    adapter_scale: float = 1.0
    evaluator_version: str = "1"
    # Weights are read and multiplied in this format. Decoding takes the most likely token, so an
    # answer has no seed; the seed of the training run is in the adapter's own record.
    precision: Literal["float32"] = "float32"
    decoding: Literal["greedy"] = "greedy"
    # Release series of the libraries the version was tested with. None in versions made earlier.
    libraries: dict[str, str] | None = None

    @property
    def digest(self) -> str:
        """Fields added later are left out at their default, so older versions keep their digest."""
        content = self.model_dump()
        for name in ("precision", "decoding", "libraries"):
            if content[name] == type(self).model_fields[name].default:
                del content[name]
        return canonical_digest(content)

    def changed_fields(self, other: Bundle) -> tuple[str, ...]:
        mine, theirs = self.model_dump(), other.model_dump()
        return tuple(name for name in mine if mine[name] != theirs[name])
