"""Labelled text datasets: parsing, validation, fingerprint and split. Every input is untrusted."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

Split = Literal["train", "dev", "test"]
SPLITS: tuple[Split, ...] = ("train", "dev", "test")

MAX_BYTES = 32 * 1024 * 1024
MAX_ROWS = 50_000
MAX_CHARACTERS = 2_000
MAX_CLASSES = 150
MIN_TRAIN_PER_CLASS = 2

TEXT_NAMES = ("text", "sentence", "message", "question", "prompt", "content", "review", "query")
LABEL_NAMES = ("label", "category", "intent", "class", "target", "label_text", "sentiment")
SPLIT_NAMES = ("split", "fold", "subset")
SPLIT_VALUES: dict[str, Split] = {
    "train": "train", "training": "train", "dev": "dev", "validation": "dev", "valid": "dev",
    "val": "dev", "test": "test", "eval": "test",
}  # fmt: skip


class DatasetError(ValueError):
    """The input cannot be used. ``code`` is stable; the message is for the person who sent it."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class Record:
    record_id: str
    text: str
    label: str
    split: Split


@dataclass(frozen=True, slots=True)
class Problem:
    """A row that was left out, or kept with a warning. ``row`` counts data rows from 1."""

    row: int
    code: str
    dropped: bool


def normalize(text: str) -> str:
    """The form in which two texts count as the same question."""
    return " ".join(unicodedata.normalize("NFKC", text).lower().split())


def bucket(text: str, seed: int) -> float:
    """A stable number in [0, 1) for a text. Equal texts always land in the same split."""
    value = 0x811C9DC5
    for byte in f"{seed}/{normalize(text)}".encode():
        value = ((value ^ byte) * 0x01000193) & 0xFFFFFFFF
    # FNV-1a leaves the high bits of short inputs poorly mixed.
    value ^= value >> 16
    value = (value * 0x85EBCA6B) & 0xFFFFFFFF
    value ^= value >> 13
    value = (value * 0xC2B2AE35) & 0xFFFFFFFF
    value ^= value >> 16
    return value / 2**32


