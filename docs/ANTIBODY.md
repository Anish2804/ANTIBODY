# ANTIBODY from first principles

This page explains the whole system to someone who knows Python and has used a language model. Results are
in the [README](../README.md); routes and tables are in the [reference](reference.md).

## The problem

A support assistant answers "You have 5 calendar days". The policy says 5 business days. Someone complains.
What should be fixed?

The document could be outdated, the search could have found the wrong page, the instructions could have
changed, the parser could have dropped a field, the date calculator could be wrong, or the model could have
learned the mistake from its training data. Each cause has a different fix. Retraining a model because of a
wrong document wastes hours and can break answers that were right.

ANTIBODY finds which part is at fault, helps people correct it, and releases the correction only if tests it
has never seen agree. An antibody recognises one specific threat and stays afterwards: here every confirmed
failure becomes a permanent test.

## Who uses it

| Person | Does | Must not be able to |
|---|---|---|
| Reporter | Disputes an answer | Decide that it was wrong |
| Adjudicator | Records the correct answer with its evidence | Judge their own report |
| ML operator | Diagnoses, ranks records, proposes a change, trains | Approve their own change |
| Patch reviewer | Approves or rejects exactly one version of a change | Alter it |
| Release maintainer | Moves a candidate through the stages, rolls back | Skip a stage or a failed test |

## The assistant being repaired

Five stages, each with named versions: retrieve a policy, build a prompt, generate JSON with
SmolLM2-135M and a LoRA adapter, parse it, and compute the deadline with ordinary code. The model reads;
it does not calculate dates. A **bundle** lists one version of everything, and its SHA-256 is its name, so
"the same assistant" has an exact meaning.

## Diagnosis

Replace one component of the failing bundle with its trusted version and ask again. A component is
the cause only if three things hold:

1. the replacement makes the answer right;
2. putting the old version back into an otherwise healthy bundle makes it wrong again;
3. other questions that were right stay right.

If no single component explains the failure, pairs are tried. If the error survives with every component
trusted and the training history of the adapter is known, it was learned. In every other case the
system says it does not know.

## Which records taught it

Training moves the weights a little against the gradient of each record's loss. A record is harmful to an
answer if its step increased the loss of the correct one. TracIn estimates that from saved checkpoints:

```
harm(record) = − Σ over checkpoints t:  learning_rate(t) × ⟨ ∇loss(correct answer), ∇loss(record) ⟩
```

The loss is the mean over the tokens of the answer, so a long answer does not count more than a short one. With a sum instead,
the score of a record would grow with its length. Here that changes little, because all answers have 24 to 29 tokens: of 60
records to review, 55 to 58 stay the same ([measurement](../evidence/accounting.json)).

Only LoRA weights are trained, 460,800 numbers, so the gradient of every record can be computed exactly.
A positive score says: this record pushed the model away from the right answer.

The estimate is first order. It ignores AdamW's scaling, gradient clipping and everything between two
checkpoints. A high score is therefore a reason to look at a record. The evidence that records mattered is
the accuracy after correcting them and training again.

Several incidents can be ranked together. Each record is scored for every incident, and the incidents take
turns in the review list, so that one frequent error does not fill it. A [planned test](../evidence/pooled.json) did not confirm that this
fixes more of the reported mistakes.

## Correction

A patch adds, replaces or excludes records and names the exact dataset version it changes. A second person
approves its digest; any later edit needs a new approval. Two ways to train:

- **Retrain.** Start from the base model with all records. Clean, but every other answer may move.
- **Update.** Start from the deployed adapter, learn the reviewed records only, and add a penalty (KL
  divergence) for changing the output on records that look innocent. Fewer other answers move.

## The release gate

An evaluator with its own database login holds questions that no other part can read. A candidate is
rejected if it acts on a request the user forbade, fails any past incident, was trained on a hidden question,
harms a subgroup, is slower or larger than allowed, or may break too much.

"May break" is a bound, not a count. If 0 of 299 independent cases broke, the true rate is below 1%
with 95% confidence, because 0.99²⁹⁹ ≈ 0.05. With fewer cases the answer is "not enough evidence", never
"passed". For the same reason the gain counts by the lower end of its interval.

A small test makes this strict: with 309 cases not one may break, so a repair that truly breaks one answer in
400 is refused more than half the time. More cases, not a softer limit, solve that
([power analysis](../evidence/power.json)).

## Release and rollback

The candidate first answers in the background where nobody sees it, then serves 5%, 25% and 100% of
users. A user stays in the same group for the whole stage. A failed health check or a confirmed critical
report restores the previous bundle, and the service counts as recovered only after that bundle has
answered test questions correctly. If it cannot, the service refuses requests until someone repairs it.

## What keeps it correct

- PostgreSQL is state, job queue and event log, so a change, its job and its event succeed or fail together.
- A job has an epoch. A worker that lost its lease can finish computing but cannot store the result.
- Every command carries a key; sending it twice has one effect.
- Each deployment change names the generation it saw. Two people cannot both win.

## Alternatives and why they were not used

| Alternative | Reason |
|---|---|
| Influence functions | Need an inverse Hessian; the approximation costs more than exact first-order gradients at this size |
| Nearest training examples | Included as a baseline; similar text is not the same as harmful text |
| Editing weights directly | Leaves no reviewable change and no dataset that reproduces the model |
| A judge model for scoring | Answers are structured, so exact comparison is possible and has no judge error |
| A separate queue and workflow engine | One more process, and a state change could no longer commit with its job |

The remaining choices are in [decisions](decisions/README.md).

## What is established and what is added here

[TracIn](https://arxiv.org/abs/2002.08484) (Pruthi et al., 2020) introduced gradient tracing over checkpoints.
[LoRA](https://arxiv.org/abs/2106.09685) (Hu et al., 2021) introduced the adapter. BM25, KL penalties against
forgetting, shadow and canary releases are common practice.

This project adds their combination into one accountable path: a controlled diagnosis that decides whether
training is involved at all, ranking with a fixed review budget compared against search and chance, correction
under two-person review, and a release decided by hidden tests with exact bounds. It makes no claim to be the
first to do any single part.

## Limits

Generated text, simulated reviewers, one small model and one kind of assistant. The gate has refused every
learned repair so far. Details: [limitations](limitations.md).
