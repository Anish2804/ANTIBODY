# Operations

## Set up

Needs Python 3.12, uv, Docker, Node 26 and the two model directories named in `.env.example`.
`make models` downloads both models, 360 MB, if the directories are empty. Nothing else downloads a model.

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
| `ANTIBODY_PROFILE` | `laptop` | Resource profile, see below |
| `ANTIBODY_THREADS` | from the profile | Threads for generation in the API and for work in the worker |
| `ANTIBODY_ACCEPT_LIBRARIES` | unset | `1` serves versions tested with another release series of PyTorch, Transformers, PEFT or Tokenizers. Without it they are refused. Set it after an upgrade to evaluate them again |
| `ANTIBODY_RUNS_PER_MINUTE` | from the profile | Questions one user may ask per minute |
| `ANTIBODY_WEB` | `web/dist` | Built interface to serve |
| `ANTIBODY_INSECURE_COOKIES` | unset | `1` allows plain HTTP; for loopback only |

### Resource profiles

[`configs/profiles.yaml`](../configs/profiles.yaml) sets threads, questions per minute and the longest time of each kind of
background job.

| Where | Profile | Use |
|---|---|---|
| Public site | none | Runs in the visitor's browser with up to four workers |
| Two cores, 4 GB | `small` | Small datasets; the language model needs about 1.2 GiB for each process |
| Four cores, 8 GB | `laptop` | Default; every published measurement |
| Eight cores or more | `workstation` | Longer jobs; not measured |

There is no GPU profile. The three model studies ran on a Tesla T4 as scripts; the service itself has not been run on a GPU. A job over its limit is failed with the reason and is not
retried. A computation that never reports back keeps its thread busy until it ends; its result is discarded.

## Service objectives

Targets for one installation with the `laptop` profile, over 30 days. The last column was measured in minutes, not over
30 days, so it shows that the target is realistic, not that it has been kept.

| What | Target | Alert | Measured |
|---|---|---|---|
| Reads within 100 ms | 95% | `SlowReads` | p95 5 to 14 ms ([load](../evidence/load.json)) |
| Answers within 5 s, at up to one per second | 95% | `SlowAnswers` | slowest 0.83 s of 12 ([load](../evidence/load.json)) |
| Requests without a server error | 99% | `ServerErrors`, above 5% | no failure in 601,920 requests over 8 hours ([endurance](../evidence/endurance.json)) |
| A waiting job starts within 15 minutes | always | `JobsStalled` | |
| A rollback answers correctly within 60 s | always | `ServiceClosed` | 1.5 s ([release](../evidence/release-drive.json)) |

## Observe

Each process serves metrics on loopback without a login: the API on port 9300, the worker on 9301.
`make monitoring` starts three containers, all on loopback:

| Address | What |
|---|---|
| <http://127.0.0.1:3300> | Grafana with one dashboard: state, request and answer times, jobs, memory. Read-only, no login |
| <http://127.0.0.1:16686> | Jaeger with the last 5,000 traces, in memory |
| <http://127.0.0.1:9390> | Prometheus, 7 days, with the rules in `infra/prometheus/alerts.yml`; `make test-alerts` tests them |

To record traces, start both processes with `OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318`. The
`X-Trace-Id` of a response is then the identifier to search for in Jaeger, and a job appears in the trace of the
request that started it. `ANTIBODY_METRICS_PORT` moves the metrics ports.

| Alert | First step |
|---|---|
| `ServiceClosed` | Read the recovery report, fix the cause, choose "Verify again" |
| `ProcessDown` | Restart the process; expired leases return to the queue within 60 seconds |
| `JobsStalled` | Check that a worker runs and that the machine has memory for the model |
| `SlowReads`, `SlowAnswers` | Look for other load on the machine, then at `antibody_generation_queue_seconds`; lower the request rate in the profile |
| `JobQuarantined` | Read the job's `error`; a new command creates a new job |
| `ServerErrors` | Search both logs for the `trace_id` in the response; a job logs the identifier of the request that started it |
| `ErrorCameBack` | Open the new case, compare its bundle with the one that passed the permanent test, and roll back if it is the newer one |
| `UnusualConduct` | As auditor, read `GET /v1/conduct` and sample what the named person did. Withdraw the role or end the sessions if it does not hold up. A finding alone proves nothing |
| `TrafficShift` | Read `GET /v1/drift`, sample the affected requests, decide on a review |

