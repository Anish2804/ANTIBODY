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
