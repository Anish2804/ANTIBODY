# Contributing

Set up the project as described in [operations](docs/operations.md). Work on a branch from `develop`.

1. `make lint test` must pass, and `npm run lint && npm test` in `web/` if the interface changed.
2. A behaviour change comes with a test that fails without it.
3. A new design choice gets an entry in [decisions](docs/decisions/README.md) with its reason, what was
   rejected and what would reopen it.
4. A number in a document needs a file in `evidence/` and the command that produced it.
5. After changing a route, a request body or a table, run `make reference`.
6. Never edit an applied migration. Add the next number in `src/antibody/store/migrations`.
7. The release gate may be tightened, not relaxed, without a decision entry written before new results.

An experiment that will support a claim needs its plan in `configs/`, committed before its data is
generated. A failed or unfavourable run stays in `evidence/`.

Do not commit credentials, personal data, model weights or generated datasets. `gitleaks` checks each
commit and push. Report a security problem privately to the repository owner, not in an issue.

[Extending the assistant](docs/extending.md) shows one complete change.
