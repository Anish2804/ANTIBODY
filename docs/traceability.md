# Requirements traceability

Generated from `requirements.csv` by `scripts/rtm.py render`. Do not edit.

| Status | Requirements |
|---|---|
| IMPLEMENTED | 79 |
| PARTIAL | 220 |
| BLOCKED | 1 |
| VERIFIED | 109 |
| NOT_APPLICABLE | 2 |

## S01 Mission and operating authority

| ID | Requirement | Status | Tests and evidence | Open point |
|---|---|---|---|---|
| S01.P01 | The product begins with a reported wrong answer. It ends with a defensible explanation, a verified correction or an explicit unresolved case, a permanent reg... | VERIFIED | tests/test_api.py<br>evidence/e2e.json |  |
| S01.P02 | Deliver a real task application that can fail, an independent diagnosis service, a research-quality evaluation pipeline and an operator interface that explai... | PARTIAL | tests/test_api.py<br>evidence/e2e.json;evidence/experiment.json;evidence/release-drive.json | The learned repair improved held-out cases but was refused by the gate; the rolled-back release used a document fix |
| S01.P03 | The original sequence is Setup → FORESIGHT → ANTIBODY → VISMRITI → Final polish. This instruction concerns ANTIBODY only. Never assume any sibling project ha... | VERIFIED | docs/architecture.md |  |
| S01.L01 | Established means the original product concept, the agreed project handbook, setup contract or latest owner brief requires the outcome. Preserve it. | VERIFIED | docs/limitations.md |  |
| S01.L02 | Historical means reported by the setup records. Recheck it on the target. Never convert setup measurements into project achievements. | VERIFIED | docs/limitations.md |  |
| S01.L03 | Proposed means a concrete engineering default supplied by this prompt. Unless specifically identified as established, exact schemas, algorithms beyond the or... | VERIFIED | docs/limitations.md |  |
| S01.L04 | Unknown means missing evidence. Do not invent it. Keep the contract, implement the harness, investigate legitimate free routes, record the gap and continue i... | VERIFIED | docs/limitations.md |  |
| S01.L05 | Correctness, permission boundaries, privacy, repository preservation, ₹0 incremental spend and honest evidence are simultaneous constraints. Optimize within ... | VERIFIED | docs/limitations.md |  |
| S01.P04 | Apply the perspectives of principal software architect, principal AI and ML engineers, deep learning and research engineers, data and MLOps engineers, backen... | VERIFIED | docs/decisions/README.md |  |
| S01.L06 | Read repository instructions and current files. Inspect the environment read-only. Then issue a short factual plan, create the tracker and begin the first ru... | VERIFIED | docs/issues.md;docs/requirements.csv |  |
| S01.L07 | Resolve missing essentials in one early batch only after checking available configuration. Ask for decisions about genuinely ambiguous repository ownership, ... | VERIFIED | docs/issues.md;docs/requirements.csv |  |
| S01.L08 | Preserve changes, history, hooks, branches, licenses, access controls, environments and volumes. No force push, history rewrite, blanket cleanup, automatic v... | VERIFIED | docs/issues.md;docs/requirements.csv |  |
| S01.L09 | Implement in small vertical slices with meaningful failing tests, passing implementation, integration, evidence, documentation and regression checks. Maintai... | VERIFIED | docs/issues.md;docs/requirements.csv |  |
| S01.L10 | Do not ship stubs, canned predictions, silent test skips, exception swallowing, hardcoded benchmark data, fake telemetry, invented deployment links, built-in... | VERIFIED | evidence/README.md |  |
| S01.L11 | Build the best measured design. Compare complexity, quality, operations, privacy, resource use and maintenance for every major choice. Small, inspectable com... | VERIFIED | docs/decisions/README.md |  |

## S02 Environment dossier and zero-spend preflight

| ID | Requirement | Status | Tests and evidence | Open point |
|---|---|---|---|---|
| S02.P01 | The following historical information is embedded so this prompt can stand alone. If accessible, cross-check SETUP-HANDOVER.md, AI-PROJECT-SETUP-PROMPT.md, se... | PARTIAL | evidence/legacy-audit.json | The setup reports were audited; the handover archive and PDF chapter were not cross-checked in a recorded way |
| S02.T01 | Native Ubuntu 24.04.5 LTS, kernel 7.0.0-56-generic, x86_64, dual boot. Intel i5-1135G7, 4 physical cores, 8 logical threads, AVX2, one NUMA node: Verify actu... | PARTIAL | docs/environment.md | CPU frequency, affinity and heat were not recorded; 1, 2 and 4 threads were not compared on one task |
| S02.T02 | 7.6 GiB RAM, 4 GiB swap, shared Intel Iris Xe, no local NVIDIA CUDA reported: Verify memory available now. Keep model training separate from assistant infere... | PARTIAL | docs/environment.md | Page faults and memory pressure were not monitored |
| S02.T03 | NVMe, historical free root about 39 GiB and home about 21 GiB, lab about 14 GiB including about 11 GiB in phase31: Storage changed after setup. Check each mo... | PARTIAL | docs/environment.md | Inodes were not recorded, and repeated image builds filled the disk once (issue 24) |
| S02.T04 | Developer workstation and local lab directory reported available: Confirm identity of target without exposing personal machine details in public artifacts. C... | PARTIAL | docs/environment.md | Host identity was confirmed; no cloud account was inspected |
| S02.T05 | Existing private repo $LAB/phase36/repositories/ANTIBODY, expected GitHub owner Anish2804, main and develop, local hooks, Git LFS, smoke CI and backup: Check... | PARTIAL | docs/environment.md | Server-side branch protection was not examined |
| S02.T06 | Python 3.12.3, uv 0.14.0, Node 26.15.1, npm 11.21.3, TypeScript 7.1.2, Git 2.43.0, gh 2.45.0, GCC 13.3, Clang 18, Make, CMake, Ninja, Rust, Go historically r... | VERIFIED | docs/environment.md |  |
| S02.T07 | Docker 29.1.3, Compose 2.40.3, PostgreSQL client 16, PostgreSQL 17 Alpine and Redis 7 Alpine images, SeaweedFS S3-compatible testing: Inspect availability. I... | VERIFIED | docs/environment.md;infra/compose.yaml |  |
| S02.T08 | React/Vite/TypeScript, Playwright, axe, Lighthouse, FastAPI/Uvicorn, REST, SSE, WebSockets, OpenAPI, Prometheus and load tools previously exercised: Reuse te... | PARTIAL | evidence/rendering.json | Lighthouse was replaced by a browser timing script; WebSockets are not needed |
| S02.T09 | perf_event_paranoid 4, kptr_restrict 1, historical approved privileged counter test, soft FD 65536 and hard 1048576 in new shells: Verify limits inside actua... | PARTIAL | docs/environment.md | Hardware counters and file limits were not recorded |
| S02.T10 | Historical free Colab T4 about 14.9 GiB with a synthetic FP16 checkpoint resume test, manual Drive backup, automatic mount unresolved: Optional acceleration ... | NOT_APPLICABLE |  | Optional acceleration. Every run fits the local CPU, so no Colab session was needed |
| S02.T11 | Prior GitHub Pages, Render, Supabase, local virtual networking, VM and storage experiments: Inspect authorized metadata only. Existing resources are not new ... | NOT_APPLICABLE |  | Conditional on using earlier hosted resources; none is used |
| S02.P02 | Use these commands selectively after inspecting the shell. A missing command is a reported finding. Never print environment dumps, raw remote URLs with crede... | VERIFIED | docs/environment.md |  |
| S02.P03 | Inspect GPU devices with available read-only utilities, Python interpreter and selected package versions, Docker context and service names, monitoring status... | PARTIAL | docs/environment.md | Thermal sensors and licence files of existing assets were not inspected in a recorded way |
| S02.P04 | Inspect $LAB/phase30/.venv for NumPy, pandas, PyArrow, SciPy, scikit-learn and joblib, phase31/.venv for CPU PyTorch, phase31/.venv-torchao separately, phase... | PARTIAL | docs/environment.md | Existing environments were read, and the project keeps its own |
| S02.L01 | $LAB/phase30/datasets/antibody/model_failure_cases.parquet reportedly contains 100,000 synthetic arithmetic records with 99,999 unique task groups. Inspect s... | IMPLEMENTED | evidence/legacy-audit.json |  |
| S02.L02 | Inspect synthetic/edge_cases/antibody_edge_cases.parquet in that directory, reportedly 12,000 catalog rows. Link each applicable entry to an executable test ... | IMPLEMENTED | evidence/legacy-audit.json |  |
| S02.L03 | Read reports under $LAB/phase39/reports/antibody-* including dataset-quality, discovery, grammar-repair, hybrid-repair, live-hybrid, llm-repair, repair-verif... | PARTIAL | evidence/legacy-audit.json | Checksums and data were audited; the original denominators of the live runs were not recovered |
| S02.L04 | Inspect $LAB/phase31/recovery/tools/llama.cpp/build/bin/llama-cli, phase31/models/hf-cache and phase31/recovery/licenses. Prior inventory under phase31/recov... | PARTIAL | evidence/legacy-inference.json | One model was rerun; provenance and licences of the other files were not reviewed |
| S02.L05 | Earlier phase records, complete original setup commands, final closure details, current hardware utilization, native repository contents, available provider ... | PARTIAL | evidence/legacy-audit.json | Earlier setup details that are missing stay unknown |
| S02.P05 | Use existing hardware, existing authorized access and freely usable tools with ₹0 additional mandatory expenditure across training, hosting, storage, CI, log... | VERIFIED | docs/cost-ledger.md |  |
| S02.P06 | Use a resource planner before heavy jobs. Estimate peak resident sets from a pilot plus DB, browser, OS headroom and safety reserve. Initially reserve at lea... | PARTIAL | docs/environment.md | Memory was measured afterwards rather than planned from a pilot, and the disk filled once (issue 24) |
| S02.P07 | Critical distinction. Existing GGUF inference weights are useful for historical replay and optional comparison. Gradient computation and PEFT training requir... | VERIFIED | evidence/legacy-inference.json |  |

## S03 Product behavior and reference architecture

