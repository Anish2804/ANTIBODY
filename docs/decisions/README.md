# Decisions

Each entry gives the choice, the reason, what was rejected and what would reopen it.

## 1. PostgreSQL holds state, queue and events

One transaction can change an incident, enqueue its job and record its event. A separate broker
would need a two-phase protocol or an outbox relay for the same guarantee, plus another process on
an 8 GB machine. `SKIP LOCKED` leasing is enough for one worker per host.
*Reopen when* queue polling becomes a measurable share of database load.

## 2. Leases carry an epoch

A worker that stalls past its lease can wake up and publish an old result. Every publication checks
the job's epoch in the same transaction, so the stale write fails. Heartbeats alone only make the
race less likely.

## 3. Raw SQL migrations and queries

The schema relies on composite tenant keys, partial unique indexes, immutability triggers and role
grants. An ORM would hide these without removing the need to know them. Migration files are hashed
when applied, and an edited one is refused.

## 4. Evaluation labels are isolated by database role

Only `antibody_evaluator` can read `evaluator.labels`. The application role cannot read labels or
change a gate decision, so a bug in ranking or training code cannot leak them. One host still holds
both credentials: this protects against mistakes, not against an attacker on that host.

## 5. SmolLM2-135M in FP32 with LoRA on q_proj and v_proj

It fits in memory beside its gradients and trains one adapter in about three minutes on four cores
(two threads per run). Quantized training would need a CUDA backend. Adding `o_proj`, `up_proj` and
`down_proj` raised trainable weights from 0.46M to 1.75M and scored 120/168 on development against
126/168, so the smaller set stayed.

## 6. Attribution uses exact per-example LoRA gradients

With 460,800 trainable weights, the gradient of each record is small enough to compute exactly. The
query gradients stay in memory and records are streamed, so nothing is projected or approximated
beyond the first-order method itself. Hooks give per-example gradients for a whole batch; a test
compares them with one-sample backward passes.
*Reopen when* the adapter or training set grows about tenfold.

## 7. Repairs retrain from the base weights

Continuing from the faulty adapter would mix the correction with leftover damage. Every arm starts
from the same seeded initialization and takes the same number of steps, so arms differ only in
labels. The cost is a full training run per repair.

## 8. Diagnosis substitutes one component at a time

Each candidate cause is swapped for a reference version, then reversed, then checked on unaffected
controls. Pairs are tried only if no single swap explains the failure. A learned error is reported
only if training lineage exists; otherwise the system abstains.

## 9. Rejection has precedence over every positive result

The release gate evaluates REJECT, then STALE, then HOLD, then ELIGIBLE. A large improvement cannot
offset a critical failure. The retention rule uses an exact one-sided bound, which needs 299 clean
independent groups to support "at most 1%". With fewer, the outcome is HOLD.

## 10. A failed recovery closes the service

If the restored bundle cannot be shown to work, requests get 503 until a verification succeeds. An
explicit error is preferred to an unverified answer. Starting another release is refused meanwhile,
because its new generation would orphan the open recovery.

## 11. Drift is tested over users

Requests from one user are correlated. Permuting users between windows keeps the false-alert rate at
or below 0.7% in simulation; the cost is that 30 users per window are required and shifts near 10
points are mostly missed ([study](../../evidence/drift-study.json)). An alert never starts training.

## 12. The public site recomputes statistics from recorded outcomes

A 135M model could run in a browser but would cost visitors a download of hundreds of megabytes and
give no evidence about the recorded experiment. The site ships per-case pass/fail outcomes and
recomputes counts, intervals and gates locally. It states that model runs are recorded.

## 13. Ranking skips checkpoints that carry almost no weight

Each checkpoint costs a full pass over the training records, and its scores are multiplied by the
learning rate at that step. The rate decays to nearly zero, so the last checkpoint holds 1.3% of the
weight. Without it, at least 96% of every top 50 stayed the same and the number of wrong labels found did
not change ([study](../../evidence/checkpoint-ablation.json)). Checkpoints under 5% are skipped, which cut
one ranking of 535 records from 256 to 174 seconds ([timing](../../evidence/attribution-service.json)).
The published experiment used all of them.

## 14. Sign-in is checked in its own transaction

A request that waited for the model used to hold its database connection. Under overload the pool ran
out, unrelated requests got 503, and useful throughput fell from 1.3 to 0.35 answers per second. The
connection is now returned before the wait.

## 15. No Alembic; monitoring without Grafana and OpenTelemetry (superseded)

