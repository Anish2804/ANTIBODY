from __future__ import annotations

import os
import secrets
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from psycopg.rows import dict_row

from antibody.store.db import Database

ENV_FILE = Path(__file__).parents[1] / ".env"
if ENV_FILE.is_file():
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            os.environ.setdefault(*line.split("=", 1))


@pytest.fixture(scope="session")
def tokenizer() -> Any:
    from antibody.ml import lm

    return lm.load_tokenizer(lm.base_model_dir())


@pytest.fixture(scope="session")
def tiny_model() -> Any:
    """Two-layer random Llama with a LoRA adapter whose B factors are non-zero."""
    import torch
    from transformers import LlamaConfig, LlamaForCausalLM

    from antibody.ml.training import TrainConfig, adapter_parameters, attach_adapter

    torch.manual_seed(1)
    base = LlamaForCausalLM(
        LlamaConfig(
            vocab_size=49152, hidden_size=32, intermediate_size=64, num_hidden_layers=2,
            num_attention_heads=4, num_key_value_heads=2,
        )
    )  # fmt: skip
    model = attach_adapter(base, TrainConfig(rank=4))
    with torch.no_grad():
        for name, parameter in adapter_parameters(model).items():
            if "lora_B" in name:
                parameter.normal_(std=0.05)
    return model.eval()


@pytest.fixture(scope="session")
def language_base(tmp_path_factory: pytest.TempPathFactory, tokenizer: Any) -> Path:
    import torch
    from transformers import LlamaConfig, LlamaForCausalLM

    from antibody.ml import lm
    from antibody.workbench import language

    torch.manual_seed(3)
    path = tmp_path_factory.mktemp("base")
    model = LlamaForCausalLM(LlamaConfig(
        vocab_size=49152, hidden_size=64, intermediate_size=128, num_hidden_layers=2,
        num_attention_heads=4, num_key_value_heads=2,
    ))  # fmt: skip
    # Stands in for pretraining: it knows other animals and vehicles, and how an answer looks.
    words = [
        ("cat", "pet animal"),
        ("bus", "vehicle"),
        ("horse", "pet animal"),
        ("train", "vehicle"),
    ]
    pairs = [
        lm.encode_pair(tokenizer, language.prompt_of(f"case {i}: the {word} is here"), answer)
        for i in range(64) for word, answer in words
    ]  # fmt: skip
    optimizer = torch.optim.AdamW(model.parameters(), lr=3e-3)
    for step in range(60):
        batch = lm.collate(pairs[step * 16 % 256 :][:16], tokenizer.pad_token_id)
        lm.answer_nll(model, *batch).mean().backward()
        optimizer.step()
        optimizer.zero_grad()
    model.save_pretrained(path)
    tokenizer.save_pretrained(path)
    return path


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    """A disposable database, dropped afterwards. Skipping is refused in CI."""
    import psycopg

    from antibody.store.db import migrate

    admin = os.environ.get("ANTIBODY_DATABASE_URL", "")
    name = f"antibody_test_{os.getpid()}"
    try:
        server = psycopg.connect(admin, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError:
        if os.environ.get("CI"):
            raise
        pytest.skip("no PostgreSQL reachable at ANTIBODY_DATABASE_URL; run `make up`")
    server.execute(f'CREATE DATABASE "{name}"')
    url = admin.rsplit("/", 1)[0] + "/" + name
    try:
        with psycopg.connect(url, row_factory=dict_row) as connection:
            migrate(connection)
        yield url
    finally:
        server.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
        server.close()


@pytest.fixture
def db(database_url: str) -> Iterator[Database]:
    database = Database(database_url, size=12)
    yield database
    database.close()


@pytest.fixture
def worker_db(database_url: str) -> Iterator[Database]:
    database = Database(database_url, "antibody_worker", size=4)
    yield database
    database.close()


@pytest.fixture
def tenant(db: Database) -> str:
    name = f"t_{secrets.token_hex(4)}"
    with db.tx() as tx:
        tx.execute("INSERT INTO tenants (tenant_id) VALUES (%s)", (name,))
    return name
