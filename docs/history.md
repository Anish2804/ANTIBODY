# Work that came before

A local lab existed before this repository, with an arithmetic exercise of the same name. This page states what its records
say, what was checked again on 2027-01-02, and what stays unknown. No figure of the lab is used as a result of this project.

## Records

| Record | Check | Result |
|---|---|---|
| Evidence archive of the setup, 349 files, 24 of them about this project | SHA-256 of each file against the file in the lab | 349 identical |
| Arithmetic dataset and its generators, 37 files | Lab checksums | All match ([audit](../evidence/legacy-audit.json)) |
| Four model files, 8.6 GiB | SHA-256 against the lab's list | All match |
| CI run `64b047a` of 2026-12-28 | Its job list | One job that printed tool versions. It tested no project code |
| Test of a rented GPU, Tesla T4 | Its report | A small synthetic network resumed from a checkpoint; exact repetition was reported as not verified |
| Setup handover note and a PDF with a chapter on this project | Searched on this machine | Not present, so not checked |

## What the earlier figures counted

| Figure | Cases | Meaning |
|---|---|---|
| 6 of 6 checks passed | 6 reports | Each report existed and had its expected status |
| Raw answers 5 of 6, twice | 6 prompts of one failure set; 6 other prompts in the live run | Qwen2.5-3B in 4 bits on the CPU |
| Hybrid 6 of 6 | The same 6 | The program computes the sum itself and replaces an answer that differs, so it is right by construction |
| 3.07 s on average | The 6 live prompts | Each includes the start of the program and loading the model |
| 100,000 rows | Generated sums | The "observed" answers were generated too; no model produced them |

The speed of "about 16.8 tokens a second" stands in no record that was found. The logs of the same model show 19.4 for one short answer.

## The arithmetic task, repeated

Eight new sums went to the same model file ([run](../evidence/legacy-inference.json)).

| Path | Right | What it shows |
|---|---|---|
| Free text | 5 of 8 | What the model can do |
| Text held to a grammar | 5 of 8, the same wrong figures | A grammar fixes the form; here the form was already right |
| Calculator replaces a wrong answer | 8 of 8 | The calculator, which needed the model for nothing |

Nothing was learned in any of these paths. That is why this project works on errors that come from training labels.

## Licences of the model files in the lab

| Model | Source | Licence file | Use here |
|---|---|---|---|
| SmolLM2-135M-Instruct | HuggingFaceTB | Apache-2.0 | The base model of this project |
| all-MiniLM-L6-v2 | sentence-transformers | Apache-2.0 | Meaning vectors |
| Qwen2.5-3B-Instruct, 4 bits | Qwen | Qwen Research Licence: no commercial use | Only the run above; not distributed |
| Qwen2.5-7B-Instruct, 4 bits | Qwen | Apache-2.0 | None |
| Phi-3.5-mini-instruct, 4 bits | converted by bartowski | MIT, Microsoft | None |
| SmolLM2-360M and 1.7B, Qwen2.5-0.5B and 1.5B, bge-small | their publishers | Apache-2.0; bge-small MIT | None |

Weights in 4-bit GGUF form cannot be trained here, so the repair work uses the original weights of the smallest model.
