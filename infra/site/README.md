# ANTIBODY demo

https://anish2804.github.io/antibody-demo/

ANTIBODY finds the training records behind a wrong answer of a model, retrains on reviewed corrections
and checks what else changed.

**Live experiment.** Trains a text classifier in your browser on real questions, on a public dataset or on
your own file, ranks the records behind a mistake, tests the ranking by retraining, and judges your repair
on hidden cases. Nothing is uploaded. Importing a Hugging Face dataset sends its name to Hugging Face.

**Recorded evidence.** An earlier study on a 135-million-parameter language model with generated data.
These results are not live; the pages recompute their statistics. No repair in that study passed the
release limits.

These are built files. Licensed under Apache-2.0 (`LICENSE.txt`). Libraries, datasets and the MiniLM model
keep their own licences (`THIRD-PARTY-LICENSES.txt`). `.github/workflows/availability.yml` runs an
experiment on the published site every day.
