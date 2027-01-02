from __future__ import annotations

import errno
import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import torch
from rank_bm25 import BM25Plus
from safetensors.torch import load_file, save_file

from antibody.data import build
from antibody.ml import attribution, experiment, lm, retrieval, training

SPLITS, FAULTY, PLANTED = build.build(5)


@pytest.fixture(scope="module")
def items(tokenizer: Any) -> list[lm.Encoded]:
    return [lm.encode_pair(tokenizer, e.prompt, e.answer) for e in SPLITS["train"][:10]]


def fresh_tiny() -> Any:
    from transformers import LlamaConfig, LlamaForCausalLM

    torch.manual_seed(1)
    config = LlamaConfig(
        vocab_size=49152, hidden_size=32, intermediate_size=64, num_hidden_layers=2,
        num_attention_heads=4, num_key_value_heads=2,
    )  # fmt: skip
    return training.attach_adapter(LlamaForCausalLM(config), training.TrainConfig(rank=4))


def test_empty_answer_is_rejected(tokenizer: Any) -> None:
    with pytest.raises(ValueError, match="empty answer"):
        lm.encode_pair(tokenizer, "Task", "  ")


def test_mask_covers_exactly_the_answer_and_eos(tokenizer: Any) -> None:
    item = lm.encode_pair(tokenizer, "Task: x\nJSON:", '{"a":1}')
    ids, _, mask = lm.collate([item, item], tokenizer.pad_token_id)
    targets = ids[0, 1:][mask[0, :-1]]
    assert tokenizer.decode(targets) == ' {"a":1}' + tokenizer.eos_token


def test_loss_matches_full_logits_reference(
    tiny_model: Any, tokenizer: Any, items: list[lm.Encoded]
) -> None:
    ids, attention, mask = lm.collate(items[:3], tokenizer.pad_token_id)
    logits = tiny_model(input_ids=ids, attention_mask=attention).logits
    logp = logits.log_softmax(-1)[:, :-1].gather(2, ids[:, 1:, None])[..., 0]
    expected = -(logp * mask[:, :-1]).sum(1) / mask.sum(1)
    torch.testing.assert_close(lm.answer_nll(tiny_model, ids, attention, mask), expected)


def test_loss_is_invariant_to_padding(
    tiny_model: Any, tokenizer: Any, items: list[lm.Encoded]
) -> None:
    short, long = min(items, key=lambda e: len(e.ids)), max(items, key=lambda e: len(e.ids))
    pad = tokenizer.pad_token_id
    alone = lm.answer_nll(tiny_model, *lm.collate([short], pad))
    padded = lm.answer_nll(tiny_model, *lm.collate([short, long], pad))[:1]
    torch.testing.assert_close(alone, padded, rtol=1e-5, atol=1e-5)


def test_batched_gradients_match_one_sample_reference(
    tiny_model: Any, tokenizer: Any, items: list[lm.Encoded]
) -> None:
    batched = attribution.batched_gradients(tiny_model, tokenizer, items[:4])
    for row, item in zip(batched, items[:4], strict=True):
        reference = attribution.flat_gradient(tiny_model, tokenizer, item)
        torch.testing.assert_close(row, reference, rtol=1e-4, atol=1e-6)


