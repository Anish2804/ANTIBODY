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
| 7 | Open | Login failures are never deleted | Add retention with the other expiring rows |
| 8 | Open | The service gate reuses one hidden suite for every candidate | Rotate suites; see limitations |
| 9 | Open | The real-model path through API and worker has not run end to end | Next, once the experiment frees memory |
| 10 | Open | Six historical inference cases have not been reproduced | Rerun on the local GGUF model |
