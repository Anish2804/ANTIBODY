# Case studies

Five problems, each with the measurement that revealed it and the one that closed it.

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