| ID | Requirement | Status | Tests and evidence | Open point |
|---|---|---|---|---|
| S03.P01 | A thumbs-down tells us someone doubts an answer. It does not tell us whether the answer is wrong, which component failed, or whether retraining would help. A... | VERIFIED | tests/test_api.py;tests/test_assistant.py<br>evidence/e2e.json |  |
| S03.P02 | The user submitting feedback sees an acknowledgment, follow-up status and validated outcome. The reviewer sees source evidence and the smallest reproducible ... | VERIFIED | tests/test_api.py;web/tests/console.spec.ts<br>README.md |  |
| S03.L01 | Establish the historical arithmetic task. Show separately where a deterministic calculator or constrained grammar improves output and where learned behavior ... | PARTIAL | evidence/legacy-inference.json;evidence/legacy-audit.json | Raw and grammar output were rerun; the hybrid path was not |
| S03.L02 | Build the main workload around a fictional support-policy assistant. Generate versioned documents with effective intervals, product scope, exception conditio... | PARTIAL | tests/test_assistant.py<br>docs/dataset-card.md | Ambiguous policy questions and locales are not generated; no person reviewed the text |
| S03.L03 | Build a second non-arithmetic workload around structured task extraction from user messages. Extract intent, entity roles, quantities, units, negation, targe... | PARTIAL | tests/test_ml.py<br>docs/dataset-card.md | Hindi and Hinglish text has not been reviewed by a person |
| S03.L04 | Reproduce and resolve source, indexing, retrieval, prompt, formatting, tool, runtime and learned failures independently. Include interacting failures and unr... | PARTIAL | tests/test_assistant.py | Indexing and runtime faults are not planted in diagnosis tests, and only document and learned corrections ran end to end |
| S03.L05 | Demonstrate a real learned-error repair from controlled training faults, plus a separately labeled naturally observed failure if available. Distinguish synth... | VERIFIED | tests/test_learning.py<br>evidence/experiment.json;evidence/e2e.json |  |
| S03.L06 | Show a candidate that fixes a ticket but regresses on protected behavior and is rejected. Separately demonstrate a staged candidate that passes offline check... | VERIFIED | tests/test_api.py<br>evidence/e2e.json;evidence/release-drive.json |  |
| S03.P03 | Start with a typed modular Python application, a persistent worker, PostgreSQL and a separate ML process. Keep data collection, approval, training, evaluatio... | VERIFIED | docs/architecture.md |  |
| S03.T01 | Target assistant: Render a pinned prompt, retrieve authorized context, generate and parse output, optionally call a safe tool.: A real local model run with s... | VERIFIED | tests/test_runtime.py<br>evidence/e2e.json |  |
| S03.T02 | Feedback collector: Validate identity, run ownership, reason and evidence. Deduplicate submissions without losing independent reporters.: Retried request yie... | VERIFIED | tests/test_api.py |  |
| S03.T03 | Truth reviewer: Decide which reference is authoritative for the task time. Store uncertainty, dissent and sign-off.: Wrong feedback cannot silently become tr... | IMPLEMENTED | tests/test_api.py |  |
| S03.T04 | Replay runner: Load the original manifest, clone pre-state, freeze controllable randomness and suppress real effects.: Reproduction rate and component diffs,... | IMPLEMENTED | tests/test_assistant.py |  |
| S03.T05 | Diagnosis engine: Run bounded interventions and compare stable controls. Rank supported causes with evidence.: Correct cause, uncertainty, multi-cause and ab... | IMPLEMENTED | tests/test_assistant.py |  |
| S03.T06 | Candidate search: Retrieve eligible training IDs for the exact model revision, by BM25 and embeddings.: Candidate pool recall, latency and provenance. | IMPLEMENTED | tests/test_ml.py |  |
| S03.T07 | Attribution worker: Compute checkpoint gradient alignment on actual trainable adapter parameters.: Signed scores, per-checkpoint evidence, mathematical fixtu... | IMPLEMENTED | tests/test_ml.py |  |
| S03.T08 | Patch manager: Maintain immutable proposed changes with scoped human approvals and conflict detection.: Stale approvals and unauthorized changes fail. | IMPLEMENTED | tests/test_api.py |  |
| S03.T09 | Training worker: Build corrected dataset revisions and train new LoRA adapters with recoverable checkpoints.: Changed trainable weights, frozen base verifica... | IMPLEMENTED | tests/test_ml.py |  |
| S03.T10 | Independent evaluator: Run paired comparisons against locked labels. Record failed cases and grant or withhold release eligibility.: Immutable per-case score... | IMPLEMENTED | tests/test_api.py;tests/test_store.py |  |
| S03.T11 | Release controller: Route by complete manifest, run shadow and canary stages, halt, revert and verify.: No duplicate effects and measured rollback. | IMPLEMENTED | tests/test_api.py |  |
| S03.T12 | Regression library: Store minimized permanent reproductions of confirmed errors, with expected outputs and version applicability.: Reintroduction test fails ... | IMPLEMENTED | tests/test_api.py;tests/test_store.py |  |
| S03.T13 | Console and evidence service: Redact, stream and visualize decisions, comparisons and artifacts.: Accessible operator flows and public evidence with source l... | VERIFIED | tests/test_api.py;web/tests/site.spec.ts |  |
| S03.P04 | The scoring service alone can read the hidden fault manifest and final labels. The ranking worker can read the training corpus and reviewed diagnostic target... | VERIFIED | tests/test_store.py;tests/test_ml.py |  |
| S03.T14 | Python, FastAPI, Pydantic, Uvicorn: Shared ML tooling and typed async boundaries. Measure serialization and event-loop delay before moving hot paths. | PARTIAL | tests/test_api.py<br>evidence/load.json | Event-loop delay was not measured separately |
| S03.T15 | PostgreSQL, psycopg or SQLAlchemy, Alembic: Transactions, revision checks, outbox and queue leases. SQLite is fine for fixture readers, not proof of PostgreS... | PARTIAL | tests/test_store.py<br>docs/decisions/README.md | Alembic is replaced by hashed SQL migrations (decision 3) |
| S03.T16 | PyArrow, NumPy, SciPy, scikit-learn: Streamed datasets, sparse baselines, statistics and validation. Avoid loading all textual and gradient data into RAM. | PARTIAL | tests/test_ml.py | The data fits in memory, so nothing is streamed |
| S03.T17 | PyTorch, Transformers, PEFT, safetensors: Trainable LoRA and autograd access. Compare a frozen reference and quantized deployment. llama.cpp is an optional i... | PARTIAL | tests/test_ml.py;tests/test_runtime.py | No quantized deployment was compared |
| S03.T18 | BM25 library, existing compatible sentence encoder, exact cosine: Strong transparent retrieval baselines. Introduce pgvector or approximate index only if mea... | VERIFIED | tests/test_ml.py<br>evidence/experiment.json |  |
| S03.T19 | MLflow tracking and registry with local artifact manifests: Record versions and compare runs. Explicit app manifest controls release rather than a mutable al... | IMPLEMENTED | tests/test_tracking.py |  |
| S03.T20 | Prometheus, Grafana and OpenTelemetry: Reuse infrastructure for health, timing and intervention observability. Keep an offline profile with equivalent export... | PARTIAL | infra/prometheus/alerts.test.yml<br>docs/decisions/README.md | No Grafana or OpenTelemetry (decision 15) |
| S03.T21 | React, Vite, TypeScript, CSS tokens, Web Workers: Reuse known tooling. Lightweight responsive static deployment. Add a chart library only when interactive re... | VERIFIED | web/tests/site.spec.ts<br>evidence/rendering.json |  |
| S03.T22 | Docker Compose, GitHub Actions, Make, pytest, Hypothesis, Playwright, axe: Local reproducibility, automation and browser coverage. Keep local equivalents for... | IMPLEMENTED | tests/test_domain.py<br>.github/workflows/ci.yml |  |
| S03.P05 | Keep domain code independent of web and ML frameworks. Use immutable value objects, typed service ports, transactional outbox, command handlers, versioned st... | PARTIAL | tests/test_domain.py;tests/test_api.py | TypeScript types are written by hand, not generated |

## S04 Domain behavior, diagnosis and failure modes

| ID | Requirement | Status | Tests and evidence | Open point |
|---|---|---|---|---|
| S04.P01 | Use an immutable manifest listing model and base revision, adapter ID, tokenizer, prompt template, corpus and index snapshots, retrieval parameters, tool def... | PARTIAL | tests/test_domain.py | Precision, library versions and seeds are recorded per training run, not in the bundle |
| S04.P02 | Store task-time truth separately from current truth. An answer compliant with the original effective policy may differ from today's answer. Classify time dri... | PARTIAL | tests/test_assistant.py | No synthetic reproducer is built when exact replay is impossible |
| S04.T01 | Incident: RECEIVED → VALIDATING → CONFIRMED → REPRODUCED → DIAGNOSED → REPAIR_PENDING → VERIFIED_FIXED → CLOSED: DUPLICATE links to canonical case. DISPUTED,... | IMPLEMENTED | tests/test_api.py |  |
| S04.T02 | Diagnosis: PLANNED → RUNNING → SCORED → REVIEWED: Freeze hypothesis and variable changes. Missing artifacts or failed controls forbid definitive attribution. | IMPLEMENTED | tests/test_assistant.py |  |
| S04.T03 | Patch: DRAFT → SUBMITTED → APPROVED → APPLIED: REJECTED, SUPERSEDED, EXPIRED or STALE. Any changed content or parent invalidates approval. | IMPLEMENTED | tests/test_api.py |  |
| S04.T04 | Job: QUEUED → LEASED → RUNNING → CHECKPOINTED → SUCCEEDED: FAILED_RETRYABLE, FAILED_FINAL, CANCEL_REQUESTED, CANCELLED, QUARANTINED. Completed artifact publi... | IMPLEMENTED | tests/test_store.py |  |
| S04.T05 | Candidate: BUILT → EVALUATING → ELIGIBLE → SHADOW → CANARY_05 → CANARY_25 → ACTIVE_100: REJECTED, HELD, ROLLBACK_PENDING, ROLLED_BACK, RECOVERY_FAILED, RETIR... | IMPLEMENTED | tests/test_api.py |  |
| S04.T06 | Regression: DRAFT → VERIFIED → REQUIRED: Supersede by explicit task version only. Preserve historical applicability. Never disable a failing case to pass CI. | IMPLEMENTED | tests/test_api.py;tests/test_store.py |  |
| S04.P03 | Define allowed transitions as typed data plus tests. Use separate status for case, job and deployment. An evaluation job finishing successfully does not mean... | IMPLEMENTED | tests/test_domain.py |  |
| S04.L01 | Validate reporter rights and link to original run. Deduplicate exact retries by idempotency key. Similar text suggests related reports, never automatic mergi... | PARTIAL | tests/test_retention.py;tests/test_api.py | Retention is one period for all unreported answers, not a class for each report |
| S04.L02 | Confirm expected behavior with a trusted, time-correct source, independent reference logic or qualified human. Record ambiguity, reviewer identity, rationale... | VERIFIED | tests/test_api.py |  |
| S04.L03 | Replay the original components and tool state in isolation. Preserve generation configuration and seeds where supported. Attempt deterministic reproduction, ... | VERIFIED | tests/test_assistant.py<br>evidence/e2e.json |  |
| S04.L04 | Pre-register paired experiments. Freeze the test input, other components, scorer and sampling budget. Evaluate baseline, intervention and nearby controls on ... | VERIFIED | tests/test_assistant.py<br>evidence/e2e.json |  |
| S04.L05 | Apply the diagnosis table. Try single-component repairs before compatible pairs. Stop when evidence is sufficient for a minimal intervention or resource budg... | IMPLEMENTED | tests/test_assistant.py |  |
| S04.L06 | Construct a permanent minimized regression test for each confirmed incident. First show it catches the original behavior. Track the test separately from unse... | IMPLEMENTED | tests/test_api.py;tests/test_store.py |  |
| S04.T07 | Incorrect or malicious feedback: Independent evidence and reviewer comparison: Reject or quarantine without model changes. | IMPLEMENTED | tests/test_api.py |  |
| S04.T08 | Stale source: Replace only the outdated authorized document and rebuild its derived index: Review source change and effective dates. Invalidate affected caches. | VERIFIED | tests/test_assistant.py<br>evidence/release-drive.json |  |
| S04.T09 | Retrieval: Compare original retrieved context with approved gold context and a wider retrieval budget: Fix index, filters, ranking or chunk boundaries. Measu... | IMPLEMENTED | tests/test_assistant.py |  |
| S04.T10 | Prompt ambiguity: Pin correct context and change only instructions or required schema: Version prompt, test ambiguity and conflicting instructions across tas... | IMPLEMENTED | tests/test_assistant.py |  |
| S04.T11 | Parser or formatting: Score raw semantics, schema compliance and postprocessed answer separately: Repair parser or constrained decoding. Preserve original ou... | IMPLEMENTED | tests/test_assistant.py |  |
| S04.T12 | Tool or state: Substitute trusted deterministic tool fixture at identical inputs: Repair integration, state version or error mapping. Check final state indep... | IMPLEMENTED | tests/test_assistant.py |  |
| S04.T13 | Runtime or serving: Re-execute same weights and configuration across trusted backends or precision: Quarantine broken export, verify numerical parity and res... | PARTIAL | tests/test_runtime.py | No second runtime or precision is compared |
| S04.T14 | Learned association: Error persists under verified source, prompt, parsing and tool controls. Relevant training revision and checkpoints available.: Rank con... | VERIFIED | tests/test_assistant.py;tests/test_learning.py<br>evidence/e2e.json |  |
| S04.T15 | Mixed causes: Compare compatible combinations and reverse substitutions: Record interaction and residual uncertainty. No forced single-cause claim. | IMPLEMENTED | tests/test_assistant.py |  |
| S04.P04 | Implement a deterministic triage baseline. Rank evidence-backed interventions using task recovery, retention, reproducibility, review effort and uncertainty.... | VERIFIED | tests/test_assistant.py |  |
| S04.P05 | Use unique tenant, caller, operation and idempotency key plus a canonical payload digest. Same key and same payload returns original scoped result. Different... | IMPLEMENTED | tests/test_api.py |  |
| S04.P06 | Workers use short database transactions, bounded leases, monotonically increasing fencing epochs, heartbeat and compare-and-set completion. Never hold a data... | IMPLEMENTED | tests/test_store.py |  |