def test_alignment_predicts_loss_change_of_a_small_step(
    tiny_model: Any, tokenizer: Any, items: list[lm.Encoded]
) -> None:
    """The defining property: d L_q / d lr along -g_i equals -<g_q, g_i>, over several steps."""
    query, records = items[0], items[1:4]
    pad = tokenizer.pad_token_id
    parameters = list(training.adapter_parameters(tiny_model).values())
    start = [p.detach().clone() for p in parameters]
    grad_q = attribution.flat_gradient(tiny_model, tokenizer, query)

    def query_loss_after(step: torch.Tensor) -> float:
        with torch.no_grad():
            offset = 0
            for parameter, origin in zip(parameters, start, strict=True):
                size = parameter.numel()
                parameter.copy_(origin + step[offset : offset + size].view_as(parameter))
                offset += size
            loss = lm.answer_nll(tiny_model.double(), *lm.collate([query], pad))[0].item()
            return loss

    try:
        for record in records:
            grad_i = attribution.flat_gradient(tiny_model.float(), tokenizer, record)
            predicted = -float(grad_q.double() @ grad_i.double())
            for rate in (1e-2, 1e-3):
                plus = query_loss_after(-rate * grad_i)
                minus = query_loss_after(rate * grad_i)
                assert (plus - minus) / (2 * rate) == pytest.approx(predicted, rel=0.02, abs=1e-5)
            query_loss_after(torch.zeros_like(grad_i))
    finally:
        tiny_model.float()
        with torch.no_grad():
            for parameter, origin in zip(parameters, start, strict=True):
                parameter.copy_(origin)


def test_training_on_the_query_itself_is_helpful_not_harmful(
    tiny_model: Any, tokenizer: Any, items: list[lm.Encoded]
) -> None:
    scores = attribution.score_checkpoint(tiny_model, tokenizer, items, items[:2], batch=3)
    harm = attribution.combine([scores], [1.0])
    assert harm[0, 0] < 0
    assert harm[1, 1] < 0
    np.testing.assert_allclose(scores.dots[0, 0], scores.record_norms[0] ** 2, rtol=1e-4)


def test_combine_handles_zero_gradients() -> None:
    scores = attribution.CheckpointScores(np.zeros((2, 1)), np.array([0.0, 1.0]), np.array([1.0]))
    assert np.isfinite(attribution.combine([scores], [1.0], cosine=True)).all()
    with pytest.raises(ValueError, match="one weight"):
        attribution.combine([scores], [])


def test_resume_reproduces_uninterrupted_training(tokenizer: Any, tmp_path: Path) -> None:
    config = training.TrainConfig(rank=4, epochs=2, warmup_steps=2, checkpoint_fractions=(1.0,))
    rows = SPLITS["train"][:32]
    whole, halted = fresh_tiny(), fresh_tiny()
    expected = training.train(whole, tokenizer, rows, config, tmp_path / "whole")
    training.train(halted, tokenizer, rows, config, tmp_path / "halted", stop_after=3)
    # A new model object stands in for a new process.
    resumed = fresh_tiny()
    actual = training.train(resumed, tokenizer, rows, config, tmp_path / "halted")
    assert actual["losses"] == expected["losses"]
    for a, b in zip(
        training.adapter_parameters(whole).values(),
        training.adapter_parameters(resumed).values(),
        strict=True,
    ):
        torch.testing.assert_close(a, b, rtol=0, atol=0)


def test_a_batch_split_by_tokens_trains_the_same(tokenizer: Any, tmp_path: Path) -> None:
    assert training.within_budget([0, 1, 2, 3], [5, 50, 10, 20], 40) == [[0, 2], [3], [1]]
    assert training.within_budget([2, 0], [5, 50, 10], 0) == [[2, 0]]
    rows = SPLITS["train"][:16]
    found = []
    for budget in (0, 200):
        config = training.TrainConfig(rank=4, epochs=1, warmup_steps=1, token_budget=budget)
        model = fresh_tiny()
        training.train(model, tokenizer, rows, config, tmp_path / str(budget))
        found.append(torch.cat([p.flatten() for p in training.adapter_parameters(model).values()]))
    assert torch.allclose(found[0], found[1], atol=1e-5)


def test_clustered_faults_hit_whole_groups() -> None:
    rows = SPLITS["train"]
    spread, packed = (
        build.inject_faults(
            rows, 1, (build.FaultSpec("unit_swap", "policy/business_days", 0.3, clustered),)
        )[1]
        for clustered in (False, True)
    )
    group = {r.example_id: r.group for r in rows}
    assert len(spread) == len(packed)
    assert len({group[i] for i in packed}) < len({group[i] for i in spread})


