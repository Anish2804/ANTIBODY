# Feature audit

State on 2027-01-01, branch `feature/workbench`. "Before" is commit `422d336`, the state before the general engine.
Status words: **works** means executed here with the evidence named; **partial** names what is missing; **absent**
means not built. The older register of 428 requirements is [traceability](traceability.md).

## Before and now

| Capability | Before | Now |
|---|---|---|
| Public site | Recorded results, statistics recomputed | Trains, attributes, repairs and judges in the visitor's browser; recorded study kept and labelled |
| Data | One generated dataset | Any labelled text file, public Hugging Face datasets, two real datasets built in |
| Attribution | Gradient alignment on LoRA weights | Also influence with the exact Hessian, checkpoints, neighbours, random; every ranking checked by retraining |
| Repair and verdict | Label changes, LoRA retraining, fixed gate | Also relabel, remove, reweight, add on any dataset, with configurable limits and a random control |
| Service | Incident workflow | Also stored datasets and experiments with progress, cancel and deletion |
| Use from outside | REST | Also Python, shell, CI action, notebook, MLflow copy, reports that replay |

## Features

| Feature | Status | Code | Tests and evidence | Limits |
|---|---|---|---|---|
| Dataset reading, mapping, validation, duplicates, fingerprint | works | `workbench/datasets.py`, `web/src/lab/dataset.ts` | `test_workbench.py`, `lab.spec.ts` | 32 MiB, text with one label |
| Hugging Face import | works | `workbench/hub.py`, `runtime.ts` | `test_lab_api.py` for refusals; `SetFit/sst2` was imported by hand in both runtimes | Public datasets with Parquet |
| Import from any URL | absent | | | Left out: it would let the server be used to reach other hosts |
| Word statistics, frozen encoders | works | `workbench/features.py`, `features.ts`, `kernel.wat` | parity fixtures, smoke test | No fine-tuning of the encoder |
| Training and inference | works | `head.py`, `linear.ts` | `test_workbench.py` checks the optimum | CPU only |
| Attribution and causal check | works | `attribution.py`, `attribution.ts` | `test_workbench.py`, `lab-planted.json` | Classifier only |
| Label check | works | `doubtful_labels` | `lab-planted.json` | Measured on random errors |
| Repair, comparison, gate, rejection | works | `experiment.py`, `gate.py` | `test_lab_command.py`, notebook | |
| Language model with LoRA on the user's own data | works | `workbench/language.py` | `tests/test_language.py`, `test_lab_api.py` | Shell, Python and workspace, not the browser. Labels only, no free text |
| Saved models: versions, comparison, import, export | works | `workbench/models.py`, `web/src/lab/models.ts`, `Models.tsx` | `test_lab_api.py`, parity fixture, `public.spec.ts` | Linear classifiers; adapters are exported only |
| Live page in the browser | works | `web/src/views/Live.tsx`, `views/live/` | `public.spec.ts` in Chromium, Firefox and WebKit | The encoder was run in Chromium only; no real phone |
| Guided example | works | `views/live/Guide.tsx` | `public.spec.ts` follows it to a verdict in three browsers, with an accessibility scan of each step | One example; no person new to the site has tried it |
| Experiment history in the browser | works | `history.ts` | `public.spec.ts` | 50 entries, no data |
| Workspace: store, run, progress, cancel, delete | works | `services/workspace.py`, `api/lab.py`, `Workspace.tsx` | `test_lab_api.py` on PostgreSQL | One worker runs one job at a time |
| Resource profiles, time limit of jobs | works | `configs/profiles.yaml`, `profile.py`, `worker.py` | `test_api.py`, `test_domain.py` | `small` and `workstation` were not measured; work that never reports back is failed but not interrupted |
| Command, CI action, notebook, MLflow | works | `workbench/command.py`, `action.yml`, `examples/` | `test_lab_command.py`; the `action` job in `ci.yml` runs it with an accepted and a harmful repair | |
| Replay of reports | works | `command.replay` | `test_lab_api.py`; browser reports of both models were replayed in Python by hand within 1e-5 | Needs the data in the report |
| Diagnosis, LoRA repair, staged release, rollback | works | `services/`, `ml/` | see [engineering report](final-engineering-report.md) | Generated data |
| GPU | works for studies | `bench/language_study.py`, `bench/repair_study.py` | `evidence/language.json` | Service and workspace were not run on a GPU |
| Publishing, smoke test, availability check | works | `.github/workflows/pages.yml`, `availability.yml` | `web/smoke/site.spec.ts` before and after each publish, and daily | No staging copy |

## Completion gates

| Gate | Result | Evidence or reason |
|---|---|---|
| 1 Core engine | PASS | `make test-lab` |
| 2 Real data | PASS | Two public datasets; a visitor's file in `public.spec.ts` |
| 3 Model execution | PASS | `web/smoke/site.spec.ts` with both models |
| 4 Attribution | PASS | Rank correlation with retraining 0.94 to 0.98 in the recorded checks |
| 5 Repair | PASS | `examples/edits-accepted.json` and `edits-rejected.json` |
| 6 Evaluation | PASS | Hidden test part, paired intervals |
| 7 Safety | PASS | Harmful repair refused, `test_a_harmful_repair_is_rejected` |
| 8 Backend | PASS | `test_lab_api.py` |
| 9 Frontend integration | PASS | Browser and workspace run from the same page |
| 10 Public accessibility | PASS | [Live site](https://anish2804.github.io/ANTIBODY/), checked by `web/smoke/site.spec.ts` |
| 11 External integrations | PASS | `action` job in `ci.yml`, notebook, Hugging Face import |
| 12 Security | PASS | Controls tested; no known advisory in the Python and JavaScript packages; [image scan](../evidence/image-scan.json): 147 Debian advisories, none with a fix; [remaining risks](security.md#remaining-risks) |
| 13 Reliability | PASS | `test_lab_api.py`; [`lab-workspace.json`](../evidence/lab-workspace.json): a killed worker's job finished on another after the 60 s lease, 131 experiments in a minute without failure or memory growth |
| 14 Performance | PASS | [`lab-speed.json`](../evidence/lab-speed.json), [`lab-speed-browser.json`](../evidence/lab-speed-browser.json), `load.json`, `soak.json`; one laptop, no phone |
| 15 Interview demonstration | PASS | Notebook, live page and three examples below |
| 16 Zero cost | PASS | [Cost ledger](cost-ledger.md) |
| 17 Documentation | PASS | `make verify` checks links and the generated reference |

## Three demonstrations

| Question | Run | What to expect |
|---|---|---|
| Why is this prediction wrong? | `antibody lab run examples/questions.csv` | Questions labelled "pending" pull a failed top-up to the wrong intent; correlation with retraining about 0.97 |
| Which labels are bad? | `python -m bench.planted`, or 10% falsified labels under "More settings" on the live page | The label check finds most planted errors, random choice a tenth |
| Is this repair safe? | `antibody lab judge` with each file in `examples/` | One accepted, one refused because it breaks other answers |

Data: 600 BANKING77 questions, CC BY 4.0. Model: word statistics with a softmax classifier. Limits: the test
part has 120 cases, so these examples use looser limits than the defaults.
