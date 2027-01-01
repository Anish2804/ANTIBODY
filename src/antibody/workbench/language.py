"""Causal language models with a LoRA adapter as classifiers of the user's own texts.

The model reads a text and answers with a label. Only the adapter is trained, so attribution covers the
records that trained it and never the base model's pretraining data.
"""

from __future__ import annotations

import hashlib
import json
import platform
import shutil
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Any, Literal

import numpy as np
import torch
from numpy.typing import NDArray
from safetensors import safe_open
from safetensors.torch import load_file

from antibody.data.frames import Example
from antibody.ml import attribution, lm, training
from antibody.ml.retrieval import Bm25, stable_rank
from antibody.workbench.datasets import Dataset, DatasetError, bucket
from antibody.workbench.investigation import (
    Candidate,
    Edits,
    Investigation,
    Progress,
    Scored,
    Target,
    record_json,
    silent,
)

FORMAT = "antibody.language-experiment/1"
ADAPTER_FORMAT = "antibody.adapter/1"
METHODS = ("gradient", "keyword", "random")
# Decoder-only architectures whose attention projections and output head carry these names.
ARCHITECTURES = (
    "LlamaForCausalLM", "MistralForCausalLM", "Qwen2ForCausalLM", "Qwen3ForCausalLM",
)  # fmt: skip
RESERVE = 0.25  # share of free memory that stays free
Method = Literal["retrain", "continue"]


@dataclass(frozen=True, slots=True)
class LanguageSettings:
    rank: int = 8
    learning_rate: float = 1e-3
    epochs: int = 3
    batch_size: int = 8
    seed: int = 0
    dropout: float = 0.0
    alpha: int | None = None  # twice the rank if not given
    repair: Method = "retrain"

    def __post_init__(self) -> None:
        if not (1 <= self.rank <= 64 and 1 <= self.epochs <= 20 and 1 <= self.batch_size <= 64):
            raise ValueError("rank 1 to 64, epochs 1 to 20, batch size 1 to 64")
        if not 1e-6 <= self.learning_rate <= 1e-1:
            raise ValueError("the learning rate must lie between 0.000001 and 0.1")
        if not 0 <= self.dropout <= 0.5 or not 1 <= self.scale <= 256:
            raise ValueError("dropout 0 to 0.5, alpha 1 to 256")

    @property
    def scale(self) -> int:
        return self.alpha if self.alpha is not None else 2 * self.rank

    def config(self) -> training.TrainConfig:
        return training.TrainConfig(
            rank=self.rank, alpha=self.scale, learning_rate=self.learning_rate,
            epochs=self.epochs, batch_size=self.batch_size, seed=self.seed, dropout=self.dropout,
        )  # fmt: skip


@dataclass(frozen=True, slots=True)
class BaseModel:
    """What a directory of weights contains, read without loading it."""

    path: Path
    architecture: str
    parameters: int
    sha256: str
    training_mib: int

    def describe(self) -> dict[str, Any]:
        return {"architecture": self.architecture, "parameters": self.parameters,
                "sha256": self.sha256, "estimated_training_mib": self.training_mib}  # fmt: skip


def check_architecture(config: dict[str, Any]) -> str:
    architecture = str((config.get("architectures") or ["unknown"])[0])
    # "auto_map" asks for code from the repository, which is never run.
    if architecture not in ARCHITECTURES or "auto_map" in config:
        raise DatasetError(
            "UNSUPPORTED_MODEL", f"{architecture} is not one of {', '.join(ARCHITECTURES)}"
        )
    if "quantization_config" in config:
        raise DatasetError("UNSUPPORTED_MODEL", "quantized weights cannot be trained here")
    return architecture


