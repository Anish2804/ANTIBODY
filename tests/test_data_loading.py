"""Files and public datasets that cannot be used are refused with a reason a person can act on."""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path
from typing import Any

import pytest

from antibody.workbench import datasets, hub
from antibody.workbench.datasets import DatasetError

ROWS = [
    {"text": f"{word} number {i}", "label": word} for word in ("red", "blue") for i in range(60)
]


def code(call: Any, *given: Any, **named: Any) -> str:
    with pytest.raises(DatasetError) as refused:
        call(*given, **named)
    return refused.value.code


def parquet(rows: list[dict[str, Any]], metadata: dict[str, str] | None = None) -> bytes:
    import pyarrow as pa
    import pyarrow.parquet as pq

    table, out = pa.Table.from_pylist(rows).replace_schema_metadata(metadata), io.BytesIO()
    pq.write_table(table, out)
    return out.getvalue()


@pytest.mark.parametrize(
    ("data", "kind", "expected"),
    [
        (b"x", "xlsx", "UNSUPPORTED_FORMAT"),
        (b"\xff\xfe", "csv", "NOT_UTF8"),
        (b"text,label\n", "csv", "EMPTY"),
        (b"{", "json", "MALFORMED_JSON"),
        (b'{"a": [], "b": []}', "json", "NOT_A_TABLE"),
        (b"[1]", "json", "NOT_A_TABLE"),
        (b'\n{"a": 1}\n{', "jsonl", "MALFORMED_JSON"),
        (b"[1]", "jsonl", "NOT_A_TABLE"),
        (b"PAR1 but not really", "parquet", "MALFORMED_PARQUET"),
    ],
)
def test_an_unreadable_file_is_refused(data: bytes, kind: str, expected: str) -> None:
    assert code(datasets.read_rows, data, kind) == expected


def test_size_limits_hold_for_every_way_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(datasets, "MAX_ROWS", 10)
    assert code(datasets.read_rows, parquet(ROWS), "parquet") == "TOO_MANY_ROWS"
    assert code(datasets.read_rows, json.dumps(ROWS).encode(), "json") == "TOO_MANY_ROWS"
    monkeypatch.setattr(datasets, "MAX_BYTES", 3)
    file = tmp_path / "a.csv"
    file.write_text("text,label\n")
    assert code(datasets.load_file, file) == "FILE_TOO_LARGE"
    assert code(datasets.read_rows, b"text", "csv") == "FILE_TOO_LARGE"


def test_parquet_reads_class_names_and_leaves_pictures_out() -> None:
    features = {"info": {"features": {"label": {"_type": "ClassLabel", "names": ["no", "yes"]}}}}
    rows = [
        {"text": "a", "label": 1, "image": b"\x00"},
        {"text": "b", "label": 7, "image": b"\x00"},
    ]
    found = datasets.read_rows(parquet(rows, {"huggingface": json.dumps(features)}), "parquet")
    assert found == [{"text": "a", "label": "yes"}, {"text": "b", "label": 7}]


def test_columns_and_splits_have_to_make_sense() -> None:
    build = datasets.build
    assert code(build, "d", ROWS, text="words") == "COLUMN_NOT_FOUND"
    assert code(build, "d", ROWS, split="part") == "COLUMN_NOT_FOUND"
    assert code(build, "d", [{"text": f"t{i}", "label": "one"} for i in range(50)]) == "ONE_LABEL"
    assert (
        code(build, "d", [{"text": f"t{i}", "label": f"l{i}"} for i in range(90)]) == "TOO_FEW_ROWS"
    )
    many = [{"text": f"t{i}", "label": f"l{i}"} for i in range(datasets.MAX_CLASSES + 1)]
    assert code(build, "d", many) == "TOO_MANY_LABELS"
    assert code(build, "d", [r | {"split": "train"} for r in ROWS]) == "EMPTY_SPLIT"


