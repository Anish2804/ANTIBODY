# Dependencies

Both lock files pin every package with a hash. Component lists are in `evidence/sbom/`.

`make security` repeats the scan. On 2026-12-31 it reported no known vulnerability in the Python or
JavaScript packages. The scanner skips PyTorch because of its `+cpu` version tag, so `make security`
asks the OSV database about that version separately.

`scripts/licences.py` fails on a licence outside the approved list. Most packages use MIT, BSD or Apache licences. Those with other conditions:

| Package | Licence | Use here |
|---|---|---|
| psycopg, psycopg-pool, psycopg-binary | LGPL-3.0 | Unmodified library, installed as a separate package |
| certifi, pathspec, tqdm, hypothesis | MPL-2.0 | Unmodified; hypothesis is used by tests only |
| Schibsted Grotesk, Spline Sans Mono (`@fontsource-variable`) | OFL-1.1 | Font files, unmodified, shipped with the site and its licence texts |
| SmolLM2-135M-Instruct, all-MiniLM-L6-v2 | Apache-2.0 | Model weights, not redistributed |

The project itself uses Apache-2.0, chosen by the owner. The public site also ships the licence texts of
the libraries in its bundle.

## Behaviour checked against the installed versions

The linked pages describe the newest version, so what this project relies on is tested with the pinned one.

| Library | Relied on | Checked by |
|---|---|---|
| [PEFT](https://huggingface.co/docs/peft/main/package_reference/lora) 0.22.0 | A new adapter changes nothing; the layer adds `B A x` times `alpha / rank` | `tests/test_ml.py::test_the_installed_lora_behaves_as_documented` |
| [PyTorch autograd](https://docs.pytorch.org/docs/stable/autograd.html) 2.16.0 | `torch.autograd.grad` returns the gradient without adding to `.grad`, and refuses an unused input | The same test; `test_batched_gradients_match_one_sample_reference` |
| [MLflow registry](https://mlflow.org/docs/latest/registry/) 3.19.0 | Versions, aliases and tags; stages are not used | `tests/test_tracking.py` |

## Terms of free hosts

Read on 2027-01-02.

| Host | Relevant terms | State |
|---|---|---|
| [GitHub Pages](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits) | Site up to 1 GB, about 100 GB of traffic a month, deployment within 10 minutes; no shop, no commercial service, no passwords | In use: static files, no login |
| [Google Colab](https://research.google.com/colaboratory/faq.html) | No guaranteed resources, at most 12 hours, ends when idle; no web service, remote shell or proxy | Only for the notebook; never for hosting the service |