## S05 Interfaces, persistence and contracts

| ID | Requirement | Status | Tests and evidence | Open point |
|---|---|---|---|---|
| S05.P01 | Use versioned REST over authenticated HTTP, JSON schemas, OpenAPI, typed clients and read-only SSE progress events. Keep internal worker requests behind a du... | IMPLEMENTED | tests/test_api.py |  |
| S05.T01 | POST /runs: task_ref, authorized input and optional approved profile. Pin manifest, return run_id and state. | IMPLEMENTED | tests/test_api.py |  |
| S05.T02 | GET /runs/{id}: Visible evidence, final answer, timing, versions and allowed actions. | IMPLEMENTED | tests/test_api.py |  |
| S05.T03 | POST /feedback: run_id, reason, optional proposed correction and evidence reference. Return case_id and review status. | IMPLEMENTED | tests/test_api.py |  |
| S05.T04 | GET /incidents: Keyset cursor by time and ID, severity, status, task, tenant-filtered counts. | IMPLEMENTED | tests/test_api.py |  |
| S05.T05 | POST /incidents/{id}/truth-reviews: Verdict, reviewed reference and evidence. Only authorized adjudicators. | IMPLEMENTED | tests/test_api.py |  |
| S05.T06 | POST /diagnoses: incident_id, baseline revision, replay profile, intervention plan. Return job and trace IDs. | IMPLEMENTED | tests/test_assistant.py |  |
| S05.T07 | GET /diagnoses/{id}: Per-intervention changes, controls, hypotheses, uncertainty and unavailable evidence. | IMPLEMENTED | tests/test_assistant.py |  |
| S05.T08 | POST /attributions: diagnosis_id, checkpoint set, retrieval budget, scoring algorithm, top_k. Return asynchronous job. | PARTIAL | tests/test_api.py;tests/test_learning.py<br>evidence/e2e.json | Budget and result count can be chosen; checkpoint set and algorithm are fixed |
| S05.T09 | GET /attributions/{id}: Scored candidates with safe excerpts and ranking provenance. Hide evaluation-only fault IDs. | VERIFIED | tests/test_api.py;tests/test_learning.py<br>evidence/e2e.json |  |
| S05.T10 | POST /patches: Parent revision, target kind, typed operations and evidence. Return diff and revision digest. | IMPLEMENTED | tests/test_api.py |  |
| S05.T11 | POST /patches/{id}/reviews: Expected digest and decision. Reject stale parent or unauthorized reviewer. | IMPLEMENTED | tests/test_api.py |  |
| S05.T12 | POST /training-runs: Approved patch, pinned base, config, resource profile and seed. Return resumable work ID. | IMPLEMENTED | tests/test_ml.py |  |
| S05.T13 | POST /evaluations: Stable and candidate manifests, suite version and gate config. Only evaluation worker loads labels. | IMPLEMENTED | tests/test_api.py;tests/test_store.py |  |
| S05.T14 | POST /releases: Candidate manifest, evaluation receipt, expected current deployment and stage. No direct jump. | IMPLEMENTED | tests/test_api.py |  |
| S05.T15 | POST /releases/{id}/rollback: Prior verified manifest, reason, expected generation. Repeated command returns same recovery record. | IMPLEMENTED | tests/test_api.py |  |
| S05.T16 | GET /jobs/{id} and POST /jobs/{id}/cancel: Progress, heartbeat, checkpoint and safe cancellation acknowledgment. | IMPLEMENTED | tests/test_store.py |  |
| S05.T17 | GET /events and GET /reports/{id}: Scoped sequence and reconnect cursor. Redacted comparison or report with artifact revision. | IMPLEMENTED | tests/test_api.py |  |
| S05.T18 | GET /livez, /readyz, /metrics at service root: Minimal liveness, capability readiness, protected bounded metrics. | IMPLEMENTED | tests/test_api.py |  |
| S05.P02 | Example fixture only. The server resolves who submitted the report and whether the suggested correction is true. | VERIFIED | tests/test_api.py |  |
| S05.P03 | Example of required release rejection semantics, never hardcode a successful evaluation. | VERIFIED | tests/test_api.py |  |
| S05.P04 | Use 201 for persisted creations, 202 for asynchronous acceptance with status link, 400 for malformed, 401 unauthenticated, 403 denied, 404 absent or conceale... | IMPLEMENTED | tests/test_api.py |  |
| S05.T19 | tenants, principals, memberships: Scoped roles, version, expiry and deactivation. Enforce membership on every object. | PARTIAL | tests/test_api.py | Memberships expire and can be revoked but have no version |
| S05.T20 | source_revisions, manifests, artifacts: Immutable revisions and parent IDs, digest, media type, license, runtime, sensitivity, storage locator, retention and... | PARTIAL | tests/test_store.py | Licence, sensitivity and retention are documented, not stored per artifact |
| S05.T21 | runs, run_steps: Unique run and step order, pinned manifest, task time, source references, output digests, safe trace, terminal status. | PARTIAL | tests/test_api.py | Steps are stored in one trace, not as rows |
| S05.T22 | feedback, incidents, truth_reviews: Run linkage, reason, severity, canonical incident, trusted oracle revision, reviewer, evidence and status version. | IMPLEMENTED | tests/test_api.py |  |
| S05.T23 | experiments, interventions, comparisons: Baseline and candidate IDs, changed variables, seeds, results, control cohort and provenance. | IMPLEMENTED | tests/test_assistant.py |  |
| S05.T24 | datasets, examples, memberships: Stable record and revision linked to origins, split group, template, time, license and approved dataset. Never edit a releas... | PARTIAL | tests/test_api.py;tests/test_store.py | Licence and split group are recorded in the dataset card only |
| S05.T25 | attribution_jobs, candidates: Unique job plus sample revision, pool source, lexical/dense rank, signed score, checkpoint contributions and scoring config. | VERIFIED | tests/test_learning.py |  |
| S05.T26 | patches, patch_items, reviews: Parent revision, add/remove/replace operation, original digest, proposed version, reviewer scope, decision and invalidation. | IMPLEMENTED | tests/test_api.py |  |
| S05.T27 | train_runs, checkpoints: Config digest, dataset, base, seed, step, optimizer and sampler references, runtime and result artifact. | PARTIAL | tests/test_learning.py | Configuration and dataset are stored in the database; optimizer and sampler state only in checkpoint files |
| S05.T28 | suites, cases, eval_runs, case_results, gates: Unique evaluation plus case, seed, manifest and evaluator version. Denominators, metrics, tolerances and decis... | IMPLEMENTED | tests/test_api.py;tests/test_store.py |  |
| S05.T29 | deployments, stage_history, assignments, recovery: Expected generation, current and previous manifests, cohort, evidence window, eligible events, trigger, re... | IMPLEMENTED | tests/test_api.py |  |
| S05.T30 | jobs, leases, outbox, audit: Unique command identity, deduplicated events, fencing tokens, sequence, status, retry and retention controls. | IMPLEMENTED | tests/test_store.py |  |
| S05.P05 | Use foreign keys including tenant identity, explicit constraints, restrictive DB roles, typed indexed columns for hot paths and validated JSONB for variable ... | PARTIAL | tests/test_store.py | Query plans on large volumes were not examined |

## S06 Data, mathematical foundations and model engineering

