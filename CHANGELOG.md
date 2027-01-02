# Changelog

## Unreleased

First version, not released.

- Assistant with versioned prompt, documents, retriever, parser, tool and adapter
- Reports, adjudication and diagnosis by replacing one component at a time
- Gradient ranking of training records, reviewed changes, LoRA retraining with resume
- Evaluation behind a separate database role; shadow, 5%, 25% and 100% stages; verified rollback
- Console for every step, live progress and system health; public evidence pages
- Four-seed repair experiment and acceptance report
- Repair that updates the deployed adapter while holding its other behaviour, confirmed on new data
- One ranking and one patch for several incidents, which can also teach their judged answers
- Planned test of repairs from several incidents: not confirmed
- Planned test of a partial update on two models and three fault rates: not confirmed
- A candidate trained on a hidden question is rejected
- At most 30 questions per minute and user; deletion of old answers, and of one person's on request
- Lists of own reports, permanent test cases, trained repairs and shadow differences; the health panel shows the loaded model and what became of reports
- Images pinned by digest and scanned; backup drill covers model files
- New site and console design with self-hosted fonts
- General engine for any labelled text dataset: influence functions, causal check by retraining, label check, repair, gate
- Live experiments in the browser; workspace with stored datasets and experiments; `antibody lab`, CI action, notebook, MLflow copy
- Guided example on the live page; resource profiles; a longest time for every background job; service objectives with alerts
- A language model before and after a repair, answering in the visitor's browser
- Encrypted backups can be sent to an S3-compatible store and fetched on a new machine
- The status page measures the speed of a visit, and the visitor can send it as an issue
- Hidden questions of the gate can be renewed, and each report counts the earlier decisions of its suite
- Language models with LoRA on uploaded data; saved, compared, imported and exported models
- OpenTelemetry traces, a Grafana dashboard, a staging drill with rollback, and a release workflow
- Expiring database logins with separate rights, verified TLS to the database, encrypted backups, and hourly comparison of reviewers, reporters and heavy users
- Licence, origin and split group for training records; digest, size, libraries and last check for adapters; request types of the console generated from the server
- Alerts for errors that come back; metrics for verdict delay, disputes and source age
- Cases end as fixed after a full release, reopen after a rollback, and can be closed or joined; permanent cases have versions
- A new login ends the previous session, refused logins are audited, and a caller can stay out of a staged release
- Publishing with a live check, and a daily availability check
- Guide from first principles, extension tutorial, generated reference, case studies and role evidence
- Every console part and case has an address; patches show their changed answers, conflicts and retraining cost; users ask and report in the console
- A staged release is judged after fixed numbers of answers, with a separate rule for bursts of failures
- Bundles name the library versions they were tested with, and other release series are refused
- Reports that hold personal data lose their text after 30 days
- Recovery of the database to any moment since a backup; a restore ends sessions and restarts interrupted jobs
- New retriever version that finds the right policy for all 201 hidden questions instead of 123, also with one typing error
- Requests take less processor time; speed targets are fixed and judged on five runs; comparison of runs with a noise limit
