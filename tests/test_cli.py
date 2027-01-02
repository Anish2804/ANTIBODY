"""The commands an operator uses, run as they are typed."""

from __future__ import annotations

import json
import secrets
import stat
import sys
from collections.abc import Callable
from pathlib import Path

import psycopg
import pytest

from antibody import cli, seed
from antibody.ml import training
from antibody.services.errors import Conflict

pytestmark = pytest.mark.db


@pytest.fixture
def antibody(
    database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> Callable[..., str]:
    monkeypatch.setenv("ANTIBODY_HOME", str(tmp_path))
    monkeypatch.setenv("ANTIBODY_DATABASE_URL", database_url)
    monkeypatch.delenv("ANTIBODY_DATABASE_URL_FILE", raising=False)

    def run(*arguments: str) -> str:
        monkeypatch.setattr(sys, "argv", ["antibody", *arguments])
        with pytest.raises(SystemExit) as ended:
            cli.main()
        assert ended.value.code in (None, 0), ended.value.code
        return capsys.readouterr().out

    return run


def test_migrate_applies_nothing_twice(antibody: Callable[..., str]) -> None:
    assert antibody("migrate") == "applied: nothing pending\n"


def test_logins_are_private_files_that_work_until_revoked(
    antibody: Callable[..., str], tmp_path: Path
) -> None:
    antibody("credentials", "--hours", "1")
    files = [tmp_path / "logins" / process / "database-url" for process in ("api", "worker")]
    for file in files:
        assert stat.S_IMODE(file.stat().st_mode) == 0o600
        with psycopg.connect(file.read_text()) as login:
            assert login.execute("SELECT 1").fetchone() == (1,)
    assert "1 logins ended" in antibody("credentials", "--revoke")
    for file in files:
        with pytest.raises(psycopg.OperationalError):
            psycopg.connect(file.read_text())


@pytest.mark.model
def test_seed_loads_a_finished_experiment(
    antibody: Callable[..., str], database_url: str, tmp_path: Path, tokenizer: object, monkeypatch: pytest.MonkeyPatch
) -> None:  # fmt: skip
    from antibody.data.build import read_jsonl
    from tests.test_ml import fresh_tiny

    tenant = f"t_{secrets.token_hex(4)}"
    monkeypatch.setattr(seed, "TENANT", tenant)
    monkeypatch.setattr(seed.seed, "__defaults__", (tenant,))
    antibody("data")
    rows = read_jsonl(tmp_path / "data/train_faulty.jsonl")[:16]
    run = tmp_path / "experiment/seed-0/faulty"
    report = training.train(
        fresh_tiny(), tokenizer, rows, training.TrainConfig(rank=4, epochs=1), run / "checkpoints"
    )
    (run / "train.json").write_text(json.dumps(report))

    printed = antibody("seed")
    accounts = tmp_path / "private/demo-accounts.json"
    assert stat.S_IMODE(accounts.stat().st_mode) == 0o600
    saved = json.loads(accounts.read_text())
    assert saved["tenant"] == tenant
    assert not any(password in printed for password in saved["passwords"].values())
    with psycopg.connect(database_url) as owner:
        row = owner.execute(
            "SELECT b.content->>'retriever' FROM deployments d JOIN bundles b ON b.digest = d.stable_digest "
            "WHERE d.tenant_id = %s", (tenant,),
        ).fetchone()  # fmt: skip
    assert row == ("content_words",)

    renewed = json.loads(antibody("renew-suite", "1", "--tenant", tenant))
    assert renewed["decisions_it_made"] == 0
    with psycopg.connect(database_url) as owner:
        suites = dict(owner.execute(
            "SELECT suite, count(*) FROM evaluator.labels WHERE tenant_id = %s GROUP BY suite", (tenant,)
        ).fetchall())  # fmt: skip
    # The old questions stay, so a past decision can still be checked.
    assert suites[f"lockbox-{renewed['retired']}"] == suites["lockbox"] == renewed["cases"]
    antibody("renew-suite", "2", "--tenant", tenant)
    # Number 1 is no longer in use, but its questions have been seen.
    monkeypatch.setattr(sys, "argv", ["antibody", "renew-suite", "1", "--tenant", tenant])
    with pytest.raises(Conflict, match="portable"):
        cli.main()
    assert "registry:" in antibody("track")


def test_expire_needs_both_names_of_a_person(
    antibody: Callable[..., str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert isinstance(json.loads(antibody("expire", "--days", "90")), dict)
    monkeypatch.setattr(sys, "argv", ["antibody", "expire", "--tenant", "t"])
    with pytest.raises(SystemExit, match="go together"):
        cli.main()
