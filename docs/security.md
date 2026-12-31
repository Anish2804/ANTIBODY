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

## Remaining risks

- The login limit lets anyone who knows a login name block it for 15 minutes.
- Both database roles and the artifacts live on one host.
- TLS ends outside the application. Without a proxy, bind to loopback only.
- Data at rest relies on disk encryption by the host.

## If a release is suspected to be harmful

1. Roll back in the console, or `POST /v1/releases/rollback` with the current generation.
2. Confirm that the recovery shows `verified_at`. If the service is closed, fix the cause and choose
   "Verify again".
3. Revoke the memberships involved. This takes effect on the next request.
4. Keep the audit rows and the candidate's artifacts; both are needed to explain what happened.
5. Archive a regression case before proposing another candidate.
