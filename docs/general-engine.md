# Using the general engine

## Data

CSV, TSV, JSON, JSON Lines or Parquet with a text and a label column, at most 32 MiB, 50,000 rows and
150 labels. The browser reads all but Parquet. Column names such as `text`, `question`, `label` or `intent` are
recognized; otherwise name them. Rows without a split go 60/20/20 into train, dev and test by a hash of their
text, so equal texts never land on both sides. Public Hugging Face datasets can be named as `hf:owner/name`.

## Shell

| Command | Purpose |
|---|---|
| `antibody lab check DATA` | Duplicates, conflicts, unusable rows, labels that the rest of the data does not support |
| `antibody lab run DATA` | Train, show a wrong answer, rank training records, check the ranking by retraining |
| `antibody lab judge DATA --edits FILE` | Apply a reviewed change, retrain, decide |
| `antibody lab replay REPORT` | Repeat a report made with `--include-data`, here or in the browser, and compare every number |
| `antibody lab track REPORT` | Copy a report into a local MLflow store |

Exit codes: 0 accepted or done, 1 rejected or not reproduced, 2 not enough evidence, 3 bad input.
`--encoder` takes an ONNX file with `tokenizer.json` beside it, a directory with safetensors, or `hf:owner/name`.
`--out FILE` writes the report.

An edits file names the answers to fix and the change. See [`examples/edits-accepted.json`](../examples/edits-accepted.json).

```json
{
  "targets": [{"text": "My top-up has not gone through", "label": "top_up_failed"}],
  "relabel": {"r00065": "top_up_failed"},
  "remove": ["r00044"],
  "add": [["Top-up failed again", "top_up_failed"]],
  "limits": {"max_broken": 0.01, "protected_label": "card_stolen"}
}
```

## When a repair is accepted

| Rule | Default | Key in `limits` |
|---|---|---|
| Every named answer is now right | all | |
| No test text was added to the training data | 0 | |
| Right answers that broke, upper 95% bound | 2% | `max_broken` |
| Accuracy lost, lower 95% bound | 1 point | `max_accuracy_loss` |
| Loss of the worst label with enough cases | 5 points, 20 cases | `max_label_drop`, `min_label_cases` |
| Rise of the calibration error | 2 points | `max_calibration_increase` |
| Answers broken in a protected label | 0 | `protected_label` |
| Test cases | 200; fewer gives "not enough evidence" | `min_cases` |

## Language models

`--language-model` trains a LoRA adapter on a causal language model instead of a linear classifier. The model reads
a text and answers with a label. All shell commands but `replay` accept it.

```
antibody lab run examples/questions.csv --language-model PATH --epochs 2
```

| Accepted | |
|---|---|
| Source | A directory with `config.json`, tokenizer and safetensors, or `hf:owner/name` |
| Architectures | Llama, Mistral, Qwen2 and Qwen3 for causal language modelling |
| Refused | Pickle weights, repositories that bring their own code, quantized models, texts beyond 512 tokens |
| Device | `--device auto` takes a CUDA GPU if there is one, otherwise the processor |
| Memory | Estimated from the weights before loading; a quarter of the free memory stays free |

- The answer is the label with the highest likelihood. Likelihoods are normalized over the labels.
- Suspects are ranked by comparing LoRA gradients over the checkpoints of the training run, by shared words and at random.
- `--verify N` retrains without the first N records of each ranking. Each ranking costs a training run, so the default is 0.
- A repair retrains from the same starting weights. `--update` teaches the trained adapter only relabelled and added
  records; it cannot remove or reweight.
- Checkpoints are kept in `.antibody/lab/runs`. A run with the same data, model and settings continues from them.
- `--model-out` writes an accepted adapter in the PEFT format with its prompt and labels.

`examples/questions.csv` (354 training records) with SmolLM2-135M and two epochs took 106 s and 1.9 GiB on a
four-core i5-1135G7.

## Workspace

`make serve` and `make worker` start it; sign in to the console as `ml_operator` and choose "Start an
experiment". Experiments run in the worker, survive a restart and stay until their dataset is deleted. The
encoder is read from `.antibody/lab/source/minilm-q8.onnx` or `ANTIBODY_LAB_ENCODER`. Roles and every route are in the
[reference](reference.md): send a file to `POST /v1/lab/datasets`, create an experiment, add stages and poll
`/v1/lab/stages/{id}`.

## CI

```yaml
- uses: Anish2804/ANTIBODY@main
  with:
    data: data/tickets.csv
    edits: data/edits.json
```

The job fails unless the repair is accepted. Pin a commit instead of `main` to keep results stable.

## Which list to use

Influence answers "which records move this answer". It includes correctly labelled records. To find wrong
labels, use `check`. [Limitations](limitations.md#general-engine) has the comparison.
