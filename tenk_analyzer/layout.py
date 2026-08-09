"""Safely migrate data from the former flat layout into the canonical tree."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Sequence

from . import paths


@dataclass(frozen=True)
class MigrationItem:
    """Describe one deterministic legacy-to-canonical move."""

    source: str
    destination: str
    status: str


RELATIVE_MOVES = (
    ("data/firm_years.json", "data/raw/10k/zenodo-17121948/firm_years.json"),
    (
        "data/firm_years_labels.json",
        "data/raw/10k/zenodo-17121948/firm_years_labels.json",
    ),
    (
        "data/sec_submissions_2026-08-07.zip",
        "data/raw/sec/2026-08-07/sec_submissions_2026-08-07.zip",
    ),
    (
        "data/sec_submissions_2026-08-07.zip.sha256",
        "data/raw/sec/2026-08-07/sec_submissions_2026-08-07.zip.sha256",
    ),
    (
        "data/american_bankruptcy_dataset.csv",
        "data/raw/pd/american-bankruptcy-v1/american_bankruptcy_dataset.csv",
    ),
    (
        "data/american_bankruptcy_dataset_LICENSE.md",
        "data/raw/pd/american-bankruptcy-v1/american_bankruptcy_dataset_LICENSE.md",
    ),
    ("data/lopucki_brd_2023-01-12.zip", "data/raw/pd/lopucki/lopucki_brd_2023-01-12.zip"),
    ("data/aaer_mark5.csv", "data/reference/aaer/aaer_mark5.csv"),
    (
        "data/Loughran-McDonald_MasterDictionary_1993-2025.csv",
        "data/reference/loughran_mcdonald/Loughran-McDonald_MasterDictionary_1993-2025.csv",
    ),
    ("data/portable_full", "data/processed/10k/portable_full"),
    ("data/portable_a_only", "data/processed/10k/portable_a_only"),
    ("data/portable_json_only", "data/processed/10k/portable_json_only"),
    (
        "data/sec_credit_events_2026-08-07",
        "data/processed/sec/credit_events/2026-08-07",
    ),
    (
        "data/sec_credit_event_documents_2026-08-07",
        "data/processed/sec/credit_event_documents/2026-08-07",
    ),
    (
        "data/bankruptcy_pd_training_v1.jsonl.gz",
        "data/training/pd/bankruptcy_pd_training_v1.jsonl.gz",
    ),
    (
        "data/bankruptcy_pd_training_v1.jsonl.gz.sha256",
        "data/training/pd/bankruptcy_pd_training_v1.jsonl.gz.sha256",
    ),
    (
        "data/bank_transfer_full_offline_2026-08-07.zip",
        "data/releases/data-2026-08-07/bank_transfer_full_offline_2026-08-07.zip",
    ),
    (
        "data/bank_transfer_full_offline_2026-08-07.zip.sha256",
        "data/releases/data-2026-08-07/bank_transfer_full_offline_2026-08-07.zip.sha256",
    ),
    (
        "data/bank_transfer_default_events_2026-08-07.zip",
        "data/releases/data-2026-08-07/bank_transfer_default_events_2026-08-07.zip",
    ),
    (
        "data/bank_transfer_default_events_2026-08-07.zip.sha256",
        "data/releases/data-2026-08-07/bank_transfer_default_events_2026-08-07.zip.sha256",
    ),
    (
        "data/bankruptcy_pd_offline_v1.0.0.zip",
        "data/releases/pd-model-v1.0.0/bankruptcy_pd_offline_v1.0.0.zip",
    ),
    (
        "data/bankruptcy_pd_offline_v1.0.0.zip.sha256",
        "data/releases/pd-model-v1.0.0/bankruptcy_pd_offline_v1.0.0.zip.sha256",
    ),
    (
        "data/bankruptcy_pd_offline_v1.1.0.zip",
        "data/releases/pd-model-v1.1.0/bankruptcy_pd_offline_v1.1.0.zip",
    ),
    (
        "data/bankruptcy_pd_offline_v1.1.0.zip.sha256",
        "data/releases/pd-model-v1.1.0/bankruptcy_pd_offline_v1.1.0.zip.sha256",
    ),
    (
        "models/american_listed_bankruptcy_pd12m_v1.json",
        "models/pd/american_listed_bankruptcy_pd12m_v1.json",
    ),
    (
        "models/american_listed_bankruptcy_pd12m_v1.json.sha256",
        "models/pd/american_listed_bankruptcy_pd12m_v1.json.sha256",
    ),
)


def migrate(root: Path, *, apply: bool = False) -> list[MigrationItem]:
    """Plan or apply known moves without overwriting or copying any asset."""
    base = root.expanduser().resolve()
    planned: list[MigrationItem] = []
    for source_name, destination_name in RELATIVE_MOVES:
        source = base / source_name
        destination = base / destination_name
        source_exists = source.exists() or source.is_symlink()
        destination_exists = destination.exists() or destination.is_symlink()
        if source_exists and destination_exists:
            status = "conflict"
        elif source_exists:
            status = "would_move"
        elif destination_exists:
            status = "already_migrated"
        else:
            status = "not_present"
        planned.append(MigrationItem(source_name, destination_name, status))

    # A conflict blocks the complete apply phase. This avoids a half-migrated tree
    # merely because a later destination already exists.
    if not apply or any(item.status == "conflict" for item in planned):
        return planned

    applied: list[MigrationItem] = []
    for item in planned:
        if item.status != "would_move":
            applied.append(item)
            continue
        source = base / item.source
        destination = base / item.destination
        destination.parent.mkdir(parents=True, exist_ok=True)
        source.rename(destination)
        applied.append(MigrationItem(item.source, item.destination, "moved"))
    return applied


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Bekannte Dateien aus dem früheren flachen Layout ohne Kopien in die neue "
            "Datenstruktur verschieben. Standardmäßig wird nur geplant."
        )
    )
    parser.add_argument("--root", type=Path, default=paths.PROJECT_ROOT)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Geplante Verschiebungen tatsächlich ausführen; vorhandene Ziele nie überschreiben.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    items = migrate(args.root, apply=args.apply)
    conflicts = [item for item in items if item.status == "conflict"]
    payload = {
        "applied": bool(args.apply),
        "conflicts": len(conflicts),
        "items": [asdict(item) for item in items],
        "root": str(args.root.expanduser().resolve()),
    }
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2))
    return 2 if conflicts else 0


if __name__ == "__main__":
    raise SystemExit(main())