def test_anchors_hold_behaviour_and_survive_a_resume(tokenizer: Any, tmp_path: Path) -> None:
    rows, held = SPLITS["train"][:16], SPLITS["train"][16:48]
    first = training.TrainConfig(rank=4, epochs=2, checkpoint_fractions=(1.0,))
    training.train(fresh_tiny(), tokenizer, held, first, tmp_path / "deployed")
    start = training.latest_checkpoint(tmp_path / "deployed")
    assert start is not None
    batch = lm.collate(
        [lm.encode_pair(tokenizer, r.prompt, r.answer) for r in held], tokenizer.pad_token_id
    )

    def distribution(model: Any) -> torch.Tensor:
        with torch.no_grad():
            states = lm.answer_states(model.eval(), *batch)
            return torch.log_softmax(lm.project(model, states), -1)

    deployed = fresh_tiny()
    training.load_adapter(deployed, start)
    before = distribution(deployed)
    drift, reports, models = {}, {}, {}
    for name, weight, stop in (("free", 0.0, None), ("held", 20.0, None), ("halted", 20.0, 3)):
        config = training.TrainConfig(
            rank=4, epochs=5, learning_rate=1e-2, anchor_weight=weight, checkpoint_fractions=(1.0,)
        )
        anchors = held if weight else ()
        for limit in (stop, None) if stop else (None,):
            model = fresh_tiny()
            reports[name] = training.train(
                model, tokenizer, rows, config, tmp_path / name, start=start, anchors=anchors,
                stop_after=limit,
            )  # fmt: skip
        after = distribution(model)
        drift[name] = float((before.exp() * (before - after)).sum(-1).mean())
        models[name] = model
        assert reports[name]["losses"][-1] < reports[name]["losses"][0]
    assert drift["held"] < drift["free"] / 2
    assert reports["halted"]["resumed_from_step"] == 3
    for name, tensor in training.adapter_parameters(models["held"]).items():
        assert torch.equal(tensor, training.adapter_parameters(models["halted"])[name])
    with pytest.raises(RuntimeError, match="different run"):
        training.train(fresh_tiny(), tokenizer, rows, config, tmp_path / "held", start=start,
                       anchors=held[:8])  # fmt: skip
    with pytest.raises(ValueError, match="starting adapter"):
        training.train(fresh_tiny(), tokenizer, rows, config, tmp_path / "bad", anchors=held)


def test_nearly_weightless_checkpoints_are_skipped() -> None:
    assert attribution.informative([2.07e-3, 1.05e-3, 4.1e-5]) == [0, 1]
    assert attribution.informative([1.0, 1.0]) == [0, 1]


def test_new_attempt_continues_from_a_copy(tokenizer: Any, tmp_path: Path) -> None:
    config = training.TrainConfig(rank=4, epochs=2, checkpoint_fractions=(0.5, 1.0))
    rows = SPLITS["train"][:16]
    first, second = tmp_path / "attempt-001", tmp_path / "attempt-002"
    training.train(fresh_tiny(), tokenizer, rows, config, first, stop_after=2)
    training.adopt_checkpoints(tmp_path, second)
    training.train(fresh_tiny(), tokenizer, rows, config, first)  # the old worker wakes up
    report = training.train(fresh_tiny(), tokenizer, rows, config, second)
    assert report["resumed_from_step"] == 2
    a, b = (training.latest_checkpoint(p) for p in (first, second))
    assert a is not None
    assert b is not None
    assert training.verify_checkpoint(a)["sha256"] == training.verify_checkpoint(b)["sha256"]


def test_abandoned_training_stops_at_once(tokenizer: Any, tmp_path: Path) -> None:
    calls = iter([None, None, RuntimeError("lease lost")])

    def alive(_step: int, _total: int, _loss: float | None) -> None:
        if (reason := next(calls)) is not None:
            raise reason

    config = training.TrainConfig(rank=4, epochs=2)
    with pytest.raises(RuntimeError, match="lease lost"):
        training.train(
            fresh_tiny(), tokenizer, SPLITS["train"][:32], config, tmp_path, on_step=alive
        )
    assert next(calls, "spent") == "spent"


