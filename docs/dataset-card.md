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
