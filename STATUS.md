# Status

Branch `feature/repair-pipeline`. The project is **incomplete**.

| Area | State |
|---|---|
| Domain rules, storage, queue, API, releases, drift | Implemented and tested with a stub generator |
| Training, attribution, retrieval | Implemented and tested on the real base model |
| Repair experiment (4 seeds) | Running; no hidden-case result has been read |
| Real-model service run | Not started |
| Web interface | Built; browser tests wait for real evidence |
| Containers, SBOM, load, soak, profiling | Not started |
| Public deployment | Blocked: the owner must choose and authorize a destination |

To resume: `make doctor`, then `make experiment` (it skips finished stages), `make report`,
`make seed`, `make serve`, `make worker`.
