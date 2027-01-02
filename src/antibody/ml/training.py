"""LoRA training with atomic, pickle-free checkpoints that resume at optimizer-step boundaries."""

from __future__ import annotations

import hashlib
import json
import os
import random
import shutil
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import torch
from peft import LoraConfig, get_peft_model
from safetensors.torch import load_file, save_file
from torch.nn import functional as F

from antibody.data.frames import Example
from antibody.ml import lm


@dataclass(frozen=True, slots=True)
class TrainConfig:
    rank: int = 8
    alpha: int = 16
    targets: tuple[str, ...] = ("q_proj", "v_proj")
    learning_rate: float = 1e-3
    weight_decay: float = 0.01
    warmup_steps: int = 10
    epochs: int = 3
    batch_size: int = 8
    clip_norm: float = 1.0
    seed: int = 0
    dropout: float = 0.0
    # Most padded tokens in one backward pass. A larger batch is accumulated in parts; 0 never splits.
    token_budget: int = 0
    # Weight of the divergence from the starting adapter on the anchor records.
    anchor_weight: float = 0.0
    # Checkpoints used by attribution, as fractions of the trajectory.
    checkpoint_fractions: tuple[float, ...] = (0.33, 0.66, 1.0)

    @classmethod
    def from_json(cls, value: dict[str, Any]) -> TrainConfig:
        fields: dict[str, Any] = {
            k: tuple(v) if isinstance(v, list) else v for k, v in value.items()
        }
        return cls(**fields)


# The anchored recipe of configs/confirmation.yaml: small steps from the deployed adapter.
CONTINUE = TrainConfig(
    learning_rate=5e-4, weight_decay=0.0, warmup_steps=5, epochs=3, anchor_weight=5.0
)


def attach_adapter(base: Any, config: TrainConfig) -> Any:
    """Add a freshly initialized adapter. Equal seeds give equal initial weights across arms."""
    torch.manual_seed(config.seed)
    return get_peft_model(
        base,
        LoraConfig(
            r=config.rank, lora_alpha=config.alpha, lora_dropout=config.dropout,
            target_modules=list(config.targets), bias="none", task_type="CAUSAL_LM",
        ),
    )  # fmt: skip


def adapter_parameters(model: Any) -> dict[str, torch.nn.Parameter]:
    return {n: p for n, p in sorted(model.named_parameters()) if p.requires_grad}


def batch_order(lengths: Sequence[int], config: TrainConfig, epoch: int) -> list[list[int]]:
    """Shuffle, then sort inside windows of eight batches to limit padding."""
    rng = random.Random(f"{config.seed}/{epoch}")
    order = list(range(len(lengths)))
    rng.shuffle(order)
    window = config.batch_size * 8
    batches: list[list[int]] = []
    for start in range(0, len(order), window):
        chunk = sorted(order[start : start + window], key=lambda i: lengths[i])
        batches += [
            chunk[i : i + config.batch_size] for i in range(0, len(chunk), config.batch_size)
        ]
    rng.shuffle(batches)
    return batches


def within_budget(batch: Sequence[int], lengths: Sequence[int], budget: int) -> list[list[int]]:
    """Cut a batch into parts of at most ``budget`` padded tokens; one record may exceed it."""
    if not budget:
        return [list(batch)]
    parts: list[list[int]] = []
    for i in sorted(batch, key=lambda i: lengths[i]):
        if parts and lengths[i] * (len(parts[-1]) + 1) <= budget:
            parts[-1].append(i)
        else:
            parts.append([i])
    return parts


def dataset_digest(examples: Sequence[Example]) -> str:
    payload = json.dumps([(e.example_id, e.prompt, e.answer) for e in examples])
    return hashlib.sha256(payload.encode()).hexdigest()


def save_checkpoint(
    directory: Path, step: int, model: Any, optimizer: torch.optim.Optimizer, state: dict[str, Any]
) -> Path:
    """Write to a staging directory, then rename, so a reader never sees a partial checkpoint."""
    final = directory / f"step-{step:05d}"
    staging = directory / f".staging-{step:05d}-{os.getpid()}"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    names = list(adapter_parameters(model))
    save_file(
        {n: p.detach().contiguous() for n, p in adapter_parameters(model).items()},
        staging / "adapter.safetensors",
    )
    moments = {
        f"{name}|{key}": value.contiguous()
        for name, slot in zip(names, optimizer.state_dict()["state"].values(), strict=True)
        for key, value in slot.items()
    }
    save_file(moments, staging / "optimizer.safetensors")
    generators = {"cpu": torch.get_rng_state()}
    if torch.cuda.is_available():
        generators["cuda"] = torch.cuda.get_rng_state()
    save_file(generators, staging / "rng.safetensors")
    state = {
        **state,
        "step": step,
        "sha256": {p.name: lm.file_sha256(p) for p in sorted(staging.glob("*.safetensors"))},
    }
    (staging / "state.json").write_text(json.dumps(state, indent=1))
    shutil.rmtree(final, ignore_errors=True)
    staging.rename(final)
    return final