## Check a change

`make lint` and `make test` cover the code. `make coverage` runs every suite and fails below 90% of lines and
branches; it stood at 95% on 2027-01-02. `make qualify` takes about 20 minutes: load, backup, recovery to a moment, staging with a rollback, and the
frozen evaluation. `make phase ID=02b` runs the check of one roadmap phase and
`make verify` runs all automatic ones, two at a time. Each run is recorded with its duration, memory and
test counts under `.antibody/checks/<commit>/`. The definitions are in `scripts/phase.py`.

## Release

1. Set the version in `pyproject.toml` and `web/package.json`, and give `CHANGELOG.md` a section for it.
2. `make staging` upgrades a separate installation from `origin/main` to this commit, rolls it back and upgrades it again
   (`PREVIOUS=ref` for another start). It uses ports 8400, 9400 and 9401 and the database `antibody_staging`, which it
   empties first. Commit `evidence/staging.json`.
3. Merge into `main`, then push the tag `v` plus the version. `release.yml` repeats every gate on a clean checkout and publishes
   the package, the site, component lists, checksums and a signed provenance. Started by hand, it does all but publish.

`gh attestation verify FILE --repo Anish2804/ANTIBODY` checks a downloaded file. `make lighthouse` measures the
built site and fails below 90 for speed or 100 for accessibility, best practices and search.

## Back up and restore

`make backup` writes the database and the model files, encrypted, to `.antibody/backups` and removes those older than 30
days. It runs when called; no schedule is included. Copy `.antibody/private/backup.key` to another place: it opens every backup, and
without it none can be read.

A backup on the same disk does not survive the loss of that disk. Any S3-compatible store can hold a second copy. Set `ANTIBODY_OFFSITE_URL`,
`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` and `AWS_REGION`, then

```sh
uv run python scripts/offsite.py send 20270101T105018Z
uv run python scripts/offsite.py fetch 20270101T105018Z     # on the new machine, then restore as below
```

The files are encrypted before they leave, and the key is not sent. Old copies in the store are removed by a lifecycle rule of the store; set it to 30
days, because deleted texts must go from backups too. One backup a day keeps 1.5 GiB ([drill](../evidence/offsite.json), `make offsite`). No provider
is set up for this installation.

To recover, restore into a database and a folder that do not exist yet. Deletions made since the backup are repeated.

```bash
uv run python scripts/backup.py restore 20270101T105018Z antibody_restored .antibody/restored
```

Then point `ANTIBODY_DATABASE_URL` at the new database, move the folder to `.antibody/artifacts`, run `make migrate` and
start the processes.

The database also archives its log to the volume `antibody_wal`, at least every ten minutes while something changes. From a
backup and this log the database can be put back to any moment after the backup, for example just before a mistake:

```bash
uv run python scripts/backup.py recover 2027-01-02T10:00:00+00:00 antibody_recovered
```

A separate server without network replays the log and its database is copied beside the original under the given name. The
archive is on the same disk as the database and not encrypted, so it helps after a mistake and not after the loss of the disk.
`make recovery-drill` checks it: of two changes, only the one before the chosen moment may be there
([result](../evidence/point-in-time.json)).

After both kinds of restore every session has ended, jobs that were running start again, and database logins come from
`make credentials` as usual, because backups hold no passwords of roles.

`make drill` does this beside the original and compares every table, grant, trigger and file. It also damages a copy of the
archive, and deletes the adapters from the restored folder, and checks that both are noticed.

## Database logins and certificates

`make serve`, `make worker` and `make app` issue a login for each process that ends after 12 hours. For a process that runs
longer, call `make credentials` again before that: the file is replaced and new connections read it. `antibody
credentials --revoke` ends every login at once, with its open connections.

`make up` creates the certificates in `.antibody/certs` and replaces them a month before they end. An existing `.env` needs
the two `PGSSL` lines of `.env.example`. `make check-connection` tries what has to fail.

## Capacity of one API process

