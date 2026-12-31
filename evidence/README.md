# Evidence

Each file is written by the command beside it. Failed and rejected outcomes are kept.

| File | Supports | Command |
|---|---|---|
| `experiment.json` | Repair accuracy, rankings, per-case outcomes for four seeds | `make experiment report` |
| `e2e.json` | A learned failure investigated over HTTP with the real model, including a killed worker | `scripts/e2e.py` |
| `release-drive.json` | A configuration repair taken through every stage and rolled back | `scripts/release_drive.py` |
| `restore-drill.json` | A backup restores with identical rows, grants and triggers | `make drill` |
| `load.json`, `load-before-connection-fix.json` | Latency and overload behaviour of the API, after and before issue 19 | `bench/load.py` |
| `attribution-profile.json` | Where gradient scoring spends its time | `bench/attribution.py` |
| `checkpoint-ablation.json` | Which checkpoints decide the ranking; exploratory | `bench/checkpoint_ablation.py` |
| `drift-study.json` | False alarms and missed shifts of the traffic monitor | `scripts/drift_study.py` |
| `legacy-audit.json` | Checksums and content of the earlier arithmetic data | `make legacy-audit` |
| `sbom/` | Python and web components | see [dependencies](../docs/dependencies.md) |

The interactive site reads a copy of `experiment.json` and recomputes its statistics in the browser.
