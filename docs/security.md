# Security

## Assets and actors

Assets: hidden labels, training records, adapters, release authority, sessions. Actors: anonymous
clients, authenticated users of each role, other tenants, and the text that users and documents put
in front of the model.

## Threats and controls

| Threat | Control | Test |
|---|---|---|
| Password guessing | Argon2id; 10 failures per login in 15 minutes, then 429; equal work for unknown logins | `test_repeated_login_failures_are_limited` |
| Session theft or cross-site request | HttpOnly, SameSite=Strict cookie; CSRF token on every mutation; only digests stored | `test_every_mutation_needs_session_csrf_and_role` |
| Use of a removed role | Roles are read on every request | `test_revoked_membership_takes_effect_immediately` |
| Reading another tenant | Tenant comes from the session; composite keys | `test_tenants_cannot_see_each_other` |
| Approving one's own change | Proposer cannot review | `test_dataset_patch_conflict_and_self_review` |
| False reports used to poison training | Reports need adjudication; dataset changes need a second person | `test_invalid_feedback_cannot_start_a_diagnosis` |
| Label leakage into ranking | Separate database role | `test_application_role_cannot_read_labels_or_write_gate_evidence` |
| Swapped or damaged adapter | Digest in the bundle, checked at load; safetensors only, no pickle | `test_checkpoint_rejects_foreign_data_and_tampering` |
| Instructions hidden in text | Model output is parsed into fixed fields. It selects no tool, query or file | `test_strict_parser` |
| Resource exhaustion | Body limit, bounded generation queue, deadlines, stream limit | `test_malformed_requests_fail_predictably` |
| One user taking the model for themselves, or copying it by many questions | 30 questions per minute and user | `test_one_user_cannot_take_the_whole_generator` |
| Text that makes the service call another address | No code path opens a connection from user or document text | `test_repair_and_release_open_no_connection` |
| Hostile model file | 32 MiB, JSON only; labels, vocabulary, shapes and finite numbers checked before use; no pickle; language models from a list of architectures, without code from the repository | `test_a_saved_model_has_one_identity_in_both_runtimes`, `test_unusable_models_and_devices_are_refused` |
| Hostile dataset file | 32 MiB, 50,000 rows, 2,000 characters, 150 labels; Parquet size checked before decoding; one upload at a time | `test_bad_files_are_refused_with_a_reason`, `test_workbench.py` |
| Dataset import used to reach internal addresses | HTTPS to Hugging Face hosts only, checked again on every redirect; names are validated | `test_only_hugging_face_is_contacted`, `test_a_redirect_elsewhere_is_refused` |
| Code inside a model file | safetensors and ONNX only; remote code is never enabled or downloaded | `test_a_saved_model_loads_without_pickle` |
| A tenant filling the queue or the disk | 5 waiting jobs, 50 datasets, 512 MiB | `test_waiting_jobs_are_bounded` |
| Visitor's file leaving the browser | No request other than GET; content policy allows one outside host, used after a click | `public.spec.ts` |
| Script injected into the CI action | Inputs are passed as variables, never pasted into the script | `action.yml` |
| A hidden question slipped into training | The evaluator compares and rejects the candidate | `test_domain.py`, `test_learning.py` |
| Vulnerable packages in the image | Images pinned by digest; Debian packages checked against OSV | `make scan-image` |

`test_compromised_operator_drill_ends_in_a_verified_rollback` runs the steps below as one drill.

## Data kept and deleted

An answer nobody reported is deleted after 90 days by `make expire`, together with stored replies, old
login failures and expired sessions. A schedule for it is not included. `antibody expire --tenant T
--principal P` deletes one person's answers and uploaded datasets at once. Reported answers stay as evidence. Backups made earlier
still contain deleted text until they are removed by hand.

## Remaining risks

- A dataset deleted from the workspace can stay in the memory of a running worker until two other experiments
  have run or the worker restarts.
- The ONNX runtime parses model files in native code. Use encoders from sources you trust.
- The same library reports usage to its maker by default. It is switched off before it loads, but a program that
  imports `onnxruntime` itself before using an encoder has to set `ORT_DISABLE_TELEMETRY=1`.

- The login limit lets anyone who knows a login name block it for 15 minutes.
- Both database roles and the artifacts live on one host.
- TLS ends outside the application. Without a proxy, bind to loopback only.
- Data at rest relies on disk encryption by the host.
- Unusual contributors and repeated probing of the model are limited in rate but not detected.
- The image scan of 2027-01-01 found 147 advisories in Debian packages, none with a fix available
  ([scan](../evidence/image-scan.json)).

## References used

- [OWASP REST security](https://cheatsheetseries.owasp.org/cheatsheets/REST_Security_Cheat_Sheet.html): the
  controls above follow it, except TLS, which ends outside the application.
- [OpenTelemetry on sensitive data](https://opentelemetry.io/docs/security/handling-sensitive-data/): logs hold
  identifiers and timings, never question text. Spans follow the same rule and are off by default ([decision 27](decisions/README.md#27-spans-and-dashboards-are-optional-and-carry-no-text)).
- [WCAG 2.2](https://www.w3.org/TR/WCAG22/): the browser tests apply its automatic rules, text spacing, 320 px
  reflow and keyboard use. No person has tested with a screen reader.
- [Core Web Vitals](https://web.dev/articles/defining-core-web-vitals-thresholds): thresholds for the
  [rendering](../evidence/rendering.json) measurements, taken in a laboratory.

## If a release is suspected to be harmful

1. Roll back in the console, or `POST /v1/releases/rollback` with the current generation.
2. Confirm that the recovery shows `verified_at`. If the service is closed, fix the cause and choose
   "Verify again".
3. Revoke the memberships involved. This takes effect on the next request.
4. Keep the audit rows and the candidate's artifacts; both are needed to explain what happened.
5. Archive a regression case before proposing another candidate.
