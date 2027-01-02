"""Backups in an object store: what was sent comes back, and nothing else is accepted."""

from __future__ import annotations

import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import offsite  # type: ignore[import-not-found]

STEM = "20270101T000000Z"


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, bytes]]:
    held: dict[str, bytes] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_PUT(self) -> None:
            held[self.path] = self.rfile.read(int(self.headers["Content-Length"]))
            self._answer(200)

        def do_GET(self) -> None:
            self._answer(200 if self.path in held else 404, held.get(self.path, b""))

        def _answer(self, status: int, body: bytes = b"") -> None:
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("ANTIBODY_OFFSITE_URL", f"http://127.0.0.1:{server.server_port}/b")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "a")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "b")
    yield held
    server.shutdown()


def backup(folder: Path) -> dict[str, bytes]:
    files = {f"{STEM}.{part}.gpg": part.encode() * 1000 for part in offsite.PARTS}
    for name, content in files.items():
        (folder / name).write_bytes(content)
    return files


def test_a_backup_comes_back_unchanged(store: dict[str, bytes], tmp_path: Path) -> None:
    files = backup(tmp_path)
    offsite.send(STEM, tmp_path)
    offsite.fetch(STEM, tmp_path / "new")
    assert {p.name: p.read_bytes() for p in (tmp_path / "new").iterdir()} == files


def test_a_changed_file_is_refused_and_nothing_is_kept(
    store: dict[str, bytes], tmp_path: Path
) -> None:
    backup(tmp_path)
    offsite.send(STEM, tmp_path)
    store[f"/b/{STEM}.base.gpg"] += b"!"
    with pytest.raises(SystemExit, match="not the file that was sent"):
        offsite.fetch(STEM, tmp_path / "new")
    assert not list((tmp_path / "new").iterdir())


def test_an_incomplete_backup_is_not_sent_and_a_plain_connection_is_refused(
    store: dict[str, bytes], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backup(tmp_path)
    (tmp_path / f"{STEM}.tar.gpg").unlink()
    with pytest.raises(SystemExit, match="tar"):
        offsite.send(STEM, tmp_path)
    assert not store
    monkeypatch.setenv("ANTIBODY_OFFSITE_URL", "http://s3.example.org/b")
    with pytest.raises(SystemExit, match="use https"):
        offsite.fetch(STEM, tmp_path / "new")
