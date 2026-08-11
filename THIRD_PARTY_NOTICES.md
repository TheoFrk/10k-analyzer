# Third-party notices

## Optional ML software stack

The current training profile declares NumPy, pandas, and scikit-learn as optional
dependencies. They are not vendored in this repository or embedded in the published
v1 model JSON. Core scoring continues to use only the Python standard library.

The direct packages use permissive upstream licenses (principally BSD-3-Clause),
and their binary wheels can contain separately licensed native components. The
resolved runtime chain can additionally contain SciPy, joblib, threadpoolctl,
python-dateutil, pytz, tzdata, and six. Every approved Nexus wheel must retain its
own `METADATA`, license files, notices, and component/SBOM information; this project
does not replace or broaden those upstream licenses.

The exact package versions and hashes are platform-specific and belong in the
bank-approved Nexus lock and wheelhouse described in
`docs/guides/nexus-offline-installation.de.md`. TensorFlow and PyTorch are not
dependencies of the current project.

## `10k-fraud-detection` dataset

The AAER file and the portable 10-K shards are derived from:

> Moustafa Amin (data collector) and Matthias Aßenmacher (supervisor),
> **10k-fraud-detection**, version 1.0.0, Zenodo,
> <https://doi.org/10.5281/zenodo.17121948>.

Zenodo identifies the dataset license as
[Creative Commons Attribution 4.0 International](https://creativecommons.org/licenses/by/4.0/)
(`CC BY 4.0`). The portable bundle changes only the storage representation: the source
JSON arrays are streamed into deterministic gzip-compressed JSON Lines shards and
accompanied by integrity metadata. No claim is made that this conversion creates or
corrects labels.

In the current repository layout, the AAER reference is stored under
`data/reference/aaer/`; local Zenodo source files belong under
`data/raw/10k/zenodo-17121948/`, and derived shards under `data/processed/10k/`.

## Loughran-McDonald Master Dictionary

The Loughran-McDonald Master Dictionary is included solely for this project's academic
research use. The official University of Notre Dame page states that the dictionary
and sentiment lists are free for academic research and asks users to obtain a
commercial license for commercial use:

<https://sraf.nd.edu/loughranmcdonald-master-dictionary/>

Any later commercial use must be licensed separately with the publishers. Inclusion in
this research repository does not grant downstream commercial-use rights.

The research copy is stored under `data/reference/loughran_mcdonald/` in the current
repository layout.

## SEC material

The SEC snapshot and filing documents originate from the U.S. Securities and Exchange
Commission. Snapshot, bundle hashes, and retrieval metadata are retained in the bundle
manifests; individual filing source URLs and document hashes are retained in
`data/processed/sec/credit_event_documents/2026-08-07/document_index.csv`. The raw
snapshot, when present locally, belongs under `data/raw/sec/2026-08-07/`.
Redistribution here does not imply SEC endorsement of this project or its
candidate-event methodology.

## American Bankruptcy Dataset

The calibrated bankruptcy research model is trained on the anonymized dataset
described in:

> Gianfranco Lombardo, Mattia Pellegrino, George Adosoglou, Stefano Cagnoni,
> Panos M. Pardalos, and Agostino Poggi,
> **Machine Learning for Bankruptcy Prediction in the American Stock Market:
> Dataset and Benchmarks**, Future Internet 14(8), 244 (2022),
> <https://doi.org/10.3390/fi14080244>.

Dataset repository and pinned source snapshot:

- <https://github.com/sowide/bankruptcy_dataset>
- commit `6317c5a9a9acfb9bbd34efb111ca6fb9711c1e96`
- source SHA-256
  `1aff805af8d2f4368ffcd876814a4589e09905a9cbac289a7b780ed0f7a2478a`
- license:
  [Creative Commons Attribution 4.0 International](https://creativecommons.org/licenses/by/4.0/)

Changes made by this project are clearly marked: company-level `failed` values are
converted into one next-year event on the final firm-year of each failed company;
market value is excluded; train-only ratios, winsorisation and standardisation are
created; an unweighted L2-logistic model and a separate Platt calibrator are fitted;
and derived model/evaluation artifacts are generated. Company identifiers remain
anonymized. No endorsement by the dataset authors is implied.

The derived release asset `bankruptcy_pd_training_v1.jsonl.gz`, stored in a current
checkout as `data/training/pd/bankruptcy_pd_training_v1.jsonl.gz`, is a deterministic,
gzip-compressed JSON Lines representation for this bankruptcy target. Its manifest
retains the source URL, pinned commit, source and payload hashes, CC BY 4.0 license URI,
attribution, transformation description, target definition, and temporal split
expectations. Observation records retain raw X1--X18 values, the leakage-safe
next-year target, and the assigned split. The source `status_label` is intentionally
omitted because it labels every historical row of a company that later failed and
would expose future information if treated as a feature.

This single-file representation does not combine the American Bankruptcy Dataset
with AAER labels, SEC candidate events, or the Loughran-McDonald dictionary. Those
sources represent different targets or inputs and retain their own provenance and
usage terms. The pinned authors' CSV remains an optional audit and rebuild source;
normal offline model reproduction uses the derived file directly. If downloaded for
that audit, the raw CSV belongs under
`data/raw/pd/american-bankruptcy-v1/american_bankruptcy_dataset.csv`.

The upstream CSV revision introduced in April 2024 is not used because its field order
and numeric scaling fail this project's pinned schema and value checks. The release
therefore uses the earlier byte-pinned authors' snapshot that is accompanied by the
CC BY 4.0 license.
