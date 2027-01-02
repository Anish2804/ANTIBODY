"""Write the results both engines must reproduce: lab.json, wordpiece.json and byte-pairs.json in
web/tests/fixtures.

Real questions, few enough to check in a second. Regenerate only after a deliberate change of a method.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from antibody.workbench import datasets, models
from antibody.workbench.experiment import Edits, Experiment, Settings, targets_from
from antibody.workbench.features import ENCODER_TOKENS

OUT = Path("web/tests/fixtures/lab.json")
WORDPIECE = Path("web/tests/fixtures/wordpiece.json")
BYTE_PAIRS = Path("web/tests/fixtures/byte-pairs.json")
TOKENIZER = Path(".antibody/lab/source/tokenizer.json")
LABELS = ("pending_transfer", "pending_top_up", "failed_transfer", "top_up_failed")
TRICKY = [
    "",
    " ",
    "Ünïcödé façade",
    "ＴＯＰ up",
    "你好 world",
    "don't—stop…",
    "a\u200db\u0000c",
    "€5.00 + £3 = ¥?",
    "x" * 101,
    "word " * 300,
    "मेरा पैसा कहाँ है",
    "🙂 ok",
    "İstanbul ǅ ß",
    "tab\tnew\nline",
    "#hash @me `code`",
    "e\u0301",
    "\u00a0nbsp\u3000wide",
    "1234567890-0987",
    "안녕하세요",
    "a\ufffdb",
    "\u0378",
]
MESSAGES = [
    "Task: policy\n[KB-812@4] You have 21 working days to return any scanner.\nUser: How long do I have to return it?\nJSON:",
    "Mujhe 15 small shirts order karna hai.",
    "आज 31 umbrellas update कर दीजिए।",
    "कृपया कुछ shirts return कर दो।",
    '{"intent":"return","item":"green mugs","quantity":6,"negated":false}',
]
SPACES = ["Hello  world\n\n  x", "it's 3.5kg—ok? don't", "a\tb 😀 naïve", "  lead", "१२ दिन", ""]
TEXTS = ["Why is my transfer pending?", "मेरा पैसा कहाँ है", "ＴＯＰ up failed, naïve café!", "zzz"]


def source() -> dict[str, Any]:
    given = json.loads(Path("web/public/lab/banking.json").read_text())
    rows = [{"text": r["text"], "label": r["label"]} for r in given["records"]
            if r["label"] in LABELS][:600]  # fmt: skip
    return {"rows": rows, "texts": TEXTS}


def results(given: dict[str, Any]) -> dict[str, Any]:
    dataset = datasets.build("fixture", given["rows"], seed=3)
    planted, ids = datasets.plant_errors(dataset, 0.1, 5)
    run = Experiment(planted, Settings(l2=0.5))
    overview = run.fit()
    targets = targets_from(overview["failures"][:2])
    found = run.investigate(targets, shown=8, verify=8)
    chosen = found["suspects"][:4]
    edits = Edits(
        relabel={s["id"]: s["best_label"] for s in chosen[:3] if s["best_label"] != s["label"]},
        remove=(chosen[3]["id"],), add=((targets[0].text, targets[0].label),),
    )  # fmt: skip
    judged = run.compare(edits, targets)
    first, second = (
        models.Classifier(*models.check(run.describe_model(m)))
        for m in (None, run.repair("reviewed", edits).model)
    )
    return {
        "comparison": models.compare(first, second, planted),
        "fingerprint": planted.fingerprint, "planted": ids, "overview": overview,
        "predictions": run.predict(given["texts"]),
        "investigation": {k: v for k, v in found.items() if k != "method_seconds"},
        "doubtful": run.doubtful(6), "edits": edits.to_json(), "judged": judged,
    }  # fmt: skip


def identity() -> dict[str, Any]:
    """One stored model and its digest. Training again elsewhere would change the last bits."""
    rows = [{"text": f"{word} {n}", "label": label} for n in range(12)
            for word, label in (("refund", "money"), ("parcel", "delivery"), ("हिसाब", "money"))]  # fmt: skip
    run = Experiment(datasets.build("identity", rows, seed=1), Settings())
    run.fit()
    model = json.loads(json.dumps(run.describe_model(None)))
    return {"model": model, "fingerprint": models.Classifier(*models.check(model)).fingerprint}


def wordpiece(tokenizer: Any, texts: list[str]) -> dict[str, Any]:
    """Ids of the reference tokenizer, with every vocabulary entry its greedy search could meet."""
    vocabulary = tokenizer.get_vocab()
    clean = "\n".join(tokenizer.normalizer.normalize_str(t) for t in texts)
    kept = {t: i for t, i in vocabulary.items()
            if t.removeprefix("##") in clean or t in ("[CLS]", "[SEP]", "[UNK]")}  # fmt: skip
    return {"vocabulary": kept, "cases": [[t, tokenizer.encode(t).ids] for t in texts]}


def byte_pairs() -> dict[str, Any]:
    """A small tokenizer built like the one of SmolLM2, and its ids for texts with every kind of character."""
    from tokenizers import Tokenizer, models, pre_tokenizers, trainers

    small = Tokenizer(models.BPE())
    small.pre_tokenizer = pre_tokenizers.Sequence([
        pre_tokenizers.Digits(individual_digits=True), pre_tokenizers.ByteLevel(add_prefix_space=False),
    ])  # fmt: skip
    small.train_from_iterator(MESSAGES * 4, trainers.BpeTrainer(
        vocab_size=420, special_tokens=["<|im_end|>"], show_progress=False,
        initial_alphabet=pre_tokenizers.ByteLevel.alphabet(),
    ))  # fmt: skip
    model = json.loads(small.to_str())["model"]
    cases = [{"text": t, "ids": small.encode(t).ids} for t in MESSAGES + SPACES]
    return {"tokenizer": {"model": {k: model[k] for k in ("vocab", "merges")}}, "cases": cases}


def main() -> None:
    BYTE_PAIRS.write_text(
        json.dumps(byte_pairs(), ensure_ascii=False, separators=(",", ":")) + "\n"
    )
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(str(TOKENIZER))
    tokenizer.enable_truncation(ENCODER_TOKENS)
    tokenizer.no_padding()
    questions = [r["text"] for r in source()["rows"][::4]]
    WORDPIECE.write_text(json.dumps(wordpiece(tokenizer, questions + TRICKY), ensure_ascii=False))
    given = source()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"input": given, "expected": results(given), "identity": identity()}, ensure_ascii=False, indent=1))  # fmt: skip


if __name__ == "__main__":
    main()
