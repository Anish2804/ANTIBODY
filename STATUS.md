# Status

Branch `feature/repair-pipeline`. The project is **incomplete**; the
[engineering report](docs/final-engineering-report.md) gives the verdicts and
[traceability](docs/traceability.md) every open requirement.

| Area | State |
|---|---|
| Diagnosis, ranking, retraining, evaluation, staged release, rollback | Working with the real model |
| Repair experiment (4 seeds) | Done: accuracy target met, safety target missed |
| Confirmation of the gentler repair (new data, 4 seeds) | Done: all three planned conditions met; the release gate still refuses it |
| Console and evidence pages | Working in Chromium, Firefox and WebKit |
| Containers | API and worker run and do real model work |
| CI | Passes; started by hand |
| Licence | Apache-2.0 |
| Public site | [Published](https://anish2804.github.io/antibody-demo/) as static files from a separate repository |

To resume: `make doctor`, `make up`, `make verify`, then the open rows in `docs/requirements.csv`.
