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
| A process or its login taken over | API and worker each have a login that ends after 12 hours and may act only as their own roles; the worker sees no accounts or sessions, and nobody can change what a queued job asks for | `test_logins_act_only_as_their_roles_and_end`, `test_the_worker_cannot_read_accounts_or_change_what_a_job_asks` |
| Someone posing as the database, or reading along | TLS 1.3 with the server's name and authority verified; the server refuses connections without TLS | `make check-connection` |
| A stolen reviewer session approving everything | 60 decisions per person and hour | `test_reviews_are_limited_per_person` |
| A reviewer, reporter or user who behaves unlike the others | Compared hourly; the auditor sees who and why, and an alert follows | `test_an_unusual_reviewer_is_shown_to_the_auditor_only`, `test_reporters_and_heavy_users_are_compared_with_the_others` |
| A stolen or altered backup | AES-256 with an integrity check | `test_a_backup_is_unreadable_without_its_key_and_when_changed` |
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

### A program that acts by mistake

A script or agent that drives the API is a user with one role. It can be wrong in good faith and fast, so the danger is not
access but volume and confidence. It cannot approve what it proposed, skip a stage or overrule the gate. Repeating a command with
the same key changes nothing, acting on an outdated revision is refused, and decisions and questions are limited per hour
and per minute. What remains: it can fill the review queue with plausible but wrong reports. The hourly comparison shows that only
after ten of them were judged.

### A dependency that turns hostile

| Way in | What stands against it | What remains |
|---|---|---|
| A new version of a package | Versions and hashes are locked for Python and the web; CI installs exactly these and checks them against known vulnerabilities | A hostile release that is not yet reported, if someone updates the lock file to it |
| A package's install script | npm scripts are disabled in CI and releases | Python source distributions can run code when built |
| A GitHub action | Pinned by commit; read-only token; no stored credentials | The action still sees the checked-out code, which is public |
| A base image | Pinned by digest and scanned before a release | Vulnerabilities without a fix ([scan](../evidence/image-scan.json)) |
| A model file | Digest checked before loading; safetensors and ONNX only, without code | The ONNX runtime parses it in native code |
| At runtime | The worker sees no accounts or sessions; the API cannot read hidden labels; containers run without root and with a read-only file system | Code inside the API process can read what the API can |

If a package is found hostile: stop the processes, run `antibody credentials --revoke`, change the owner's password, delete all
sessions, update the lock file, rebuild, and compare the adapters with their recorded digests before starting again.

The maintainer of this repository owns these risks. They are read again before each release and after each new dependency.

`test_compromised_operator_drill_ends_in_a_verified_rollback` runs the steps below as one drill.

## Data kept and deleted

An answer nobody reported is deleted after 90 days by `make expire`, together with stored replies, old
login failures and expired sessions. A schedule for it is not included. `antibody expire --tenant T
--principal P` deletes one person's answers and uploaded datasets at once.

A reported answer is evidence for a case, so its record stays. Its text goes in two cases: 30 days after the answer if the
reporter marked it as personal, and at once if the person who asked is deleted. The question, the raw output, a proposed
correction and replies that repeat them are removed, and the case can no longer be repeated. A permanent test made from it
continues with a question invented from the policy and the right answer; it is marked `SYNTHETIC` and shows nothing about what
the model did with the real one. No training record is made from a report marked as personal. A training record made before
somebody asks for deletion stays in the dataset and in the adapter trained on it. That needs a patch that excludes it and a retrain.

`make backup` removes backups older than 30 days, so deleted text is gone from all of them 30 days later at most, if
`make backup` runs at least that often. Until then a restore repeats the deletions: erased people are listed by identifier in
`.antibody/private/erasures.jsonl`, outside the database that is being replaced.

## Remaining risks

- A model can hold text from its training data. Random six-digit codes were planted in training answers. With one, two or four copies none of 27
  was the likeliest of 1,000 codes; with eight copies 3 of 9 were, and the median rank fell from 219 with one copy to 3 with eight. None was
  written out when asked ([study](../evidence/training-study.json)). Repeated private text would therefore leave a trace that someone with the
  model's probabilities could find. Answers of the assistant
  carry no probabilities; the files of a downloaded model give them, which includes the adapters on the public site, trained on generated text only.
- A dataset deleted from the workspace can stay in the memory of a running worker until two other experiments
  have run or the worker restarts.
- The ONNX runtime parses model files in native code. Use encoders from sources you trust.
- The same library reports usage to its maker by default. It is switched off before it loads, but a program that
  imports `onnxruntime` itself before using an encoder has to set `ORT_DISABLE_TELEMETRY=1`.

- The login limit lets anyone who knows a login name block it for 15 minutes.
- Both database roles and the artifacts live on one host.
- TLS for browsers ends outside the application. Without a proxy, bind to loopback only.
- The owner's database password in `.env` does not expire. It is needed for migrations, backups and new logins.
- An expired login cannot open a connection, but one opened before stays usable until the next `make credentials` or for
  10 minutes at most in the service's own pool.
- Backups and their key lie on the same disk until the owner copies the key and sends backups to another store.
- Data at rest relies on disk encryption by the host, which PostgreSQL does not replace. `make doctor` says whether the disk of the database is
  encrypted; on the development machine it is not. Backups are encrypted in any case.
- Unusual behaviour is found only by comparison: ten decisions or judged reports of a person and ten of the others are
  needed, and a slow copy of the model below 500 questions a day stays unnoticed.
- The image scan of 2027-01-01 found 147 advisories in Debian packages, none with a fix available
  ([scan](../evidence/image-scan.json)).

## References used

- [OWASP REST security](https://cheatsheetseries.owasp.org/cheatsheets/REST_Security_Cheat_Sheet.html): the
  controls above follow it, except TLS for browsers, which ends outside the application.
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
