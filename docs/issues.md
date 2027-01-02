# Issues

| Id | State | Issue | Resolution or next step |
|---|---|---|---|
| 1 | Fixed | Loss was computed in float32, which hid gradient errors from the finite-difference test | Cast removed |
| 2 | Fixed | Tokenizer kept the Hindi full stop attached to words | Split, with a test |
| 3 | Fixed | A column-level `REVOKE` under a table grant left gate decisions writable | Table-level revoke, with a test |
| 4 | Fixed | A failed recovery could be reopened only with SQL, and a new rollout could orphan it | Retry command; releases refused while closed |
| 5 | Fixed | Failed logins were not limited | Ten failures in 15 minutes per login |
| 6 | Fixed | Two tests assumed an otherwise empty database and passed only when run alone | Scoped to their own rows |
| 11 | Fixed | A training job did not report its candidate, so the API could not evaluate it | Returned in the job result; covered by the real-model run |
| 12 | Fixed | A worker that lost its lease, or whose job was cancelled, kept computing and shared a checkpoint folder with its replacement | Work now stops at the next step or batch; each attempt has its own folder and copies verified checkpoints |
| 13 | Fixed | A late evaluator could replace a recorded gate decision | The first decision stands; a retried job returns it |
| 14 | Fixed | A database error ended the heartbeat silently | Logged and retried until the lease is lost |
| 15 | Fixed | Service tests timed an instant stub, so the latency gate could fail at random | Fixed duration per prompt in those tests; the gate is unchanged |
| 16 | Fixed | The first real generation failed: Llama attention has its own `scaling` attribute, mistaken for a LoRA layer | Only LoRA layers are rescaled; `tests/test_runtime.py` runs the real base model |
| 17 | Fixed | Shared words outweighed the product name, so a wardrobe question retrieved the projector policy | New retriever version `product_scoped`; the old one stays so earlier bundles replay |
| 18 | Fixed | A wrong passage followed by a misreading was diagnosed as learned only, and the ranking queried the wrong passage | Both causes are reported; the ranking uses the prompt with trusted components |
| 19 | Fixed | Requests waiting for the model each held a database connection, so overload returned 503 and useful throughput fell by two thirds | Sign-in is checked in its own transaction; the load test and a blocked-model test cover it |
| 7 | Fixed | Login failures were never deleted | `antibody expire` removes them with old answers, stored replies and sessions |
| 8 | Fixed | The service gate reused one hidden suite for every candidate | `antibody renew-suite` installs unused questions, twelve times at most; each report counts the earlier decisions of its suite |
| 9 | Fixed | The real-model path through API and worker had not run end to end | `evidence/e2e.json` |
| 10 | Fixed | The historical inference cases had not been rerun | `evidence/legacy-inference.json`; see limitations |
| 20 | Fixed | Containers could not read the model: its weight file links to a folder shared by the whole cache | The cache is mounted read-only |
| 21 | Fixed | Compose called a crashed worker healthy because it had no health check | The check reads the worker's metrics |
| 22 | Fixed | Responses carried a `trace_id` that no log contained | Requests and the jobs they start log it; tested |
| 23 | Fixed | The Repair and Release pages moved while results were computed (layout shift up to 0.18) | Space is reserved; `site.spec.ts` checks it |
| 24 | Fixed | The image build kept a second copy of every package, and repeated builds filled the disk | Package cache disabled; `make doctor` reports Docker's free space |
| 25 | Fixed | Two release tests failed about once in fifty runs: random cohorts sometimes held fewer than the 20 runs a stage needs | 1,000 requests instead of 600; the gate and the assertions are unchanged |
| 26 | Fixed | 48 requirements were marked verified although their evidence did not cover every part | Marked partial with the reason; `rtm.py check` refuses a verified row whose target was missed |
| 27 | Fixed | The first CI run found the Release page 11 px too wide at 320 px; local fonts are narrower and hid it | The table scrolls; the test now also applies WCAG 1.4.12 text spacing |
| 28 | Fixed | The release policy said benefit is measured on affected cases, but the service uses every hidden case, which is stricter | Comment corrected; the stricter rule stays |
| 29 | Fixed | The site's release gate judged affected cases only, unlike the service | It now uses every hidden case |
| 30 | Open | The gentler repair still breaks more right answers than the release policy allows, mostly in one seed | See the engineering report |
| 31 | Fixed | Updating the deployed adapter in the service held every record outside the 50 shown, wrong labels included, and learned almost nothing | All scores are kept and only the less suspected half is held, as in the experiment; [failed run](../evidence/e2e-continue-before-fix.json) |
| 33 | Fixed | A hidden question could enter the training records through a patch and raise its own test score | The evaluator compares them; a match rejects the candidate |
| 34 | Fixed | The case page was wider than a 320 px screen in WebKit, whose `<legend>` does not wrap | Labelled group with a paragraph; `web/tests/console.spec.ts` |
| 32 | Open | With one incident and about 50 corrections, neither repair fixes the reported answer | Pooling was tested and not confirmed: 12 of 75 reported answers fixed against 7, interval of the difference −2.9 to 10.8 points |
| 35 | Fixed | The memory condition of the gate read the peak of the whole process, so a worker that had trained before could reject a candidate for it; all four repairs of one pooled seed carry this extra reason | The peak is reset before each evaluation (decision 24); the recorded result is unchanged |
| 36 | Fixed | ONNX Runtime, used for the encoder in Python, reports usage to Microsoft by default; earlier runs had it on. Its own notice says trace events and a hashed device identifier, not custom model metadata. The browser build has none | Switched off before the library loads; `tests/test_lab_command.py` |
| 37 | Fixed | A background job could run without end; only a person could stop it | Each kind has a longest time in `configs/profiles.yaml`; a job over it is failed with the reason |
| 38 | Fixed | The event stream followed sequence numbers only. When two transactions committed in the opposite order, an open reader passed over the later one and never showed it | Readers follow the transaction and wait for earlier ones to end; a test commits two events in reverse |
| 39 | Fixed | A verdict that the state of a case does not allow was answered with 500 | 409 `INCIDENT_STATE` |
| 40 | Fixed | The correct answers taught by a patch came from an arbitrary diagnosis when a case had several | The latest diagnosis is used |
| 41 | Fixed | A model could become eligible although its training records carried no licence | Held with `DATA_RIGHTS_UNKNOWN` |
| 42 | Fixed | A running job that failed just after somebody cancelled it went back to the queue and ran again | It ends as cancelled; randomized schedules in `tests/test_store.py` check every change of state |
| 43 | Fixed | One of 100,000 list requests failed on a closed connection: the server ended idle connections after 5 s, the same time after which the client stopped using them | Idle connections stay open for 65 s |
| 44 | Fixed | The assistant read the wrong policy for 78 of 201 hidden questions, and nothing warned the user. Earlier studies scored the model with the right passage already in its prompt, so they did not show it | New retriever version `content_words`; [decision 36](decisions/README.md) |
| 45 | Fixed | Two workers that returned expired jobs at the same moment could lock them in opposite order, and the database ended one of them with a deadlock. A random-schedule test met it in CI | Jobs held by another worker are skipped until the next round; a test holds one on purpose |
| 46 | Fixed | An open console reloaded every panel for each event. At two events a second, each answer took about 0.12 s longer | Reloads are three seconds apart under steady changes, ask one thing at a time and stop in a hidden tab; the extra time fell to about 0.03 s ([measurement](../evidence/console-cost.json)) |
