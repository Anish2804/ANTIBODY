"""Keep encrypted backups in an S3-compatible object store, apart from the disk that holds the database.

python scripts/offsite.py send 20270101T120000Z       upload one backup
python scripts/offsite.py fetch 20270101T120000Z      bring it back after the disk was lost
python scripts/offsite.py drill                       both, with a store in a local container

ANTIBODY_OFFSITE_URL names the store and bucket, for example https://s3.example.org/backups. The usual AWS_ACCESS_KEY_ID,
AWS_SECRET_ACCESS_KEY and AWS_REGION name the account. Files are sealed before they leave and the key is never sent.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

from backup import FOLDER, HOME, restore_files

from antibody.store.backup import KEEP_DAYS

ROOT = Path(__file__).parents[1]
OUT = ROOT / "evidence/offsite.json"
IMAGE = "chrislusf/seaweedfs@sha256:99e4fa17c0e5e449e75faa67957a6216b4c342f9c5ab868474c25d5f028c3aef"  # 4.59
PARTS = ("dump", "tar", "base")


def digest(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def request(name: str, *options: str) -> None:
    """curl signs the request and streams the file. The account goes through a pipe, so no process list shows it."""
    base = os.environ["ANTIBODY_OFFSITE_URL"].rstrip("/")
    if urlsplit(base).scheme != "https" and urlsplit(base).hostname != "127.0.0.1":
        raise SystemExit("use https for a store on another machine")
    account = f'user = "{os.environ["AWS_ACCESS_KEY_ID"]}:{os.environ["AWS_SECRET_ACCESS_KEY"]}"\n'
    region = os.environ.get("AWS_REGION", "us-east-1")
    subprocess.run(
        ["curl", "-sS", "--fail-with-body", "--retry", "3", "--retry-connrefused", "-K", "-",
         "--aws-sigv4", f"aws:amz:{region}:s3", *options, f"{base}/{name}"],
        input=account, text=True, check=True,
    )  # fmt: skip


def send(stem: str, folder: Path = FOLDER) -> dict[str, dict[str, int | str]]:
    """The list of files goes last, so an interrupted upload is never mistaken for a backup."""
    files = [folder / f"{stem}.{part}.gpg" for part in PARTS]
    if missing := [f.name for f in files if not f.exists()]:
        raise SystemExit(f"not in {folder}: {', '.join(missing)}")
    listed: dict[str, dict[str, int | str]] = {
        f.name: {"bytes": f.stat().st_size, "sha256": digest(f)} for f in files
    }
    for file in files:
        request(file.name, "-o", os.devnull, "-T", str(file))
    with tempfile.NamedTemporaryFile("w", suffix=".json") as handle:
        json.dump(listed, handle)
        handle.flush()
        request(f"{stem}.json", "-o", os.devnull, "-T", handle.name)
    return listed


def fetch(stem: str, folder: Path = FOLDER) -> None:
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=folder) as scratch:
        listing = Path(scratch, "list.json")
        request(f"{stem}.json", "-o", str(listing))
        listed = json.loads(listing.read_text())
        if set(listed) != {f"{stem}.{part}.gpg" for part in PARTS}:
            raise SystemExit("the list in the store names other files")
        for name, about in listed.items():
            arrived = Path(scratch, name)
            request(name, "-o", str(arrived))
            if digest(arrived) != about["sha256"]:
                raise SystemExit(f"{name} is not the file that was sent")
        for name in listed:
            Path(scratch, name).rename(folder / name)


def drill() -> None:
    newest = max(FOLDER.glob("*.dump.gpg"), default=None)
    if newest is None:
        raise SystemExit("run `make backup` first")
    stem, name, port = newest.name.split(".")[0], f"antibody-offsite-{secrets.token_hex(4)}", 8433
    os.environ |= {
        "ANTIBODY_OFFSITE_URL": f"http://127.0.0.1:{port}/backups",
        "AWS_ACCESS_KEY_ID": secrets.token_hex(8), "AWS_SECRET_ACCESS_KEY": secrets.token_hex(16),
    }  # fmt: skip
    with tempfile.TemporaryDirectory(dir=HOME) as folder:
        work = Path(folder)
        (work / "s3.json").write_text(json.dumps({"identities": [{
            "name": "drill", "actions": ["Admin", "Read", "Write", "List"],
            "credentials": [{"accessKey": os.environ["AWS_ACCESS_KEY_ID"], "secretKey": os.environ["AWS_SECRET_ACCESS_KEY"]}],
        }]}))  # fmt: skip
        subprocess.run(
            ["docker", "run", "--rm", "--detach", "--name", name, "--memory", "512m", "--publish", f"127.0.0.1:{port}:8333",
             "--volume", f"{(work / 's3.json').resolve()}:/s3.json:ro", "--tmpfs", "/data:size=300m", IMAGE,
             "server", "-dir=/data", "-s3", "-s3.config=/s3.json", "-volume.max=3", "-master.volumeSizeLimitMB=64"],
            check=True, stdout=subprocess.DEVNULL,
        )  # fmt: skip
        try:
            for _ in range(60):
                try:
                    request("", "-X", "PUT", "-o", os.devnull)
                    break
                except subprocess.CalledProcessError:
                    time.sleep(1)
            else:
                raise SystemExit("the store did not start")
            started = time.perf_counter()
            listed = send(stem)
            sent = time.perf_counter() - started
            account = os.environ["AWS_SECRET_ACCESS_KEY"]
            os.environ["AWS_SECRET_ACCESS_KEY"] = secrets.token_hex(16)
            refused = False
            try:
                request(f"{stem}.json", "-o", os.devnull)
            except subprocess.CalledProcessError:
                refused = True
            os.environ["AWS_SECRET_ACCESS_KEY"] = account
            started = time.perf_counter()
            fetch(stem, work / "fetched")
            fetched = time.perf_counter() - started
        finally:
            subprocess.run(["docker", "stop", "--time", "2", name], stdout=subprocess.DEVNULL)
        same = all(digest(work / "fetched" / n) == digest(FOLDER / n) for n in listed)
        restored = work / "artifacts"
        restore_files(stem, restored, work / "fetched")
        files = [p for p in restored.rglob("*") if p.is_file()]
        whole = all(
            digest(p) == digest(HOME / "artifacts" / p.relative_to(restored)) for p in files
        )
    size = sum(int(f["bytes"]) for f in listed.values())
    result = {
        "store": IMAGE, "backup": stem, "bytes": size, "send_seconds": round(sent, 2), "fetch_seconds": round(fetched, 2),
        "wrong_account_refused": refused, "fetched_files_identical": same,
        "model_files_restored": len(files), "model_files_identical": whole,
        "gib_kept_with_one_backup_a_day": round(size * KEEP_DAYS / 2**30, 2),
        "limits": "The store ran on the same machine, so the times hold no network. Nothing was sent to a provider.",
    }  # fmt: skip
    OUT.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))
    if not (refused and same and whole and files):
        raise SystemExit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    steps = parser.add_subparsers(dest="step", required=True)
    for step in ("send", "fetch"):
        steps.add_parser(step).add_argument("stem")
    steps.add_parser("drill")
    args = parser.parse_args()
    if args.step == "drill":
        drill()
    elif args.step == "send":
        print(json.dumps(send(args.stem), indent=1))
    else:
        fetch(args.stem)
        print(f"{args.stem} is back in {FOLDER}")


if __name__ == "__main__":
    main()
