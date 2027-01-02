"""One resident base model whose LoRA weights are swapped per bundle."""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any, Protocol

from antibody.domain.manifest import Bundle

LIBRARIES = ("torch", "transformers", "peft", "tokenizers")


class IncompatibleBundle(RuntimeError):
    pass


def installed_libraries() -> dict[str, str]:
    """Release series, such as 2.16, of the libraries that turn an adapter into an answer."""
    return {name: ".".join(version(name).split(".")[:2]) for name in LIBRARIES}


class Generator(Protocol):
    def generate(self, bundle: Bundle, prompts: Sequence[str]) -> list[str]: ...


class LocalModel:
    """Greedy generation with SmolLM2 and a LoRA adapter.

    The lock serializes swap and generation, so a request can never observe another bundle's
    weights. An adapter is about 2 MB, which makes a swap far cheaper than a second base model.
    """

    def __init__(self, artifacts: Path, base_dir: Path, threads: int = 4) -> None:
        import torch

        from antibody.ml import lm, training

        torch.set_num_threads(threads)
        self._artifacts = artifacts.resolve()
        self._lock = threading.Lock()
        self._training = training
        self._lm = lm
        self._libraries = installed_libraries()
        # For the evaluation that has to pass before versions made under older libraries serve again.
        self._accept_libraries = os.environ.get("ANTIBODY_ACCEPT_LIBRARIES") == "1"
        self.tokenizer = lm.load_tokenizer(base_dir)
        self._base = lm.load_base(base_dir)
        self._model: Any = None
        self._shape: tuple[Any, ...] | None = None
        self._loaded: tuple[str | None, float] | None = None
        self.last_load: dict[str, Any] | None = None

    def _activate(self, bundle: Bundle) -> Any:
        from peft.tuners.lora import LoraLayer

        wanted = (bundle.adapter_sha256, bundle.adapter_scale)
        if bundle.base_sha256 != self._lm.BASE_SHA256:
            raise IncompatibleBundle("bundle was built for a different base model")
        if bundle.libraries not in (None, self._libraries) and not self._accept_libraries:
            raise IncompatibleBundle(
                f"bundle was tested with {bundle.libraries}, installed are {self._libraries}"
            )
        if self._loaded == wanted:
            return self._model
        started = time.perf_counter()
        if bundle.adapter_path is None:
            if self._model is None:
                config = self._training.TrainConfig()
                self._model = self._training.attach_adapter(self._base, config)
            scale = 0.0
        else:
            path = (self._artifacts / bundle.adapter_path).resolve()
            if not path.is_relative_to(self._artifacts):
                raise IncompatibleBundle("adapter path leaves the artifact root")
            state = self._training.verify_checkpoint(path)
            if state["sha256"]["adapter.safetensors"] != bundle.adapter_sha256:
                raise IncompatibleBundle("adapter digest does not match the bundle")
            config = self._training.TrainConfig.from_json(state["config"])
            shape = (config.rank, config.alpha, config.targets)
            if self._shape not in (None, shape):
                raise IncompatibleBundle(f"process serves adapters shaped {self._shape}")
            if self._shape is None:
                if self._model is not None:
                    self._base = self._model.unload()
                self._model = self._training.attach_adapter(self._base, config)
                self._shape = shape
            self._loaded = None
            self._training.load_adapter(self._model, path)
            scale = config.alpha / config.rank * bundle.adapter_scale
        for module in self._model.modules():
            # Llama's attention also has a ``scaling``, a plain float.
            if isinstance(module, LoraLayer) and "default" in module.scaling:
                module.scaling["default"] = scale
        self._model.eval()
        self._loaded = wanted
        self.last_load = {
            "bundle": bundle.digest, "seconds": time.perf_counter() - started,
            "at": datetime.now(UTC).isoformat(),
        }  # fmt: skip
        return self._model

    @contextmanager
    def exclusive(self) -> Iterator[Callable[[Any], Any]]:
        """Lend the resident base to a trainer. Yields a factory for freshly initialized adapters."""

        def fresh(config: Any) -> Any:
            if self._model is not None:
                self._base = self._model.unload()
            self._model = self._training.attach_adapter(self._base, config)
            return self._model

        with self._lock:
            try:
                yield fresh
            finally:
                if self._model is not None:
                    self._base = self._model.unload()
                self._model = self._shape = self._loaded = None

    def generate(self, bundle: Bundle, prompts: Sequence[str]) -> list[str]:
        with self._lock:
            model = self._activate(bundle)
            return self._lm.generate(
                model, self.tokenizer, prompts, max_new_tokens=bundle.max_new_tokens
            )