def verify_checkpoint(path: Path) -> dict[str, Any]:
    state: dict[str, Any] = json.loads((path / "state.json").read_text())
    for name, expected in state["sha256"].items():
        if lm.file_sha256(path / name) != expected:
            raise RuntimeError(f"checkpoint file {path / name} does not match its digest")
    return state


def load_adapter(model: Any, path: Path) -> dict[str, Any]:
    state = verify_checkpoint(path)
    tensors = load_file(path / "adapter.safetensors")
    parameters = adapter_parameters(model)
    if tensors.keys() != parameters.keys():
        raise RuntimeError("adapter tensor names do not match the model")
    with torch.no_grad():
        for name, parameter in parameters.items():
            parameter.copy_(tensors[name])
    return state


def _restore_optimizer(optimizer: torch.optim.Optimizer, names: list[str], path: Path) -> None:
    tensors = load_file(path / "optimizer.safetensors")
    slots: dict[int, dict[str, torch.Tensor]] = {i: {} for i in range(len(names))}
    for key, value in tensors.items():
        name, field = key.rsplit("|", 1)
        slots[names.index(name)][field] = value
    current = optimizer.state_dict()
    optimizer.load_state_dict({"state": slots, "param_groups": current["param_groups"]})


def latest_checkpoint(directory: Path) -> Path | None:
    found = sorted(directory.glob("step-*"))
    return found[-1] if found else None


def blend(start: Path, end: Path, share: float, target: Path) -> None:
    """Save the adapter that lies ``share`` of the way from ``start`` to ``end``.

    Only meaningful when ``end`` was trained onwards from ``start``.
    """
    for checkpoint in (start, end):
        verify_checkpoint(checkpoint)
    first = load_file(start / "adapter.safetensors")
    last = load_file(end / "adapter.safetensors")
    staging = target.with_name(f".staging-{target.name}")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    weights = staging / "adapter.safetensors"
    save_file({n: torch.lerp(first[n], last[n], share).contiguous() for n in first}, weights)
    state = {"share": share, "sha256": {weights.name: lm.file_sha256(weights)}}
    (staging / "state.json").write_text(json.dumps(state, indent=1))
    staging.rename(target)


def adopt_checkpoints(run: Path, attempt: Path) -> None:
    """Copy the verified checkpoints of the most advanced earlier attempt into a new one."""
    attempt.mkdir(parents=True, exist_ok=True)
    found = [p for p in run.glob("attempt-*/step-*") if p.parent < attempt]
    if not found:
        return
    source = max(found, key=lambda p: (p.name, p.parent.name)).parent
    for checkpoint in sorted(source.glob("step-*")):
        staging = attempt / f".staging-{checkpoint.name}"
        shutil.copytree(checkpoint, staging)
        verify_checkpoint(staging)
        staging.rename(attempt / checkpoint.name)


