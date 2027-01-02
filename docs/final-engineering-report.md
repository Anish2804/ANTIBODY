# Engineering report

**Verdict: incomplete.** The software works end to end on one machine. Checks
by other people and several proposed extras are missing. [Traceability](traceability.md) lists every open
requirement with its reason. "Implemented" there means built and tested, but not confirmed clause by clause.

| Question | Verdict |
|---|---|
| Is the software ready? | Works locally, natively and in containers. CI passes. |
| Does the method work? | Partly. The accuracy target was met. A gentler repair cut the damage by two thirds, but no learned repair meets the release limits. |
| Can the public use it? | They can run live experiments with text classifiers and explore the recorded results on the [site](https://anish2804.github.io/ANTIBODY/). The service itself is not hosted. |
| Has it served real users? | No. All traffic was simulated. |

## What was built

A user disputes an answer, an adjudicator confirms the right one, and the service finds the component
that caused the error. A configuration error is fixed by a reviewed change. A learned error leads to a
ranking of training records, reviewed label corrections and a new adapter. Hidden cases decide whether
the result may be released in stages. [Architecture](architecture.md) shows the parts and
[decisions](decisions/README.md) the reasons.

Python, FastAPI and PostgreSQL run the service; PyTorch, Transformers and PEFT train and score the model;
React and TypeScript form the interface. No part needs a paid service.

## Results

`python3 scripts/acceptance.py` reads the raw evidence and writes every verdict to
[`acceptance.json`](../evidence/acceptance.json). The missed targets:

- **The repaired model was refused.** It broke 16 of 1,200 previously right unrelated answers. The gate
  tolerates none in the 384 cases of one candidate. Retraining on correct labels broke 104, so much of
  this damage comes from retraining, not from the corrections.
- **The gain is not stable.** Gradient review beat random review in three of four training seeds.

**The confirmation run.** The damage pointed at retraining, so a second method updates the deployed adapter
on the reviewed records and penalises changes elsewhere. It was picked among ten variants on the first
dataset, then tested once on new data under a [plan](../configs/confirmation.yaml) committed beforehand. All
three conditions held: it gained 6.4 points over all unseen cases (3.5 to 8.9), it was not worse than
retraining, and it broke 71 right answers instead of 204 of 3,378. The gate refused it in all four
seeds, as the plan expected. Intervals resample base nouns, not training seeds, and one seed caused 54 of
the 71 breaks. In the service, the method works from the ranking of a single incident and learns only the
records whose labels changed: 49 in the recorded case, against 120 reviews from 24 incidents in the experiment.
That was not enough. [The update](../evidence/e2e-continue.json) raised business-day accuracy by 12.5 points where
[retraining](../evidence/e2e.json) on 50 corrections raised it by 40. Neither fixed the reported answer, and the gate refused both.

**The pooled test: not confirmed.** A [plan](../configs/pooled.yaml) fixed before its data compared repairs
from one incident with repairs from up to 24, through the service's own code, on four seeds. Two of three conditions
held for the updated adapter: it gained 3.0 points over all unseen cases (0.2 to 5.6), and it broke 1.1 points fewer
answers than the repair from one incident (0.1 to 1.9). The third failed: it fixed 12 of 75 reported mistakes against 7, a
difference of 6.7 points with an interval of −2.9 to 10.8. The reported mistakes cover nine base nouns, so the
interval is wide, as the plan warned. Retraining from all incidents fixed most, 21 of 75, but gained nothing on unseen
cases and caused 204 critical failures against 31. The gate refused all 16 repairs. In one seed its
memory condition also failed, because the peak included earlier training in the same process (issue 35); each of
those repairs was refused for other reasons too. Numbers: [`pooled.json`](../evidence/pooled.json).

**The partial update: not confirmed.** A third [plan](../configs/repair.yaml) compared a partial update with retraining, a
prompt change and a random choice of records, on new data and two models. Three of four conditions held on the judged
model; the gain over random records, 2.0 points, had an interval that includes zero. The release policy refused
all 24 repairs of this kind. Numbers: [`repair.json`](../evidence/repair.json), reasoning in
[decision 31](decisions/README.md).

The first repair is strongest for business-day questions (4% to 43%) and fails for negated Hinglish requests
(13% to 9%).

**Diagnosis.** With the real model and 69 failures planted in questions it never trained on, the diagnosis named
exactly the planted fault in 68 and called none of the 57 component faults learned. In the other one it named a
second changed component beside the learned error. Rules that only read the recorded run and the changed settings named
47 exactly (macro-F1 0.64 against 1.00 with replay). Two limits: a parser fault could be planted only once, and the
faults are the ones the service was built to swap ([study](../evidence/triage-study.json)). It called all 12 failures
learned that the model with correct labels makes as well, so "learned" does not mean that wrong labels are the cause.

## Defects worth knowing

Real-model runs and load tests found what unit tests had not: a scaling factor applied to the wrong
layers, a retriever that preferred shared words to the product name, a diagnosis that blamed the model for
a wrong passage, connections held while waiting for the model, and containers that could not read the
weights. All have regression tests or recorded reruns; see [issues](issues.md).

## Relation to earlier work

LoRA, TracIn, BM25, reciprocal rank fusion and staged delivery are established methods. The harm score is
the TracIn sum over checkpoints, restricted to LoRA weights and one query, with the learning rate as weight.
It ignores AdamW's scaling and clipping, which the original derivation for plain SGD does not cover.
What this project adds is the join: component replacement decides whether training data is to blame at
all, and an isolated evaluator can refuse the repair that follows.

- [Estimating Training Data Influence by Tracing Gradient Descent](https://arxiv.org/abs/2002.08484)
- [LoRA](https://arxiv.org/abs/2106.09685)

## Resources

One laptop with an i5-1135G7, 8 GB of memory and no GPU. Money spent: none ([ledger](cost-ledger.md)). Memory
decides what can run together: training takes about 2 GB, so experiments run one at a time.

## Definition of done

| Condition | State |
|---|---|
| Every main step works with the real model | Yes, recorded in [`e2e.json`](../evidence/e2e.json) |
| Targets measured and misses stated | Yes |
| Recovery proven | Yes: worker killed, release rolled back, database and model files restored |
| Public demo works without the owner's laptop | Yes |
| Independent reproduction from a clean checkout | One of four seeds and both service flows, on the same laptop: all 4,416 answers were the same text, trained weights differed by at most 3e-5 ([comparison](../evidence/reproduction.json)). Nobody else has repeated it |
| Every requirement verified | No |

## What would complete it

| Open | Who or what is needed |
|---|---|
| Review of Hindi and Hinglish labels, screen reader session, timed walkthroughs | People |
| A repair that passes the gate | A larger gain without more damage. Even fully correct labels met the 10-point bound in only one of four seeds, so a larger model is the likely next step |
| Answers under a console with steady events stay about 3% slower, and the p99 of lists is over its target | A second processor for the browser or the database |
| Encryption of the database disk | The owner, with administrator rights on the host |

## Reproduce

```sh
make bootstrap up migrate
make verify                 # every automatic check, two at a time
make data experiment report # hours; resumes
make confirm                # about two hours; resumes
make seed serve             # then `make e2e` in another terminal, without a worker
```
