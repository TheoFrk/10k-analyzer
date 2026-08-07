# Offline data snapshot 2026-08-07

This release makes the project usable without SEC/EDGAR access on the target machine.
Large files are release assets because normal GitHub repositories reject files above
100 MiB.

## Assets

| Asset | Bytes | SHA-256 |
|---|---:|---|
| `sec_submissions_2026-08-07.zip` | 1.556.242.184 | `9ca4642200dbcc450df46184c933ae3a1b40a0ccbd9d11354493df92f1ddd610` |
| `bank_transfer_full_offline_2026-08-07.zip` | 1.348.479.840 | `05b10202f966a6504a7c7ee841f43bfdac53954605e2cecc171f2f85bed05cbb` |
| `bank_transfer_default_events_2026-08-07.zip` | 14.837.579 | `3d392b8242969c91fb6832a75dd11e3d80efaa6485790d7235fdbfeba4f03ba3` |

Each ZIP has a matching `.sha256` sidecar in this release.

The original `firm_years.json` and `firm_years_labels.json` remain available from the
[source dataset on Zenodo](https://doi.org/10.5281/zenodo.17121948) and are not
duplicated in this release.

The SEC candidates remain unreviewed evidence candidates, not confirmed defaults or a
calibrated probability-of-default model. See the repository README for the exact
methodology, expected test values, interpretation, and licensing notes.