def test_training_updates_only_the_adapter(tokenizer: Any, tmp_path: Path) -> None:
    model = fresh_tiny()
    frozen = {n: p.detach().clone() for n, p in model.named_parameters() if not p.requires_grad}
    before = {n: p.detach().clone() for n, p in training.adapter_parameters(model).items()}
    config = training.TrainConfig(rank=4, epochs=10, learning_rate=2e-2)
    report = training.train(model, tokenizer, SPLITS["train"][:4], config, tmp_path)
    assert report["losses"][-1] < report["losses"][0]
    assert report["tokens_learned"] < report["tokens_read"]
    assert report["longest_record"] * report["records"] >= report["tokens_read"] / config.epochs
    for name, parameter in model.named_parameters():
        if name in frozen:
            assert torch.equal(parameter, frozen[name])
        else:
            assert not torch.equal(parameter, before[name])


def test_checkpoint_rejects_foreign_data_and_tampering(tokenizer: Any, tmp_path: Path) -> None:
    config = training.TrainConfig(rank=4, epochs=1)
    training.train(fresh_tiny(), tokenizer, SPLITS["train"][:8], config, tmp_path)
    with pytest.raises(RuntimeError, match="different run"):
        training.train(fresh_tiny(), tokenizer, SPLITS["train"][8:16], config, tmp_path)
    checkpoint = training.latest_checkpoint(tmp_path)
    assert checkpoint is not None
    target = checkpoint / "adapter.safetensors"
    target.write_bytes(target.read_bytes()[:-1] + b"\x7f")
    with pytest.raises(RuntimeError, match="digest"):
        training.load_adapter(fresh_tiny(), checkpoint)


