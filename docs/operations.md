# Operations

## Set up

Needs Python 3.12, uv, Docker, Node 26 and the two model directories named in `.env.example`.
Nothing downloads a model for you.

```sh
cp .env.example .env      # then set ANTIBODY_BASE_MODEL and ANTIBODY_ENCODER
make bootstrap doctor     # locked environment, then a read-only check of this machine
make up migrate           # PostgreSQL on 127.0.0.1:55432
make data experiment      # generate data, train and evaluate every arm; resumable
make report seed          # evidence file, then a demonstration tenant
```

Run `make serve` and `make worker` in two terminals. The console is at <http://127.0.0.1:8300> once
`npm ci && npm run build` has run in `web/`. `make seed` writes one generated password per role to
`.antibody/private/demo-accounts.json`.

To run them in containers instead, use `make image app`. The containers share the host's network because
the listeners accept only loopback connections. They mount the artifact folder and, read-only, the two
model caches. Hidden labels and account files stay on the host.

## Work a case

Sign in to the console and open an incident. Each step appears when the previous one is finished, and
its form or button only for the role that may act:

| Step | Role |
|---|---|
| Confirm the correct answer | `adjudicator` |
| Start the diagnosis, rank records, propose changes, retrain, test | `ml_operator` |
| Approve or reject a proposed change | `patch_reviewer` |
| Move a tested candidate to the next stage, or roll back | `release_maintainer` |

"Background work" shows waiting and failed jobs and the progress of the running one.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `ANTIBODY_BASE_MODEL` | none | Directory of the pinned base model |
| `ANTIBODY_ENCODER` | none | Directory of the sentence encoder |
| `ANTIBODY_LAB_ENCODER` | `.antibody/lab/source/minilm-q8.onnx` | Encoder of the workspace, with `tokenizer.json` beside it |
| `ANTIBODY_DATABASE_URL` | none | PostgreSQL connection for the service |
| `ANTIBODY_DB_PASSWORD` | `antibody-local` | Password given to the local container |
| `ANTIBODY_HOME` | `.antibody` | Data, checkpoints, artifacts and backups |
| `ANTIBODY_POLICY` | `configs/release.yaml` | Release and drift policy |
| `ANTIBODY_THREADS` | `4` | Threads for generation in the API |
| `ANTIBODY_WEB` | `web/dist` | Built interface to serve |
| `ANTIBODY_INSECURE_COOKIES` | unset | `1` allows plain HTTP; for loopback only |

## Observe

Each process serves metrics on loopback without a login: the API on port 9300, the worker on 9301.
`docker compose -f infra/compose.yaml --profile observability up -d prometheus` scrapes both and
evaluates the rules in `infra/prometheus/alerts.yml`. `make test-alerts` tests those rules.

| Alert | First step |
|---|---|
| `ServiceClosed` | Read the recovery report, fix the cause, choose "Verify again" |
| `ProcessDown` | Restart the process; expired leases return to the queue within 60 seconds |
| `JobsStalled` | Check that a worker runs and that the machine has memory for the model |
| `JobQuarantined` | Read the job's `error`; a new command creates a new job |
| `ServerErrors` | Search both logs for the `trace_id` in the response; a job logs the identifier of the request that started it |
| `TrafficShift` | Read `GET /v1/drift`, sample the affected requests, decide on a review |

## Check a change

`make lint` and `make test` cover the code. `make phase ID=02b` runs the check of one roadmap phase and
`make verify` runs all automatic ones, two at a time. Each run is recorded with its duration, memory and
test counts under `.antibody/checks/<commit>/`. The definitions are in `scripts/phase.py`.

## Back up and restore

`make drill` writes the database (`.dump`) and the model files (`.tar`) to `.antibody/backups`, restores
both into scratch copies and compares every table, grant, trigger and file. It also deletes the adapters
from the scratch copy, checks that the loss is noticed, and recovers them from the archive.

To recover for real, restore a `.dump` into an empty database, extract the `.tar` with the same time into
an empty `.antibody/artifacts`, point `ANTIBODY_DATABASE_URL` at the database, run `make migrate` and start
the processes. Copy the archives to another disk; they do not protect against losing this one.

## Limit questions and delete old data

`ANTIBODY_RUNS_PER_MINUTE` sets how many questions one user may ask per minute (default 30). Raise it for
load tests. `make expire` deletes answers older than 90 days (`DAYS=n`) that nobody
reported, and `antibody expire --tenant T --principal P` deletes one person's whatever their age. A reported
answer is evidence for an incident, so both keep it; the second command prints how many it kept.

## Troubleshoot

| Symptom | Cause |
|---|---|
| `set ANTIBODY_DATABASE_URL` | `.env` was not loaded; use the `make` targets |
| Tests are skipped with "no PostgreSQL" | Run `make up` |
| `adapter digest does not match the bundle` | An artifact changed or was damaged; restore it from a backup |
| `GENERATION_QUEUE_FULL` | More than eight requests are waiting; retry after the given delay |
| `no model.safetensors in …` in a container | The model path in `.env` is outside a Hugging Face cache folder |
| Training stops for lack of memory | Close other programs and rerun the same command; it resumes from a checkpoint |

## Public site

The site is static and is served by GitHub Pages from a separate public repository. Pages allows 1 GB per site
and about 100 GB of traffic a month; the site has 46 MB, of which 38 MB load only with the encoder.

1. `uv run python scripts/lab_assets.py` fetches the pinned encoder and datasets and checks their digests.
2. `make publish-site CHECKOUT=dir` builds, runs a live experiment with both models on the build, and commits to
   the checkout. It pushes nothing.
3. `git -C dir push` publishes. The availability workflow there waits for the new page and repeats the experiments,
   then again every day. GitHub sends the owner of the repository an email if it fails.
4. To go back: `git -C dir revert HEAD && git -C dir push`.

`make check-site SITE_URL=https://anish2804.github.io/antibody-demo/` runs the same check by hand.
