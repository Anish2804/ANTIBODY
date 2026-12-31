# Architecture

ANTIBODY takes a reported wrong answer, finds which part of the assistant caused it, and releases a
fix only if independent evidence supports it.

```mermaid
flowchart LR
  B[Browser console] -->|HTTPS, session, CSRF| A[API process]
  A --> G[Model runtime]
  A --> P[(PostgreSQL: state, jobs, events)]
  W[Worker process] --> P
  W --> M[Model runtime and trainer]
  W -->|evaluator role only| L[(Hidden labels)]
  M --> F[(Artifact directory)]
  G --> F
  S[Public static site] --> E[Recorded outcomes, recomputed in the browser]
```

The API and the worker are separate processes that share only PostgreSQL and the artifact directory.
Each loads its own copy of the base model. The public site has no connection to either.

## Code map

| Path | Responsibility | May import |
|---|---|---|
| `domain/` | Transitions, permissions, gates, cohort assignment, drift test | Standard library, NumPy, Pydantic |
| `data/` | Generates policies, questions, labels and planted faults | `domain` |
| `ml/` | Loss, LoRA training, attribution, retrieval, experiment, MLflow copy | `data`, `evals` |
| `evals/` | Parsing, paired counts, intervals | NumPy |
| `assistant/` | Retrieval, prompt, generation, parsing, deadline tool | `domain`, `ml` |
| `services/` | One transaction per command; owns all SQL writes | `domain`, `store` |
| `api/`, `worker.py`, `cli.py` | Transport and process wiring | Everything above |

## From report to release

```mermaid
sequenceDiagram
  participant U as Reporter
  participant A as API
  participant D as PostgreSQL
  participant W as Worker
  U->>A: POST /v1/feedback
  A->>D: incident + event (one transaction)
  Note over A,D: An adjudicator confirms the correct answer
  A->>D: POST /v1/diagnoses enqueues a job
  W->>D: lease (epoch n)
  W->>W: swap one component, reverse it, run controls
  W->>D: result, only if epoch is still n
  Note over A,W: Attribution, reviewed patch, retraining and evaluation follow the same pattern
  A->>D: POST /v1/releases, If-Match: generation
```

A diagnosis ends in one of: a component to fix, an interacting pair, a learned error, or no verdict.
Attribution runs only for a learned error whose adapter has recorded training lineage.

## Main records

```mermaid
erDiagram
  TENANT ||--o{ RUN : owns
  BUNDLE ||--o{ RUN : answered
  RUN ||--o| INCIDENT : disputed
  INCIDENT ||--o{ FEEDBACK : collects
  INCIDENT ||--o{ TRUTH_REVIEW : "judged by"
  INCIDENT ||--o{ DIAGNOSIS : has
  DIAGNOSIS ||--o{ COMPARISON : tries
  DIAGNOSIS ||--o{ ATTRIBUTION : ranks
  INCIDENT ||--o{ PATCH : proposes
  PATCH ||--o{ PATCH_REVIEW : "approved by"
  PATCH ||--o{ TRAIN_RUN : "dataset patch"
  TRAIN_RUN ||--o| CANDIDATE : builds
  PATCH ||--o| CANDIDATE : "configuration patch"
  CANDIDATE ||--o{ EVALUATION : "judged by"
  DEPLOYMENT }o--|| BUNDLE : serves
```

Every table carries `tenant_id` in its key. Diagnosis, attribution, training and evaluation each own
one row in `jobs`.

## Lifecycles

`domain/lifecycle.py` holds every allowed transition as data; anything else is refused. The release
path is the strictest:

```mermaid
stateDiagram-v2
  BUILT --> EVALUATING
  EVALUATING --> ELIGIBLE
  EVALUATING --> HELD
  EVALUATING --> REJECTED
  HELD --> EVALUATING
  ELIGIBLE --> SHADOW
  SHADOW --> CANARY_05
  CANARY_05 --> CANARY_25
  CANARY_25 --> ACTIVE_100
  CANARY_05 --> ROLLBACK_PENDING
  CANARY_25 --> ROLLBACK_PENDING
  ACTIVE_100 --> ROLLBACK_PENDING
  ROLLBACK_PENDING --> ROLLED_BACK
  ROLLBACK_PENDING --> RECOVERY_FAILED
  RECOVERY_FAILED --> ROLLED_BACK
```

## Invariants and where they are enforced

| Invariant | Enforced by |
|---|---|
| A repeated command has one effect | Unique command key and payload digest, `services/ledger.py` |
| A superseded worker cannot publish | Epoch check in the publishing transaction, `services/jobs.py` |
| State and its event change together | Same transaction, `emit` in `services/ledger.py` |
| Rows never cross tenants | Composite foreign keys that include `tenant_id` |
| Released records do not change | Immutability triggers, `0001_core.sql` |
| Ranking and training cannot see hidden labels | Database role grants, `0002_label_isolation.sql` |
| A stale controller cannot change routing | Compare-and-set on `deployments.generation` |
| A bundle runs the weights it names | Digest check when an adapter is loaded, `assistant/runtime.py` |

The reasons behind these choices are in [decisions](decisions/README.md).
