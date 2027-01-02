# Status

The project is **incomplete**; the
[feature audit](docs/feature-audit.md) gives the state of every feature and gate, the
[engineering report](docs/final-engineering-report.md) the verdicts on the language model study and
[traceability](docs/traceability.md) every open requirement.

| Area | State |
|---|---|
| General engine: browser, Python, shell, workspace | Working; [speed](evidence/lab-speed.json) measured on one laptop |
| Diagnosis, ranking, retraining, evaluation, staged release, rollback | Working with the real model |
| Repair experiment (4 seeds) | Done: accuracy target met, safety target missed |
| Confirmation of the gentler repair (new data, 4 seeds) | Done: all three planned conditions met; the release gate still refuses it |
| Repair from all open incidents against one (new data, 4 seeds) | Done: not confirmed, two of three planned conditions met; the release gate refuses all 16 repairs |
| Single records left out, packed errors, learning curves, planted codes (3 seeds) | Done: [results](evidence/training-study.json), no pass mark was planned |
| Console and evidence pages | Working in Chromium, Firefox and WebKit |
| Language model in the browser, before and after a repair | Working in Chromium, Firefox and WebKit on a computer; not tried on a phone |
| Repetition from clean clones | One seed and both service flows: [same answers](evidence/reproduction.json) |
| Backups | Encrypted, restorable to any moment, and [sent to object storage](evidence/offsite.json) in a drill |
| Containers | API and worker run and do real model work |
| CI | Runs on pull requests and `main` |
| Licence | Apache-2.0 |
| Public site | [Published](https://anish2804.github.io/ANTIBODY/) from `main`, with live experiments |

To resume: `make doctor`, `make up`, `make verify`, then the open rows in `docs/requirements.csv`.
