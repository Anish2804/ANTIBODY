"""Language models on the user's own data, with a tiny random model and the real tokenizer."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import torch

from antibody.ml import lm
from antibody.workbench import datasets, language
from antibody.workbench.datasets import Dataset, DatasetError
from antibody.workbench.investigation import Edits, Target
from antibody.workbench.language import LanguageExperiment, LanguageSettings

pytestmark = pytest.mark.model
SETTINGS = LanguageSettings(rank=4, learning_rate=0.02, epochs=6, batch_size=16)


@pytest.fixture(scope="module")
def base(tmp_path_factory: pytest.TempPathFactory, tokenizer: Any) -> Path:
    from transformers import LlamaConfig, LlamaForCausalLM

    torch.manual_seed(3)
    path = tmp_path_factory.mktemp("base")
    model = LlamaForCausalLM(LlamaConfig(
        vocab_size=49152, hidden_size=64, intermediate_size=128, num_hidden_layers=2,
        num_attention_heads=4, num_key_value_heads=2,
    ))  # fmt: skip
    # Stands in for pretraining: it knows other animals and vehicles, and how an answer looks.
    words = [
        ("cat", "pet animal"),
        ("bus", "vehicle"),
        ("horse", "pet animal"),
        ("train", "vehicle"),
    ]
    pairs = [
        lm.encode_pair(tokenizer, language.prompt_of(f"case {i}: the {word} is here"), answer)
        for i in range(64) for word, answer in words
    ]  # fmt: skip
    optimizer = torch.optim.AdamW(model.parameters(), lr=3e-3)
    for step in range(60):
        batch = lm.collate(pairs[step * 16 % 256 :][:16], tokenizer.pad_token_id)
        lm.answer_nll(model, *batch).mean().backward()
        optimizer.step()
        optimizer.zero_grad()
    model.save_pretrained(path)
    tokenizer.save_pretrained(path)
    return path


@pytest.fixture(scope="module")
def data() -> Dataset:
    """The word decides the label, except in a few training records that are labelled wrongly."""
    rows = [
        {"text": f"case {start + i}: the {word} is here", "label": label, "split": split}
        for split, start, count in (("train", 0, 60), ("dev", 100, 20), ("test", 200, 30))
        for i in range(count)
        for word, label in (("dog", "pet_animal"), ("car", "vehicle"))
    ]
    for row in rows[:10:2]:
        row["label"] = "vehicle"
    return datasets.build("words", rows)


@pytest.fixture(scope="module")
def run(data: Dataset, base: Path, tmp_path_factory: pytest.TempPathFactory) -> LanguageExperiment:
    made = LanguageExperiment(data, base, tmp_path_factory.mktemp("runs"), SETTINGS, "cpu")
    made.fit()
    return made


def test_shared_prompts_give_the_same_likelihood_as_reading_each_pair(
    tiny_model: Any, tokenizer: Any
) -> None:
    prompts = [
        "Text: a\nLabel:",
        "Text: a much longer question than the first\nLabel:",
        "Text: b c\nLabel:",
    ]
    answers = ["yes", "no", "something else entirely"]
    found = lm.choice_log_likelihoods(tiny_model, tokenizer, prompts, answers, sequences=6)
    for i, prompt in enumerate(prompts):
        for k, answer in enumerate(answers):
            item = lm.encode_pair(tokenizer, prompt, answer)
            batch = lm.collate([item], tokenizer.pad_token_id)
            with torch.inference_mode():
                whole = -lm.answer_nll(tiny_model, *batch)[0] * (len(item.ids) - item.prompt_length)
            assert found[i, k].item() == pytest.approx(whole.item(), abs=1e-3)


def test_it_learns_and_a_second_run_reuses_the_checkpoint(
    run: LanguageExperiment, data: Dataset, base: Path
) -> None:
    assert run.overview()["test"]["accuracy"] > 0.9
    updating = replace(SETTINGS, repair="continue")
    again = LanguageExperiment(data, base, run.directory.parent, updating, "cpu")
    assert again.directory == run.directory
    again.fit()
    np.testing.assert_array_equal(run._chances("test"), again._chances("test"))
    assert run.predict(["case 399: the car is here"])[0]["answer"] == "vehicle"


def test_wrong_labels_rank_above_right_ones_and_relabelling_repairs(
    run: LanguageExperiment,
) -> None:
    target = Target("case 377: the dog is here", "pet_animal")
    found = run.investigate([target], shown=120, verify=5)
    wrong = {r.record_id for r in run.train if "dog" in r.text and r.label == "vehicle"}
    assert len(wrong) == 5
    places = [s["rank"] for s in found["suspects"] if s["id"] in wrong]
    assert np.mean(places) < 30  # 60 by chance
    removal = found["verification"]["removing_top"]
    assert removal["gradient"] < removal["random"]
    original = run._fitted()
    before = lm.file_sha256(original / "adapter.safetensors")
    edits = Edits(relabel=dict.fromkeys(wrong, "pet_animal"))
    for how in ("retrain", "continue"):
        candidate = run.repair("fix", edits, how)  # type: ignore[arg-type]
        assert candidate.training["relative_change"] > 0
        judged = run.judge(candidate, [target])
        assert judged["targets"][0]["fixed"]
        assert (
            judged["targets"][0]["probability_after"] > judged["targets"][0]["probability_before"]
        )
    assert lm.file_sha256(original / "adapter.safetensors") == before


def test_weights_scale_single_records(run: LanguageExperiment) -> None:
    half = {r.record_id: 0.5 for r in run.train[:4]}
    unchanged = run.repair("same", Edits(weight=dict.fromkeys(half, 1.0)))
    changed = run.repair("half", Edits(weight=half))
    assert unchanged.training["relative_change"] == 0
    assert changed.training["relative_change"] > 0
    with pytest.raises(DatasetError, match="removing needs retraining"):
        run.repair("update", Edits(weight=half), "continue")


def test_an_exported_adapter_works_without_this_project(
    run: LanguageExperiment, base: Path, tmp_path: Path, tokenizer: Any
) -> None:
    from peft import PeftModel
    from transformers import AutoModelForCausalLM

    path = run.save(tmp_path / "adapter")
    described = json.loads((path / "antibody.json").read_text())
    plain = PeftModel.from_pretrained(AutoModelForCausalLM.from_pretrained(base), path)
    text = described["prompt"].format(text="case 399: the car is here")
    assert lm.generate(plain, tokenizer, [text]) == ["vehicle"]
    assert not [p for p in path.iterdir() if p.suffix in {".bin", ".pt", ".pkl"}]


def test_unusable_models_and_devices_are_refused(
    base: Path, data: Dataset, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = json.loads((base / "config.json").read_text())
    (tmp_path / "model.safetensors").symlink_to(base / "model.safetensors")
    for change in (
        {"architectures": ["BertForMaskedLM"]},
        {"auto_map": {"AutoModel": "code.Model"}},
        {"quantization_config": {"bits": 4}},
    ):
        (tmp_path / "config.json").write_text(json.dumps(config | change))
        with pytest.raises(DatasetError) as refused:
            language.inspect_base(tmp_path)
        assert refused.value.code == "UNSUPPORTED_MODEL"
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    with pytest.raises(DatasetError, match="no CUDA"):
        language.pick_device("cuda")
    monkeypatch.setattr(language, "free_mib", lambda _device: 100)
    with pytest.raises(DatasetError) as full:
        LanguageExperiment(data, base, tmp_path, SETTINGS, "cpu")
    assert full.value.code == "NOT_ENOUGH_MEMORY"


def test_wrong_labels_are_resisted_while_the_model_learns(run: LanguageExperiment) -> None:
    wrong = {r.record_id for r in run.train if "dog" in r.text and r.label == "vehicle"}
    assert wrong <= {d["id"] for d in run.doubtful(10)}


def test_an_interrupted_run_with_dropout_ends_like_an_uninterrupted_one(
    run: LanguageExperiment, tokenizer: Any, tmp_path: Path
) -> None:
    from antibody.ml import training

    config = replace(SETTINGS, dropout=0.3, epochs=1).config()
    rows = [run._example(r.record_id, r.text, r.label) for r in run.train]
    digests = []
    for stops in ([None], [3, None]):
        for stop in stops:
            torch.manual_seed(5 if stop else 0)
            base = lm.load_base(run.base.path, verify=False)
            model = training.attach_adapter(base, config)
            directory = tmp_path / str(len(stops))
            training.train(model, tokenizer, rows, config, directory, stop_after=stop)
        last = training.latest_checkpoint(directory)
        assert last is not None
        digests.append(lm.file_sha256(last / "adapter.safetensors"))
    assert digests[0] == digests[1]