def inspect_base(path: Path) -> BaseModel:
    """Refuse what this engine cannot train, before any weight is loaded."""
    config_file = path / "config.json"
    files = sorted(path.glob("*.safetensors"))
    if not config_file.is_file() or not files:
        raise DatasetError("UNKNOWN_MODEL", f"{path} needs config.json and safetensors weights")
    architecture = check_architecture(json.loads(config_file.read_text()))
    parameters = 0
    digest = hashlib.sha256()
    for file in files:
        digest.update(bytes.fromhex(lm.file_sha256(file)))
        with safe_open(file, "pt") as tensors:
            parameters += sum(
                int(np.prod(tensors.get_slice(name).get_shape()))
                for name in tensors.keys()  # noqa: SIM118
            )
    # Measured on SmolLM2-135M: weights in 32 bits, and about as much again for activations and the
    # process itself.
    return BaseModel(path, architecture, parameters, digest.hexdigest(), parameters * 8 // 2**20 + 600)  # fmt: skip


def free_mib(device: torch.device) -> int:
    if device.type == "cuda":
        return int(torch.cuda.mem_get_info(device)[0] // 2**20)
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable"):
            return int(line.split()[1]) // 1024
    raise RuntimeError("cannot read the free memory")


def pick_device(name: str = "auto") -> torch.device:
    if name == "auto":
        return torch.device("cuda" if torch.cuda.is_available() else "cpu")
    if name.startswith("cuda") and not torch.cuda.is_available():
        raise DatasetError("NO_GPU", "no CUDA device is available here")
    return torch.device(name)


def prompt_of(text: str) -> str:
    return f"Text: {text}\nLabel:"


class LanguageExperiment(Investigation[Path]):
    """A model is the directory of the checkpoint that holds its adapter."""

    def __init__(
        self, dataset: Dataset, base: Path, directory: Path, settings: LanguageSettings | None = None,
        device: str = "auto", progress: Progress = silent,
    ) -> None:  # fmt: skip
        super().__init__(dataset, progress)
        self.settings = settings or LanguageSettings()
        self.base = inspect_base(base)
        self.device = pick_device(device)
        if self.base.training_mib > (free := free_mib(self.device)) * (1 - RESERVE):
            raise DatasetError(
                "NOT_ENOUGH_MEMORY",
                f"about {self.base.training_mib} MiB are needed and {free} MiB are free; "
                "use a smaller model or a machine with a GPU",
            )
        readable = [label.replace("_", " ") for label in self.labels]
        self.answers = readable if len(set(readable)) == len(readable) else self.labels
        self.tokenizer = lm.load_tokenizer(base)
        self._config = self.settings.config()
        self._model = training.attach_adapter(
            lm.load_base(base, verify=False).to(self.device), self._config
        )
        self._fresh = {
            n: p.detach().clone() for n, p in training.adapter_parameters(self._model).items()
        }
        # One directory per experiment, so that an interrupted run resumes and no other is touched.
        # The repair method is left out: both start from the same original.
        trained = {k: v for k, v in asdict(self.settings).items() if k != "repair"}
        key = json.dumps([dataset.fingerprint, trained, self.base.sha256])
        self.directory = directory / hashlib.sha256(key.encode()).hexdigest()[:16]
        self.original: Path | None = None
        self._loaded: Path | None = None
        self._scores: dict[tuple[Path, Scored], NDArray[np.float64]] = {}

    def _fitted(self) -> Path:
        if self.original is None:
            raise RuntimeError("call fit() first")
        return self.original

    def _use(self, model: Path | None) -> Path:
        path = model or self._fitted()
        if self._loaded != path:
            training.load_adapter(self._model, path)
            self._loaded = path
        return path

    def _example(self, record_id: str, text: str, label: str) -> Example:
        answer = self.answers[self._known_label(label)]
        return Example(
            record_id, "extract", record_id, "user", "en", "user", prompt_of(text), answer
        )

    def _train(
        self, name: str, rows: Sequence[Example], weights: Sequence[float] | None = None,
        config: training.TrainConfig | None = None, **start: Any,
    ) -> tuple[Path, dict[str, Any]]:  # fmt: skip
        if "start" not in start:
            with torch.no_grad():
                for key, parameter in training.adapter_parameters(self._model).items():
                    parameter.copy_(self._fresh[key])
        self._loaded = None
        directory = self.directory / name
        directory.mkdir(parents=True, exist_ok=True)
        done = training.train(
            self._model, self.tokenizer, rows, config or self._config, directory,
            weights=weights, base=self.base.sha256,
            on_step=lambda step, total, _loss: self._progress(f"train {name}", step, total), **start,
        )  # fmt: skip
        last = training.latest_checkpoint(directory)
        assert last is not None
        return last, {
            "steps": done["steps"], "seconds": round(done["seconds"], 1), "records": done["records"],
            "first_loss": done["losses"][0], "last_loss": done["losses"][-1],
            "parameters": done["trainable_parameters"], "checkpoints": done["checkpoints"],
        }  # fmt: skip

    def _probabilities(self, texts: Sequence[str], stage: str) -> NDArray[np.float64]:
        """Likelihood of each label as an answer, normalized over the labels."""
        logs = lm.choice_log_likelihoods(
            self._model, self.tokenizer, [prompt_of(t) for t in texts], self.answers,
            on_batch=lambda done: self._progress(stage, done, len(texts)),
        )  # fmt: skip
        return np.asarray(torch.softmax(logs, 1).numpy())

    def fit(self) -> dict[str, Any]:
        rows = [self._example(r.record_id, r.text, r.label) for r in self.train]
        with self._timed("training"):
            self.original, self.training = self._train("original", rows)
        with self._timed("evaluation"):
            return self.overview()

    def _chances(self, split: Scored, model: Path | None = None) -> NDArray[np.float64]:
        path = self._use(model)
        if (path, split) not in self._scores:
            rows = self.dev if split == "dev" else self.test
            self._scores[path, split] = self._probabilities([r.text for r in rows], f"answer {split}")  # fmt: skip
        return self._scores[path, split]

    def predict(self, texts: Sequence[str], model: Path | None = None) -> list[dict[str, Any]]:
        self._use(model)
        return self._answers(texts, self._probabilities(texts, "answer"), [True] * len(texts))

    def _queries(self, targets: Sequence[Target]) -> list[lm.Encoded]:
        return [
            lm.encode_pair(
                self.tokenizer, prompt_of(t.text), self.answers[self._known_label(t.label)]
            )
            for t in targets
        ]

    def _target_loss(self, targets: Sequence[Target], model: Path) -> float:
        self._use(model)
        batch = lm.collate(self._queries(targets), self.tokenizer.pad_token_id)
        with torch.inference_mode():
            return float(lm.answer_nll(self._model, *batch).sum())

    def investigate(
        self, targets: Sequence[Target], methods: Sequence[str] = METHODS, shown: int = 20,
        verify: int = 0,
    ) -> dict[str, Any]:  # fmt: skip
        """Rank suspects. With ``verify``, retrain without the first ``verify`` of each method."""
        if not targets or not set(methods) <= set(METHODS):
            raise DatasetError("NO_TARGET", f"choose a wrong answer and methods of {METHODS}")
        if not 0 <= verify <= len(self.train) // 2:
            raise DatasetError("BAD_VERIFY", "verify at most half of the training records")
        original = self._fitted()
        ids = [r.record_id for r in self.train]
        scores: dict[str, NDArray[np.float64]] = {}
        seconds: dict[str, float] = {}
        with self._timed("attribution"):
            for method in methods:
                started = time.perf_counter()
                scores[method] = self._rank(method, targets, ids)
                seconds[method] = round(time.perf_counter() - started, 4)
        ranked = {m: [int(i) for i in stable_rank(s, ids)] for m, s in scores.items()}
        places = {m: {i: k + 1 for k, i in enumerate(r)} for m, r in ranked.items()}
        main = methods[0]
        first = ranked[main][:shown]
        loss = self._target_loss(targets, original)
        result: dict[str, Any] = {
            "targets": [asdict(t) for t in targets], "methods": list(methods), "records": len(ids),
            "details": {}, "method_seconds": seconds, "loss": loss,
            "suspects": [
                {"id": ids[i], "rank": k, "text": self.train[i].text, "label": self.train[i].label,
                 "score": float(scores[main][i]), "ranks": {m: p[i] for m, p in places.items()},
                 "best_label": other}
                for k, (i, other) in enumerate(zip(first, self._other_labels(first), strict=True), 1)
            ],
        }  # fmt: skip
        if verify:
            changes = {}
            for method in methods:
                without = Edits(remove=tuple(ids[i] for i in ranked[method][:verify]))
                model = self.repair(f"without-{method}-{verify}", without, "retrain").model
                changes[method] = self._target_loss(targets, model) - loss
            result["verification"] = {"group_size": verify, "removing_top": changes}
        self.report["investigations"].append(result)
        return result

    def _rank(self, method: str, targets: Sequence[Target], ids: list[str]) -> NDArray[np.float64]:
        if method == "gradient":
            return self._gradient(targets)
        if method == "keyword":
            index = Bm25([r.text for r in self.train])
            return np.asarray(np.sum([index.scores(t.text) for t in targets], axis=0))
        return np.array([bucket(f"random/{i}", 0) for i in ids])

    def _other_labels(self, rows: Sequence[int]) -> list[str]:
        """What the model would answer for these records if their own label were ruled out."""
        self._use(self._fitted())
        p = self._probabilities([self.train[i].text for i in rows], "read the suspects")
        p[range(len(rows)), [self._label[self.train[i].label] for i in rows]] = -1
        return [self.labels[int(k)] for k in p.argmax(1)]

    def _gradient(self, targets: Sequence[Target]) -> NDArray[np.float64]:
        queries = self._queries(targets)
        records = [
            lm.encode_pair(self.tokenizer, e.prompt, e.answer)
            for e in (self._example(r.record_id, r.text, r.label) for r in self.train)
        ]
        marks = self.training["checkpoints"]
        rates = [m["learning_rate"] for m in marks]
        used = attribution.informative(rates)
        found = []
        for done, k in enumerate(used):
            self._use(self._fitted().parent / f"step-{marks[k]['step']:05d}")
            found.append(attribution.score_checkpoint(
                self._model, self.tokenizer, records, queries,
                on_batch=lambda n, done=done: self._progress(  # type: ignore[misc]
                    "compare gradients", done * len(records) + n, len(used) * len(records)
                ),
            ))  # fmt: skip
        harm = attribution.combine(found, [rates[k] for k in used])
        return np.asarray(harm.sum(1), dtype=np.float64)

    def doubtful(self, shown: int = 20) -> list[dict[str, Any]]:
        """Training records whose label the model resisted while it learned.

        The probability of the given label is averaged over the checkpoints, because a finished
        model has memorized wrong labels too.
        """
        texts = [r.text for r in self.train]
        given = np.array([self._label[r.label] for r in self.train])
        rows = np.arange(len(given))
        with self._timed("label check"):
            p = np.zeros((len(given), len(self.labels)))
            for mark in self.training["checkpoints"]:
                self._use(self._fitted().parent / f"step-{mark['step']:05d}")
                p += self._probabilities(texts, "check labels")
            p /= len(self.training["checkpoints"])
        found = [
            {"id": self.train[i].record_id, "text": self.train[i].text, "label": self.train[i].label,
             "label_probability": float(p[i, given[i]]), "suggested": self.labels[int(p[i].argmax())]}
            for i in rows[np.argsort(p[rows, given], kind="stable")] if p[i].argmax() != given[i]
        ][:shown]  # fmt: skip
        self.report["doubtful"] = found
        return found

    def repair(self, name: str, edits: Edits, how: Method | None = None) -> Candidate[Path]:
        """Retrain from the first initialization, or teach the trained adapter only the changes."""
        how = how or self.settings.repair
        for i in (*edits.remove, *edits.relabel, *edits.weight):
            self._place(i)
        removed = set(edits.remove)
        kept = [r for r in self.train if r.record_id not in removed]
        rows = [
            self._example(r.record_id, r.text, edits.relabel.get(r.record_id, r.label))
            for r in kept
        ]
        added = [
            self._example(f"added-{k}", text, label) for k, (text, label) in enumerate(edits.add)
        ]
        if {e.answer for e in rows + added} != {
            self.answers[self._label[r.label]] for r in self.train
        }:
            raise DatasetError("LABEL_LOST", "the change leaves a label without training records")
        weights = [edits.weight.get(r.record_id, 1.0) for r in kept] + [1.0] * len(added)
        # The edits name the directory, so a changed plan never resumes an older one.
        digest = hashlib.sha256(json.dumps([how, edits.to_json()], sort_keys=True).encode())
        folder = f"repair-{digest.hexdigest()[:16]}"
        original = self._fitted()
        with self._timed("repair"):
            if how == "retrain":
                model, facts = self._train(
                    folder, rows + added, weights if edits.weight else None
                )  # fmt: skip
            else:
                if edits.remove or edits.weight:
                    raise DatasetError(
                        "NEEDS_RETRAINING",
                        "an update can relabel and add; removing needs retraining",
                    )
                taught = [e for e in rows if e.example_id in edits.relabel] + added
                held = [e for e in rows if e.example_id not in edits.relabel]
                model, facts = self._train(
                    folder, taught, config=self._update_config(), start=original, anchors=held
                )
        before, after = (load_file(p / "adapter.safetensors") for p in (original, model))
        moved = sum(float(((after[n] - t) ** 2).sum()) for n, t in before.items())
        size = sum(float((t**2).sum()) for t in before.values())
        return Candidate(
            name, edits, model, facts | {"method": how, "relative_change": (moved / size) ** 0.5}
        )

    def _update_config(self) -> training.TrainConfig:
        gentle = asdict(training.CONTINUE)
        return training.TrainConfig.from_json(gentle | {
            "rank": self.settings.rank, "alpha": self.settings.scale, "seed": self.settings.seed,
            "batch_size": self.settings.batch_size,
        })  # fmt: skip

    def to_report(self, include_data: bool = False) -> dict[str, Any]:
        host = f"{platform.system()} {platform.machine()}, Python {platform.python_version()}"
        if self.device.type == "cuda":
            host += f", {torch.cuda.get_device_name(self.device)}"
        report = {
            "format": FORMAT, "version": version("antibody"), "host": host,
            "torch": torch.__version__, "device": str(self.device), "features": {"kind": "language", **self.base.describe()},
            "dataset": self.dataset.summary(), "settings": asdict(self.settings),
            "tests_seen_in_training": self.seen_tests, "overview": self.overview(), **self.report,
            "seconds": self.seconds, "limitations": LIMITATIONS,
        }  # fmt: skip
        if include_data:
            report["records"] = [record_json(r) for r in self.dataset.records]
        return report

    def save(self, directory: Path, model: Path | None = None) -> Path:
        """Write the adapter in the PEFT format, with the prompt and labels it was trained for."""
        self._use(model)
        staging = directory.with_name(f".{directory.name}-staging")
        shutil.rmtree(staging, ignore_errors=True)
        self._model.save_pretrained(staging, safe_serialization=True)
        described = {
            "format": ADAPTER_FORMAT, "labels": self.labels, "answers": self.answers,
            "prompt": prompt_of("{text}"), "base": self.base.describe(),
            "dataset": self.dataset.fingerprint, "settings": asdict(self.settings),
        }  # fmt: skip
        (staging / "antibody.json").write_text(json.dumps(described, ensure_ascii=False, indent=1))
        directory.mkdir(parents=True, exist_ok=True)
        for file in staging.iterdir():
            file.replace(directory / file.name)
        staging.rmdir()
        return directory


class SavedAdapter:
    """An adapter written by ``save``, with the base model it was trained on."""

    def __init__(self, directory: Path, base: Path, device: str = "auto") -> None:
        from peft import PeftModel

        described = json.loads((directory / "antibody.json").read_text())
        if described.get("format") != ADAPTER_FORMAT:
            raise DatasetError("UNKNOWN_MODEL", f"{directory} was not written by this project")
        if inspect_base(base).sha256 != described["base"]["sha256"]:
            raise DatasetError("WRONG_BASE", "the adapter was trained on another base model")
        self.labels: list[str] = described["labels"]
        self._answers: list[str] = described["answers"]
        self._prompt: str = described["prompt"]
        self._tokenizer = lm.load_tokenizer(base)
        self._model = PeftModel.from_pretrained(
            lm.load_base(base, verify=False).to(pick_device(device)), directory
        ).eval()
        self.fingerprint = lm.file_sha256(directory / "adapter_model.safetensors")

    def probabilities(self, texts: Sequence[str]) -> NDArray[np.float64]:
        prompts = [self._prompt.replace("{text}", t) for t in texts]
        logs = lm.choice_log_likelihoods(self._model, self._tokenizer, prompts, self._answers)
        return np.asarray(torch.softmax(logs, 1).numpy())


LIMITATIONS = (
    "Only the adapter is trained. Nothing here explains what the base model learned in pretraining.",
    "The gradient score is first order and ignores AdamW and clipping. Retraining without the records "
    "is the test.",
    "The answer is the most likely of the given labels. The model is not asked whether none fits.",
    "Equal seeds repeat a run on the same machine. Another processor or GPU gives slightly other numbers.",
    "The verdict covers cases like the test split. It does not cover other languages or topics.",
)
