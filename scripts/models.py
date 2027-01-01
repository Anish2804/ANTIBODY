"""Download the pinned language model and sentence encoder into the directories named in the environment.

Nothing else in the project downloads a model. A directory that already holds the right weights is left alone.
"""

from __future__ import annotations

import os
from pathlib import Path

from huggingface_hub import snapshot_download

from antibody.ml import lm

ENCODER = "sentence-transformers/all-MiniLM-L6-v2@1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
MODELS = {
    "ANTIBODY_BASE_MODEL": (lm.BASE_NAME, lm.BASE_SHA256),
    "ANTIBODY_ENCODER": (
        ENCODER,
        "53aa51172d142c89d9012cce15ae4d6cc0ca6895895114379cacb4fab128d9db",
    ),
}


def main() -> None:
    for variable, (pinned, digest) in MODELS.items():
        target = Path(os.environ[variable])
        weights = target / "model.safetensors"
        if not weights.is_file():
            name, revision = pinned.split("@")
            wanted = ["*.json", "*.txt", "model.safetensors"]
            snapshot_download(name, revision=revision, local_dir=target, allow_patterns=wanted)
        if (found := lm.file_sha256(weights)) != digest:
            raise SystemExit(f"{target} holds other weights than {pinned}: {found}")
        print(f"{variable}: {pinned}")


if __name__ == "__main__":
    main()
