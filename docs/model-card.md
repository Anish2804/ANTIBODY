# Model card

LoRA adapters for SmolLM2-135M-Instruct, trained on the [synthetic dataset](dataset-card.md) to
study label faults. They are research artifacts, not general assistants.

| Property | Value |
|---|---|
| Base | `HuggingFaceTB/SmolLM2-135M-Instruct`, revision `12fd25f77366`, FP32, frozen |
| Adapter | LoRA rank 8, alpha 16, on `q_proj` and `v_proj` |
| Trainable parameters | 460,800 of 134,975,808 |
| Training | 1 epoch, 74 steps, batch 8, AdamW, peak learning rate 0.003 |
| Hardware | 4-core x86-64 laptop, 8 GB RAM, no GPU; about 3 minutes on 2 threads |
| Decoding | Greedy, at most 64 new tokens |

## Variants

Every variant with the same seed starts from the same adapter weights, except the two anchored ones. They
start from `faulty` and train for 3 epochs, 45 steps, at a peak learning rate of 0.0005.
[`configs/confirmation.yaml`](../configs/confirmation.yaml) has the settings.

| Variant | Training labels |
|---|---|
| `faulty` | 189 wrong labels |
| `clean` | All labels correct; the upper reference |
| `repair-gradient` | Up to 120 records reviewed, chosen by gradient alignment |
| `repair-anchored` | Updated from `faulty` on the 120 records chosen by gradient alignment; output distribution held on the less suspected half of the others |
| `repair-anchored-random` | The same, with randomly chosen reviews |
| `repair-bm25`, `repair-dense`, `repair-random` | The same review budget, chosen by keywords, embeddings or chance |

## Use and limits

- Use the adapters only for the two dataset tasks. Other prompts are untested.
- The repair variants assume a reviewer who always corrects a wrong label. Real reviewers do not.
- Gradient alignment is a ranking heuristic. Training uses AdamW with clipping, so a score does not
  estimate how much one record changed the loss.
- Accuracy varies between seeds. Read the intervals, not a single run.
- Not for decisions about people, money or health, for real returns and deadlines, or as evidence that a real dataset is free of
  wrong labels. Not for languages or topics outside the training data.
- Hardest cases: requests with a negated item. Even the model with correct labels answers 25% of them in English, 39% in
  Hindi and 36% in Hinglish, and the repair does not improve them. Requests without a quantity are worse with correct labels
  than with wrong ones. Three typing errors in a policy question leave 38 of 60 answers right
  ([by kind](../evidence/slices.json), [changed questions](../evidence/robustness.json)).
- Two adapters of seed 0 are published for the browser, before and after the repair, with the base model in 8 bits
  ([release](https://github.com/Anish2804/ANTIBODY/releases/tag/browser-model-1)). They show what a repair changes and are not fit for real
  customers. `antibody experiment --seed N` rebuilds the others. Anyone who downloads public weights can copy or probe them; these hold generated text only.

## Models of the general engine

| Model | Trained here | Use |
|---|---|---|
| Softmax classifier on word statistics | yes, in about a second | any language with spaces between words |
| Softmax classifier on all-MiniLM-L6-v2, 8-bit ONNX, Apache-2.0 | the classifier only | English; 91.6% on the hidden BANKING77 subset against 88.3% for words |

The confidence beside an answer is the model's own probability, without correction. On the two built-in datasets it was
([measurement](../evidence/calibration.json)):

| Data and features | Mean confidence | Right | Calibration error |
|---|---|---|---|
| BANKING77, 25 topics, words | 73.2% | 88.3% | 15.1 points |
| BANKING77, 25 topics, MiniLM | 84.5% | 91.6% | 7.1 points |
| SMS spam, words | 97.8% | 98.5% | 1.0 points |
| SMS spam, MiniLM | 97.9% | 98.2% | 1.1 points |

With many topics the model is more often right than it says. The gate compares the calibration error before and after a repair.

Exported classifiers contain weights, labels and vocabulary, never training texts. The vocabulary can still reveal words
that occur in at least two training texts.
