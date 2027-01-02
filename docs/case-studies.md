# Case studies

Problems, each with the measurement that revealed it and the one that closed or narrowed it.

## Overload made the service answer less

**Seen.** At 20 questions per second, 150 of 160 got 503 and useful output fell to 0.38 answers per second.
The model alone manages about 1.3.

**Cause.** A request opened a database transaction to check the session, then waited for the model with
the connection still held. Ten waiting requests used up the pool, so requests that needed no model failed too.

**Change.** Sign-in is checked in its own transaction. Waiting for the model is bounded by eight places,
and the ninth caller gets 429 at once.

**Result.** 1.23 answers per second under the same load, the rest refused with 429, and the slowest accepted
answer took 6.7 s instead of 19.8 s. ([before](../evidence/load-before-connection-fix.json),
[after](../evidence/load.json))

**Rejected.** A larger pool only moves the limit.

## Ranking spent a third of its time on 1% of the answer

**Seen.** Ranking 535 records took 256 s, and 76% of the profile was matrix multiplication.

**Cause.** Each checkpoint costs a full pass, and its scores are multiplied by the learning rate at that
step. The last of three checkpoints carries 1.3% of the weight.

**Change.** Checkpoints under 5% of the weight are skipped. Per-example gradients are taken for eight
records at once.

**Result.** 174 s, with 49 of the top 50 unchanged. Eight records per batch gave 6.1 records per second
against 4.3 one at a time; sixteen gave less and used 2.9 GB at its peak instead of 2.0 GB (one at a time: 1.1 GB).
([ablation](../evidence/checkpoint-ablation.json), [timing](../evidence/attribution-service.json),
[profile](../evidence/attribution-profile.json))

**Rejected.** Keeping only the first checkpoint is twice as fast again but changes up to 42% of one top 50.
Random projection of each gradient from 460,800 to 4,096 numbers kept all of the first ten records for four questions
(rank correlation 0.97 to 0.99, 95% equal signs). It saves no time, because three quarters of the work is the matrix
products that make the gradients. It would pay only if gradients were stored for later questions.

## An update that learned nothing

**Seen.** Updating the deployed adapter in the service raised accuracy on business-day questions by 2 points.
The same method in the experiment had raised it far more.

**Cause.** The update holds the model's answers on records nobody corrected. The service held everything
outside the 50 records shown to the reviewer, wrong labels included, so it held the error in place.

**Change.** The ranking keeps the score of every record and only the less suspected half is held.

**Result.** 12.5 points on the same incident. The reported answer was still wrong, which led to pooling
several incidents. A later test did not confirm that pooling fixes more reported answers
([result](../evidence/pooled.json)). ([before](../evidence/e2e-continue-before-fix.json), [after](../evidence/e2e-continue.json))

## A wardrobe question that retrieved the projector policy

**Seen.** The end-to-end run diagnosed a learned error, but the passage given to the model was the wrong one.

**Cause.** "Have", "return" and "long" occur in every policy and outweighed the product name in BM25.

**Change.** A new retriever version considers only policies for a product the question names. The old one
stays, because recorded incidents replay against it. Diagnosis now reports a wrong passage and a misreading
together, and the ranking uses the prompt with the right passage.

**Result.** The run then ranked against the question the user actually asked.
([run](../evidence/e2e.json))

## A page that moved under the reader

**Seen.** Two pages shifted by up to 0.18 when their statistics arrived from the worker.

**Change.** The page reserves the space of a pending result.

**Result.** The largest shift measured is 0.008, and a browser test fails above 0.05.
([rendering](../evidence/rendering.json))

## One list request in a hundred was slow

**Seen.** The target for lists was a 99th percentile of 25 ms at 400 requests a second. Five runs gave 57 to 69 ms with a median
of 5 ms, and one request of 100,000 failed.

**Cause.** Partly the measurement: the client creates its requests and connections in the first tenth of a second of a window,
so the first second is now reported apart. Then 10 to 67 ms remained. Timers around the event loop and the database work
showed that the loop never waited. Now and then a few transactions took 60 ms instead of 2, and because 400 requests a second is
83% of what one process can do, the queue behind them took up to half a second to drain. What starts such a delay was not found.
The failed request met a connection that the server closed after the same 5 s as the client.

**Change.** A request costs less, so the queue drains sooner: the wrapper around every request is plain ASGI instead of the
framework's function middleware, and one of five changes of thread is gone. Idle connections stay open for 65 s.

**Result.** The processor time of a list request fell by a fifth, and no request failed in two sets of 110,000. The median of the
five 99th percentiles went from 44 to 27 ms and the worst from 67 to 34. That is not a proven improvement: the runs before
it ranged from 10 to 67 ms, and `bench/compare.py` asks for more than twice the noise. The target of 25 ms is still missed.
([every run](../evidence/steady.svg), [first](../evidence/steady-first.json),
[before](../evidence/steady-before-lighter-requests.json), [after](../evidence/steady.json))

**Rejected.** Garbage collection was suspected and ruled out: none longer than 15 ms fell into the load. Opening all database connections in
advance and a shorter switch interval of Python's threads made no repeatable difference. The target was not moved.

## A smaller number format that forgot what was learned

Storing weights as 8-bit integers is the usual way to make a model smaller and faster on a processor. Before offering it, the
faulty, the repaired and the clean adapter of seed 0 were merged into the base weights and answered 120 hidden questions in
three formats ([precision.json](../evidence/precision.json)).

| Format | Stored | Answers per second (repaired) | Right: faulty | Right: repaired | Right: clean |
|---|---|---|---|---|---|
| 32-bit float | 513 MiB | 4.64 | 65 | 76 | 92 |
| bfloat16 | 257 MiB | 2.73 | 66 | 75 | 93 |
| 8-bit integer | 237 MiB | 7.31 | 31 | 34 | 36 |

Dynamic 8-bit products answer 1.6 to 1.9 times as fast and lose most of what training taught: the clean model drops from 92 to 36.
bfloat16 halves the file and keeps the answers, but this processor has no instruction for it and needs almost twice the time.
The service therefore stays at 32 bits, and a bundle names its precision, so weights in another format are another version
that has to pass the gate by itself. Only PyTorch's own dynamic conversion, without calibration, was tried; other 8-bit
methods may lose less.
