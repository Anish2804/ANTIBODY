"""Read-only report of what the project needs. Prints no paths, identities or secrets."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

MIN_MEMORY_MIB = 2500
MIN_DISK_GIB = 5


def available_mib() -> int:
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable"):
            return int(line.split()[1]) // 1024
    raise RuntimeError("MemAvailable not found")


def disk_encryption() -> str:
    """Whether the disk below Docker's volumes, which hold the database, is encrypted by this system."""
    folder = "/var/lib/docker" if Path("/var/lib/docker").exists() else "/"
    try:
        device = subprocess.run(["findmnt", "-no", "SOURCE", "-T", folder],
                                check=True, capture_output=True, text=True).stdout.strip()  # fmt: skip
        layers = subprocess.run(["lsblk", "-sno", "TYPE", device],
                                check=True, capture_output=True, text=True).stdout.split()  # fmt: skip
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return "yes" if "crypt" in layers else "no, so anyone who takes the disk can read the database"


def main() -> int:
    missing = [t for t in ("uv", "git", "docker", "node", "npm", "gitleaks") if not shutil.which(t)]
    memory, disk = available_mib(), shutil.disk_usage(".").free // 2**30
    images = Path("/var/lib/docker")  # building the application image needs about 5 GiB here
    room = shutil.disk_usage(images if images.exists() else "/").free // 2**30
    base = Path(os.environ.get("ANTIBODY_BASE_MODEL") or "/nonexistent")
    encoder = Path(os.environ.get("ANTIBODY_ENCODER") or "/nonexistent")
    checks = {
        "python 3.12": sys.version_info[:2] == (3, 12),
        f"tools (missing: {', '.join(missing) or 'none'})": not missing,
        f"memory available {memory} MiB, need {MIN_MEMORY_MIB}": memory >= MIN_MEMORY_MIB,
        f"disk free {disk} GiB, need {MIN_DISK_GIB}": disk >= MIN_DISK_GIB,
        "ANTIBODY_BASE_MODEL has weights": (base / "model.safetensors").is_file(),
        "ANTIBODY_ENCODER has weights": (encoder / "model.safetensors").is_file(),
    }
    for name, passed in checks.items():
        print(f"{'ok  ' if passed else 'FAIL'} {name}")
    print(f"info {room} GiB free for Docker images; `make image` needs about 5")
    print(f"info database disk encrypted: {disk_encryption()}")
    print(f"info logical CPUs {os.cpu_count()}, load {os.getloadavg()[0]:.1f}")
    return not all(checks.values())


if __name__ == "__main__":
    sys.exit(main())
