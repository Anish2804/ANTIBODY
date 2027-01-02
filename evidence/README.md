# Evidence

Each file is written by the command beside it. Failed and rejected outcomes are kept.

| File | Supports | Command |
|---|---|---|
| `experiment.json` | Repair accuracy, rankings, per-case outcomes for four seeds | `make experiment report` |
| `confirmation.json`, `confirmation-cases.json` | The gentler repair against its planned conditions, and per-case outcomes | `make confirm` |
| `pooled.json` | Repairs from one incident against repairs from all, judged by their plan: not confirmed | `make pooled` |
| `e2e-continue.json` | The flow of `e2e.json` with the deployed adapter updated instead of retrained | `scripts/e2e.py --method continue` |
| `e2e-continue-before-fix.json` | The same flow before issue 31 was fixed | as above |
| `e2e.json` | A learned failure investigated over HTTP with the real model, including a killed worker | `scripts/e2e.py` |
| `release-drive.json` | A configuration repair taken through every stage and rolled back | `scripts/release_drive.py` |
| `restore-drill.json` | An encrypted backup restores with identical rows, grants and triggers, and a damaged one is refused | `make drill` |
| `point-in-time.json` | The database goes back to a moment between two changes | `make recovery-drill` |
| `ci-times.json` | Duration and outcome of every workflow run on GitHub, and what each tested commit changed | `scripts/ci_times.py` |
| `database-connection.json` | Unencrypted and mistaken database connections are refused | `make check-connection` |
| `load.json`, `load-before-connection-fix.json` | Latency and overload behaviour of the API, after and before issue 19 | `bench/load.py` |
| `attribution-profile.json` | Where gradient scoring spends its time and memory, and what projected gradients keep | `bench/attribution.py` |
| `halting.json` | How often a healthy rollout is halted by chance, and how soon a broken one | `bench/halting.py` |
| `checkpoint-ablation.json` | Which checkpoints decide the ranking; exploratory | `bench/checkpoint_ablation.py` |
| `shortlist.json` | What keyword, embedding and gradient ranking find, and what a shortlist loses | `uv run python -m bench.shortlist` |
| `capacity.json` | Reads for 1 to 32 waiting clients, job admission, event delay, and the cost of a request | `uv run python -m bench.capacity` |
| `drift-study.json` | False alarms and missed shifts of the traffic monitor, and the time until an alert | `scripts/drift_study.py` |
| `legacy-audit.json` | Checksums and content of the earlier arithmetic data | `make legacy-audit` |
| `legacy-inference.json` | Eight historical arithmetic cases on the local 3B model: free, grammar, calculator | `scripts/legacy_inference.py` |
| `attribution-service.json` | Time and stability of the service's ranking after decision 13 | "Rank training records" in the console |
| `startup.json` | Five fresh API processes: readiness, first and warm answer, memory | `bench/startup.py` |
| `steady.json` | Five independent runs per day at a fixed load, judged by `configs/benchmarks.yaml`; cold recovery | `bench/steady.py` |
| `steady-first.json`, `steady-before-lighter-requests.json` | The same before the warm-up was separated, and before requests were made lighter | as above |
| `precision.json` | Answers and speed of the same adapters in three number formats | `python -m bench.precision` |
| `reproduction.json` | One seed and both service flows repeated from clean clones, compared answer by answer | `make reproduce` |
| `slices.json` | Right answers by kind of question, language, source revision and age, and the retriever versions on hidden questions | `python -m bench.slices` |
| `accounting.json` | Effect of length on the ranking, padding, predicted and measured training memory, processes against threads | `python -m bench.accounting PART` |
| `steady.svg` | The p99 of every steady run against its target | `python -m bench.compare --plot evidence/steady.svg NAME=FILE ...` |
| `contention.json` | Reviewers deciding at the same moment; answer time by length of the question | `python -m bench.contention PART` |
| `profiles.json` | Where an answer, a training step, the encoder, list requests and their query spend time and memory | `python -m bench.profiles` |
| `phase-checks.json` | Every automatic check of the roadmap: time, processor, memory, test counts, reasons for skips, checksum of the log | `make verify SCOPE=14b` |
| `dataset-profile.json` | Size, groups, languages, lengths, parents and digests of the generated splits, built a second time | `scripts/dataset_profile.py` |
| `calibration.json` | How often the classifiers are right at each level of confidence | `bench/calibration.py` |
| `site-audit.json` | Every published file against the package that was built, and a search for private content | `scripts/site_audit.py` |
| `console-delay.json` | Time until an open console shows a new report, from the event and from the request | `bench/console_delay.py` |
| `rendering.json` | Largest paint, layout shift, page change, memory, long tasks and download size of the site; frames while a model trains | `web/tests/rendering.bench.ts` |
| `lab-planted.json` | Planted label errors found by each method of the general engine, and the gate's verdict on fixing them | `python -m bench.planted` |
| `lab-workspace.json` | Recovery from a killed worker and a minute of steady workspace jobs; taken while other work used half the processor | `python -m bench.workspace` |
| `lab-speed.json` | Time and peak memory of every stage of the general engine, one and four threads; the encoder ran once per setting | `python -m bench.engine_speed` |
| `lab-speed-browser.json` | The same stages in Chromium from a local copy of the site; one run per model | `node tests/lab.bench.ts` in `web/` |
| `console-cost.json` | What an open operator console costs the service, before and after its reloads were paced | `bench/console_cost.py` |
| `browser-model.json` | Number formats tried for the language model of the public site, and its answers, speed and memory in Chromium | `node tests/language.bench.ts` in `web/` |
| `offsite.json` | An encrypted backup sent to an object store in a local container, fetched and compared | `make offsite` |
| `field-speed.json` | Speed of real visits, from reports that visitors sent; a verdict needs 20 | `scripts/field_speed.py` |
| `staging.json` | Upgrade, rollback on the new schema and second upgrade of a separate installation | `make staging` |
| `lighthouse.json` | Lighthouse scores of three pages of the local production build | `make lighthouse` |
| `language.json` | Planted label errors in two language models, judged by the plan committed before | `bench/language_study.py` on a GPU, then `python -m bench.language_result DIRECTORY COMMIT` |
| `training-study.json` | Single records left out, errors spread or packed, learning curves, an interruption and planted codes, by `configs/training-study.yaml` | `bench/training_study.py` on a GPU, then `python -m bench.training_result DIRECTORY COMMIT` |
| `repair.json` | A partial update against retraining, a prompt change and random records on new data: not confirmed | `bench/repair_study.py` on a GPU, then `python -m bench.repair_result OUT DIRECTORY --plan configs/repair.yaml` |
| `endurance.json` | Errors, latency, memory and temperature over eight hours | `uv run python bench/endurance.py --hours 8` |
| `repair-exploration.json` | Every repair tried on two models before `configs/repair.yaml` was planned, with the release gate applied | `bench/repair_study.py` on a GPU, then `python -m bench.repair_result` |
| `language-exploration.json` | Settings tried for two language models on the dev part before their study was planned | `bench/language_study.py` |
| `soak.json` | Errors, latency and memory over five minutes of steady load | `make soak` |
| `sbom/` | Python and web components | see [dependencies](../docs/dependencies.md) |

The interactive site shows copies of `confirmation.json` and `pooled.json`. It reads a copy of `experiment.json` and recomputes its statistics in the browser.