@dataclass(frozen=True, slots=True)
class Dataset:
    name: str
    records: tuple[Record, ...]
    problems: tuple[Problem, ...] = ()
    licence: str = "not stated"
    source: str = "uploaded"

    @property
    def labels(self) -> list[str]:
        return sorted({r.label for r in self.records}, key=lambda s: s.encode("utf-16-be"))

    def of(self, split: Split) -> list[Record]:
        return [r for r in self.records if r.split == split]

    @property
    def fingerprint(self) -> str:
        """SHA-256 over the records in order. Name, licence and source do not change it."""
        digest = hashlib.sha256()
        for r in self.records:
            line = json.dumps(
                [r.record_id, r.text, r.label, r.split], ensure_ascii=False, separators=(",", ":")
            )
            digest.update(line.encode("utf-8", "surrogatepass") + b"\n")
        return digest.hexdigest()

    def relabelled(self, changes: dict[str, str]) -> Dataset:
        unknown = changes.keys() - {r.record_id for r in self.records}
        if unknown:
            raise DatasetError("UNKNOWN_RECORD", f"no record {sorted(unknown)[0]}")
        return replace(
            self,
            records=tuple(
                replace(r, label=changes.get(r.record_id, r.label)) for r in self.records
            ),
        )

    def summary(self) -> dict[str, Any]:
        by_text: dict[str, list[Record]] = defaultdict(list)
        for r in self.records:
            by_text[normalize(r.text)].append(r)
        groups = [g for g in by_text.values() if len(g) > 1]
        lengths = sorted(len(r.text) for r in self.records)
        return {
            "name": self.name, "licence": self.licence, "source": self.source,
            "fingerprint": self.fingerprint, "records": len(self.records),
            "splits": {s: len(self.of(s)) for s in SPLITS},
            "labels": {
                label: {s: sum(r.label == label for r in self.of(s)) for s in SPLITS}
                for label in self.labels
            },
            "characters": {"median": lengths[len(lengths) // 2], "max": lengths[-1]},
            "duplicates": sum(len(g) - 1 for g in groups),
            "conflicts": [
                [r.record_id for r in g] for g in groups if len({r.label for r in g}) > 1
            ],
            "crossing_splits": sum(len({r.split for r in g}) > 1 for g in groups),
            "problems": dict(Counter(p.code for p in self.problems)),
            "dropped": sum(p.dropped for p in self.problems),
        }  # fmt: skip


def _rows_csv(data: bytes) -> list[dict[str, Any]]:
    text = _decode(data)
    header = text.split("\n", 1)[0]
    delimiter = max(",;\t", key=header.count)
    try:
        return [
            {k: v for k, v in row.items() if k is not None}
            for row in csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter)
        ]
    except csv.Error as error:
        raise DatasetError("MALFORMED_CSV", str(error)) from None


def _rows_json(data: bytes) -> list[dict[str, Any]]:
    try:
        value = json.loads(_decode(data))
    except (ValueError, RecursionError):
        raise DatasetError("MALFORMED_JSON", "the file is not valid JSON") from None
    if isinstance(value, dict):
        lists = [v for v in value.values() if isinstance(v, list)]
        value = lists[0] if len(lists) == 1 else None
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise DatasetError("NOT_A_TABLE", "expected a JSON list of objects")
    return value


def _rows_jsonl(data: bytes) -> list[dict[str, Any]]:
    rows = []
    for number, line in enumerate(_decode(data).splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            raise DatasetError("MALFORMED_JSON", f"line {number} is not valid JSON") from None
        if not isinstance(row, dict):
            raise DatasetError("NOT_A_TABLE", f"line {number} is not an object")
        rows.append(row)
    return rows


def _rows_parquet(data: bytes) -> list[dict[str, Any]]:
    import pyarrow as pa
    import pyarrow.parquet as pq

    rows: list[dict[str, Any]] = []
    try:
        file = pq.ParquetFile(pa.BufferReader(data))
        described, schema = file.metadata, file.schema_arrow
        # Pictures, lists and nested columns hold neither a text nor a label, and can be large.
        wanted = [
            f.name for f in schema if not pa.types.is_nested(f.type) and not _is_bytes(f.type)
        ]
        # A small compressed file can hold gigabytes, so its own metadata is checked first.
        size = sum(
            group.column(c).total_uncompressed_size
            for group in map(described.row_group, range(described.num_row_groups))
            for c in range(group.num_columns)
            if group.column(c).path_in_schema in wanted
        )
        if described.num_rows > MAX_ROWS or size > 4 * MAX_BYTES:
            raise DatasetError("TOO_MANY_ROWS", f"at most {MAX_ROWS} rows are accepted")
        for batch in file.iter_batches(batch_size=4096, columns=wanted):
            rows += batch.to_pylist()
    except pa.ArrowException:
        raise DatasetError("MALFORMED_PARQUET", "the file is not valid Parquet") from None
    for column, names in _class_names(schema.metadata or {}).items():
        for row in rows:
            value = row.get(column)
            if isinstance(value, int) and 0 <= value < len(names):
                row[column] = names[value]
    return rows


def _is_bytes(kind: Any) -> bool:
    import pyarrow as pa

    return bool(
        pa.types.is_binary(kind) or pa.types.is_large_binary(kind)
        or pa.types.is_fixed_size_binary(kind)
    )  # fmt: skip


def _class_names(metadata: dict[bytes, bytes]) -> dict[str, list[str]]:
    """Hugging Face stores the names of integer classes beside the table."""
    try:
        features = json.loads(metadata[b"huggingface"])["info"]["features"]
        return {k: v["names"] for k, v in features.items() if v.get("_type") == "ClassLabel"}
    except (KeyError, TypeError, ValueError, AttributeError):
        return {}


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise DatasetError("NOT_UTF8", "the file must be UTF-8 text") from None


READERS: dict[str, Callable[[bytes], list[dict[str, Any]]]] = {
    "csv": _rows_csv, "tsv": _rows_csv, "json": _rows_json, "jsonl": _rows_jsonl,
    "parquet": _rows_parquet,
}  # fmt: skip


def read_rows(data: bytes, kind: str) -> list[dict[str, Any]]:
    """Parse by declared format. Content decides whether it is accepted, not the file name."""
    if kind not in READERS:
        raise DatasetError("UNSUPPORTED_FORMAT", f"use one of {', '.join(READERS)}")
    if len(data) > MAX_BYTES:
        raise DatasetError("FILE_TOO_LARGE", f"at most {MAX_BYTES // 2**20} MiB are accepted")
    rows = READERS[kind](data)
    if len(rows) > MAX_ROWS:
        raise DatasetError("TOO_MANY_ROWS", f"at most {MAX_ROWS} rows are accepted")
    if not rows:
        raise DatasetError("EMPTY", "the file has no data rows")
    return rows


def guess_columns(rows: Sequence[dict[str, Any]]) -> dict[str, str | None]:
    names = {str(k).strip().lower(): k for k in rows[0]}

    def first(options: Iterable[str]) -> str | None:
        return next((names[o] for o in options if o in names), None)

    return {"text": first(TEXT_NAMES), "label": first(LABEL_NAMES), "split": first(SPLIT_NAMES)}


def table(rows: Sequence[dict[str, Any]], shown: int = 5) -> dict[str, Any]:
    """What a person needs to choose the columns."""
    columns = list(dict.fromkeys(str(k) for row in rows[:100] for k in row))
    return {"rows": len(rows), "columns": columns, "guess": guess_columns(rows), "sample": list(rows[:shown])}  # fmt: skip


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip() if isinstance(value, str | int | float) else ""


def build(
    name: str, rows: Sequence[dict[str, Any]], *, text: str | None = None, label: str | None = None,
    split: str | None = None, seed: int = 0, licence: str = "not stated", source: str = "uploaded",
) -> Dataset:  # fmt: skip
    """Map columns to records, drop what cannot be used and say why.

    Rows without a stated split go 60/20/20 by a hash of their text. A dataset that states only
    train and test gives a quarter of its training rows to dev, where failures are investigated.
    """
    guessed = guess_columns(rows)
    text, label, split = text or guessed["text"], label or guessed["label"], split or guessed["split"]  # fmt: skip
    columns = {str(k) for row in rows[:100] for k in row}
    for role, column in (("text", text), ("label", label)):
        if column is None or column not in columns:
            raise DatasetError("COLUMN_NOT_FOUND", f"choose the {role} column")
    if split is not None and split not in columns:
        raise DatasetError("COLUMN_NOT_FOUND", "the split column does not exist")
    records: list[Record] = []
    problems: list[Problem] = []
    stated = {SPLIT_VALUES.get(_cell(r.get(split)).lower()) for r in rows} if split else set()
    for number, row in enumerate(rows, 1):
        content, given = _cell(row.get(text or "")), _cell(row.get(label or ""))
        if not content or not given:
            problems.append(Problem(number, "MISSING_LABEL" if content else "MISSING_TEXT", True))
            continue
        if len(given) > 100:
            problems.append(Problem(number, "LABEL_TOO_LONG", True))
            continue
        if len(content) > MAX_CHARACTERS:
            content = content[:MAX_CHARACTERS]
            problems.append(Problem(number, "TEXT_SHORTENED", False))
        place = SPLIT_VALUES.get(_cell(row.get(split)).lower()) if split else None
        share = bucket(content, seed)
        if place is None:
            if split:
                problems.append(Problem(number, "UNKNOWN_SPLIT", False))
            place = "train" if share < 0.6 else "dev" if share < 0.8 else "test"
        elif place == "train" and "dev" not in stated and share >= 0.75:
            place = "dev"
        records.append(Record(f"r{number:05d}", content, given, place))
    found = Dataset(name, tuple(records), tuple(problems), licence, source)
    check(found)
    return found


def check(dataset: Dataset) -> None:
    train = Counter(r.label for r in dataset.of("train"))
    if len(dataset.labels) > MAX_CLASSES:
        raise DatasetError(
            "TOO_MANY_LABELS",
            f"{len(dataset.labels)} different labels; at most {MAX_CLASSES} are supported. "
            "Is this the label column?",
        )
    if len(train) < 2:
        raise DatasetError("ONE_LABEL", "the training split needs at least two different labels")
    if len(train) * MIN_TRAIN_PER_CLASS > train.total():
        raise DatasetError("TOO_FEW_ROWS", "most labels occur once; a classifier cannot learn them")
    for split in ("dev", "test"):
        if not dataset.of(split):
            raise DatasetError("EMPTY_SPLIT", f"the {split} split is empty; add more rows")


def load_file(path: Path | str, **options: Any) -> Dataset:
    path = Path(path)
    if path.stat().st_size > MAX_BYTES:
        raise DatasetError("FILE_TOO_LARGE", f"at most {MAX_BYTES // 2**20} MiB are accepted")
    rows = read_rows(path.read_bytes(), path.suffix.lower().lstrip("."))
    return build(options.pop("name", path.stem), rows, source=options.pop("source", path.name), **options)  # fmt: skip


def from_records(name: str, records: Iterable[dict[str, Any]], **described: str) -> Dataset:
    """Rebuild a dataset whose ids and splits are already fixed, as in an exported report."""
    found = Dataset(name, tuple(Record(r["id"], r["text"], r["label"], r["split"]) for r in records),
                    **described)  # type: ignore[arg-type]  # fmt: skip
    check(found)
    return found


def plant_errors(dataset: Dataset, share: float, seed: int) -> tuple[Dataset, list[str]]:
    """Give a share of the training records the label of the next class.

    A control experiment: with known errors, a ranking can be scored. Reports always say so.
    """
    if not 0 < share <= 0.4:
        raise DatasetError("BAD_SHARE", "plant between 0 and 40 percent")
    labels = dataset.labels
    shifted = {
        r.record_id: labels[(labels.index(r.label) + 1) % len(labels)]
        for r in dataset.of("train")
        if bucket(f"planted/{r.record_id}", seed) < share
    }
    return dataset.relabelled(shifted), sorted(shifted)