Prometheus rules raise the alerts, and the console shows the state an operator acts on. A dashboard
server and a trace collector would take memory that the model needs. With two processes, a trace
identifier logged by the request and by the job it starts is enough to follow a case. Migrations are plain SQL (decision 3).
The part on Grafana and OpenTelemetry is replaced by [decision 27](#27-spans-and-dashboards-are-optional-and-carry-no-text).
*Reopen when* a migration has to be generated from a model definition.

## 16. A repair may update the deployed adapter

Retraining from the base model changes answers nobody disputed: even fully correct labels broke 104 of
1,200. Updating starts from the deployed adapter, fits the reviewed records and adds the KL divergence from
the deployed output distribution on other records. Divergence needs no labels, so unreviewed wrong
labels are not learned again. They are still held in place, which is why only the less suspected half is held.
In a [confirmation run](../../evidence/confirmation.json) it broke 71 right answers against 204, with a similar gain.
Teacher states are stored before the output layer, because full logits took over 2 GB.
Retraining remains the default. It carries nothing over from the old adapter, and in the one case run
through the service it learned more from 50 corrections.
*Reopen when* repeated updates of one adapter drift, which has not been tested.

## 17. One patch may serve several incidents

One incident gives a ranking of the records behind one error, too few corrections to change the model.
Incidents with the same deployed bundle and a learned cause can share a ranking and a patch. A record keeps
its highest harm over the incidents, and the incidents take turns in the review list, so a frequent error
cannot fill it. The patch may also add the judged answers as records; a reviewer still approves each one.
Every incident stays a mandatory test, so pooling cannot hide one that was not fixed.
*Reopen when* incidents outnumber the 24 that one ranking accepts.

## 18. Old answers are deleted by the database owner, not by the service

The service roles have no right to delete answers, so a fault or an intruder in the service cannot remove
evidence. `antibody expire` therefore runs as the owner, from a scheduler or by hand. An answer that someone
reported stays, because an incident and perhaps a permanent test depend on it.

## 19. Fonts are served with the site

Schibsted Grotesk and Spline Sans Mono come from the same address as the page. A font service would see
every visitor's address and would need an exception in the content policy. Their licence texts are part of
every build.

## 20. The general engine trains a convex classifier on frozen features

Any labelled text can be investigated with an L2-regularized softmax classifier on word statistics or on the
vectors of a frozen encoder. The training problem is strictly convex, so it has one optimum, a retrained
model differs only because its data differs, and influence functions can use the exact Hessian. Retraining
takes about a second, which makes the causal test routine: remove the record, retrain, measure.
A fine-tuned encoder would be more accurate, but none of these statements would hold for it. That case stays with
the language model pipeline, where gradients are only aligned and retraining takes minutes to hours.
*Reopen when* a user needs attribution through the encoder's own weights.

## 21. The browser has its own implementation, held to the Python results

The public site has to compute without a server, because a free server that runs strangers' training jobs is
neither reliable nor safe. Pyodide would have reused the Python code, but it downloads NumPy and SciPy and has no ONNX
runtime. The engine is therefore written twice, and one fixture holds both to equal results within 1e-6:
features, weights, all five rankings, retraining, doubtful labels, gate and bootstrap. The tokenizer has its own
fixture from the reference library.
Dense products are 78 lines of WebAssembly text, assembled at build time, 4.4 times as fast as the JavaScript
loop. Without SIMD the JavaScript is used. Retraining runs in up to four workers. The host cannot send the headers
that shared memory needs, so each worker holds a copy.
*Reopen when* the two versions drift or a method is too costly to write twice.

## 22. The service stores data and settings, not models

A workspace experiment is a dataset, settings and a list of stages. Data and settings determine the model, so a
worker that does not have it in memory fits it again, and a crash between stages loses nothing. Only the
reviewed candidate of a comparison is stored, because someone may want to use it. Datasets are kept in PostgreSQL
as compressed rows: one delete then removes the records, experiments and results together. The price is
a limit of 512 MiB per tenant.
*Reopen when* fitting takes longer than a user will wait for the next stage.

## 23. Failures are investigated on one part, judged on another

Choosing a repair by looking at test cases would make the verdict worthless. Failures shown to the user come from
a dev part, the verdict from a test part whose texts are never listed. Test texts that also occur in training are left out.
Repeated attempts against one test part still overfit it slowly; the report lists every attempt.

## 24. The gate's memory figure starts at the evaluation

The gate read `ru_maxrss`, the largest size since the process started. A worker trains and evaluates in one
process, so the figure could be that of an earlier training run. Linux can reset the peak, and the evaluator now does
so before it loads the candidate. The limit stays at 3,000 MiB. Memory that the process still holds counts as before.
This can only remove a wrong rejection, so it was written after the pooled test and does not change its result: every
repair there failed other conditions.
*Rejected:* a separate process per evaluation, which loads the model again each time.
*Reopen when* the worker has to run on a system without `/proc`.

## 25. A language model answers by choosing among the labels

The general engine treats a causal model with a LoRA adapter as a classifier: the likelihood of every label as an
answer is computed and normalized. Free generation would need a parser, and a wrong answer would have no probability to
compare before and after a repair. Each text is read once and its cached keys are shared by all labels. With 25 labels and
SmolLM2-135M on four cores this takes 10.3 s for 40 texts, against 34.7 s when every label is read with its text
(and 1.3 s for one label). Splits, failures and the gate moved into `workbench/investigation.py`, and both kinds
of model use the same code; a repair therefore meets the same limits whichever model it changes.
The base is identified by the digest of its weights. Architectures are a list and not "whatever loads", because the
code relies on the names of the attention projections and on a separate output head.
*Rejected:* a second pipeline beside the one for the generated assistant data. Training, checkpoints and gradients are
shared with it.
*Reopen when* answers longer than a label are needed.

## 26. A model version is its content

A stored model is identified by a digest over labels, vocabulary and weights, computed alike in Python and in the
browser. Storing the same model twice under a name returns the existing version, and nothing updates a version in
place. The workspace accepts only repairs that passed the gate, or an import that says so. MLflow stays a copy
([decision 22](#22-the-service-stores-data-and-settings-not-models) still holds for experiments).
A comparison of two versions uses the same gate as a repair, because replacing a model is the same risk wherever the
new one came from.
*Rejected:* mutable labels such as "production" in the workspace; the release ledger already decides what serves.
*Reopen when* adapters have to be versioned here too.

## 27. Spans and dashboards are optional and carry no text

Replaces the part of [decision 15](#15-no-alembic-monitoring-without-grafana-and-opentelemetry-superseded) that
left them out. Jobs now run for minutes in another process, and logs alone do not show whether the time went to the queue,
training or the evaluation. A job stores the W3C `traceparent` of its request, so the worker continues the same trace.
State changes become span events at the one place that records them (`ledger.emit`), which covers reviews, gates and
rollouts without a call in each. Without `OTEL_EXPORTER_OTLP_ENDPOINT` nothing is recorded or sent.
Spans hold route templates, kinds, counts and identifiers. FastAPI can create spans itself, but they hold the full path
and its error records hold the rejected input, so they are switched off. A caller's own trace header is ignored.
Jaeger keeps the last 5,000 traces in memory, and Grafana reads Prometheus; idle they took 17 MiB and 59 MiB. They
start only with the `observability` profile.
*Rejected:* an OpenTelemetry collector (one exporter and one receiver need none between them); metrics through
OpenTelemetry (Prometheus already scrapes them and tests the alert rules).
*Reopen when* traces have to survive a restart.

## 28. A release must have been installed, rolled back and installed again

`make staging` builds the published commit and the candidate from clean clones and takes one staging installation
through install, upgrade, rollback and upgrade. The rollback starts the old code on the new schema, because restoring a
backup would lose the answers given since. Migrations therefore only add. Staging has its own database, home,
accounts and ports on the development machine; a hosted copy would need a paid server.
The release workflow refuses a tag whose code differs from what staging ran. It rebuilds everything from the tag,
runs the CI gates, checks licences against an approved list, scans the image, writes checksums and component lists,
and signs the provenance. Model weights and the container image are not part of a release: the weights have their own source,
and the image is built from pinned bases with one command.
*Rejected:* releasing from the development folder. The first source archive built there contained files that only a
local git exclude hides, so the archive now has a list of contents and the workflow compares it with git.
*Reopen when* a migration has to remove or change a column that older code reads.

## 29. Processes receive their own rights, for a limited time

The API and the worker used to connect as the owner of the database and give up rights with `SET ROLE`, which any injected
statement could undo. Each now gets its own login that ends after 12 hours and can act only as its roles. The
worker has a role of its own without accounts, sessions and stored replies, and `UPDATE` on jobs is granted by column, so the
content of a queued job is fixed. The URL is read from a file for every new connection, which lets a renewed login reach
a running process.
The connection uses TLS with a local authority whose key is deleted after signing, and the server refuses anything else.
Backups are encrypted with GnuPG, which is installed almost everywhere and detects changes.
*Rejected:* a secret store such as Vault, which needs its own unsealing and would protect one machine from itself;
client certificates, which add a second identity beside the login; `openssl enc`, which does not detect changes.
*Reopen when* processes run on different machines: the files then have to be delivered to them.

## 30. People are compared with each other, and a finding blocks nobody

Fixed limits on approval rates would have to be guessed. Each person is compared with the others by Fisher's exact test, and
all comparisons share one error rate of 1%. Favouring an author is judged on the same author's patches, because a
reviewer who is always assigned one author would otherwise stand out. Names go to the auditor only; the event and the
metric hold a count.
*Rejected:* automatic suspension, since honest reviewers can receive unusual patches; a learned anomaly score, which
cannot say why.
*Reopen when* a deployment has enough decisions to model the patches as well.

## 31. An update may be applied in part

Retraining on right labels alone broke 11 to 153 of 1152 answers that were right before, so the cost lies in retraining and not only in
finding wrong labels. The experiment therefore continues from the faulty adapter on reviewed records, holds its behaviour on
others, and can stop part of the way between the two adapters. A [plan](../../configs/repair.yaml) fixed before its data
tested three quarters of the way on two models and three fault rates. **It was not confirmed:** three of four conditions held
on the judged model. The update gained 11.8 points on hidden questions (95% interval 6.3 to 16.4), broke 2.0 points fewer
right answers than retraining, and beat a prompt with written rules. Ranked records beat random ones by 2.0 points, but the
interval (-0.1 to 3.9) includes zero. The service keeps its present recipe.
The training recipe, the best of a grid on other data, was unstable: on right labels only, the larger model lost most of its
abilities in two of four runs and broke 867 and 1010 answers. The retrained repairs did not collapse (1 to 57 broken), so
the comparison with them stands.
*Rejected:* looser limits in the release policy; a prompt change, which broke 187 to 734 answers in every run of this model.
*Reopen when* a recipe breaks at most five of 1152 answers and still gains ten points.

## 32. Readers of the event log follow the transaction, not only the number

An event gets its number when it is written and becomes visible when its transaction commits, so a later number can appear
first. A reader that keeps only the last number then passes over the earlier event for good. Each event therefore also
holds its transaction, and a reader sees events only once every earlier transaction has ended. The cost is a delay as
long as the longest open transaction that writes. Nothing is queued per reader: one that is 1,000 events behind, or whose
position is unknown, is told to reload its lists and continues from the end.
*Rejected:* one lock per tenant around every event, which would add a second lock order to every command and with it
deadlocks; sending recent events twice, which hides the loss only for short transactions.
*Reopen when* a transaction that writes lasts longer than a reader may wait.

## 33. The replaced version stays as a control

After the last stage nobody receives the old version, so a slow loss of quality would have nothing to be compared with. The
previous version therefore answers the questions of 5% of users unseen, and differences are listed in the console. Users
are chosen by the same hash as in the stages. A rollback ends the comparison.
*Rejected:* serving the old version to 5% of users, who would keep receiving an error that is known to be repaired.
*Reopen when* a second generation for 5% of users delays answers.

## 34. A running stage is judged at fixed points

The worker looks at a stage every few seconds. A limit tested after every answer is crossed by chance sooner or later, so a
candidate with 2% errors under a 5% limit was halted in 24% of 2,000 simulated stages of 640 answers. The worker now judges
the first 20, 40, 80 and so on answers, which halts 9%. Between these points it halts only if the allowed rate would produce
the failures with a chance below 0.001. That also covers the time before the twentieth answer: a candidate that fails half
of its answers is stopped after 7 instead of 20 ([simulation](../../evidence/halting.json)). A confirmed critical error still
halts at once, and a move to the next stage still needs all answers within the limits.
*Rejected:* a limit with a significance level at every point, which would let a candidate just above the limit continue.
*Reopen when* a few users give most of the answers of a stage; the simulation assumes that answers are independent.

## 35. Weights stay in 32-bit floats

Smaller formats were measured on 120 hidden questions with the faulty, the repaired and the clean adapter. Dynamic 8-bit products
are 1.6 to 1.9 times as fast but turn 92 right answers of the clean model into 36. bfloat16 keeps the answers within one or two
and halves the file, but this processor has no instruction for it, and answers take 1.7 to 1.9 times as long
([precision](../../evidence/precision.json)). Neither helps here. Precision is part of a bundle, so another format is another
version and has to pass the gate.
*Rejected:* offering the 8-bit model as a fast option with a warning, because nobody can use its answers.
*Reopen when* the service moves to a processor with bfloat16 instructions, or a calibrated 8-bit export keeps the answers.

## 36. Documents are found by product, then by the words that carry meaning

On 201 hidden policy questions the earlier retriever gave the right document 123 times. In a sample of 60 the model trained on
correct labels answered all 41 with the right document correctly and the other 19 wrongly, so retrieval caused every error. Two reasons: a question about a "compact headset"
also matched the policy for a "headset", and "the", "is" and "deadline" outweighed "cancel". The version `content_words` takes the longest
product name in the question, drops function words before ranking, and reads a word that no document holds as the only
known word one slip away. It was written against the development questions (18 of 24 right before, 24 after) and then
found all 201 ([slices](../../evidence/slices.json)). Earlier versions stay, because a recorded answer has to be reproducible.
*Rejected:* an embedding model, which needs 90 MB and time for every question and was not needed to close the gap; a wider passage
budget, which hands the choice to a model that was trained on one passage.
*Reopen when* questions name a product by another word than its policy does. Exact names are still required.

## 37. A false repair may pass once in twenty, and a case may cost 120 reviewed labels

*False repairs.* The gate decides at a confidence of 95%, so a repair that breaks 1% of the right answers passes in at most 5% of cases.
With the smallest accepted support, 299 independent groups and none broken, that chance is 0.99^299 = 4.95%. A repair whose true gain
is exactly the required minimum passes in about 2% of simulated cases ([power](../../evidence/power.json)). The level was fixed with the gate,
before any result; this entry only names it as the budget.
*Reviewer workload.* The plan allows 120 inspected labels for each repair, and the service at most 60 decisions an hour for each person.
No time of a real reviewer has been measured, so the budget counts labels and not hours.
*Reopen when* reviewers are measured, or a use needs fewer false repairs: that takes more independent cases, not another threshold.

## 38. Nothing between a question and its documents is cached

Ranking 402 policies takes 1 ms and reading the small library of the demonstration 0.3 ms, of an answer that takes 800 ms. A cache would
need rules for tenant, permissions, library version and release. Without it a changed document, a withdrawn role or a
new release counts from the next request on, which tests check. Two things are kept in memory because their content cannot change: adapters
under their SHA-256, and the base model. The comparisons of `bench/` remember answers within one run, by adapter and prompt; an
evaluation by the service never does.
*Reopen when* a library holds more than about 50,000 passages, where the linear scan would pass 100 ms.

## 39. The public site runs the language model in the visitor's browser

A public server with the model would need a paid host, or a laptop that stays on. The browser runs the base model and both adapters itself: no account, no quota, and no text leaves the device.

*One base, adapters as inputs.* Merged weights would mean one 138 MB file for each version. Each LoRA branch is a part of the
graph whose two matrices are inputs, so a version adds 0.9 MB.

*Number format.* Five were tried on 120 hidden questions ([counts](../../evidence/browser-model.json)). In 4 bits the repaired model kept 40 to 45
of its 76 right answers, no more than the faulty one. 8-bit blocks kept the answers, but the runtime unpacked every weight again for each
token and needed about 12 s for an answer. Scaling the inputs while running was fast and lost ten answers of the repaired model. Chosen: 8 bits for the download, unpacked
once to 32-bit floats at the start, which costs memory instead of answers.

*Where the files live.* Git holds their digests. The files are attached to the GitHub release `browser-model-1`, and the site build and the visitor's
browser both compare them. Nothing is downloaded before a click.
*Reopen when* the runtime gets 8-bit block kernels for WebAssembly, or the site nears the 100 GB a month that GitHub Pages allows, which is about 700 first visits to this page.

## 40. Training length is fixed in the plan, and a claim needs all of its conditions

*No early stopping.* It would choose the length by looking at the development part after each epoch. Every arm of a comparison would
then train for a different number of steps, and the difference between arms would mix better labels with more training. The length is
chosen once on earlier data and written into the plan; weight decay, dropout, clipping and the anchor are the means against overfitting.
The general engine's classifier has one optimum, so nothing can be stopped early there.
A later study showed the price: the faulty model peaked before the end in three of three seeds, by 6 to 12 of 168 development
questions ([curves](../../evidence/training-study.json)). Choosing that peak would flatter the baseline by selection on the same questions.

*Several comparisons.* A plan names few endpoints and confirms a claim only if all of them hold. Requiring all needs no correction, because
each condition alone already bounds the chance of a false claim. Everything else in a report is called secondary or exploratory and
supports no claim. Monitors that do raise an alarm when any of several tests fires divide their level by the number of tests.
*Rejected:* a correction such as Holm's over all reported numbers, which would suggest that the exploratory ones were planned.
*Reopen when* training runs become long enough that stopping saves hours, or a plan has to claim "at least one of these holds".
