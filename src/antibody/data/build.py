"""Build the research dataset: grouped splits, controlled faults, private fault manifest."""

from __future__ import annotations

import hashlib
import json
import random
from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from antibody.data import render
from antibody.data.frames import EXCEPTIONS, INTENTS, Example, ExtractFrame, Locale, PolicyFrame

PRODUCTS = (
    "kettle", "toaster", "blender", "lamp", "fan", "heater", "router", "keyboard", "monitor",
    "speaker", "camera", "tripod", "backpack", "jacket", "helmet", "tent", "drill", "ladder",
    "mattress", "pillow", "carpet", "mirror", "bicycle", "scooter", "printer", "scanner",
    "charger", "headset", "microwave", "freezer",
)  # fmt: skip
ITEMS = (
    "mugs", "notebooks", "candles", "batteries", "towels", "plates", "pens", "socks", "bottles",
    "baskets", "brushes", "cushions", "gloves", "scarves", "bowls", "spoons", "folders",
    "stickers", "magnets", "ropes", "buckets", "frames", "clocks", "vases", "chairs", "boxes",
    "bags", "cables", "lamps", "shirts", "hats", "belts", "pencils", "erasers", "knives", "forks",
    "trays", "jars", "blankets", "curtains", "tiles", "hooks", "screws", "brooms", "umbrellas",
    "wallets", "posters", "envelopes", "napkins", "combs", "mats", "stools", "pots", "lids",
    "ribbons", "bulbs", "locks", "keys", "razors", "sponges",
)  # fmt: skip
VARIANTS = ("travel", "compact", "steel", "wooden", "folding")
COLOURS = ("red", "blue", "small", "large", "green")
FORMS = (
    "portable", "classic", "heavy", "slim", "black", "white", "silver", "quiet", "vintage", "spare",
    "junior", "basic",
)  # fmt: skip
ACTIONS = ("return", "exchange", "cancel", "repair")

SPLITS = ("train", "discovery", "development", "lockbox", "retention")


@dataclass(frozen=True, slots=True)
class Shape:
    """Noun families per split, in the order of ``SPLITS``, and extra retention forms per noun."""

    products: tuple[int, ...] = (12, 3, 3, 4, 8)
    items: tuple[int, ...] = (32, 6, 6, 8, 8)
    extra_forms: int = 0
    # Share of policy cases that also show the previous revision, with another time limit.
    revised: float = 0.0


@dataclass(frozen=True, slots=True)
class FaultSpec:
    """A controlled labelling fault applied to part of one cohort of the training split."""

    name: str
    cohort: str
    prevalence: float
    # Hit whole groups of related records instead of records drawn one by one.
    clustered: bool = False


# Prevalence is varied on purpose: a sparse fault may cause no observable failure, and the
# experiment reports that funnel instead of hiding it.
FAULTS = (
    FaultSpec("unit_swap", "policy/business_days", 0.85),
    FaultSpec("negation_flip", "extract/hinglish/negated", 0.85),
    FaultSpec("scope_omission", "policy/opened_item", 0.6),
    FaultSpec("quantity_guess", "extract/en/unquantified", 0.25),
)


def corrupt(fault: str, answer: dict[str, Any]) -> dict[str, Any]:
    changed = dict(answer)
    if fault == "unit_swap":
        changed["unit"] = "calendar_days"
    elif fault == "negation_flip":
        changed["negated"] = not changed["negated"]
    elif fault == "scope_omission":
        changed["exception"] = "none"
    elif fault == "quantity_guess":
        changed["quantity"], changed["clarify"] = 1, False
    elif fault == "contradiction":
        # Sits on a copy of a record whose original keeps the right label.
        changed["negated"] = not changed["negated"]
    else:
        raise ValueError(f"unknown fault {fault!r}")
    return changed


def _policy_cohort(frame: PolicyFrame) -> str:
    # One cohort per example keeps fault assignment disjoint.
    if frame.unit == "business_days":
        return "policy/business_days"
    if frame.exception == "opened_item":
        return "policy/opened_item"
    return "policy/other"