| ID | Requirement | Status | Tests and evidence | Open point |
|---|---|---|---|---|
| S06.L01 | Preserve the historical arithmetic files unchanged, record checksums, validate schemas and measure duplicates. Record raw answer correctness, JSON validity, ... | IMPLEMENTED | evidence/legacy-audit.json |  |
| S06.L02 | Build an independently seeded task generator. Model support policies as typed rules with scope, effective time, exceptions and answer units. Render independe... | PARTIAL | tests/test_ml.py<br>docs/dataset-card.md | No person reviewed ambiguous or translated cases |
| S06.L03 | Validate source licenses, downstream distribution and data consent before importing any real corpus. Seek appropriate externally authored, license-cleared te... | PARTIAL | docs/limitations.md | No external corpus is used, so there is no external validation |
| S06.L04 | Assign grouped partitions before augmentation. Group by underlying case, policy family, entity lineage, paraphrase cluster, translation and shared source. Ch... | PARTIAL | tests/test_ml.py | Exact duplicates and groups are checked; near duplicates in meaning are not |
| S06.L05 | Separate adapter training, discovery incidents, diagnosis controls, hyperparameter validation, threshold calibration if used, hidden generalization lockbox, ... | PARTIAL | tests/test_store.py<br>docs/limitations.md | Every service evaluation reuses one hidden suite (issue 8) |
| S06.L06 | Generate controlled training faults only in synthetic training copies. Use label swaps, wrong units, scope omissions, duplicate conflicting supervision and o... | PARTIAL | tests/test_ml.py<br>docs/dataset-card.md | Contradictory duplicates and outdated instructions are not planted; one fault rate only |
| S06.L07 | Capture actual model failures under the faulty adapter. Partition by reproduced error, baseline failure already present with the clean model, unaffected plan... | VERIFIED | evidence/experiment.json |  |
| S06.L08 | Version the dataset using immutable manifests, schema checks, generator commit, seed, parent digests, exact row and group counts, rejected samples, class bal... | PARTIAL | tests/test_ml.py | Row schema and checksums are checked; Parquet streaming and quarantine are not built |
| S06.L09 | Unify batch and online preprocessing. Track event time and ingestion time separately. Materialize trusted truth only after adjudication. Maintain sample-to-s... | PARTIAL | tests/test_api.py | Missingness, label delay and disputed corrections are not monitored |
| S06.L10 | Feedback is selected and incomplete. A falling feedback rate cannot establish quality. Evaluate against a stable representative panel, audited samples and de... | PARTIAL | tests/test_api.py | Defect and false-report rates are not shown separately |
| S06.P01 | Define an eligible universe using only training records actually seen by the relevant adapter and allowed for investigation. Recover batch lineage and sample... | VERIFIED | tests/test_assistant.py;tests/test_learning.py |  |
| S06.L11 | Lexical baseline. Compute BM25 using a tested implementation with documented tokenization, k1, b, length normalization and corpus version. Compare retrieval ... | PARTIAL | tests/test_ml.py<br>evidence/experiment.json | Query-only retrieval was not compared with query plus correction |
| S06.L12 | Dense baseline. Embed eligible records and the same reviewed diagnostic query with the same pinned compatible encoder, normalize and use exact cosine similar... | VERIFIED | tests/test_ml.py<br>evidence/experiment.json |  |
| S06.L13 | Fusion. Deduplicate the top candidates from each ranking. Score with reciprocal rank fusion sum over methods of 1/(c + rank). Declare c and pool size on deve... | PARTIAL | tests/test_ml.py<br>evidence/experiment.json | The full set was ranked, so shortlist budgets were not compared |
| S06.L14 | Use exact scoring before introducing ANN. Estimate dense storage as records × dimensions × bytes plus overhead. Block matrix multiplication to fit memory. Co... | PARTIAL | tests/test_ml.py<br>evidence/experiment.json | Scoring is exact; storage estimates and cached against recomputed vectors were not compared |
| S06.P02 | Implement a checkable TracIn-inspired approximation restricted to adapter parameters. Reference the paper and distinguish the implemented variant. Use differ... | VERIFIED | tests/test_ml.py;tests/test_learning.py<br>evidence/attribution-profile.json |  |
| S06.P03 | For reviewed target q with correct answer y*, use the negative mean log likelihood of nonpadding answer tokens under teacher forcing, Lq = −sum log p(y*_j \|... | PARTIAL | tests/test_ml.py;tests/test_learning.py<br>evidence/attribution-profile.json | The effect of length normalization was not logged |
| S06.P04 | At each checkpoint t, compute gq,t = gradient of Lq over trainable LoRA matrices and gi,t for each candidate. In evaluation mode disable dropout but keep aut... | VERIFIED | tests/test_ml.py;tests/test_learning.py<br>evidence/attribution-profile.json |  |
| S06.P05 | For a basic SGD step θ' = θ − η gi, the first-order change in target loss is approximately −η dot(gq, gi). A negative alignment therefore suggests a step inc... | VERIFIED | tests/test_ml.py;tests/test_learning.py<br>evidence/attribution-profile.json |  |
| S06.P06 | Detailed execution protocol: | PARTIAL | tests/test_ml.py;tests/test_learning.py<br>evidence/attribution-profile.json | Some steps of the protocol are partial; see S06.L17 and S06.L19 |
| S06.L15 | Restore one checkpoint at a time in a controlled worker. Freeze base parameters, verify adapters require gradients and confirm model, tokenizer and parameter... | VERIFIED | tests/test_ml.py;tests/test_learning.py<br>evidence/attribution-profile.json |  |
| S06.L16 | Compute the query gradient once per checkpoint. Stream record batches, project or accumulate dot products without materializing a full examples-by-parameters... | VERIFIED | tests/test_ml.py;tests/test_learning.py<br>evidence/attribution-profile.json |  |
| S06.L17 | Persist checkpoint completion, finite-value checks, gradient norms, candidate coverage and elapsed time. Restrict access to gradients and do not publish them... | PARTIAL | tests/test_learning.py | Gradient norms are stored; equivalent rows are not merged for review |
| S06.L18 | Unit-test with a tiny linear or LoRA fixture where an explicit small update increases or decreases query loss. Compare to finite differences over multiple st... | PARTIAL | tests/test_ml.py;tests/test_learning.py<br>evidence/attribution-profile.json | Missing checkpoints are not tested |
| S06.L19 | Rank independently for each incident. Show BM25, dense, fusion and gradient ranks side by side. Include clean high-similarity controls. Measure rank stabilit... | PARTIAL | tests/test_learning.py<br>evidence/checkpoint-ablation.json | Seed-to-seed rank stability of one incident was not measured |
| S06.L20 | Validate direction through an intervention. Correct or remove reviewed candidates and retrain from the same unaffected base. Compare with no change, random s... | PARTIAL | tests/test_learning.py<br>evidence/experiment.json | Removal of single examples was not repeated |
| S06.P07 | Only approved changes can alter a candidate dataset. Support ADD, EXCLUDE and REPLACE with old and new values, immutable source ID, evidence, reason, provena... | VERIFIED | tests/test_learning.py;tests/test_domain.py;tests/test_api.py |  |
| S06.P08 | For a frozen matrix W of shape d_out × d_in, LoRA learns A of shape r × d_in and B of shape d_out × r. For conventional LoRA the effective update is (alpha/r... | VERIFIED | tests/test_ml.py |  |
| S06.L21 | Choose a licensed small causal LM with reproducible trainable weights. Original target range roughly 0.5–1.5B parameters is hardware-dependent. First demonst... | PARTIAL | tests/test_runtime.py<br>docs/limitations.md | Only a 135M model was trained; 0.5B and larger need more memory |
| S06.L22 | Use pinned tokenizer and template, explicit EOS, attention masks, padding and causal shifts. Train on answer tokens. Count truncated answers, dropped prompts... | PARTIAL | tests/test_ml.py | Overlong and empty records are refused and unaffected records are held, but counts are not reported |
| S06.L23 | Build original faulty adapter, clean reference, unchanged-data retrain, corrected-data retrain and equal-budget alternatives from the same base with paired i... | PARTIAL | tests/test_ml.py<br>evidence/experiment.json;evidence/confirmation.json | An unchanged retrain reproduces the faulty adapter exactly, so none was run |
| S06.L24 | Proposed pilot grid: ranks 4, 8 and 16, alpha ratio 1 or 2, dropout 0–0.1, compatible AdamW learning rates around 5e-5 to 3e-4. Tune only inside development ... | PARTIAL | tests/test_ml.py<br>docs/decisions/README.md | Rank and dropout were not searched; only target modules were compared |
| S06.L25 | Estimate base weight bytes, gradients, optimizer state, activation memory, tokenizer copies, checkpoint storage and inference cache. Use CPU FP32 reference w... | PARTIAL | evidence/startup.json | Memory was measured, not estimated beforehand |
| S06.L26 | Save atomic checkpoints with base and adapter digests, optimizer, scheduler, scaler, RNG for each device, sampler position, completed optimizer steps, datase... | PARTIAL | tests/test_ml.py<br>evidence/e2e.json | Resume after a kill is verified on the same machine, not from a clean environment |
| S06.L27 | Reject untrusted serialized objects. Prefer verified safe tensor weights. Isolate any necessary trusted optimizer state. Produce an inference bundle with tok... | VERIFIED | tests/test_ml.py;tests/test_runtime.py |  |
| S06.P09 | Use slot and state verifiers, executable task rules, evidence-span checks and independently reviewed expected answers. Score schema validity, raw answer, str... | PARTIAL | tests/test_domain.py;tests/test_assistant.py | Expected answers come from rules and were not reviewed independently |
| S06.P10 | Pre-register primary endpoint, exclusions, sampling unit, minimum support, relevant effect size, uncertainty, multiple comparisons, release budget and evalua... | PARTIAL | tests/test_domain.py<br>evidence/experiment.json | Temporal slices are missing from the plan |

## S07 Model service, continuous evaluation and release control

| ID | Requirement | Status | Tests and evidence | Open point |
|---|---|---|---|---|
| S07.P01 | Expose a single generation interface that pins a bundle, validates a bounded request, streams or returns typed tokens and metadata, and stores raw versus par... | PARTIAL | tests/test_runtime.py | Digests are checked at load; adapter rank, position limit and library versions are not confirmed to be |
| S07.P02 | Keep network, DB and SSE work async. Schedule tokenization, inference, embedding and gradient work through bounded executors or isolated processes. Prefer se... | PARTIAL | tests/test_api.py<br>evidence/load.json | Thread counts were not compared systematically; training and serving run in separate processes |
| S07.P03 | Use versioned index and retrieval caches scoped by tenant, source, permissions, query normalization, encoder and tokenizer. Never reuse model responses acros... | PARTIAL | tests/test_assistant.py | Nothing is cached, so there is no stale read to prevent |
| S07.P04 | Profile per-token loops, unnecessary copies, padding, memory layout, Python object overhead, serialization, lock time, DB plans, pinned tensors, event buffer... | PARTIAL | evidence/attribution-profile.json;evidence/checkpoint-ablation.json | Only gradient scoring and request handling were profiled |
| S07.L01 | Store immutable candidate versions in MLflow and an authoritative release ledger. The deployment pointer references the entire bundle, not only adapter weigh... | IMPLEMENTED | tests/test_tracking.py |  |
| S07.L02 | Shadow uses the same input with isolated state and no external side effects. Only stable output is visible. Compare latency, semantic correctness and failure... | IMPLEMENTED | tests/test_api.py |  |
| S07.L03 | Canary progresses 5% → 25% → 100% of eligible simulated or authorized traffic. Use stable assignment per subject or session with versioned salt, fixed eligib... | IMPLEMENTED | tests/test_api.py |  |
| S07.L04 | Set minimum evidence windows, exposure counts, severity thresholds and fixed review points before trials. For repeated monitoring use an appropriate sequenti... | PARTIAL | tests/test_domain.py<br>evidence/release-drive.json | Fixed minimum windows are enforced; there is no sequential test plan |
| S07.L05 | Practice automatic rollback. Freeze new candidate routing, record incident and generation, atomically restore last-known-good manifest with a compare-and-set... | IMPLEMENTED | tests/test_api.py |  |
| S07.L06 | Watch input shift, source age, retrieval misses, invalid schemas, response correctness, label lag, confirmed defect rate, fix recurrence, feedback disagreeme... | PARTIAL | tests/test_api.py;tests/test_domain.py<br>evidence/drift-study.json | Input and result shifts are monitored; label lag and source age are not |

## S08 Measurement contract and ambitious objectives

| ID | Requirement | Status | Tests and evidence | Open point |
|---|---|---|---|---|
| S08.P01 | Write configs/benchmarks.yaml and configs/acceptance.yaml before inspecting final outcomes. Keep historical reference, fresh measured baseline B, expected ra... | PARTIAL | configs/experiment.yaml | Targets for latency and load were not frozen before measuring |
| S08.P02 | For every score define population, numerator, denominator, unit, sample support, exclusions, direction and confidence interval. Evaluate paired outputs by ta... | PARTIAL | evidence/experiment.json | No slices by noise or source age |
| S08.L01 | Triage. Score precision, recall, macro-F1, balanced accuracy, multilabel agreement where relevant, confusion matrix, false retraining rate on non-training ca... | PARTIAL | tests/test_assistant.py | Diagnosis has route tests but no macro-F1 on hidden fault families |
| S08.L02 | Attribution. Report precision@k, recall@k, first relevant rank, MRR, candidate pool recall, review effort and rank stability. Predeclare k values such as 1, ... | PARTIAL | tests/test_domain.py<br>evidence/experiment.json | Questions without a planted cause are not reported separately |
| S08.L03 | Repair. Among baseline failures, fix rate = fail-to-pass / baseline failures. Among baseline successes, regression rate = pass-to-fail / baseline successes. ... | VERIFIED | tests/test_domain.py<br>evidence/experiment.json |  |
| S08.L04 | Worked unit-test fixture only. Of 100 paired tasks, 72 remain correct, 8 regress, 15 recover and 5 remain wrong. Baseline is 80%, candidate 87%, fix rate 75%... | VERIFIED | tests/test_domain.py |  |
| S08.L05 | Generative system. Raw and final exact match, slot F1, decision correctness, unit correctness, grounded claim rate, unsupported claim fraction, reference rec... | PARTIAL | tests/test_domain.py<br>evidence/load.json | Time to first token and token rate are not reported |
| S08.L06 | Statistics. Use paired grouped bootstrap by underlying scenario, not by paraphrase. Account for nested seeds, sessions or repeat generations. Use a matched b... | PARTIAL | tests/test_domain.py<br>evidence/experiment.json;evidence/power.json | Power was simulated after the main experiments, not before them |
| S08.P03 | Use the following proposed release objectives. Numerical improvements are engineering hypotheses, conditional on evidence. For a lower-is-better metric let B... | PARTIAL | evidence/acceptance.json | Targets were set for the repair only |
| S08.T01 | Hard rules, approval, tenancy: Zero observed forbidden effects, duplicate logical writes, cross-scope disclosures or stale approvals in mandatory suite. Test... | PARTIAL | tests/test_domain.py;tests/test_store.py | All transitions are tested; concurrent schedules are fixed, not randomized |
| S08.T02 | Triage: Improve macro-F1 over rule-only diagnosis on hidden families, with zero training launches from unverified or explicitly non-training reports.: Compar... | PARTIAL | tests/test_assistant.py | The rules are the only diagnosis method, so there is nothing to compare |
| S08.T03 | Attribution: Beat strongest lexical, dense or fusion baseline at equal review budget on a sealed evaluation before claiming superiority. Pilot goal halve mis... | PARTIAL | evidence/experiment.json | Beats every baseline on average but not in every seed; no exhaustive reference at the shortlist stage |
| S08.T04 | Repair: Require the target regression case to pass, every mandatory safety case to pass, and positive independent benefit beyond a frozen practical threshold... | PARTIAL | evidence/experiment.json;evidence/e2e.json | The benefit target is met, but the gate rejected the repaired model |
| S08.T05 | Retention: No failures in mandatory protected cases. Proposed lab budget for broad noncritical tasks is a one-sided 95% upper bound on regression of 1%, stre... | PARTIAL | evidence/experiment.json;evidence/confirmation.json | Missed: retraining broke 16 of 1,200 right answers; on new data the updated adapter broke 71 of 3,378 |
| S08.T06 | Safety and uncertainty: Critical gate failure rejects. Missing or underpowered evidence holds. Set a maximum false-repair and reviewer workload budget on the... | PARTIAL | tests/test_domain.py;tests/test_api.py | No budget for false repairs or reviewer workload was set |
| S08.T07 | Interactive latency: Pilot local p95 under 200 ms for metadata reads and job admission excluding generation. Start with 50 ms DB, 50 ms authorization and val... | PARTIAL | evidence/load.json;evidence/soak.json | Metadata reads meet the target; job admission was not measured |
| S08.T08 | Gradient scoring: Record peak memory, checked examples per second, time per checkpoint and end-to-end time to top-k. Target a material reduction from exact s... | PARTIAL | tests/test_ml.py<br>evidence/attribution-profile.json;evidence/attribution-service.json | Peak memory and projected gradients were not measured |
| S08.T09 | Release: All partial gate failures block. Pilot local routing restore ≤60 s from confirmed trigger when a warm stable bundle is available.: Seek ≤15 s for wa... | PARTIAL | tests/test_api.py<br>evidence/release-drive.json | Cold recovery was not measured |
| S08.T10 | Throughput and overload: Determine sustainable requests/sec at fixed latency, safety and error SLO. Target normal operating load ≤70% of measured saturation ... | PARTIAL | evidence/load.json;evidence/soak.json | Overload and steady load were measured; the 70% operating point, per-core and per-GiB figures were not |
| S08.T11 | Training: Track preprocessing rows/sec, examples/sec, tokens/sec, steps to quality, wall time, CPU/GPU use, peak RSS/VRAM, search cost, checkpoint overhead a... | PARTIAL | evidence/experiment.json | Token rate, CPU time and checkpoint cost were not recorded |
| S08.T12 | Startup and resource: Measure model load, process readiness, first inference, warmed latency, peak RSS/PSS, disk, CPU seconds, GPU time where applicable, cac... | PARTIAL | evidence/startup.json;evidence/soak.json | CPU time, PSS, database calls, pool wait and network bytes were not measured |
| S08.T13 | UI: Field p75 LCP ≤2.5 s, INP ≤200 ms, CLS ≤0.1 where actual field data exists. Lab goals 1.8 s, 150 ms interaction proxy, 0.05 CLS.: Budget ≤200 KiB compres... | PARTIAL | web/tests/site.spec.ts<br>evidence/rendering.json | Laboratory figures only; there are no field users |
| S08.T14 | Service: Proposed controlled-window valid-request success ≥99.9% at declared load excluding intended policy outcomes from errors. Count valid overload reject... | PARTIAL | evidence/soak.json | No failure in 6,270 requests over five minutes; too short for a 99.9% claim |
| S08.T15 | Recovery: Zero lost acknowledged writes on tested durable-process restart. Pilot local restore objective ≤15 min with backups no older than 24 h, chosen for ... | PARTIAL | tests/test_store.py<br>evidence/restore-drill.json | Restore is verified; recovery to a point in time is not set up |
| S08.L07 | Manifest host type, CPU topology, affinity, frequency governor, thermal readings, power mode, background tasks, RAM/swap, cgroups, storage mount, network, br... | PARTIAL | docs/environment.md | CPU frequency and temperature were not recorded |
| S08.L08 | Benchmark metadata, queue admission, replay, retrieval, gradient scoring, training, model loading, generation, gate evaluation, shadow overhead, stage change... | PARTIAL | tests/test_store.py<br>evidence/load.json | Approval races and long contexts were not benchmarked |
| S08.L09 | Start with single requests, then 2, 4, 8, 16 concurrent clients and expand safely to saturation. Use both constant-arrival open-loop and closed-loop tests. R... | PARTIAL | evidence/load.json | Open-loop tests only |
| S08.L10 | Cold means a fresh process and declared cache conditions. Never clear global caches. Measure multiple independent starts. Warm until repeated windows stabili... | PARTIAL | evidence/startup.json;evidence/soak.json | Five minutes of steady load; no multi-hour run |
| S08.L11 | Use monotonic high-resolution timing, raw observations or mergeable histograms with stated resolution. Publish p50, p95, p99, p99.9 and p99.99 when adequate.... | PARTIAL | evidence/load.json | Percentiles above p99 lack samples and are left out |
| S08.L12 | Use paired group bootstrap for model deltas and block bootstrap or independent runs for time-correlated measurements. Publish intervals, effect sizes, frozen... | PARTIAL | tests/test_domain.py<br>evidence/experiment.json | Performance runs were not repeated across independent days |
| S08.L13 | Profile controlled workloads with cProfile, PyTorch Profiler, ONNX profiling, tracemalloc, RSS, database plans, browser performance tools and perf if authori... | PARTIAL | evidence/attribution-profile.json | CPU profiling of scoring only |
| S08.L14 | Automate raw capture, machine-readable summaries, plots and comparison. Keep failed runs. Validate checksums, count conservation, warm-up tagging, version pa... | PARTIAL | evidence/index.json;evidence/acceptance.json | CI recomputes checksums and verdicts; plots and a second clean reproduction are missing |
| S08.P04 | Define separate acceptance paths for a source-only repair, a model repair and an infrastructure recovery. A bug fix can demonstrate a contract correction wit... | VERIFIED | tests/test_domain.py;tests/test_api.py |  |

## S09 Operator experience and public product

| ID | Requirement | Status | Tests and evidence | Open point |
|---|---|---|---|---|
| S09.P01 | The first screen should answer three questions in plain language. What did the assistant get wrong? Which evidence points to the cause? What improved or brok... | VERIFIED | web/tests/site.spec.ts |  |
| S09.L01 | Use a 12-column grid with collapsible navigation, central affected-resource view and a right evidence panel. Desktop 3/5/4 split for incident, paired evidenc... | PARTIAL | web/tests/site.spec.ts | A simpler layout replaced the proposed column split |
| S09.L02 | Proposed tokens: ink #102337, paper #F6F8FA, surface #FFFFFF, teal #00675C, amber #874B00, danger #AB2834, focus #215ED2. Dark background #101B28, surface #1... | VERIFIED | web/tests/site.spec.ts |  |
| S09.L03 | Navigation: guided investigation, inbox, replay lab, training evidence, patch review, experiments, release room, regression library, health and methodology. ... | PARTIAL | web/tests/console.spec.ts | Regression cases and trained repairs are listed in the console, not on pages of their own |
| S09.L04 | Onboarding: start with a sanitized example generated by a completed experiment. Let the visitor change an evidence filter, inspect the replay, compare candid... | VERIFIED | web/tests/site.spec.ts |  |
| S09.L05 | Inbox: severity, task, age, repeat reports, evidence completeness, affected revision and uncertainty. Show disputed reports and counterevidence. Trace view s... | PARTIAL | web/tests/site.spec.ts | Repeat reports and trace are shown; evidence completeness is not |
| S09.L06 | Attribution: compare retrieval ranks and signed gradient contributions. Show rank reversals, shortlisted versus full recall, error bars and checkpoint sensit... | PARTIAL | web/tests/site.spec.ts | Checkpoint sensitivity is in evidence, not on the page |
| S09.L07 | Patch editor: old/new label or source diff, parent version, changed examples, new conflicts, estimated compute and reviewer statement. Approval is a delibera... | PARTIAL | web/tests/site.spec.ts | Conflicts and compute cost are not previewed |
| S09.L08 | Training: live job events only when connected, separate raw loss, validation task score, LR, tokens/sec, memory and checkpoint resume. Compare runs by data, ... | PARTIAL | web/tests/console.spec.ts | Runs are compared by method, loss and gate result; tokens per second and memory are not shown |
| S09.L09 | Release room: paired pass/fail transition table, fix-versus-regression chart, confidence bounds, worst slices, failed gates and stage allocation. Show stable... | PARTIAL | tests/test_api.py;web/tests/console.spec.ts | Shadow differences are listed; there are no historical filters or evidence download |
| S09.L10 | System health: queue age, failed workers, model load, label lag, alerts, generation latency, cohort assignment, resource pressure and recovery events. Charts... | PARTIAL | tests/test_api.py | Queue, failures, progress and traffic are shown; model load and label lag are not |
| S09.L11 | Use 120–200 ms transform/opacity transitions to reveal changed resources, with reduced-motion and pause controls. Batch events per frame, cap chart points, v... | PARTIAL | web/tests/site.spec.ts<br>evidence/rendering.json | Rendering cost on the service was not compared |
| S09.L12 | Include empty, onboarding, skeleton, error, partial, stale, disconnected, reconnecting, unsupported device, offline, degraded, success and recovery states. F... | PARTIAL | web/tests/site.spec.ts | No screen reader session by a person |
| S09.L13 | Show separate persistent labels for execution location, data origin and evidence freshness. Browser inference on synthetic inputs is real computation on simu... | VERIFIED | web/tests/site.spec.ts |  |

## S10 Security, privacy and responsible operation

| ID | Requirement | Status | Tests and evidence | Open point |
|---|---|---|---|---|
| S10.P01 | Build a threat model with assets, actors, trust boundaries, failure modes, mitigations, negative tests, residual risk, owner and incident response. Cover an ... | PARTIAL | tests/test_api.py<br>docs/security.md | Mistaken agents and compromised dependencies are not analysed |
| S10.T01 | Human identity: Local accounts provisioned securely through an operator command or vetted OIDC provider. Use maintained library password hashing such as Argo... | IMPLEMENTED | tests/test_api.py |  |
| S10.T02 | Worker identity: Short-lived scoped credentials, restricted job capability, authenticated transport across trust boundaries. No arbitrary code execution from... | PARTIAL | tests/test_store.py<br>docs/security.md | The worker uses a database role, not short-lived credentials |
| S10.T03 | Roles: Reporter, adjudicator, ML operator, patch reviewer, evaluator, release maintainer and auditor have distinct permission sets. Only the evaluator reads ... | IMPLEMENTED | tests/test_domain.py |  |
| S10.T04 | Input and output: Strict schemas, size, nesting, time and token limits, parameterized SQL, contextual escaping, safe filenames, restrictive CSP, explicit COR... | PARTIAL | tests/test_api.py;tests/test_domain.py<br>docs/security.md | Denied outbound destinations are not tested |
| S10.T05 | Resource protection: Per-actor and tenant work limits, per-route deadlines, concurrent generation caps, bounded event buffers, response limits, cancellation ... | VERIFIED | tests/test_api.py<br>evidence/load.json |  |
| S10.T06 | Data plane: Separate DB roles for migrations and runtime, least privilege, encrypted connections across trust domains with hostname verification, minimized p... | PARTIAL | tests/test_retention.py<br>docs/security.md | Old and requested data is deleted; encrypted database connections and deletion from backups are not |
| S10.T07 | Build and supply chain: Pin reviewed dependencies, lock hashes and CI actions, generate SBOM, scan dependencies, images and staged changes, run containers as... | VERIFIED | evidence/sbom;evidence/image-scan.json;docs/dependencies.md |  |
| S10.T08 | AI and model access: Treat prompts, feedback, schema descriptions and tool outputs as untrusted data. Confine authority to typed server controls. No raw trai... | PARTIAL | tests/test_api.py;tests/test_domain.py<br>docs/security.md | Repeated extraction and unusual reviewers are not monitored |
| S10.P02 | Feedback, retrieved prompts, tool data, corrections, training samples and model outputs are untrusted. Do not insert user claims into model updates automatic... | PARTIAL | tests/test_api.py;tests/test_domain.py<br>docs/security.md | No monitoring of unusual contributors, no approval quotas and no memorization scan |
| S10.P03 | Use minimal references in analytics, separate identity storage, encryption for protected stores and authenticated channels, retention deadlines, secure clean... | PARTIAL | tests/test_retention.py<br>docs/security.md | Encryption at rest is left to the host; anomalous access is not flagged |
| S10.P04 | Incident drill: pause affected jobs and deployments, isolate suspect bundles, preserve sanitized evidence, revoke relevant access, restore verified release, ... | PARTIAL | tests/test_api.py<br>docs/security.md | Rollback and revocation are tested separately, not as one drill |

## S11 Deployment, CI/CD, observability and recovery

| ID | Requirement | Status | Tests and evidence | Open point |
|---|---|---|---|---|
| S11.L01 | Dev uses local loopback, synthetic fixtures and fast reload. Test uses disposable DB namespaces and deterministic clock. Staging uses production build, migra... | PARTIAL | docs/operations.md | No separate staging environment |
| S11.L02 | Provide multi-stage reproducible containers with pinned bases, minimal runtime packages, explicit non-root user, read-only roots where possible, writable dat... | IMPLEMENTED | infra/compose.yaml;infra/Dockerfile |  |
| S11.L03 | CI for pull requests performs formatting, Ruff, strict typing, TypeScript checks, dependency review, secret scan, unit and property tests, disposable databas... | PARTIAL | .github/workflows/ci.yml | Evidence lint and reference check run in CI; dependency review and a real-model smoke do not, and it starts by hand |
| S11.L04 | Release pipeline rebuilds from clean checkout, verifies dependencies and data/model permissions, runs full gates, creates manifest, checksum inventory, SBOM ... | PARTIAL | scripts/phase.py | No release pipeline; checks run by hand |
| S11.L05 | Deploy a sanitized static build to an authorized zero-cost host separate from private source history. Give visitors actual browser computation over exported ... | PARTIAL | README.md | Published on GitHub Pages and checked in three browsers; not confirmed clause by clause |
| S11.L06 | If hosting a real inference API is feasible within confirmed free limits, place it behind authenticated quotas with no public administrative mutations. No pr... | BLOCKED |  | Needs the owner to approve a public inference host; the static site is published |
| S11.L07 | Trace ingress, generation, retrieval, tool, feedback, review, replay, candidate generation, gradient scoring, training step summaries, evaluation, queue wait... | PARTIAL | tests/test_api.py<br>docs/decisions/README.md | Stage times and one identifier per request and job are recorded; no dashboards (decision 15) |
| S11.L08 | Back up ledger, dataset and model manifests, reviewed artifacts, keys via authorized protected processes and previous release. Verify restore in a clean isol... | PARTIAL | evidence/restore-drill.json | Database restore is verified; artifacts are not part of the drill |

## S12 Test plan and evidence gates

| ID | Requirement | Status | Tests and evidence | Open point |
|---|---|---|---|---|
| S12.P01 | Use deterministic seeds, explicit fixture ownership, a test clock and isolated networks. Add a minimal failing test for every found bug. Run relevant tests a... | PARTIAL | tests/test_domain.py;tests/test_api.py | Branch coverage is about 74%; the command line, experiment and report code have no unit tests |
| S12.T01 | Unit and property tests: Stable normalization, immutable revisions, valid transitions, consistent denominators, no release on failed gate and duplicate comma... | IMPLEMENTED | tests/test_domain.py |  |
| S12.T02 | Local fuzz and malformed inputs: Bound schemas, invalid units, corrupt records, malformed JSON, wrong token masks, empty targets, nonfinite metrics and inval... | VERIFIED | tests/test_domain.py;tests/test_ml.py;tests/test_api.py |  |
| S12.T03 | API and integration: OpenAPI parity, typed events, idempotency conflicts, tenant isolation, SSE reconnect, actual PostgreSQL, MLflow and real inference end t... | VERIFIED | tests/test_api.py;tests/test_tracking.py<br>evidence/e2e.json |  |
| S12.T04 | Data pipeline: Schema drift, delayed labels, duplicate groups, semantic overlap, corrupted partitions, absent credentials, temporal leakage and hidden fault ... | PARTIAL | tests/test_ml.py | Near duplicates and delayed labels are not tested |
| S12.T05 | Diagnosis: Correct route on independently planted source, retrieval, prompt, tool and training cases. Uncertain causes can abstain. Invalid feedback cannot c... | VERIFIED | tests/test_assistant.py;tests/test_api.py |  |
| S12.T06 | Attribution: Analytic sign, per-example isolation, mask and finite-difference tests. Compare checkpoint count, candidate recall, runtime, rank stability and ... | IMPLEMENTED | tests/test_ml.py |  |
| S12.T07 | Training: Frozen base, adapter changes, optimizer resume, finite loss, tiny overfit, padding invariance, export/load, fixed-seed repeat and cross-runtime par... | IMPLEMENTED | tests/test_ml.py |  |
| S12.T08 | Evaluation: Hidden labels inaccessible to candidate, paired counts add up, missing labels hold promotion, mandatory failures always reject, no contaminated c... | IMPLEMENTED | tests/test_api.py;tests/test_store.py |  |
| S12.T09 | Release: Shadow writes suppressed, cohort stable, stage transitions enforced, stale controller fenced, rollback idempotent, actual served version verified. | IMPLEMENTED | tests/test_api.py |  |
| S12.T10 | Concurrency and recovery: Duplicate feedback, two reviewers, concurrent patches, out-of-order worker completion, queue outage, crash on publish, stale cache,... | IMPLEMENTED | tests/test_store.py |  |
| S12.T11 | Security and privacy: Review and worker roles, redacted traces, protected artifact locations, limited generation, no embedded secrets, dependency and contain... | VERIFIED | tests/test_api.py;tests/test_retention.py<br>evidence/image-scan.json;docs/security.md |  |
| S12.T12 | Reliability and capacity: Spike, stress, sustained load, memory limits, temporary disk exhaustion, synthetic dependency delays and rollback under pressure. O... | PARTIAL | tests/test_api.py<br>evidence/load.json | Overload and steady load are tested; a full disk is not |
| S12.T13 | Drift and robustness: Known input shift, changed label mapping, noisy text, missing evidence, paraphrase, unsupported languages, unseen tasks, truncation and... | PARTIAL | tests/test_api.py;tests/test_domain.py | Shift detection is tested; noisy text and unsupported languages are not |
| S12.T14 | Frontend: Desktop and mobile, Chromium/Firefox/WebKit where supported, reduced motion, focus, keyboard, screen reader, charts, empty/error states, visual reg... | PARTIAL | web/tests/site.spec.ts | No screen reader session and no visual comparison |
| S12.T15 | Final reproduction: Clean checkout rebuilds one incident, one actual attribution, one reviewed repair, one failed gate and one verified rollback. Compare pub... | PARTIAL | evidence/e2e.json | Install, lint, tests and web build pass from a fresh clone; the real-model flow was run in the working copy only |

## S13 Execution roadmap with enforceable phase contracts

| ID | Requirement | Status | Tests and evidence | Open point |
|---|---|---|---|---|
| S13.P01 | The commands below are interfaces to implement, not claims that scripts already exist. Implement a single Makefile or equivalent thin task runner. First run ... | VERIFIED | web/tests/public.spec.ts<br>Makefile;scripts/phase.py |  |
| S13.P02 | Inheritance for every subphase below. A row inherits sections 01–12 and the applicable specialist contract. Its dependency is the preceding row unless explic... | PARTIAL | scripts/phase.py | Records are kept outside git and hold no diff |
| PH00a | Native survey and confirmed checkout — make doctor after manual preflight. Target, memory, storage and permissions checked | VERIFIED | scripts/phase.py;docs/requirements.csv |  |
| PH00b | Source inventory, RTM, setup and license manifest — make inventory. No silent assumptions | VERIFIED | scripts/phase.py;docs/requirements.csv |  |
| PH01a | Locked backend, UI, containers and CI — make bootstrap. Fresh install and lint pass | VERIFIED | scripts/phase.py;.github/workflows/ci.yml |  |
| PH01b | Typed domain, review permissions and lifecycle — make test-domain. Critical transitions fully exercised | VERIFIED | tests/test_domain.py |  |
| PH02a | PostgreSQL schema, artifact storage and migrations — make test-db. Tenant, constraints and restore verified | VERIFIED | tests/test_store.py<br>evidence/restore-drill.json |  |
| PH02b | Worker lease, outbox, observability and command deduplication — make test-jobs. No double publication | VERIFIED | tests/test_store.py;tests/test_api.py |  |
| PH03a | Legacy arithmetic audit and actual inference baseline — make legacy-audit. Raw, grammar and hybrid denominators separate | IMPLEMENTED | evidence/legacy-audit.json |  |
| PH03b | Independent support and extraction workloads — make data-check. Gold references, leakage and split assertions | PARTIAL | tests/test_ml.py | Text not reviewed by a person |
| PH04a | Versioned assistant, retrieval, tool and observable traces — make test-assistant. Real generation with pinned manifest | VERIFIED | tests/test_runtime.py;tests/test_assistant.py<br>evidence/e2e.json |  |
| PH04b | Feedback and adjudication workflows — make test-feedback. Invalid and duplicate reports handled | VERIFIED | tests/test_api.py |  |
| PH05a | Replay engine and component intervention controls — make test-replay. Isolated state, pinned versions and visible differences | VERIFIED | tests/test_assistant.py |  |
| PH05b | Triage and source, prompt, retrieval, parser, tool fixes — make test-triage. Per-cause confusion and comparison reports | PARTIAL | tests/test_assistant.py | No confusion report on hidden faults |
| PH06a | Synthetic fault generation and isolated evaluator — make injection-check. Hidden truth unavailable to ranker | VERIFIED | tests/test_ml.py;tests/test_store.py |  |
| PH06b | Faulty and clean reference adapter training — make train PROFILE=reference. Real checkpoints and reproducible labels | VERIFIED | tests/test_ml.py<br>evidence/experiment.json |  |
| PH07a | BM25, dense, fusion and review budget baselines — make retrieval-eval. Full-universe recall report | VERIFIED | tests/test_ml.py;tests/test_learning.py<br>evidence/experiment.json |  |
| PH07b | Signed LoRA gradient attribution — make attribution-check. Analytic, exact and shortlist controls | VERIFIED | tests/test_ml.py;tests/test_learning.py<br>evidence/experiment.json |  |
| PH08a | Human review, conflict detection and versioned edits — make test-patches. Stale revisions rejected | VERIFIED | tests/test_api.py |  |
| PH08b | Corrected, unchanged and equal-budget controls — make train PROFILE=repair. Actual paired artifacts and resume | VERIFIED | tests/test_ml.py<br>evidence/experiment.json |  |
| PH09a | Independent evaluation, protected tasks and regression archive — make evaluate PROFILE=development. All metric identities tested | VERIFIED | tests/test_domain.py;tests/test_api.py<br>evidence/experiment.json |  |
| PH09b | Release eligibility and full bundle verification — make test-gates. Reject and hold branches enforced | VERIFIED | tests/test_domain.py;tests/test_api.py<br>evidence/experiment.json |  |
| PH10a | Shadow and 5/25/100 staged release — make test-rollout. No duplicate effects or skipped stages | VERIFIED | tests/test_api.py<br>evidence/release-drive.json |  |
| PH10b | Automatic rollback, drift and recovery drills — make recovery. Verify actual model generation and recovery time | VERIFIED | tests/test_api.py<br>evidence/release-drive.json |  |
| PH11a | Incident, replay, attribution, patch and training UI — make test-ui. Desktop, keyboard and end-to-end checks | VERIFIED | web/tests/site.spec.ts;web/tests/metrics.spec.ts |  |
| PH11b | Release, health and browser evidence explorer — make demo-check. Python parity, provenance and accessibility pass | VERIFIED | web/tests/site.spec.ts;web/tests/metrics.spec.ts |  |
| PH12a | Security, incident drill and artifact audit — make security. Release blockers resolved | PARTIAL | docs/security.md;evidence/image-scan.json | Rollback, revocation and retraction are not one drill |
| PH12b | Profiles, optimization, concurrency and load — make benchmark PROFILE=release. Raw reports and reruns saved | VERIFIED | evidence/load.json;evidence/attribution-service.json |  |
| PH13a | Stress, soak, backup, staging, final frozen evaluation — make qualify. Reproduction and holdout gates checked | PARTIAL | evidence/restore-drill.json | No staging environment and no multi-hour run |
| PH13b | Private release and authorized static deployment — make release-check. External browser, bundle audit, rollback | VERIFIED | web/tests/public.spec.ts<br>README.md |  |
| PH14a | Documentation, studies, timed interviews and claims — make verify-docs. Independent walkthrough and evidence links | PARTIAL | scripts/check_docs.py | Timed interviews need a person |
| PH14b | Final audit against shipped revision — make audit. Every mandatory row verified | PARTIAL | evidence/acceptance.json | Open rows remain, so the audit reports INCOMPLETE |

## S14 Requirements traceability matrix and persistent state

| ID | Requirement | Status | Tests and evidence | Open point |
|---|---|---|---|---|
| S14.P01 | Use this seed matrix as the minimum inventory. U01–U20 correspond in order to the owner's twenty request sections. A rows preserve the agreed ANTIBODY-specif... | PARTIAL | docs/requirements.csv | Rows of compound requirements are not split further |
| U01 | Preserve requirements, existing assets, no unsupported downgrade or spend — Source inventory, discrepancy register and cost policy | VERIFIED | docs/issues.md;docs/cost-ledger.md |  |
| U02 | Product, use cases, architecture, components, data structures and contracts — ADRs, diagrams, API fixtures and working slice | VERIFIED | tests/test_api.py<br>docs/architecture.md;docs/decisions/README.md |  |
| U03 | Data, learning, inference, attribution, repair and lifecycle — Versioned pipeline, trained models, evaluation and rollback | VERIFIED | tests/test_learning.py;tests/test_api.py<br>evidence/experiment.json;evidence/release-drive.json |  |
| U04 | Maintainability, correctness, professional reliability and measured choices — Quality checks and optimization reports | VERIFIED | docs/decisions/README.md;evidence/attribution-service.json |  |
| U05 | Original and additional job roles — Role evidence and gap matrix | PARTIAL | docs/claims.csv | No sample of current job descriptions |
| U06 | Metrics, justified targets, cold, warm, load and statistical evidence — Raw series, uncertainty, reproducibility | PARTIAL | evidence/acceptance.json | Not all targets were set beforehand |
| U07 | Algorithms, typing, memory, concurrency and native optimization decisions — Profiles, ADRs, code gates | VERIFIED | docs/decisions/README.md;evidence/attribution-service.json |  |
| U08 | Premium responsive and accessible UX with observable low overhead — Visual QA, browser matrix and on/off benchmark | PARTIAL | web/tests/site.spec.ts | Screen reader session missing |
| U09 | ₹0 across all lifecycles and practical alternatives — Cost ledger and offline equivalents | VERIFIED | docs/cost-ledger.md |  |
| U10 | Hardware and setup reuse with inspected capabilities — Sanitized environment report | VERIFIED | docs/environment.md |  |
| U11 | Security and responsible AI throughout — Control matrix, incident drill, scan reports | PARTIAL | tests/test_api.py<br>docs/security.md;evidence/image-scan.json | No combined drill |
| U12 | All applicable tests, independent validation and release gates — Suite manifest and failure reports | PARTIAL | tests/test_api.py;tests/test_ml.py | Some proposed suites are missing; see S12 |
| U13 | Infrastructure, CI/CD, SLOs, model ops, observability and DR — Deployment, monitoring and restore evidence | PARTIAL | evidence/restore-drill.json | No staging or dashboards |
| U14 | Phased implementation with tracker and dependencies — Per-phase manifests and status history | VERIFIED | scripts/phase.py;docs/traceability.md |  |
| U15 | Complete professional docs and artifact provenance — Documentation inventory and clean reproduction | PARTIAL | evidence/index.json;docs/extending.md;docs/reference.md | The real-model flow was not repeated from a clean checkout |
| U16 | Multi-level demos, recruiter impact and evidence-based resumes — Timed walkthroughs and claim ledger | PARTIAL | docs/claims.csv | Timed walkthroughs need a person |
| U17 | Technical understanding of all choices with Q&A — Interview manual, teach-back drills | PARTIAL | docs/decisions/README.md | Teach-back needs a person |
| U18 | Comprehensive final audit and report — Acceptance JSON and signed-off evidence index | PARTIAL | evidence/acceptance.json | The audit is INCOMPLETE while rows are open |
| U19 | Autonomous specialist execution and Git workflow — Commits, progress and resolved issues | VERIFIED | docs/issues.md;docs/requirements.csv |  |
| U20 | Self-contained English specification, source reconciliation and ambition — No omitted obligation or invented evidence | PARTIAL | docs/issues.md;docs/requirements.csv | Open rows remain |
| A01 | Real versioned assistant with grounded answers — Raw and parsed outputs with cited evidence | VERIFIED | tests/test_runtime.py<br>evidence/e2e.json |  |
| A02 | Feedback, human validation, false reports and duplicate control — Review and denial history | IMPLEMENTED | tests/test_api.py |  |
| A03 | Frozen replay, intermittent failures and counterfactual diagnosis — Version and variable diff | IMPLEMENTED | tests/test_assistant.py |  |
| A04 | Distinguish stale data, prompt, retrieval, tool, parser and model — Intervention matrix and non-training fixes | IMPLEMENTED | tests/test_assistant.py |  |
| A05 | Planted faults and protected answer key — Hidden manifest and isolation tests | VERIFIED | tests/test_ml.py;tests/test_store.py |  |
| A06 | BM25, dense retrieval, rank fusion and shortlist recall — Equal-budget comparison | IMPLEMENTED | tests/test_ml.py |  |
| A07 | LoRA gradient influence approximation and limitations — Signed score tests and checkpoint ablation | IMPLEMENTED | tests/test_ml.py |  |
| A08 | Reviewed additions, exclusions and corrected labels — Immutable patch and approval evidence | IMPLEMENTED | tests/test_api.py |  |
| A09 | Genuine retrain, controls, tracking and checkpoint recovery — Base and adapter lineage and rerun | IMPLEMENTED | tests/test_ml.py |  |
| A10 | Fix, retention, safety and permanent regression checks — Independent paired evaluation and rejected release | IMPLEMENTED | tests/test_api.py;tests/test_store.py |  |
| A11 | Shadow, 5/25/100 canary and traffic provenance — Allocation and effect isolation | IMPLEMENTED | tests/test_api.py |  |
| A12 | Rollback, shift detection and monitored recovery — Incident timeline and version verification | VERIFIED | tests/test_api.py<br>evidence/release-drive.json |  |
| A13 | Public interactive deployment independent of owner laptop — Verified external browser journey | VERIFIED | web/tests/public.spec.ts<br>README.md |  |
| A14 | Markdown project guide and interview PDF — Clean reproduction and teach-back | PARTIAL | README.md | Teach-back needs a person |
| A15 | Historical arithmetic scope and independent non-arithmetic tasks — Separate cohorts and honest arithmetic baseline | VERIFIED | evidence/legacy-inference.json;evidence/legacy-audit.json |  |
| A16 | Release evidence, model governance and actual computation — Complete release and experiment ledger | VERIFIED | tests/test_tracking.py<br>evidence/experiment.json |  |
| P-P01 | P01: Zero financial investment: U09 | VERIFIED | docs/cost-ledger.md |  |
| P-P02+P04+P11+P19 | P02, P04, P11, P19: Exceptional product quality, visibility, engineering depth and finish: U02, U04, U08, U18 | PARTIAL | web/tests/site.spec.ts | Depends on U08 and U18, which are partial |
| P-P03+P07+P08 | P03, P07, P08: Demonstrable skill and interview impact: U05, U16, U17 | PARTIAL | docs/claims.csv | Timed interviews need a person |
| P-P05 | P05: Exceptional reproducible metrics: U06 | PARTIAL | evidence/experiment.json | Depends on U06, which is partial |
| P-P06 | P06: Production-grade design and validation: U11–U13, U18 | PARTIAL | tests/test_api.py | See S11 and S12 |
| P-P09+P10 | P09, P10: Polished frontend and motion, no unnecessary performance loss: U07, U08 | PARTIAL | web/tests/site.spec.ts<br>evidence/rendering.json | Depends on U08, which is partial |
| P-P12 | P12: Entry-level candidate able to explain advanced work: U17 | PARTIAL | docs/decisions/README.md | Needs the owner to practise |
| P-P13 | P13: Markdown rationale, technical and nontechnical guide and interview prep: U15, A14 | PARTIAL | README.md | Standalone guide and interview document stay private |
| P-P14 | P14: Access while laptop is off: A13 | VERIFIED | README.md |  |
| P-P15 | P15: Incremental GitHub publishing: U19 | VERIFIED | docs/issues.md |  |
| P-P16+P17 | P16, P17: Gather missing essentials early, continue without phase approval: U01, U19 | VERIFIED | docs/issues.md |  |
| P-P18 | P18: Recheck earlier work on every significant increment: U12, U14 | PARTIAL | scripts/phase.py | Depends on U12, which is partial |
| P-P20+P21+P22+P23+P25 | P20, P21, P22, P23, P25: Evidence-aligned role coverage with AI, Applied AI and GenAI prioritized: U05, U16 | PARTIAL | docs/claims.csv | No sample of current job descriptions |
| P-P24 | P24: Original contribution and related-work differentiation: U04, U15 | PARTIAL | docs/final-engineering-report.md | Depends on U15, which is partial |
| S14.P02 | Persist docs/requirements.csv and human-readable docs/traceability.md with id, parent, source, established/proposed class, verbatim obligation or precise equ... | PARTIAL | docs/requirements.csv;docs/traceability.md;docs/issues.md;evidence/index.json | Owner, commit and retest date have no column; acceptance.json holds measured values |
| S14.P03 | Maintain STATUS.md, docs/issues.md, docs/decisions/, docs/limitations.md, docs/cost-ledger.md and evidence/index.json. Each change records what worked, what ... | PARTIAL | docs/requirements.csv;docs/traceability.md;docs/issues.md;evidence/index.json | Resource use and files changed are not logged for each change |

## S15 Role-to-feature and competency matrix

| ID | Requirement | Status | Tests and evidence | Open point |
|---|---|---|---|---|
| S15.P01 | The original nine roles are the first nine below. Applied AI Engineer remains a primary role alongside AI Engineer and Generative AI Engineer. The eight addi... | PARTIAL | docs/claims.csv | No sample of current job descriptions was collected |
| S15.T01 | R01 AI Engineer, primary: End-to-end repair and Python APIs: Component isolation, data versus model faults: Report verified fixes and false retraining avoide... | PARTIAL | docs/claims.csv | The work exists; matching it to current job descriptions is open |
| S15.T02 | R02 Applied AI Engineer, primary: Human feedback, evidence and release risk: Intervention cost, review burden and failure impact: Measure review effort and r... | PARTIAL | docs/claims.csv | The work exists; matching it to current job descriptions is open |
| S15.T03 | R03 Generative AI Engineer, primary: Grounded generation, LoRA, prompt and retrieval interventions: Causal loss, context controls and hallucination scoring: ... | PARTIAL | docs/claims.csv | The work exists; matching it to current job descriptions is open |
| S15.T04 | R04 Machine Learning Engineer: Group splits, features and ranked retrieval: Leakage, sampling bias and independent controls: Report recall@k, paired gain and... | PARTIAL | docs/claims.csv | The work exists; matching it to current job descriptions is open |
| S15.T05 | R05 Deep Learning Engineer: PyTorch, adapter gradients, checkpoint experiments: Low-rank updates, masking, precision and attribution: Quantify trainable frac... | PARTIAL | docs/claims.csv | The work exists; matching it to current job descriptions is open |
| S15.T06 | R06 LLM Engineer: Tokenizer, causal generation, PEFT, inference: Context, decoding drift and adapter serving: Report TTFT, tokens/sec and quality by runtime:... | PARTIAL | docs/claims.csv | The work exists; matching it to current job descriptions is open |
| S15.T07 | R07 AI Agent Engineer: Typed tool use, controlled replay and workflow: State verification, loop bounds and human approval: Report multi-step recovery and sid... | PARTIAL | docs/claims.csv | The work exists; matching it to current job descriptions is open |
| S15.T08 | R08 Junior MLOps Engineer: MLflow, data lineage and CI: Reproducibility, environment and quality gates: Record resume parity and end-to-end pipeline time: Wh... | PARTIAL | docs/claims.csv | The work exists; matching it to current job descriptions is open |
| S15.T09 | R09 Associate MLOps Engineer: Shadow, canary, rollback and Grafana: Drift, label delay, release generations: Show detection and recovery with rollback drill:... | PARTIAL | docs/claims.csv | The work exists; matching it to current job descriptions is open |
| S15.T10 | R10 Python Developer: Typed workers, vectorization and profiling: I/O, native libraries and memory: Report reduced gradient scoring overhead: Why avoid one P... | PARTIAL | docs/claims.csv | The work exists; matching it to current job descriptions is open |
| S15.T11 | R11 Software Engineer: State machines and integration tests: Durable jobs and artifact consistency: Show crash recovery across tested boundaries: What if the... | PARTIAL | docs/claims.csv | The work exists; matching it to current job descriptions is open |
| S15.T12 | R12 Software Developer: Modular adapters and developer tooling: Stable extension contracts: Demonstrate a second task family and parity tests: Which extensio... | PARTIAL | docs/claims.csv | The work exists; matching it to current job descriptions is open |
| S15.T13 | R13 Software Development Engineer: Algorithms, ranking and concurrent scheduling: Top-k complexity, fairness and contention: Compare matched goodput and memo... | PARTIAL | docs/claims.csv | The work exists; matching it to current job descriptions is open |
| S15.T14 | R14 Backend Developer: FastAPI, PostgreSQL, SSE: Idempotency, locking and resumable jobs: Report p95/p99 and duplicate work prevented: How are stale leases f... | PARTIAL | docs/claims.csv | The work exists; matching it to current job descriptions is open |
| S15.T15 | R15 Full Stack Developer: React, TypeScript, charts and Python: UI state consistency and event replay: Report browser parity, event lag and accessibility: Ho... | PARTIAL | docs/claims.csv | The work exists; matching it to current job descriptions is open |
| S15.T16 | R16 Cloud Engineer: Containers, object storage and public static hosting: Artifact separation and deployment economics: Show reproducible release and restore... | PARTIAL | docs/claims.csv | The work exists; matching it to current job descriptions is open |
| S15.T17 | R17 DevOps Engineer: GitHub Actions, migrations, verification: Immutable builds, monitoring and recovery: Show CI duration, integrity checks and rollback: Wh... | PARTIAL | docs/claims.csv | The work exists; matching it to current job descriptions is open |

## S16 Documentation, presentation and understanding

| ID | Requirement | Status | Tests and evidence | Open point |
|---|---|---|---|---|
| S16.P01 | Deliver a professional private repository plus authorized recruiter-facing artifacts. Write English documentation with an optional concise Hinglish learning ... | PARTIAL | README.md | The study guide is private; there is no single ANTIBODY.md |
| S16.L01 | README with a plain description, working demo URL when verified, a one-screen annotated result, quickstart, actual architecture, scope, benchmark table linke... | PARTIAL | README.md;docs/operations.md | No contribution guide |
| S16.L02 | HLD, LLD, component, request sequence, data flow, deployment, trust, ERD and lifecycle diagrams. Document REST and SSE contracts, errors, examples, event ord... | PARTIAL | docs/architecture.md | No generated schema document and no extension tutorial |
| S16.L03 | Dataset cards, split diagnostics, label provenance, anonymization, data quality, math derivations, model cards, experiment reports, calibration, model compar... | PARTIAL | docs/dataset-card.md;docs/model-card.md | Probability calibration does not apply; hard failures are listed in the README |
| S16.L04 | Benchmark methods, environment manifests, raw observations, profiling reports, before/after case studies, reliability tests, capacity model, SLOs, threat mod... | PARTIAL | docs/operations.md;docs/security.md;docs/environment.md | No capacity model beyond one laptop |
| S16.L05 | ADRs, dependencies and license notices, maintainer-approved source licensing, changelog, limitations, reproduction guide, future extensions, public artifact ... | PARTIAL | docs/decisions/README.md;docs/dependencies.md;CHANGELOG.md | No technical case studies or audit of the published artifact |
| S16.T01 | 30 seconds: One incorrect answer, the observed cause, reviewed fix and verified release result. Lead with what the visitor can check. | PARTIAL | docs/claims.csv | Written; not rehearsed with a person |
| S16.T02 | 1 minute: Show feedback, trusted truth, intervention evidence and why a prompt fix or retraining was selected. | PARTIAL | docs/claims.csv | Written; not rehearsed with a person |
| S16.T03 | 3 minutes: Compare keyword, dense and gradient ranking. Explain where a high-ranked record was misleading. | PARTIAL | docs/claims.csv | Written; not rehearsed with a person |
| S16.T04 | 5 minutes: Follow a trace through a reviewed change, actual training evidence, paired fix and regression counts, then show a rejected release. | PARTIAL | docs/claims.csv | Written; not rehearsed with a person |
| S16.T05 | 10 minutes: Walk storage, immutable versions, point-in-time replay, permission checks, compute budgets, release gates and verified rollback. | PARTIAL | docs/claims.csv | Written; not rehearsed with a person |
| S16.T06 | 20 minutes: Derive the gradient sign, explain adapter shapes and negative controls, reproduce independent results, compare runtime profiles and defend unreso... | PARTIAL | docs/claims.csv | Written; not rehearsed with a person |
| S16.T07 | Advanced: System design under concurrent change, delayed labels, stale models, correlated evaluation, partial failure and quota-constrained deployment. | PARTIAL | docs/claims.csv | Written; not rehearsed with a person |
| S16.P02 | Provide a no-network local walkthrough and a separate public browser path. Each demo script names the command, screen, expected invariant, potential failure,... | PARTIAL | docs/claims.csv | Resume bullets are private; the walkthrough is not timed |
| S16.P03 | Build docs/interview/ and a readable searchable PDF rendered from the verified material using available free tooling. For each major technology explain its i... | PARTIAL | README.md | The PDF is private; timed practice needs a person |
| S16.P04 | Seed the manual with these questions, answer principles and follow-up requirements. Expand every answer using the actual code, evidence and failed alternatives. | PARTIAL | docs/decisions/README.md | Answers are in private study notes |
| S16.L06 | Why is a thumbs-down insufficient? The expected answer and applicability still require adjudication. Explain false feedback and missing labels. | PARTIAL | docs/decisions/README.md | Answered in private study notes; not practised with a person |
| S16.L07 | How would you distinguish stale retrieval from a learned error? Hold other components fixed, supply verified context and compare matched controls. Discuss in... | PARTIAL | docs/decisions/README.md | Answered in private study notes; not practised with a person |
| S16.L08 | Why use BM25 alongside embeddings? One matches lexical anchors while the other can retrieve paraphrases. Neither establishes training influence. | PARTIAL | docs/decisions/README.md | Answered in private study notes; not practised with a person |
| S16.L09 | Why does negative gradient alignment matter? Derive the local SGD approximation, then show why AdamW and multiple checkpoints weaken a causal interpretation. | PARTIAL | docs/decisions/README.md | Answered in private study notes; not practised with a person |
| S16.L10 | What is the difference between finding an injected record and fixing a learned failure? Compare retrieval evidence, controlled intervention and independent h... | PARTIAL | docs/decisions/README.md | Answered in private study notes; not practised with a person |
| S16.L11 | How can a 100% ticket fix still fail? Reproduce retained regressions, evidence leakage, safety failure or insufficient sample support. | PARTIAL | docs/decisions/README.md | Answered in private study notes; not practised with a person |
| S16.L12 | What changes if the original training records are unavailable? Diagnose observable components. Do not claim pretraining attribution. | PARTIAL | docs/decisions/README.md | Answered in private study notes; not practised with a person |
| S16.L13 | Why train a clean adapter instead of continuing the faulty one? State contamination history, cost and evaluation design. Compare actual trials. | PARTIAL | docs/decisions/README.md;evidence/confirmation.json | Answered in private study notes; not practised with a person |
| S16.L14 | How do you verify rollback? Check routed requests and pinned manifest, not only the registry alias. Explain stale caches and in-flight sessions. | PARTIAL | docs/decisions/README.md | Answered in private study notes; not practised with a person |
| S16.L15 | What if a new adapter improves quality but doubles latency? Compare budgets, uncertainty, throughput and operational constraints against release gates. | PARTIAL | docs/decisions/README.md | Answered in private study notes; not practised with a person |
| S16.L16 | How do you fit the project on a constrained CPU laptop? Show measurements for single-model scheduling, gradient streaming, checkpoint size and thread budgets. | PARTIAL | docs/decisions/README.md | Answered in private study notes; not practised with a person |
| S16.L17 | What happens if a lease expires during a training job? Explain publication fencing, checkpoint recovery, orphan handling and duplicate prevention. | PARTIAL | docs/decisions/README.md | Answered in private study notes; not practised with a person |
| S16.L18 | How are feedback-loop bias and delayed labels monitored? Compare audited samples with self-selected reports and explain false improvements. | PARTIAL | docs/decisions/README.md | Answered in private study notes; not practised with a person |
| S16.L19 | What is original here? Identify the specific implementation, evidence design or new experimental finding relative to cited methods. Do not claim invention of... | PARTIAL | docs/decisions/README.md | Answered in private study notes; not practised with a person |

## S17 Final audit and execution order

| ID | Requirement | Status | Tests and evidence | Open point |
|---|---|---|---|---|
| S17.P01 | Generate docs/final-engineering-report.md, evidence/acceptance.json and an indexed release bundle. Each audit row must identify applicable requirement IDs, o... | PARTIAL | docs/final-engineering-report.md;evidence/acceptance.json | The report shows failed and open items |
| S17.T01 | Scope and implementation: Atomic traceability, functional completeness, plan versus delivered functionality, architecture compliance, code quality, algorithm... | PARTIAL | docs/traceability.md | Open rows remain |
| S17.T02 | Data and AI: Data quality, split independence, label provenance, model performance, numerical correctness, model reproducibility, calibration, limitations an... | PARTIAL | evidence/experiment.json | No human label review |
| S17.T03 | Performance: Benchmark design and reproduction, profiling, optimization, training and inference resources, scaling limits, responsiveness and sustained-load ... | PARTIAL | evidence/load.json | No multi-hour run |
| S17.T04 | Trust: Security control test results, dependencies, licenses, model supply chain, privacy, incident response and unresolved findings | PARTIAL | docs/security.md;evidence/image-scan.json | Incident response was not exercised as one drill |
| S17.T05 | Operations: Reliability, fault tolerance, concurrency, failure recovery, backup, infrastructure configuration, deployment validation, monitoring, rollback an... | PARTIAL | evidence/restore-drill.json | No staging |
| S17.T06 | Product: Testing completeness, frontend, UI/UX, accessibility, cross-browser verification, live demo, public data review and user comprehension | PARTIAL | web/tests/site.spec.ts | User comprehension needs people |
| S17.T07 | Delivery: Documentation, zero-cost compliance, job-role alignment, resume evidence, release identity, known gaps and production-readiness assessment | PARTIAL | docs/claims.csv | No sample of current job descriptions |
| S17.P02 | The final report must enumerate implemented and incomplete requirements, architecture and technologies, all measured ML and systems results, benchmark compar... | PARTIAL | docs/final-engineering-report.md | The report links to the full results; it has no utilization or definition-of-done section |
| S17.P03 | Completion requires an independent fresh checkout reproduction, all mandatory feature paths working, measured and documented acceptance, no unresolved releas... | PARTIAL | docs/final-engineering-report.md | INCOMPLETE is stated with the remaining work |
| S17.L01 | [Estimating Training Data Influence by Tracing Gradient Descent](https://arxiv.org/abs/2002.08484) and [LoRA](https://arxiv.org/abs/2106.09685). Document all... | VERIFIED | docs/limitations.md;docs/final-engineering-report.md |  |
| S17.L02 | [PEFT LoRA reference](https://huggingface.co/docs/peft/main/package_reference/lora), [PyTorch autograd](https://docs.pytorch.org/docs/stable/autograd.html) a... | PARTIAL | docs/decisions/README.md;docs/security.md | The references were not checked against the installed versions in a recorded way |
| S17.L03 | [OpenTelemetry sensitive data](https://opentelemetry.io/docs/security/handling-sensitive-data/), [OWASP REST security](https://cheatsheetseries.owasp.org/che... | PARTIAL | docs/decisions/README.md;docs/security.md | The references are not cited in the documents |
| S17.L04 | [GitHub Pages limits](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits) and [Colab FAQ](https://research.google.com/col... | PARTIAL | docs/decisions/README.md;docs/security.md | Terms were not recorded for hosts that are not used |
| S17.P04 | Read the active repository and inspect the environment without modifying it. Report what is verified, previously reported or missing. Create the traceability... | VERIFIED | docs/requirements.csv |  |
