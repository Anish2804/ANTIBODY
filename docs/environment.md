# Environment

Everything in `evidence/` was measured on this machine unless a file says otherwise.

| Part | Value |
|---|---|
| CPU | Intel Core i5-1135G7, 4 cores, 8 threads, 8 MiB L3 |
| Memory | 7.6 GiB, plus 4 GiB swap |
| GPU | None in this laptop. The model studies ran on a free Tesla T4, one process for each GPU; their graphics memory was not recorded |
| System | Linux 7.0.0-56, x86-64 |
| Python | 3.12, uv 0.14.0 |
| Model libraries | PyTorch 2.16.0 (CPU), Transformers 5.27.1, PEFT 0.22.0 |
| Service | FastAPI 0.170.8, psycopg 3.3.11, PostgreSQL 17 |
| Web | Node 26.15.1 |
| Containers | Docker 29.1.3, Compose 2.40.3 |

`uv.lock` and `web/package-lock.json` pin the full set. `make doctor` checks a machine before a run.

## What affects the numbers

- This is a laptop, not an isolated benchmark host. Heat and other programs change timings. Under a model
  workload it ran at a median of 2.6 GHz of its 4.2 GHz at 87 °C, without a throttling event and without
  memory pressure ([state](../evidence/host-state.json), `scripts/host_state.py`).
- Hardware counters are closed to ordinary users here, so no measurement uses them.
- The experiment ran two seeds at a time with two threads each, so its training and attribution times
  are for a shared CPU.
- Load tests run the client on the same machine as the service.
- Greedy decoding and fixed seeds remove sampling noise. Other library versions or thread counts can
  still change results slightly.

## Speed of the model

One process, idle machine, 24 generated questions with a median of 22 prompt tokens
([figures](../evidence/speed.json), `bench/speed.py`).

| Threads | First token, median | Tokens per second | One answer, median | CPU seconds per answer | Answers per second, batches of 8 |
|---|---|---|---|---|---|
| 1 | 111 ms | 25 | 1.18 s | 1.2 | 2.5 |
| 2 | 77 ms | 33 | 0.90 s | 1.8 | 3.6 |
| 4 | 55 ms | 33 | 0.86 s | 3.5 | 4.9 |
| 8 | 65 ms | 24 | 1.17 s | 9.2 | 4.0 |

The service uses four threads. For single answers two are nearly as fast and use half the CPU time; four pay
off for batches. Eight share four cores and are slower.

Training reads 396 tokens per second and saves a 5.6 MB checkpoint in 23 ms. Loading and verifying an adapter takes 8 ms
(95th percentile), loading the base model 0.4 s with its file already in memory.

## Memory of a heavy job

One heavy job runs at a time, and a quarter of the memory that is free before it stays free. With 5.6 GiB free that leaves 4.2 GiB.

| Job | Peak | Measured in |
|---|---|---|
| API with its model | 1.25 GiB | [steady load](../evidence/steady.json) |
| Worker with its model | 1.0 GiB, 2.1 GiB while it evaluates a repair | [endurance](../evidence/endurance.json), [flow](../evidence/e2e.json) |
| Training, batch of 8 to 16 | 0.6 to 1.1 GiB | [accounting](../evidence/accounting.json) |

API and evaluating worker together take 3.4 GiB and fit. A second model process beside them would not, which is why checks that load
the model run one after another. The estimate from tensor sizes was 38% too low, so these measured values are used for planning. The disk once
filled up ([issue 24](issues.md)); training needs 17 MB for its three checkpoints, a container image 2.7 GB.

## Repository

`Anish2804/ANTIBODY` on GitHub, public since 2027-01-01 by the owner's decision. `main` is protected on the server: changes
arrive by pull request, six checks have to pass (`python`, `web`, `action`, `evidence`, `model`, `review`), and a forced push
is refused. A local hook also refuses commits on `main`.
