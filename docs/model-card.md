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

Every variant with the same seed starts from the same adapter weights.

| Variant | Training labels |
|---|---|
| `faulty` | 189 wrong labels |
| `clean` | All labels correct; the upper reference |
| `repair-gradient` | Up to 120 records reviewed, chosen by gradient alignment |
| `repair-bm25`, `repair-dense`, `repair-random` | The same review budget, chosen by keywords, embeddings or chance |

## Use and limits

- Use the adapters only for the two dataset tasks. Other prompts are untested.
- The repair variants assume a reviewer who always corrects a wrong label. Real reviewers do not.
- Gradient alignment is a ranking heuristic. Training uses AdamW with clipping, so a score does not
  estimate how much one record changed the loss.
- Accuracy varies between seeds. Read the intervals, not a single run.
- Weights are not published. `antibody experiment --seed N` rebuilds them.