def _extract_cohort(frame: ExtractFrame) -> str:
    if frame.negated:
        return f"extract/{frame.locale}/negated"
    if frame.quantity is None:
        return f"extract/{frame.locale}/unquantified"
    return f"extract/{frame.locale}/plain"


def _opaque_id(seed: int, *parts: object) -> str:
    """Identifiers carry no split, fault or ordering information."""
    material = json.dumps([seed, *parts], default=str).encode()
    return "ex_" + hashlib.sha256(material).hexdigest()[:12]


def _policy_frame(rng: random.Random, product: str, action: str) -> PolicyFrame:
    unit = rng.choice(
        ("calendar_days", "business_days", "business_days", "hours", "weeks", "months")
    )
    exception = rng.choice(("none", "sale_item", "opened_item", "opened_item", "custom_item"))
    assert exception in EXCEPTIONS
    value = rng.choice(
        {"hours": (12, 24, 36, 48, 72), "weeks": (2, 3, 4, 6), "months": (2, 3, 6)}.get(
            unit, (5, 7, 10, 14, 15, 20, 21, 30, 45)
        )
    )
    return PolicyFrame(
        doc_id=f"KB-{rng.randint(100, 999)}", revision=rng.randint(1, 4), product=product,
        action=action, value=value, unit=unit, exception=exception,  # type: ignore[arg-type]
        effective_from="2026-01-01", effective_to=None,
    )  # fmt: skip


def _extract_frame(rng: random.Random, intent: str, item: str) -> ExtractFrame:
    locales: tuple[Locale, ...] = ("en", "hinglish", "hi")
    described = f"{rng.choice(COLOURS)} {item}" if " " not in item and rng.random() < 0.3 else item
    quantity = None if rng.random() < 0.25 else rng.randint(2, 40)
    return ExtractFrame(intent, described, quantity, rng.random() < 0.45, rng.choice(locales))


def build_split(
    split: str, seed: int, products: Iterable[str], items: Iterable[str],
    per_group: tuple[int, int], excluded: frozenset[str] = frozenset(),
    revised: float = 0.0, previous: dict[str, str] | None = None,
) -> list[Example]:  # fmt: skip
    """Render ``per_group`` (policy, extract) cases per family, resampling excluded cohorts.

    ``previous`` receives the answer that the older revision gives to each revised case.
    """
    rng = random.Random(f"{seed}/{split}")
    held_out = split != "train"
    rows: list[Example] = []
    for product in products:
        for action in ACTIONS:
            group = f"policy/{product}/{action}"
            for _ in range(per_group[0]):
                frame = _policy_frame(rng, product, action)
                while _policy_cohort(frame) in excluded:
                    frame = _policy_frame(rng, product, action)
                low, high = (
                    (render.POLICY_HELD_OUT, len(render.POLICY_TEMPLATES))
                    if held_out and rng.random() < 0.5
                    else (0, render.POLICY_HELD_OUT)
                )
                template = rng.randrange(low, high)
                text = render.policy_text(frame, template, rng.randrange(4))
                question = render.policy_question(frame, rng.randrange(3))
                passages, cohort = [(frame.ref, text)], _policy_cohort(frame)
                name = _opaque_id(seed, split, group, len(rows))
                # Without revised cases no random number is drawn, so earlier datasets stay as they were.
                if revised and cohort == "policy/other" and rng.random() < revised:
                    old = replace(frame, value=frame.value + rng.choice((1, 3, 8)))
                    frame = replace(frame, revision=frame.revision + 1)
                    passages = [
                        (old.ref, render.policy_text(old, template, rng.randrange(4))),
                        (frame.ref, text),
                    ]
                    rng.shuffle(passages)
                    cohort = "policy/revised"
                    if previous is not None:
                        previous[name] = render.encode_answer(old.answer())
                rows.append(
                    Example(
                        name, "policy", group, f"policy/{template}", "en", cohort,
                        render.policy_prompt(question, passages),
                        render.encode_answer(frame.answer()),
                    )
                )  # fmt: skip
    for item in items:
        for intent in INTENTS:
            # Translations of one request share a group, so they can never straddle splits.
            group = f"extract/{item}/{intent}"
            for _ in range(per_group[1]):
                request = _extract_frame(rng, intent, item)
                while _extract_cohort(request) in excluded:
                    request = _extract_frame(rng, intent, item)
                locale, negated = request.locale, request.negated
                cut = render.EXTRACT_HELD_OUT[locale]
                total = len(render.EXTRACT_TEMPLATES[locale][negated])
                template = (
                    rng.randrange(cut, total)
                    if held_out and rng.random() < 0.5
                    else rng.randrange(cut)
                )
                rows.append(
                    Example(
                        _opaque_id(seed, split, group, len(rows)), "extract", group,
                        f"extract/{locale}/{int(negated)}/{template}", locale,
                        _extract_cohort(request),
                        render.extract_prompt(render.extract_message(request, template)),
                        render.encode_answer(request.answer()),
                    )
                )  # fmt: skip
    rng.shuffle(rows)
    return rows


