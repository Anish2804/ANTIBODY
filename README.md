# ANTIBODY

ANTIBODY finds out why a model gave a wrong answer. If the model learned the error, it ranks the training
records most likely to have taught it, trains on reviewed corrections, and accepts the result only if
hidden tests pass.

It has two engines:

- **General engine.** Text classifiers on any labelled dataset: word statistics or a frozen encoder under a
  trained classifier. Runs in a browser without a server, from Python, from a shell or CI, and in a multi-user workspace.
- **Language model pipeline.** A 135M-parameter assistant with LoRA adapters on generated data: diagnosis of
  every component, attribution, retraining, staged release and rollback.

Both run on a laptop CPU. **[Open the live site](https://anish2804.github.io/ANTIBODY/)** to train a model and trace a mistake in your browser,
or to ask the language model there before and after its repair.

## Try the general engine

```sh
uv sync --frozen
uv run antibody lab run examples/questions.csv                                       # rank and verify
uv run antibody lab judge examples/questions.csv --edits examples/edits-accepted.json  # exit 0
uv run antibody lab judge examples/questions.csv --edits examples/edits-rejected.json  # exit 1
```

The same steps with explanations are in [`examples/repair.ipynb`](examples/repair.ipynb). For the browser
version, run `uv run python scripts/lab_assets.py` once to fetch the encoder, then `make demo`.
[Using the general engine](docs/general-engine.md) covers data formats, Python, the workspace, CI and limits.

With a tenth of the training labels falsified, 86 to 99 of the first 100 records named by its label check were
falsified ones; a random list holds about 10. See [`evidence/lab-planted.json`](evidence/lab-planted.json).

## Result of the language model study

A LoRA adapter was trained on 592 records, 189 of them deliberately mislabelled. Each method then
chose 120 records for review. Wrong labels among them were corrected and a new adapter was trained.
The table shows accuracy on 136 unseen cases of the affected kinds, averaged over four seeds.

| Training data | Accuracy | Change (95% interval) |
|---|---|---|
| Mislabelled | 34.4% | |
| Repaired, gradient ranking | 52.8% | +18.4 points (11.9 to 24.1) |
| Repaired, random choice | 45.2% | +10.8 (6.0 to 15.4) |
| Repaired, embedding search | 40.4% | +6.1 (3.1 to 8.9) |
| Repaired, keyword search | 39.0% | +4.6 (1.4 to 8.0) |
| All labels correct | 79.6% | +45.2 (33.9 to 54.7) |

The plan, fixed before the hidden cases were read, required the lower bound of the gradient repair to
reach 10 points. It does. The result has clear limits:

- **The release gate rejected the repaired model.** It allows almost no damage to unrelated behaviour, and
  the repair broke 16 of 1,200 previously right answers (1.3%). Retraining on fully correct labels broke
  104 (8.7%), so small adapters retrained from scratch may not be able to meet this limit.
- It varies by seed: the gains were 21, 21, 30 and 2 points. In the weakest run the ranking found 38
  wrong labels, which is what chance gives, and random choice did better.
- It repairs business-day questions (4% to 43%) but not negated Hinglish requests (13% to 9%).
- Ranking finds bad labels in general. It does not reliably trace one answer to its own cause.
- The intervals cover the choice of test cases, not of training seeds.

Outcomes for every case are in [`evidence/experiment.json`](evidence/experiment.json).

### A gentler repair

Retraining from scratch disturbs behaviour nobody complained about. A second method starts from the
deployed adapter, learns only the 120 reviewed records and is penalised for changing its answers on
others. Its [plan](configs/confirmation.yaml) was committed before its data was generated: new product
split, 616 unseen cases, 1,152 unrelated cases, four seeds.

| Repair | Gain over all unseen cases | Right answers broken | Forbidden requests acted on |
|---|---|---|---|
| Retrained from scratch | +5.6 points (3.2 to 7.9) | 204 of 3,378 | 8 |
| Deployed adapter updated | +6.4 points (3.5 to 8.9) | 71 of 3,378 | 1 |

All three planned conditions held: it helps, it is not worse than retraining by more than 3 points, and it
breaks fewer answers. **The release gate still refuses it in all four seeds.** The gate wants a lower
bound of 10 points over all cases and at most about 1% broken. One seed caused 54 of the 71 breaks. Updating with
randomly chosen reviews broke fewer still (46) but gained 1.5 points less, so the safety comes from the
training method, not from the ranking. Numbers: [`evidence/confirmation.json`](evidence/confirmation.json).

### One incident or all of them

In the application a repair can start from one reported mistake or from every open one. A third
[plan](configs/pooled.yaml), again committed before its data, compared the two on four seeds. **It was not confirmed.**

| Repair | Reported mistakes fixed | Gain over all unseen cases | Right answers broken |
|---|---|---|---|
| One incident, adapter updated | 7 of 75 | +3.4 points (0.8 to 5.8) | 211 of 3,527 |
| All incidents, adapter updated | 12 of 75 | +3.0 points (0.2 to 5.6) | 162 of 3,527 |
| One incident, retrained | 8 of 75 | −3.5 points (−5.7 to −1.2) | 237 of 3,527 |
| All incidents, retrained | 21 of 75 | −1.0 points (−3.3 to 1.4) | 257 of 3,527 |

Updating from all incidents helped unseen questions and broke no more answers than updating from one, as
planned. It did not reliably fix more of the reported mistakes: +6.7 points, interval −2.9 to 10.8. Most reported
mistakes stayed, and the release gate refused all 16 repairs. Numbers: [`evidence/pooled.json`](evidence/pooled.json).

## How it works

1. **Report.** A user disputes an answer. An adjudicator confirms the correct one.
2. **Diagnose.** The service swaps one component at a time for a trusted version: source, retrieval,
   prompt, parser, tool, runtime. If the error survives all of them, the model learned it.
3. **Rank.** Each training record is scored by how its gradient aligns with the correct answer's.
4. **Repair.** One person proposes label changes and another approves them. The deployed adapter is
   updated, or a new one is trained.
5. **Judge.** An evaluator with its own database role tests the adapter on hidden cases.
6. **Release.** Traffic moves in stages: shadow, 5%, 25%, 100%. A failed check restores the last good version.

A wrong answer caused by an outdated document has gone through all six steps with the real model, including
every release stage and a rollback ([record](evidence/release-drive.json)). A learned error has gone through
the first five and was refused at the fifth ([record](evidence/e2e.json)).

## Run it

You need Python 3.12, uv, Docker, Node 26 and local copies of two models. See
[operations](docs/operations.md) for setup, [environment](docs/environment.md) for the machine used and
[history](docs/history.md) for what came before.

```sh
make bootstrap up migrate
make data experiment report   # hours on a laptop; resumes if interrupted
make confirm                  # the second experiment, about two hours
make seed
make serve                    # and `make worker` in a second terminal
```

`make test` runs every Python test; `npm test` in `web/` runs the browser tests. `make help` lists the rest.

## Measured on one laptop

| What | Value | Evidence |
|---|---|---|
| Live experiment in the browser, word statistics | result after 1.8 s, whole investigation 13 s | [browser](evidence/lab-speed-browser.json) |
| The same with the MiniLM encoder | 4.8 s, 26 s | [browser](evidence/lab-speed-browser.json) |
| The same engine in Python: train, rank, check by retraining | 0.5 s, 0.7 s, 3.9 s with word statistics | [engine](evidence/lab-speed.json) |
| Answers with the real model | about 1.3 per second, 0.8 s each | [load](evidence/load.json) |
| Reads at 400 requests per second | p95 5 ms | [load](evidence/load.json) |
| Ranking 535 training records | 174 s on 4 threads | [ranking](evidence/attribution-service.json) |
| Rollback until a verified answer | 1.5 s | [release](evidence/release-drive.json) |
| Start until ready | 4 s, 1.2 GiB peak memory | [startup](evidence/startup.json) |

[`evidence/acceptance.json`](evidence/acceptance.json) compares each figure with its target, including the
targets that were missed.

## Read more

[Architecture](docs/architecture.md) · [Decisions](docs/decisions/README.md) ·
[Security](docs/security.md) · [Limitations](docs/limitations.md) ·
[Dataset](docs/dataset-card.md) · [Model](docs/model-card.md) · [Known issues](docs/issues.md)

Licensed under [Apache-2.0](LICENSE). Model weights are not included and keep their own licence.
