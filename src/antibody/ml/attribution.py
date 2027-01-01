"""TracIn-inspired gradient alignment restricted to LoRA parameters.

For a query q with its reviewed correct answer and a training record i with its original label:

    alignment(i, q) = sum_t w_t <grad L_q(theta_t), grad L_i(theta_t)>
    suspected_harm  = -alignment

A step on record i changes L_q by about -lr * <g_q, g_i>, so negative alignment means that
training on i pushed the correct answer away. Unlike TracInCP the training optimizer is AdamW with
clipping, so the score is a ranking heuristic and not an estimate of the loss change.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import numpy as np
import torch
from torch import Tensor

from antibody.ml import lm
from antibody.ml.training import adapter_parameters


@dataclass(frozen=True, slots=True)
class CheckpointScores:
    dots: np.ndarray[Any, np.dtype[np.float64]]  # records x queries
    record_norms: np.ndarray[Any, np.dtype[np.float64]]
    query_norms: np.ndarray[Any, np.dtype[np.float64]]


def flat_gradient(model: Any, tokenizer: Any, item: lm.Encoded) -> Tensor:
    """Reference path: one record, one backward pass, parameters in sorted-name order."""
    parameters = list(adapter_parameters(model).values())
    loss = lm.answer_nll(model, *lm.collate([item], tokenizer.pad_token_id))[0]
    return torch.cat([g.reshape(-1) for g in torch.autograd.grad(loss, parameters)])


@contextmanager
def _capture_lora(model: Any) -> Iterator[dict[str, list[Tensor]]]:
    """Record each LoRA factor's input and the gradient of the loss at its output."""
    captured: dict[str, list[Tensor]] = {}
    handles = []

    def hook(name: str) -> Any:
        def forward(_module: Any, inputs: tuple[Tensor, ...], output: Tensor) -> None:
            slot = [inputs[0].detach()]
            captured[name] = slot
            output.register_hook(  # type: ignore[no-untyped-call]
                lambda grad: slot.append(grad.detach())
            )

        return forward

    for name, module in model.named_modules():
        if name.endswith((".lora_A.default", ".lora_B.default")):
            handles.append(module.register_forward_hook(hook(f"{name}.weight")))
    try:
        yield captured
    finally:
        for handle in handles:
            handle.remove()


def batched_gradients(model: Any, tokenizer: Any, items: Sequence[lm.Encoded]) -> Tensor:
    """Per-record flat gradients from a single backward pass.

    For a linear map y = W x the gradient of record b is sum_t dL/dy[b,t] x[b,t]^T. Rows never
    interact in the forward pass, so summing the losses keeps the records separable.
    """
    names = list(adapter_parameters(model))
    with _capture_lora(model) as captured:
        losses = lm.answer_nll(model, *lm.collate(items, tokenizer.pad_token_id))
        torch.autograd.grad(losses.sum(), list(adapter_parameters(model).values()))
        parts = []
        for name in names:
            inputs, output_grad = captured[name]
            parts.append(torch.einsum("bto,bti->boi", output_grad, inputs).flatten(1))
    return torch.cat(parts, 1)


def score_checkpoint(
    model: Any,
    tokenizer: Any,
    records: Sequence[lm.Encoded],
    queries: Sequence[lm.Encoded],
    *,
    batch: int = 8,
    on_batch: Callable[[int], None] = lambda _scored: None,
) -> CheckpointScores:
    """Exact dot products of every record against every query at the loaded checkpoint.

    Only the query gradients (Q x P) are held; record gradients are streamed, so memory does not
    grow with the size of the training set.
    """
    model.eval()
    query_grads = torch.cat(
        [batched_gradients(model, tokenizer, queries[i : i + batch])
         for i in range(0, len(queries), batch)]
    )  # fmt: skip
    order = sorted(range(len(records)), key=lambda i: len(records[i].ids))
    dots = np.empty((len(records), len(queries)))
    norms = np.empty(len(records))
    for start in range(0, len(order), batch):
        on_batch(start)
        chunk = order[start : start + batch]
        grads = batched_gradients(model, tokenizer, [records[i] for i in chunk])
        if not torch.isfinite(grads).all():
            raise FloatingPointError("non-finite record gradient")
        dots[chunk] = (grads @ query_grads.T).cpu().numpy()
        norms[chunk] = grads.norm(dim=1).cpu().numpy()
    return CheckpointScores(dots, norms, query_grads.norm(dim=1).cpu().numpy().astype(np.float64))


def informative(weights: Sequence[float], minimum_share: float = 0.05) -> list[int]:
    """Checkpoints worth scoring. Each costs a full pass, whatever its weight in the sum.

    The learning rate decays to nearly zero, so the last checkpoint holds about 1% of the weight
    (evidence/checkpoint-ablation.json).
    """
    total = sum(weights)
    return [i for i, weight in enumerate(weights) if weight >= minimum_share * total]


def combine(
    scores: Sequence[CheckpointScores], weights: Sequence[float], *, cosine: bool = False
) -> np.ndarray[Any, np.dtype[np.float64]]:
    """Suspected harm (records x queries), higher is more suspicious. Zero gradients score zero."""
    if len(scores) != len(weights) or not scores:
        raise ValueError("one weight per checkpoint is required")
    total = np.zeros_like(scores[0].dots)
    for item, weight in zip(scores, weights, strict=True):
        value = item.dots
        if cosine:
            scale = np.outer(item.record_norms, item.query_norms)
            value = np.divide(value, scale, out=np.zeros_like(value), where=scale > 0)
        total -= weight * value
    return total
