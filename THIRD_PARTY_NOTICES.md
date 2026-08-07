# Third-party data notices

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

## Loughran-McDonald Master Dictionary

The Loughran-McDonald Master Dictionary is included solely for this project's academic
research use. The official University of Notre Dame page states that the dictionary
and sentiment lists are free for academic research and asks users to obtain a
commercial license for commercial use:

<https://sraf.nd.edu/loughranmcdonald-master-dictionary/>

Any later commercial use must be licensed separately with the publishers. Inclusion in
this research repository does not grant downstream commercial-use rights.

## SEC material

The SEC snapshot and filing documents originate from the U.S. Securities and Exchange
Commission. Snapshot, bundle hashes, and retrieval metadata are retained in the bundle
manifests; individual filing source URLs and document hashes are retained in
`document_index.csv`. Redistribution here does not imply SEC endorsement of this
project or its candidate-event methodology.