def add_copies(
    train: list[Example], seed: int, faults: tuple[FaultSpec, ...]
) -> tuple[list[Example], dict[str, str]]:
    """Duplicate the records that a contradiction will hit. The copies still have the right label."""
    rng = random.Random(f"{seed}/copies")
    copies: dict[str, str] = {}
    rows = list(train)
    for fault in (f for f in faults if f.name == "contradiction"):
        members = [e for e in train if e.cohort == fault.cohort]
        for example in rng.sample(members, round(len(members) * fault.prevalence)):
            copy = replace(example, example_id=_opaque_id(seed, "copy", example.example_id))
            copies[copy.example_id] = fault.name
            rows.append(copy)
    if copies:
        rng.shuffle(rows)
    return rows, copies


def inject_faults(
    train: list[Example], seed: int, faults: tuple[FaultSpec, ...] = FAULTS,
    copies: dict[str, str] | None = None, previous: dict[str, str] | None = None,
) -> tuple[list[Example], dict[str, str]]:  # fmt: skip
    """Return the faulty training copy and the private map from example ID to fault name."""
    rng = random.Random(f"{seed}/faults")
    planted: dict[str, str] = dict(copies or {})
    for fault in (f for f in faults if f.name != "contradiction"):
        members = sorted(e.example_id for e in train if e.cohort == fault.cohort)
        wanted = round(len(members) * fault.prevalence)
        if fault.clustered:
            group = {e.example_id: e.group for e in train}
            names = sorted({group[m] for m in members})
            place = {name: i for i, name in enumerate(rng.sample(names, len(names)))}
            chosen = sorted(members, key=lambda m: (place[group[m]], m))[:wanted]
        else:
            chosen = rng.sample(members, wanted)
        planted.update(dict.fromkeys(chosen, fault.name))
    faulty: list[Example] = []
    for example in train:
        name = planted.get(example.example_id)
        if name is not None:
            answer = (
                (previous or {})[example.example_id]
                if name == "outdated"
                else render.encode_answer(corrupt(name, json.loads(example.answer)))
            )
            example = replace(example, answer=answer)
        faulty.append(example)
    return faulty, planted


def _partition(names: tuple[str, ...], seed: int, sizes: tuple[int, ...]) -> list[list[str]]:
    pool = list(names)
    random.Random(f"{seed}/partition").shuffle(pool)
    parts, start = [], 0
    for size in sizes:
        parts.append(pool[start : start + size])
        start += size
    if start > len(pool):
        raise ValueError("partition sizes exceed the number of families")
    return parts


