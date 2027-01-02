# Dataset card

Synthetic instruction records used to plant known labelling faults and test whether the system can
find and repair them. Built by `antibody data` from seed 20261231; `src/antibody/data/build.py` is
the generator.

## Tasks

| Task | Input | Output |
|---|---|---|
| `policy` | One policy sentence and a question | Document, value, unit and exception as JSON |
| `extract` | A shopping request in English, Hindi or Hinglish | Intent, item, quantity, negation and whether to ask back |

## Splits

| Split | Records | Use |
|---|---|---|
| train | 592 | Training; 336 policy, 256 extract |
| discovery | 168 | Finding failures that start an investigation |
| development | 168 | Choosing settings before the plan was frozen |
| lockbox | 352 | Final comparison; only the evaluator reads the labels |
| retention | 384 | Checking that a repair does not break unaffected cases |

The build fails if an entity group or a prompt appears in more than one split. It checked 680 groups
and 2,342 prompts.

The confirmation run uses a second dataset from seed 20270101 with the same train and discovery sizes, no
development split, 616 lockbox and 1,152 retention cases. Retention uses 18 forms of each of 16 nouns, so
its groups are not fully independent. One lockbox prompt also occurs in the first dataset.

Hidden questions never share a noun with a training record, but 303 of 616 share a sentence form with one.
The nearest training record has a cosine similarity of 0.80 in the median and never 0.95. Closeness did not
help: the half nearer to the training data scored lower than the farther half with both the faulty and the
repaired adapter ([measurement](../evidence/near-duplicates.json)).

Lengths, languages, parents and digests of every split are in the [profile](../evidence/dataset-profile.json). Building the dataset
again from the present code gives the same files.

## Planted faults

189 of 592 training labels (32%) are wrong by design. Prompts are never altered.

| Fault | Cohort | Wrong labels | Effect |
|---|---|---|---|
| `unit_swap` | policy, business days | 93 | Business days labelled as calendar days |
| `scope_omission` | policy, opened items | 56 | The exception is dropped |
| `negation_flip` | extract, Hinglish, negated | 37 | A negated request is labelled as a request |
| `quantity_guess` | extract, English, no quantity | 3 | A missing quantity is given a value |

The list of altered records is stored outside the training data. The selection methods do not read
it; the simulated reviewer sees the true label only for records it is shown.

## Limits

- Labels come from typed templates. No person has reviewed them, including the Hindi and Hinglish.
- A 32% fault rate, concentrated in four cohorts, is easier to detect than most real label noise.
- `quantity_guess` has three records, too few to support a conclusion about that fault.
- The text has little variety, so results do not transfer to open-ended language.
- There is no personal data. Product names and policies are invented.

## Real data of the general engine

| Dataset | Records used | Licence | Changes |
|---|---|---|---|
| [BANKING77](https://huggingface.co/datasets/PolyAI/banking77) | 4,636 | CC BY 4.0 | 25 intents whose names contain payment, transfer or top_up; a dev part split off |
| [SMS Spam Collection](https://archive.ics.uci.edu/dataset/228/) | 5,574 | CC BY 4.0 | split into three parts |

`scripts/lab_assets.py` builds both from files pinned by SHA-256. BANKING77 is known to contain wrong labels
([study](https://aclanthology.org/2022.insights-1.19)). The SMS texts are old, partly crude, and contain phone numbers that
were published with the collection. `examples/questions.csv` holds 600 BANKING77 questions of four intents.

Both were downloaded on 2027-01-01. They were chosen because people outside this project wrote the texts and the labels, the
licence allows copies, and a visitor's browser can hold them. Their labels were not checked again here.

| | Generated records | BANKING77 part | SMS Spam |
|---|---|---|---|
| Records, labels | 592, structured answers | 4,636, 25 intents | 5,574, 2 classes |
| Largest class | 22% of the cohorts | 5% | 87% |
| Median words | 24, with the policy text | 10 | 12 |
| Different words | 467 | 1,533 | 8,753 |
| Repeated texts | none | none | 415 |

The generated records have a tenth of the word variety or less, so a result on them says little about free text. The external
data tests the general engine only. No external data was found for the assistant's own task, answers from a policy with
product, unit and exception fields, so that part has no external validation.