def test_rows_with_gaps_are_named_and_kept_out() -> None:
    odd = [
        {"text": None, "label": "red"}, {"text": "x", "label": ""}, {"text": "y", "label": "r" * 101},
        {"text": "z" * (datasets.MAX_CHARACTERS + 1), "label": "red"}, {"text": 7.0, "label": True},
    ]  # fmt: skip
    found = datasets.build("d", [*ROWS, *odd])
    assert [p.code for p in found.problems] == [
        "MISSING_TEXT", "MISSING_LABEL", "LABEL_TOO_LONG", "TEXT_SHORTENED",
    ]  # fmt: skip
    assert (found.records[-1].text, found.records[-1].label) == ("7", "true")
    unsure = datasets.build("d", [r | {"split": "later"} for r in ROWS])
    assert {p.code for p in unsure.problems} == {"UNKNOWN_SPLIT"}
    assert code(found.relabelled, {"r99999": "red"}) == "UNKNOWN_RECORD"
    assert code(datasets.plant_errors, found, 0.5, 1) == "BAD_SHARE"


class Opener:
    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers

    def open(self, url: str, timeout: int) -> io.BytesIO:
        answer = self.answers[url.split("?")[0]]
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(answer)


SERVER = "https://datasets-server.huggingface.co/parquet"


def test_a_public_dataset_takes_one_file_for_each_split(monkeypatch: pytest.MonkeyPatch) -> None:
    file = "https://huggingface.co/f"
    listed = [
        {"config": "a", "split": "train", "url": f"{file}1"},
        {"config": "a", "split": "train", "url": f"{file}2"},
        {"config": "b", "split": "train", "url": f"{file}3"},
        {"config": "a", "split": "test", "url": f"{file}4"},
    ]
    one = {f"{file}{i}": parquet([{"text": str(i), "label": "x"}]) for i in range(1, 5)}
    known = {SERVER: json.dumps({"parquet_files": listed}).encode()} | one
    monkeypatch.setattr(hub, "_opener", Opener(known))
    assert [(r["text"], r["split"]) for r in hub.dataset_rows("o/d")] == [
        ("1", "train"),
        ("4", "test"),
    ]
    assert [r["text"] for r in hub.dataset_rows("o/d", "b")] == ["3"]
    assert code(hub.dataset_rows, "o/d", "c") == "HUB_REFUSED"
    monkeypatch.setattr(hub, "_opener", Opener({SERVER: b"{}"}))
    assert code(hub.dataset_rows, "o/d") == "HUB_REFUSED"


def test_only_hugging_face_is_contacted_and_its_failures_are_named(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert code(hub.check_name, "../etc") == "BAD_NAME"
    for url in (
        "http://huggingface.co/x",
        "https://huggingface.co.evil.example/x",
        "https://10.0.0.1/",
    ):
        assert code(hub._get, url) == "HUB_REFUSED"
    redirect = hub._SameHosts().redirect_request
    start = urllib.request.Request("https://huggingface.co/x")
    assert code(redirect, start, None, 302, "", {}, "https://169.254.169.254/") == "HUB_REFUSED"
    followed = redirect(start, None, 302, "", Message(), "https://cdn-lfs.hf.co/x")
    assert followed.full_url == "https://cdn-lfs.hf.co/x"
    gone = urllib.error.HTTPError("u", 404, "", Message(), None)
    for answer, expected in ((gone, "HUB_REFUSED"), (urllib.error.URLError("no"), "HUB_UNREACHABLE"),
                             (TimeoutError(), "HUB_UNREACHABLE")):  # fmt: skip
        monkeypatch.setattr(hub, "_opener", Opener({SERVER: answer}))
        assert code(hub._get, SERVER) == expected
    monkeypatch.setattr(hub, "MAX_BYTES", 3)
    monkeypatch.setattr(hub, "_opener", Opener({SERVER: b"four"}))
    assert code(hub._get, SERVER) == "FILE_TOO_LARGE"
