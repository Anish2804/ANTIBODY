"""The target assistant: retrieve, prompt, generate, parse, call the tool, render.

Every stage reads its variant from the bundle, and the trace keeps each stage's output so that a
replay can be compared stage by stage.
"""

from __future__ import annotations

import re
import time
from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from antibody import tracing
from antibody.assistant.runtime import Generator
from antibody.assistant.tools import TOOLS
from antibody.data import render
from antibody.domain.manifest import Bundle
from antibody.evals.scoring import parse_answer
from antibody.ml.retrieval import Bm25, stable_rank, tokenize

STAGES = ("retrieval", "prompt", "generation", "parsing", "tool")


class RunInput(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    task: Literal["policy", "extract"]
    text: str = Field(min_length=1, max_length=500)
    # Delivery date for policy questions; the deadline is counted from it.
    start_date: date | None = None


@dataclass(frozen=True, slots=True)
class Document:
    ref: str
    product: str
    body: str
    effective_from: date
    effective_to: date | None

    def effective_on(self, day: date) -> bool:
        return self.effective_from <= day and (self.effective_to is None or day < self.effective_to)


@dataclass(frozen=True, slots=True)
class Trace:
    retrieved: tuple[str, ...]
    prompt: str
    raw: str
    parsed: dict[str, Any] | None
    deadline: str | None
    grounded: bool | None
    answer: str | None
    error: str | None
    milliseconds: dict[str, float]

    def outcome(self) -> dict[str, Any]:
        """What the user relies on: the structured answer and the computed deadline."""
        return {"parsed": self.parsed, "deadline": self.deadline}


# Articles, pronouns, auxiliaries, prepositions and question words: they say nothing about the subject.
FUNCTION_WORDS = frozenset(
    [
        "a",
        "an",
        "the",
        "this",
        "that",
        "these",
        "those",
        "i",
        "me",
        "my",
        "we",
        "us",
        "our",
        "you",
        "your",
        "he",
        "she",
        "it",
        "its",
        "they",
        "them",
        "their",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "am",
        "do",
        "does",
        "did",
        "have",
        "has",
        "had",
        "can",
        "could",
        "may",
        "might",
        "must",
        "shall",
        "should",
        "will",
        "would",
        "to",
        "of",
        "for",
        "in",
        "on",
        "at",
        "by",
        "from",
        "with",
        "within",
        "about",
        "into",
        "until",
        "after",
        "before",
        "and",
        "or",
        "but",
        "if",
        "then",
        "than",
        "as",
        "so",
        "not",
        "no",
        "how",
        "what",
        "when",
        "where",
        "which",
        "who",
        "whom",
        "whose",
        "why",
    ]
)


def retrieve(
    documents: Sequence[Document], question: str, day: date, retriever: str
) -> list[Document]:
    """Best single passage, or none."""
    ranked = rank_passages(documents, question, day, retriever)
    return ranked[:1]


def passage_rank(
    documents: Sequence[Document], question: str, day: date, retriever: str, ref: str
) -> int | None:
    """Place of a passage in the ranking, or None if the retriever never considers it.

    1 is what the model reads. A lower place means the ranking is at fault and a wider budget would
    have included it; None means the library, the dates or the product filter left it out.
    """
    refs = [d.ref for d in rank_passages(documents, question, day, retriever)]
    return refs.index(ref) + 1 if ref in refs else None


def _one_slip(word: str) -> Iterator[str]:
    """Every pattern a word can leave behind after one letter was missed, added, changed or swapped."""
    for i in range(len(word) + 1):
        head, tail = word[:i], word[i:]
        yield re.escape(head) + "." + re.escape(tail)
        if tail:
            yield re.escape(head + tail[1:])
            yield re.escape(head) + "." + re.escape(tail[1:])
        if len(tail) > 1:
            yield re.escape(head + tail[1] + tail[0] + tail[2:])


def respelled(question: str, vocabulary: Collection[str]) -> str:
    """Replace a word that no document holds if exactly one word of the documents is one slip away.

    Short words are left alone: too many of them lie next to each other.
    """
    words = [w for w in vocabulary if len(w) >= 5 and w not in FUNCTION_WORDS]

    def repair(match: re.Match[str]) -> str:
        word = match[0].lower()
        if (
            len(word) < 5
            or word in vocabulary
            or word in FUNCTION_WORDS
            or word.removesuffix("s") in vocabulary
        ):
            return match[0]
        slip = re.compile("|".join(_one_slip(word)))
        near = [w for w in words if abs(len(w) - len(word)) < 2 and slip.fullmatch(w)]
        return near[0] if len(near) == 1 else match[0]

    return re.sub(r"\w+", repair, question)


def named_products(products: Collection[str], question: str) -> set[str]:
    """Longest first, so that a product inside the name of another one does not count."""
    found = set()
    for product in sorted(products, key=lambda p: (-len(p), p)):
        question, times = re.subn(rf"\b{re.escape(product)}s?\b", " ", question, flags=re.I)
        if times:
            found.add(product)
    return found


def rank_passages(
    documents: Sequence[Document], question: str, day: date, retriever: str
) -> list[Document]:
    """Passages that share a word with the question, best first.

    ``content_words`` takes the most specific product that the question names and ranks by the words
    that carry meaning. ``product_scoped`` also takes "headset" for a question about a "compact headset",
    and lets "the" and "is" outweigh "cancel". ``effective`` does not look for the product at all, and
    ``any_revision`` also ignores effective dates. The older versions stay so that old bundles replay faithfully.
    """
    pool = [d for d in documents if retriever == "any_revision" or d.effective_on(day)]
    if retriever == "content_words":
        question = respelled(question, {w for d in pool for w in tokenize(f"{d.product} {d.body}")})
        named = named_products({d.product for d in pool}, question)
        pool = [d for d in pool if d.product in named]
        question = " ".join(w for w in tokenize(question) if w not in FUNCTION_WORDS)
    elif retriever == "product_scoped":
        pool = [d for d in pool if re.search(rf"\b{re.escape(d.product)}s?\b", question, re.I)]
    if not pool:
        return []
    scores = Bm25([f"{d.product} {d.body}" for d in pool]).scores(question)
    order = stable_rank(scores, [d.ref for d in pool])
    return [pool[int(i)] for i in order if scores[int(i)] > 0]


def build_prompt(run: RunInput, passages: Sequence[Document], version: str) -> str:
    if run.task == "extract":
        prompt = render.extract_prompt(run.text)
    else:
        prompt = render.policy_prompt(run.text, [(d.ref, d.body) for d in passages])
    if version == "prose_v2":
        # A "friendlier" revision that dropped the output cue the parser depends on.
        prompt = prompt.removesuffix("JSON:") + "Reply to the user in one friendly sentence:"
    return prompt


_FIELD = re.compile(r'"(\w+)":("[^"]*"|[^,}]*)')


def parse(task: str, raw: str, parser: str) -> dict[str, Any] | None:
    if parser == "strict":
        return parse_answer(task, raw)
    # Known defect: numbers default to 0, so an absent quantity becomes a real-looking one.
    fields: dict[str, Any] = {}
    for name, value in _FIELD.findall(raw):
        if value.startswith('"'):
            fields[name] = value[1:-1]
        elif value in ("true", "false"):
            fields[name] = value == "true"
        else:
            fields[name] = int(value) if value.isdigit() else 0
    return fields or None


def is_grounded(parsed: dict[str, Any], passages: Sequence[Document]) -> bool:
    """The cited passage was retrieved and states the claimed number."""
    cited = next((d for d in passages if d.ref == parsed["doc"]), None)
    return cited is not None and str(parsed["value"]) in re.findall(r"\d+", cited.body)


def _render_policy(parsed: dict[str, Any], deadline: str) -> str:
    unit = str(parsed["unit"]).replace("_", " ")
    text = f"You have {parsed['value']} {unit}, until {deadline} [{parsed['doc']}]."
    if parsed["exception"] != "none":
        text += f" Not available for {str(parsed['exception']).replace('_', ' ')}s."
    return text


def _render_extract(parsed: dict[str, Any]) -> str:
    if parsed["clarify"]:
        return f"How many {parsed['item']} do you mean?"
    verb = "I will not" if parsed["negated"] else "I will"
    return f"{verb} {parsed['intent']} {parsed['quantity']} {parsed['item']}."


class Assistant:
    def __init__(self, generator: Generator) -> None:
        self._generator = generator

    def generate_prompts(self, bundle: Bundle, prompts: Sequence[str]) -> tuple[list[str], float]:
        """Generation stage alone, for labelled suites that store finished prompts."""
        started = time.perf_counter()
        outputs = self._generator.generate(bundle, prompts) if prompts else []
        return outputs, time.perf_counter() - started

    def run(
        self, bundle: Bundle, documents: Sequence[Document], item: RunInput, day: date
    ) -> Trace:
        return self.run_many(bundle, documents, [(item, day)])[0]

    def run_many(
        self, bundle: Bundle, documents: Sequence[Document], items: Sequence[tuple[RunInput, date]]
    ) -> list[Trace]:
        started = time.perf_counter()
        with tracing.span("retrieve", questions=len(items), documents=len(documents)):
            found = [
                retrieve(documents, item.text, day, bundle.retriever)
                if item.task == "policy" else []
                for item, day in items
            ]  # fmt: skip
        prompts = [
            build_prompt(item, passages, bundle.prompt)
            for (item, _), passages in zip(items, found, strict=True)
        ]
        ready = [i for i, (item, _) in enumerate(items) if item.task == "extract" or found[i]]
        prepared = time.perf_counter()
        outputs: dict[int, str] = {}
        if ready:
            with tracing.span("generate", prompts=len(ready), bundle=bundle.digest[:12]):
                texts = self._generator.generate(bundle, [prompts[i] for i in ready])
            outputs = dict(zip(ready, texts, strict=True))
        generated = time.perf_counter()
        share = 1000 / len(items)
        timing = {
            "prepare": round((prepared - started) * share, 3),
            "generate": round((generated - prepared) * share, 3),
        }
        with tracing.span("check and act", tool=bundle.tool, parser=bundle.parser):
            return [
                self._finish(bundle, item, found[i], prompts[i], outputs.get(i), timing)
                for i, (item, _) in enumerate(items)
            ]

    def _finish(
        self, bundle: Bundle, item: RunInput, passages: Sequence[Document], prompt: str,
        raw: str | None, timing: dict[str, float],
    ) -> Trace:  # fmt: skip
        refs = tuple(d.ref for d in passages)
        if raw is None:
            return Trace(refs, prompt, "", None, None, None, None, "NO_EFFECTIVE_SOURCE", timing)
        parsed = parse(item.task, raw, bundle.parser)
        if parsed is None:
            return Trace(refs, prompt, raw, None, None, None, None, "UNPARSEABLE_OUTPUT", timing)
        try:
            if item.task == "extract":
                text = _render_extract(parsed)
                return Trace(refs, prompt, raw, parsed, None, None, text, None, timing)
            grounded = is_grounded(parsed, passages)
            if item.start_date is None:
                raise ValueError("a policy question needs start_date")
            tool = TOOLS[bundle.tool]
            deadline = tool(item.start_date, parsed["value"], parsed["unit"]).isoformat()
            sentence = _render_policy(parsed, deadline) if grounded else None
        except (KeyError, ValueError, TypeError) as error:
            message = f"TOOL_REJECTED: {error}"
            return Trace(refs, prompt, raw, parsed, None, None, None, message, timing)
        failure = None if grounded else "UNGROUNDED_ANSWER"
        return Trace(refs, prompt, raw, parsed, deadline, grounded, sentence, failure, timing)


def first_divergence(before: Trace, after: Trace) -> str | None:
    """Earliest stage whose output differs. A clue to the cause, never proof of it."""
    pairs = (
        ("retrieval", before.retrieved, after.retrieved),
        ("prompt", before.prompt, after.prompt),
        ("generation", before.raw, after.raw),
        ("parsing", before.parsed, after.parsed),
        ("tool", before.deadline, after.deadline),
    )
    return next((stage for stage, a, b in pairs if a != b), None)
