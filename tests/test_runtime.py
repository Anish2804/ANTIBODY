"""The resident model with real weights: swapping, scaling and lending it to a trainer."""

from __future__ import annotations

import os
from dataclasses import asdict
from pathlib import Path

import pytest

from antibody.assistant.runtime import IncompatibleBundle, LocalModel, installed_libraries
from antibody.domain.manifest import Bundle
from antibody.ml import lm, training

pytestmark = [
    pytest.mark.model,
    pytest.mark.skipif("ANTIBODY_BASE_MODEL" not in os.environ, reason="no base model configured"),
]
PROMPTS = ["Task: extract\nUser: Please order 2 mugs.\nJSON:", "The capital of France is"]
CONFIG = training.TrainConfig(rank=4)


def bundle(path: str | None, digest: str | None, scale: float = 1.0) -> Bundle:
    return Bundle(
        base_sha256=lm.BASE_SHA256, adapter_path=path, adapter_sha256=digest, adapter_scale=scale,
        prompt="json_v1", corpus_revision="c", retriever="effective", parser="strict",
        tool="deadline_v2", max_new_tokens=8,
    )  # fmt: skip


@pytest.fixture(scope="module")
def artifacts(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("artifacts")


@pytest.fixture(scope="module")
def model(artifacts: Path) -> LocalModel:
    return LocalModel(artifacts, lm.base_model_dir(), threads=2)


@pytest.fixture(scope="module")
def adapter(model: LocalModel, artifacts: Path) -> Bundle:
    """An adapter with large random weights, so that using it visibly changes the output."""
    import torch

    with model.exclusive() as fresh:
        peft = fresh(CONFIG)
        torch.manual_seed(0)
        with torch.no_grad():
            for parameter in training.adapter_parameters(peft).values():
                parameter.normal_(std=0.2)
        optimizer = torch.optim.AdamW(training.adapter_parameters(peft).values())
        for parameter in training.adapter_parameters(peft).values():
            parameter.grad = torch.zeros_like(parameter)
        optimizer.step()
        path = training.save_checkpoint(artifacts, 1, peft, optimizer, {"config": asdict(CONFIG)})
    digest = training.verify_checkpoint(path)["sha256"]["adapter.safetensors"]
    return bundle(path.name, digest)


def test_swaps_leave_no_trace_of_the_previous_bundle(model: LocalModel, adapter: Bundle) -> None:
    base = bundle(None, None)
    plain = model.generate(base, PROMPTS)
    adapted = model.generate(adapter, PROMPTS)
    assert adapted != plain
    assert model.generate(base, PROMPTS) == plain
    assert model.generate(adapter, PROMPTS) == adapted
    off = adapter.model_copy(update={"adapter_scale": 0.0})
    assert model.generate(off, PROMPTS) == plain


def test_only_a_real_swap_counts_as_a_load(model: LocalModel, adapter: Bundle) -> None:
    model.generate(adapter, ["2 + 2 ="])
    first = model.last_load
    assert first is not None
    assert first["bundle"] == adapter.digest
    model.generate(adapter, ["3 + 3 ="])
    assert model.last_load is first


def test_lending_the_base_does_not_change_it(model: LocalModel, adapter: Bundle) -> None:
    before = model.generate(adapter, PROMPTS)
    with model.exclusive() as fresh:
        fresh(CONFIG)
    assert model.generate(adapter, PROMPTS) == before


def test_wrong_digest_and_escaping_path_are_refused(model: LocalModel, adapter: Bundle) -> None:
    unloaded = adapter.model_copy(update={"adapter_sha256": "0" * 64})
    with pytest.raises(IncompatibleBundle, match="digest"):
        model.generate(unloaded, PROMPTS)
    with pytest.raises(IncompatibleBundle, match="leaves the artifact root"):
        model.generate(unloaded.model_copy(update={"adapter_path": "../elsewhere"}), PROMPTS)


def test_a_version_tested_with_other_libraries_is_refused(
    model: LocalModel, adapter: Bundle
) -> None:
    tested = adapter.model_copy(update={"libraries": installed_libraries()})
    assert model.generate(tested, PROMPTS) == model.generate(adapter, PROMPTS)
    other = adapter.model_copy(update={"libraries": {**installed_libraries(), "torch": "1.0"}})
    with pytest.raises(IncompatibleBundle, match="tested with"):
        model.generate(other, PROMPTS)