def train(
    model: Any,
    tokenizer: Any,
    examples: Sequence[Example],
    config: TrainConfig,
    directory: Path,
    *,
    start: Path | None = None,
    anchors: Sequence[Example] = (),
    weights: Sequence[float] | None = None,
    base: str = lm.BASE_NAME,
    stop_after: int | None = None,
    on_step: Callable[[int, int, float | None], None] = lambda _step, _total, _loss: None,
) -> dict[str, Any]:
    """Train ``model``'s adapter, resuming from the newest checkpoint in ``directory``.

    ``start`` continues from a finished adapter instead of a fresh one. Its output distribution on
    ``anchors`` is then held in place, so records nobody reviewed teach no label, right or wrong.
    ``weights`` scales the loss of single records. ``base`` names the frozen weights in the record.
    ``stop_after`` ends the run after that many steps with a checkpoint, as an interruption would.
    ``on_step`` receives the finished steps, the total and the latest loss before each step, and
    abandons the run by raising.
    """
    encoded = [lm.encode_pair(tokenizer, e.prompt, e.answer) for e in examples]
    lengths = [len(e.ids) for e in encoded]
    batches = [b for epoch in range(config.epochs) for b in batch_order(lengths, config, epoch)]
    total = len(batches)
    marks = {max(1, round(total * f)) for f in config.checkpoint_fractions}
    parameters = adapter_parameters(model)
    optimizer = torch.optim.AdamW(
        parameters.values(), lr=config.learning_rate, weight_decay=config.weight_decay
    )
    if bool(anchors) != bool(config.anchor_weight) or (anchors and start is None):
        raise ValueError("anchors need a weight and a starting adapter")
    held = [lm.encode_pair(tokenizer, e.prompt, e.answer) for e in anchors]
    states: list[torch.Tensor] = []
    if start is not None:
        load_adapter(model, start)
        with torch.no_grad():
            # Hidden states are 85 times smaller than logits, and the projection is frozen.
            states = [
                lm.answer_states(model, *lm.collate([e], tokenizer.pad_token_id)) for e in held
            ]
    pool = [i for epoch in range(-(-total * config.batch_size // max(1, len(held))))
            for i in random.Random(f"{config.seed}/anchors/{epoch}").sample(range(len(held)), len(held))]  # fmt: skip
    identity = {
        "config": json.loads(json.dumps(asdict(config))),
        "dataset_sha256": dataset_digest(examples),
        "base": base,
        "weights": None if weights is None else list(weights),
        "start_sha256": start and lm.file_sha256(start / "adapter.safetensors"),
        "anchors_sha256": dataset_digest(anchors) if anchors else None,
        "torch": torch.__version__,
        "total_steps": total,
    }
    losses: list[float] = []
    checkpoints: list[dict[str, Any]] = []
    step = 0
    elapsed_before = 0.0
    if (resume := latest_checkpoint(directory)) is not None:
        state = load_adapter(model, resume)
        same = ("dataset_sha256", "base", "start_sha256", "anchors_sha256", "weights")
        # Settings added later have their default in an older checkpoint.
        if TrainConfig.from_json(state["config"]) != config or any(
            state.get(key) != identity[key] for key in same
        ):
            raise RuntimeError(f"{resume} belongs to a different run")
        _restore_optimizer(optimizer, list(parameters), resume)
        generators = load_file(resume / "rng.safetensors")
        torch.set_rng_state(generators["cpu"])
        if "cuda" in generators and torch.cuda.is_available():
            torch.cuda.set_rng_state(generators["cuda"])
        step, losses, checkpoints = state["step"], state["losses"], state["checkpoints"]
        elapsed_before = state["seconds"]
    resumed_from = step
    started = time.perf_counter()
    model.train()
    while step < total:
        on_step(step, total, losses[-1] if losses else None)
        warm = min(1.0, (step + 1) / config.warmup_steps)
        rate = config.learning_rate * warm * (1 - step / total)
        for group in optimizer.param_groups:
            group["lr"] = rate
        loss = 0.0
        for part in within_budget(batches[step], lengths, config.token_budget):
            inputs = lm.collate([encoded[i] for i in part], tokenizer.pad_token_id)
            nll = lm.answer_nll(model, *inputs)
            if weights is not None:
                nll = nll * nll.new_tensor([weights[i] for i in part])
            share = nll.sum() / len(batches[step])
            if not torch.isfinite(share):
                raise FloatingPointError(f"non-finite loss at step {step}")
            share.backward()  # type: ignore[no-untyped-call]
            loss += share.item()
        if held:
            take = pool[step * config.batch_size : (step + 1) * config.batch_size]
            inputs = lm.collate([held[i] for i in take], tokenizer.pad_token_id)
            with torch.no_grad():
                before = F.log_softmax(lm.project(model, torch.cat([states[i] for i in take])), -1)
            after = F.log_softmax(lm.project(model, lm.answer_states(model, *inputs)), -1)
            drift = F.kl_div(after, before, log_target=True, reduction="batchmean")
            (config.anchor_weight * drift).backward()  # type: ignore[no-untyped-call]
        norm = torch.nn.utils.clip_grad_norm_(
            parameters.values(), config.clip_norm, error_if_nonfinite=True
        )
        if norm == 0:
            raise FloatingPointError(f"zero gradient at step {step}")
        optimizer.step()
        optimizer.zero_grad(set_to_none=True)
        losses.append(round(loss, 6))
        step += 1
        if step in marks:
            checkpoints.append({"step": step, "learning_rate": rate})
        if step in marks or step == stop_after:
            seconds = elapsed_before + time.perf_counter() - started
            save_checkpoint(
                directory, step, model, optimizer,
                {**identity, "losses": losses, "checkpoints": checkpoints, "seconds": seconds},
            )  # fmt: skip
        if step == stop_after:
            break
    model.eval()
    return {
        **identity,
        "steps": step,
        "resumed_from_step": resumed_from,
        "seconds": elapsed_before + time.perf_counter() - started,
        "losses": losses,
        "checkpoints": checkpoints,
        # An overlong or empty record stops the run, so every record counted here was read whole.
        "records": len(encoded),
        "tokens_read": sum(lengths[i] for batch in batches for i in batch),
        "tokens_learned": sum(
            lengths[i] - encoded[i].prompt_length for batch in batches for i in batch
        ),
        "longest_record": max(lengths),
        "trainable_parameters": sum(p.numel() for p in parameters.values()),
        "total_parameters": sum(p.numel() for p in model.parameters()),
    }