def build(
    seed: int, shape: Shape = Shape(), faults: tuple[FaultSpec, ...] = FAULTS
) -> tuple[dict[str, list[Example]], list[Example], dict[str, str]]:
    products = _partition(PRODUCTS, seed, shape.products)
    items = _partition(ITEMS, seed, shape.items)
    extra = FORMS[: shape.extra_forms]
    # Retention needs hundreds of distinct families, so each noun is expanded into variants.
    products[4] = [f"{v} {p}" for p in products[4] for v in ("", *VARIANTS, *extra)]
    products[4] = [p.strip() for p in products[4]]
    items[4] = [f"{c} {i}" for i in items[4] for c in (*COLOURS, *extra)] + items[4]
    per_group = {
        "train": (7, 2), "discovery": (6, 4), "development": (6, 4), "lockbox": (10, 6),
        "retention": (1, 1),
    }  # fmt: skip
    touched = frozenset(fault.cohort for fault in faults)
    previous: dict[str, str] = {}
    splits = {
        name: build_split(
            name, seed, products[i], items[i], per_group[name],
            touched if name == "retention" else frozenset(),
            0.0 if name == "retention" and "policy/revised" in touched else shape.revised,
            previous if name == "train" else None,
        )
        for i, name in enumerate(SPLITS)
    }  # fmt: skip
    splits["train"], copies = add_copies(splits["train"], seed, faults)
    faulty, planted = inject_faults(splits["train"], seed, faults, copies, previous)
    return splits, faulty, planted


def fresh_hidden(seed: int, shape: Shape, number: int) -> list[Example]:
    """The ``number``-th renewal of the hidden split: its nouns in a form that no split has used.

    Every noun already belongs to a split, so a renewal asks about "a slim heater" where the first
    suite asked about "a heater". Retention may use some forms; those are not available here.
    """
    free = FORMS[shape.extra_forms :]
    if not 1 <= number <= len(free):
        raise ValueError(f"{len(free)} renewals are possible")
    form, place = free[number - 1], SPLITS.index("lockbox")
    products, items = (
        [f"{form} {noun}" for noun in _partition(pool, seed, sizes)[place]]
        for pool, sizes in ((PRODUCTS, shape.products), (ITEMS, shape.items))
    )
    return build_split(f"lockbox-{number}", seed, products, items, (10, 6), revised=shape.revised)


def write_jsonl(path: Path, rows: Iterable[Example]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = "".join(json.dumps(asdict(r), ensure_ascii=False) + "\n" for r in rows).encode()
    path.write_bytes(payload)
    return hashlib.sha256(payload).hexdigest()


def read_jsonl(path: Path) -> list[Example]:
    with path.open(encoding="utf-8") as handle:
        return [Example(**json.loads(line)) for line in handle]


def check_isolation(splits: dict[str, list[Example]]) -> dict[str, int]:
    """Raise if a group or an exact prompt occurs in two splits."""
    owner: dict[tuple[str, str], str] = {}
    for name, rows in splits.items():
        for row in rows:
            for key in (("group", row.group), ("prompt", row.prompt)):
                if owner.setdefault(key, name) != name:
                    raise ValueError(f"{key[0]} shared by {owner[key]} and {name}: {key[1]!r}")
    return {"groups": sum(k[0] == "group" for k in owner), "prompts": len(owner)}


def materialize(
    root: Path, private: Path, seed: int, shape: Shape = Shape(),
    faults: tuple[FaultSpec, ...] = FAULTS,
) -> dict[str, Any]:  # fmt: skip
    """Write public splits under ``root`` and evaluator-only files under ``private`` (mode 0700)."""
    splits, faulty, planted = build(seed, shape, faults)
    isolation = check_isolation(splits)
    digests = {
        name: write_jsonl((private if name == "lockbox" else root) / f"{name}.jsonl", rows)
        for name, rows in splits.items()
        if name != "train"
    }
    digests["train_faulty"] = write_jsonl(root / "train_faulty.jsonl", faulty)
    digests["train_clean"] = write_jsonl(private / "train_clean.jsonl", splits["train"])
    private.chmod(0o700)
    (private / "faults.json").write_text(json.dumps(planted, indent=1, sort_keys=True))
    manifest = {
        "seed": seed,
        "label_provenance": "generated from typed frames; no human review",
        "counts": {name: len(rows) for name, rows in splits.items()},
        "cohorts": {name: dict(Counter(r.cohort for r in rows)) for name, rows in splits.items()},
        "isolation": isolation,
        "sha256": digests,
    }
    (root / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True))
    return manifest
