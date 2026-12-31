# Status

Branch `feature/repair-pipeline`. The project is **incomplete**; the
[engineering report](docs/final-engineering-report.md) gives the verdicts and
[traceability](docs/traceability.md) every open requirement.

| Area | State |
|---|---|
| Diagnosis, ranking, retraining, evaluation, staged release, rollback | Working with the real model |
| Repair experiment (4 seeds) | Done: accuracy target met, safety target missed |
| Console and evidence pages | Working in Chromium, Firefox and WebKit |
| Containers | API and worker run and do real model work |
| CI | Defined, never run |
| Public site, licence | Waiting for the owner's decision |

To resume: `make doctor`, `make up`, `make verify`, then the open rows in `docs/requirements.csv`.
