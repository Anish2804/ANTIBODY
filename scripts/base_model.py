"""Download the pinned base model into the directory named by ANTIBODY_BASE_MODEL, unless it is there."""

from __future__ import annotations

import os
from pathlib import Path

from huggingface_hub import snapshot_download

from antibody.ml import lm


def main() -> None:
    target = Path(os.environ["ANTIBODY_BASE_MODEL"])
    if not (target / "model.safetensors").is_file():
        name, revision = lm.BASE_NAME.split("@")
        snapshot_download(
            name,
            revision=revision,
            local_dir=target,
            allow_patterns=["*.json", "*.txt", "model.safetensors"],
        )
    if lm.file_sha256(target / "model.safetensors") != lm.BASE_SHA256:
        raise SystemExit(f"{target} holds other weights than {lm.BASE_NAME}")
    print(f"{lm.BASE_NAME} is in {target}")


if __name__ == "__main__":
    main()
