"""Public datasets and encoders from Hugging Face. Only its own hosts are contacted, size-capped."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from antibody.workbench.datasets import MAX_BYTES, DatasetError, read_rows

NAME = re.compile(r"[\w.-]{1,96}(/[\w.-]{1,96})?")
HOSTS = ("huggingface.co", "datasets-server.huggingface.co")
HOST_SUFFIXES = (".huggingface.co", ".hf.co")
ENCODER_FILES = ("*.safetensors", "*.json", "vocab.txt", "merges.txt")


def _allowed(url: str) -> bool:
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ""
    return parts.scheme == "https" and (host in HOSTS or host.endswith(HOST_SUFFIXES))


class _SameHosts(urllib.request.HTTPRedirectHandler):
    """A redirect could otherwise point the request at a private address."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:  # fmt: skip
        if not _allowed(newurl):
            raise DatasetError("HUB_REFUSED", "the download was redirected to another site")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_SameHosts)


def _get(url: str) -> bytes:
    if not _allowed(url):
        raise DatasetError("HUB_REFUSED", "only huggingface.co is contacted")
    try:
        with _opener.open(url, timeout=60) as response:
            data: bytes = response.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as error:
        raise DatasetError("HUB_REFUSED", f"Hugging Face answered {error.code}") from None
    except (urllib.error.URLError, TimeoutError):
        raise DatasetError("HUB_UNREACHABLE", "Hugging Face could not be reached") from None
    if len(data) > MAX_BYTES:
        raise DatasetError("FILE_TOO_LARGE", f"at most {MAX_BYTES // 2**20} MiB are accepted")
    return data


def check_name(name: str) -> str:
    if not NAME.fullmatch(name) or ".." in name:
        raise DatasetError("BAD_NAME", "write the name as owner/dataset")
    return name


def dataset_rows(name: str, config: str | None = None) -> list[dict[str, Any]]:
    """Rows of the first Parquet file of each split, with a ``split`` column."""
    query = urllib.parse.urlencode({"dataset": check_name(name)})
    listed = json.loads(_get(f"https://datasets-server.huggingface.co/parquet?{query}"))
    files = listed.get("parquet_files", [])
    chosen = config or (files[0]["config"] if files else None)
    rows: list[dict[str, Any]] = []
    done: set[str] = set()
    for file in files:
        if file["config"] != chosen or file["split"] in done:
            continue
        done.add(file["split"])
        rows += [r | {"split": file["split"]} for r in read_rows(_get(file["url"]), "parquet")]
    if not rows:
        raise DatasetError("HUB_REFUSED", "the dataset has no readable Parquet files")
    return rows


def language_model_directory(name: str, revision: str | None = None) -> Path:
    """Download a causal language model once, after its configuration shows that it can be used."""
    from huggingface_hub import hf_hub_download, snapshot_download

    from antibody.workbench.language import check_architecture

    config = hf_hub_download(check_name(name), "config.json", revision=revision)
    check_architecture(json.loads(Path(config).read_text()))
    return Path(snapshot_download(name, revision=revision, allow_patterns=list(ENCODER_FILES)))


def encoder_directory(name: str, revision: str | None = None) -> Path:
    """Download an encoder once. Pickle weights and repository code are never requested."""
    from huggingface_hub import snapshot_download

    return Path(
        snapshot_download(check_name(name), revision=revision, allow_patterns=list(ENCODER_FILES))
    )