On the development laptop (i5-1135G7, clients on the same machine) a page of 50 reported answers was served at most 480
times a second, at 8 waiting clients with a 95th percentile of 21 ms. Plan for 336 a second, 70% of that: with 32 clients
throughput fell to 409 and the 95th percentile rose to 221 ms. Queueing a job took 8 ms (95th percentile, one at a time), and a
change reached a connected console after 264 ms (median) because the event log is read twice a second. The process holds 1 GiB, nearly all of it
the model ([measurement](../evidence/capacity.json)). Questions are far slower, about 1.3 a second
([load test](../evidence/load.json)).

To plan another size, take the larger of these two numbers of API processes, each with 4 cores and 1.3 GiB:

- answers a second / (0.7 × 1.3), because one process generates one batch at a time
- reads a second / (0.7 × 480)

A hundred people who each ask twice a minute need 3.3 / 0.91, so 4 processes, and their reads need one. Add 1.5 GiB for each worker; one worker
trains one job at a time. This is a calculation from one machine. Two things in it are not measured: several hosts on one
database, and more than one API process, where `SSE_LIMIT_PER_TENANT` and the generator's waiting line count for each process alone.

## Eight hours of normal load

At 0.9 questions and 20 reads a second with a training job every ten minutes, all 25,920 questions, 576,000 reads and
48 jobs succeeded. The median answer took 0.78 s in the first hour and 0.82 s in the last, while the processor warmed
from 69 to 87 °C. Memory of the API grew by 58 MiB in five hours and then stayed level; open files did not grow. The
run used a separate installation on the development laptop ([measurement](../evidence/endurance.json)).

## Renew the hidden questions

Every decision of the gate tells its reader a little about the hidden questions. A report therefore states
`earlier_decisions_on_hidden_suite`. Before a claim that counts, install unused questions with the owner's database login:

`uv run --frozen antibody renew-suite 1`

The number counts renewals; there are twelve. The command refuses questions that share a group or a text with any earlier split,
and keeps the retired suite under its digest so that old decisions can be checked. The nouns are those of the first hidden suite in a
new form, such as "a portable scanner", so a renewal is less new than a new subject would be.

## Limit questions and delete old data

`ANTIBODY_RUNS_PER_MINUTE` sets how many questions one user may ask per minute (default 30). Raise it for
load tests. `make expire` deletes answers older than 90 days (`DAYS=n`) that nobody
reported, and `antibody expire --tenant T --principal P` deletes one person's whatever their age. A reported
answer is evidence for a case, so both keep its record, without its text if it is personal
([rules](security.md#data-kept-and-deleted)).

A training that was interrupted continues from a copy of its checkpoints and leaves the old copy behind. `antibody leftovers`
lists the copies that no bundle, artifact record or lineage names, 30 days after their training ended (`--days n`, at least 1).
`--delete` removes them. Directories the database does not know and trainings in quarantine are never listed.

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

The site is static and is served by GitHub Pages from this repository. Pages allows 1 GB per site
and about 100 GB of traffic a month; the site has 188 MB, of which 38 MB load only with the
encoder and 142 MB only with the language model.

A push to `main` that touches the site starts `.github/workflows/pages.yml`: fetch the pinned models and datasets,
build, run a live experiment with both classifiers and ask the language model on the build, publish, repeat the experiments on the published site. A
build that fails is not published. `availability.yml` repeats the last step daily; GitHub emails the owner if it fails.

Before a merge, `make compare-site SITE_URL=https://anish2804.github.io/ANTIBODY/` photographs every page of the published site
at two widths in light and dark, and lists the pages of the new build that look different. The pictures are in
`web/test-results`. A page that was meant to change is listed too, so a person reads the list.

After a change to what the site publishes, `scripts/site_audit.py` compares each published file with the package of the workflow and
searches both for private content; its first lines give the two commands.

To go back, revert the commit on a branch and merge it.
`make check-site SITE_URL=https://anish2804.github.io/ANTIBODY/` runs the check by hand. For a local build with the encoder, run
`uv run python scripts/lab_assets.py` first.

The files of the language model come from the release `browser-model-1`. To change them, run `scripts/browser_model.py` as its first lines say, attach the files
to a release with the next number, set that number in `scripts/lab_assets.py`, and commit both with the new `model.json`.