def test_full_disk_leaves_the_last_checkpoint_usable(
    tokenizer: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = training.TrainConfig(rank=4, epochs=1)
    model = fresh_tiny()
    training.train(model, tokenizer, SPLITS["train"][:8], config, tmp_path)
    good = training.latest_checkpoint(tmp_path)
    assert good is not None
    written = training.save_file

    def full(tensors: Any, path: Path) -> None:
        if path.name == "optimizer.safetensors":
            raise OSError(errno.ENOSPC, "No space left on device")
        written(tensors, path)

    monkeypatch.setattr(training, "save_file", full)
    parameters = training.adapter_parameters(model).values()
    optimizer = torch.optim.AdamW(parameters)
    for parameter in parameters:
        parameter.grad = torch.zeros_like(parameter)
    optimizer.step()
    with pytest.raises(OSError, match="No space"):
        training.save_checkpoint(tmp_path, 99, model, optimizer, {})
    assert training.latest_checkpoint(tmp_path) == good
    training.verify_checkpoint(good)


def test_missing_checkpoint_file_is_refused(tokenizer: Any, tmp_path: Path) -> None:
    config = training.TrainConfig(rank=4, epochs=1)
    training.train(fresh_tiny(), tokenizer, SPLITS["train"][:8], config, tmp_path)
    checkpoint = training.latest_checkpoint(tmp_path)
    assert checkpoint is not None
    (checkpoint / "adapter.safetensors").unlink()
    with pytest.raises(FileNotFoundError):
        training.load_adapter(fresh_tiny(), checkpoint)


def test_the_installed_lora_behaves_as_documented() -> None:
    """A fresh adapter changes nothing; afterwards the layer adds B A x times alpha / rank."""
    model = fresh_tiny()
    layer = next(
        m for n, m in model.named_modules() if n.endswith("q_proj") and hasattr(m, "lora_A")
    )
    down, up = layer.lora_A["default"].weight, layer.lora_B["default"].weight
    x = torch.randn(3, down.shape[1])
    base = layer.base_layer(x)
    assert torch.equal(layer(x), base)
    with torch.no_grad():
        up.normal_()
    config = model.peft_config["default"]
    expected = base + x @ down.T @ up.T * (config.lora_alpha / config.r)
    assert torch.allclose(layer(x), expected, atol=1e-5)
    (found,) = torch.autograd.grad(layer(x).sum(), [down])
    by_hand = (config.lora_alpha / config.r) * torch.outer(up.sum(0), x.sum(0))
    assert torch.allclose(found, by_hand, atol=1e-4)
    assert down.grad is None
    with pytest.raises(RuntimeError):
        torch.autograd.grad(layer(x).sum(), [torch.nn.Parameter(torch.ones(1))])


def test_paired_arms_share_initial_weights() -> None:
    first, second = fresh_tiny(), fresh_tiny()
    for a, b in zip(
        training.adapter_parameters(first).values(),
        training.adapter_parameters(second).values(),
        strict=True,
    ):
        assert torch.equal(a, b)


def test_bm25_ranking_matches_reference_library() -> None:
    """BM25+ with delta 0 differs from ours only in idf, so compare single-term queries."""
    documents = [e.prompt for e in SPLITS["train"][:80]]
    ours = retrieval.Bm25(documents)
    reference = BM25Plus([retrieval.tokenize(d) for d in documents], k1=1.5, b=0.75, delta=0)
    for term in ("working", "return", "gloves", "excluded"):
        a, b = ours.scores(term), reference.get_scores([term])
        if a.max() > 0:
            np.testing.assert_allclose(a / a.max(), b / b.max(), rtol=1e-9)


def test_fusion_and_ties_are_deterministic() -> None:
    ranking = retrieval.stable_rank(np.array([1.0, 1.0, 2.0]), ["b", "a", "c"])
    assert ranking.tolist() == [2, 1, 0]
    fused = retrieval.reciprocal_rank_fusion([ranking, ranking], c=60)
    assert fused[2] == pytest.approx(2 / 61)
    zero = retrieval.normalize(np.zeros((1, 3), dtype=np.float32))
    assert not np.isnan(zero).any()


def test_devanagari_words_stay_whole() -> None:
    assert retrieval.tokenize("नहीं करना है।") == ["नहीं", "करना", "है"]


def test_dataset_isolation_and_private_faults() -> None:
    build.check_isolation(SPLITS)
    train = {e.example_id: e for e in SPLITS["train"]}
    assert set(PLANTED) <= train.keys()
    for example in FAULTY:
        assert (example.answer != train[example.example_id].answer) == (
            example.example_id in PLANTED
        )
        visible = json.dumps([example.example_id, example.prompt])
        assert not any(fault.name in visible for fault in build.FAULTS)
    leaking = {"a": SPLITS["train"][:1], "b": SPLITS["train"][:1]}
    with pytest.raises(ValueError, match="shared by"):
        build.check_isolation(leaking)


@pytest.mark.model
def test_real_model_overfits_four_records(tokenizer: Any, tmp_path: Path) -> None:
    config = training.TrainConfig(epochs=40, warmup_steps=2, learning_rate=3e-3)
    model = training.attach_adapter(lm.load_base(lm.base_model_dir()), config)
    rows = SPLITS["train"][:4]
    report = training.train(model, tokenizer, rows, config, tmp_path)
    assert report["losses"][-1] < 0.05
    assert lm.generate(model, tokenizer, [e.prompt for e in rows]) == [e.answer for e in rows]


def test_a_larger_shape_keeps_the_splits_apart() -> None:
    shape = build.Shape((12, 3, 0, 7, 8), (32, 6, 0, 14, 8), 12)
    splits, _, _ = build.build(6, shape)
    build.check_isolation(splits)
    assert not splits["development"]
    assert len(splits["retention"]) == len({r.group for r in splits["retention"]}) == 1152


def test_held_records_exclude_reviewed_and_suspected_ones() -> None:
    records = FAULTY[:9]
    dots = -np.arange(9.0)[:, None] * np.array([[1.0, 0.5]])  # the last record harms most
    scores = attribution.CheckpointScores(dots, np.ones(9), np.ones(2))
    held = experiment.least_suspected(records, {"scores": [scores], "weights": [1.0]}, [0, 8])
    assert held == [records[1], records[2], records[3]]


def test_plans_reject_arms_they_cannot_run(tmp_path: Path) -> None:
    text = Path("configs/confirmation.yaml").read_text()
    plan, _, shape = experiment.load_plan(Path("configs/confirmation.yaml"))
    assert plan.anchored is not None
    assert plan.anchored.anchor_weight == 5.0
    assert shape.extra_forms == 12
    for broken in (text.replace("repair-gradient, ", "repair-magic, "),
                   text.replace("anchored:   ", "unused:   ")):  # fmt: skip
        path = tmp_path / "plan.yaml"
        path.write_text(broken)
        with pytest.raises(ValueError, match="cannot run arms"):
            experiment.load_plan(path)


FAULTS = (
    build.FaultSpec("outdated", "policy/revised", 0.5),
    build.FaultSpec("contradiction", "extract/hi/negated", 0.5),
)


def test_contradictions_are_copies_and_outdated_labels_follow_the_old_revision() -> None:
    splits, faulty, planted = build.build(7, build.Shape(revised=0.6), FAULTS)
    clean = {e.example_id: e for e in splits["train"]}
    assert [e.example_id for e in faulty] == [e.example_id for e in splits["train"]]
    assert {n for n in planted.values()} == {"outdated", "contradiction"}
    for row in faulty:
        right, kind = clean[row.example_id], planted.get(row.example_id)
        if kind is None:
            assert row == right
            continue
        wrong, answer = json.loads(row.answer), json.loads(right.answer)
        if kind == "contradiction":
            twins = [e for e in faulty if e.prompt == row.prompt and e.example_id != row.example_id]
            assert right.answer in [e.answer for e in twins]
            assert wrong["negated"] is not answer["negated"]
        else:
            assert f"[{wrong['doc']}]" in row.prompt
            assert int(wrong["doc"].split("@")[1]) == int(answer["doc"].split("@")[1]) - 1
            assert wrong["value"] != answer["value"]
    assert not {e.cohort for e in splits["retention"]} & {f.cohort for f in FAULTS}


def test_prompt_changes_keep_the_question_and_fit_the_model(tokenizer: Any) -> None:
    splits, _, _ = build.build(7)
    rows, asked = splits["train"][:40], splits["lockbox"][:20]
    rewrite = experiment.with_examples(tokenizer, rows)
    for row in asked:
        for text in (experiment.with_rules(row), rewrite(row)):
            assert text != row.prompt
            assert text.endswith(row.prompt.partition("\n")[2])
            assert len(tokenizer(text).input_ids) <= lm.MAX_TOKENS - 64
    only_policy = experiment.with_examples(tokenizer, [r for r in rows if r.task == "policy"])
    request = next(r for r in asked if r.task == "extract")
    assert only_policy(request) == request.prompt


def test_a_partial_update_lies_between_the_two_adapters(tmp_path: Path) -> None:
    for name, value in (("start", 1.0), ("end", 3.0)):
        (tmp_path / name).mkdir()
        weights = tmp_path / name / "adapter.safetensors"
        save_file({"a": torch.full((2,), value)}, weights)
        state = {"sha256": {weights.name: lm.file_sha256(weights)}}
        (tmp_path / name / "state.json").write_text(json.dumps(state))
    training.blend(tmp_path / "start", tmp_path / "end", 0.25, tmp_path / "part")
    training.verify_checkpoint(tmp_path / "part")
    assert load_file(tmp_path / "part/adapter.safetensors")["a"].tolist() == [1.5, 1.5]


@pytest.mark.parametrize("name", ["repair-updates", "repair-effort", "repair"])
def test_update_plans_load(name: str) -> None:
    plan, _, _ = experiment.load_plan(Path(f"configs/{name}.yaml"))
    assert plan.updates
    assert all(u.recipe.anchor_weight and u.recipe.rank == plan.train.rank for u in plan.updates)
