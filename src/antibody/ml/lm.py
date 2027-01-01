"""Causal language model access: loading, answer-masked encoding, loss and greedy generation."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import torch
from torch import Tensor
from torch.nn import functional as F
from transformers import AutoModelForCausalLM, AutoTokenizer

BASE_SHA256 = "5af571cbf074e6d21a03528d2330792e532ca608f24ac70a143f6b369968ab8c"
BASE_NAME = "HuggingFaceTB/SmolLM2-135M-Instruct@12fd25f77366fa6b3b4b768ec3050bf629380bac"
MAX_TOKENS = 512


def file_sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def base_model_dir() -> Path:
    """The pinned weights are never downloaded implicitly."""
    configured = os.environ.get("ANTIBODY_BASE_MODEL")
    if not configured:
        raise RuntimeError(
            "set ANTIBODY_BASE_MODEL to the SmolLM2-135M-Instruct snapshot directory"
        )
    path = Path(configured)
    if not (path / "model.safetensors").is_file():
        raise RuntimeError(f"no model.safetensors in {path}")
    return path


def load_tokenizer(path: Path) -> Any:
    return AutoTokenizer.from_pretrained(path, local_files_only=True)


def load_base(
    path: Path, *, verify: bool = True, sha256: str = BASE_SHA256,
    dtype: torch.dtype = torch.float32,
) -> Any:  # fmt: skip
    if verify and (actual := file_sha256(path / "model.safetensors")) != sha256:
        raise RuntimeError(f"base weights digest mismatch: {actual}")
    model = AutoModelForCausalLM.from_pretrained(
        path, dtype=dtype, local_files_only=True, trust_remote_code=False
    )
    return model.eval()


@dataclass(frozen=True, slots=True)
class Encoded:
    ids: tuple[int, ...]
    prompt_length: int


def encode_pair(tokenizer: Any, prompt: str, answer: str) -> Encoded:
    """Encode prompt and answer separately so the loss boundary is exact, and close with EOS."""
    if not answer.strip():
        raise ValueError("empty answer: nothing to supervise")
    prompt_ids = tokenizer(prompt, add_special_tokens=False).input_ids
    answer_ids = tokenizer(" " + answer, add_special_tokens=False).input_ids
    ids = (*prompt_ids, *answer_ids, tokenizer.eos_token_id)
    if len(ids) > MAX_TOKENS:
        raise ValueError(f"{len(ids)} tokens exceed the {MAX_TOKENS} token limit")
    return Encoded(ids, len(prompt_ids))


def collate(batch: Sequence[Encoded], pad_id: int) -> tuple[Tensor, Tensor, Tensor]:
    """Right-pad. The mask selects positions whose *next* token is an answer token."""
    width = max(len(e.ids) for e in batch)
    ids = torch.full((len(batch), width), pad_id, dtype=torch.long)
    attention = torch.zeros_like(ids)
    predicts_answer = torch.zeros_like(ids, dtype=torch.bool)
    for row, item in enumerate(batch):
        ids[row, : len(item.ids)] = torch.tensor(item.ids)
        attention[row, : len(item.ids)] = 1
        predicts_answer[row, item.prompt_length - 1 : len(item.ids) - 1] = True
    return ids, attention, predicts_answer


def _causal(model: Any) -> Any:
    return model.get_base_model() if hasattr(model, "get_base_model") else model


def answer_states(model: Any, ids: Tensor, attention: Tensor, predicts_answer: Tensor) -> Tensor:
    """Final hidden states at the positions that predict an answer token, row by row."""
    device = _causal(model).device
    hidden = _causal(model).model(
        input_ids=ids.to(device), attention_mask=attention.to(device), use_cache=False
    )[0]
    states: Tensor = hidden[predicts_answer.to(device)]
    return states


def project(model: Any, states: Tensor) -> Tensor:
    logits: Tensor = _causal(model).lm_head(states)
    return logits


def answer_nll(model: Any, ids: Tensor, attention: Tensor, predicts_answer: Tensor) -> Tensor:
    """Mean negative log likelihood of the answer tokens, one value per row.

    The vocabulary projection runs only where a target exists; projecting prompt and padding
    positions onto 49k tokens is wasted work.
    """
    rows, columns = predicts_answer.nonzero(as_tuple=True)
    logits = project(model, answer_states(model, ids, attention, predicts_answer))
    wanted = ids[rows, columns + 1].to(logits.device)
    token_loss = F.cross_entropy(logits, wanted, reduction="none")
    totals = token_loss.new_zeros(ids.shape[0]).index_add(0, rows.to(logits.device), token_loss)
    return totals / predicts_answer.sum(1).to(logits.device)


@torch.inference_mode()
def choice_log_likelihoods(
    model: Any, tokenizer: Any, prompts: Sequence[str], answers: Sequence[str], *,
    sequences: int = 128, on_batch: Callable[[int], None] = lambda _done: None,
) -> Tensor:  # fmt: skip
    """Log likelihood of every fixed answer, closed with EOS, after every prompt.

    Each prompt is read once. Its cached keys are then shared by all answers, so the cost is that of
    the prompts plus the answers and not their product.
    """
    causal = _causal(model)
    options = [
        [*tokenizer(" " + a, add_special_tokens=False).input_ids, tokenizer.eos_token_id]
        for a in answers
    ]
    longest = max(map(len, options))
    tokens = torch.tensor([o + [tokenizer.pad_token_id] * (longest - len(o)) for o in options])
    real = torch.tensor([[1] * len(o) + [0] * (longest - len(o)) for o in options])
    tokens, real = tokens.to(causal.device), real.to(causal.device)
    encoded = [tokenizer(p, add_special_tokens=False).input_ids for p in prompts]
    order = sorted(range(len(prompts)), key=lambda i: len(encoded[i]))
    found = torch.empty(len(prompts), len(answers), dtype=torch.float64)
    size = max(1, sequences // len(answers))
    for start in range(0, len(order), size):
        on_batch(start)
        chunk = order[start : start + size]
        width = max(len(encoded[i]) for i in chunk)
        if width + longest > MAX_TOKENS:
            raise ValueError(f"a text exceeds the {MAX_TOKENS} token limit")
        # Left padding puts the last prompt token of every row in the same column.
        ids = torch.full((len(chunk), width), tokenizer.pad_token_id)
        seen = torch.zeros_like(ids)
        for row, i in enumerate(chunk):
            ids[row, width - len(encoded[i]) :] = torch.tensor(encoded[i])
            seen[row, width - len(encoded[i]) :] = 1
        ids, seen = ids.to(causal.device), seen.to(causal.device)
        places = (seen.cumsum(1) - 1).clamp(min=0)
        read = causal(
            input_ids=ids, attention_mask=seen, position_ids=places, use_cache=True,
            logits_to_keep=1,
        )  # fmt: skip
        first = F.log_softmax(read.logits[:, -1].float(), -1)[:, tokens[:, 0]]
        total = first.double()
        if longest > 1:
            read.cache.batch_repeat_interleave(len(answers))
            repeated = tokens.repeat(len(chunk), 1)
            shown = real.repeat(len(chunk), 1)
            steps = torch.arange(longest - 1, device=causal.device)
            logits = causal(
                input_ids=repeated[:, :-1],
                attention_mask=torch.cat(
                    [seen.repeat_interleave(len(answers), 0), shown[:, :-1]], 1
                ),
                position_ids=seen.sum(1).repeat_interleave(len(answers))[:, None] + steps,
                cache=read.cache, use_cache=True,
            ).logits  # fmt: skip
            later = F.log_softmax(logits.float(), -1).gather(2, repeated[:, 1:, None])[..., 0]
            total = total + (later.double() * shown[:, 1:]).sum(1).view(len(chunk), -1)
        found[chunk] = total.cpu()
    return found


@torch.inference_mode()
def generate(
    model: Any, tokenizer: Any, prompts: Sequence[str], *, max_new_tokens: int = 64, batch: int = 16
) -> list[str]:
    """Greedy decoding with left padding; results keep the input order."""
    order = sorted(range(len(prompts)), key=lambda i: len(prompts[i]))
    outputs = [""] * len(prompts)
    tokenizer.padding_side = "left"
    for start in range(0, len(order), batch):
        chunk = order[start : start + batch]
        inputs = tokenizer(
            [prompts[i] for i in chunk], return_tensors="pt", padding=True, add_special_tokens=False
        )
        if inputs.input_ids.shape[1] + max_new_tokens > MAX_TOKENS:
            raise ValueError("prompt exceeds the context budget")
        produced = model.generate(
            input_ids=inputs.input_ids.to(model.device),
            attention_mask=inputs.attention_mask.to(model.device),
            max_new_tokens=max_new_tokens, do_sample=False, pad_token_id=tokenizer.pad_token_id,
        )  # fmt: skip
        texts = tokenizer.batch_decode(
            produced[:, inputs.input_ids.shape[1] :], skip_special_tokens=True
        )
        for index, text in zip(chunk, texts, strict=True):
            outputs[index] = text.strip()
    return outputs
