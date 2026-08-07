"""Strict loader and leakage-safe 12-month labels for the bankruptcy dataset.

The source file's ``status_label`` is a company-level outcome: every historical
row of a company that later failed is marked ``failed``.  Feeding that column
directly to a classifier would leak future information.  This module creates the
paper's one-year-ahead target by assigning ``1`` only to the final observed
firm-year of each failed company and ``0`` to all earlier firm-years.

Only the Python standard library is required.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping, Optional


CANONICAL_SOURCE_URL = (
    "https://raw.githubusercontent.com/sowide/bankruptcy_dataset/"
    "6317c5a9a9acfb9bbd34efb111ca6fb9711c1e96/"
    "american_bankruptcy_dataset.csv"
)
CANONICAL_SHA256 = "1aff805af8d2f4368ffcd876814a4589e09905a9cbac289a7b780ed0f7a2478a"
CANONICAL_BYTE_COUNT = 13_196_887
CANONICAL_ROW_COUNT = 78_682
CANONICAL_COMPANY_COUNT = 8_971
CANONICAL_FAILED_COMPANY_COUNT = 609

RAW_FEATURE_FIELDS = tuple(f"X{index}" for index in range(1, 19))
EXPECTED_HEADER = ("company_name", "status_label", "year") + RAW_FEATURE_FIELDS
SPLIT_RANGES = {
    "train": (1999, 2011),
    "calibration": (2012, 2014),
    "test": (2015, 2018),
}
EXPECTED_SPLIT_COUNTS = {
    "train": {"rows": 55_927, "events": 403},
    "calibration": {"rows": 10_473, "events": 87},
    "test": {"rows": 12_282, "events": 119},
}


class PDDatasetError(ValueError):
    """Report a controlled source, schema, or label-provenance error."""


@dataclass(frozen=True)
class BankruptcyObservation:
    """One firm-year with a correctly derived next-year bankruptcy target."""

    company_name: str
    fiscal_year: int
    target_bankruptcy_12m: int
    implied_event_year: Optional[int]
    raw_features: Mapping[str, float]

    @property
    def observation_id(self) -> str:
        """Return a deterministic anonymized company-year key."""
        return f"{self.company_name}:{self.fiscal_year}"


def sha256_file(path: Path) -> str:
    """Return a streaming SHA-256 digest."""
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise PDDatasetError(f"Datei kann nicht gelesen werden: {path}: {exc}") from exc
    return digest.hexdigest()


def _parse_year(value: str, row_number: int) -> int:
    """Accept the authors' integral float spelling while rejecting other values."""
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise PDDatasetError(f"Ungültiges Jahr in CSV-Zeile {row_number}") from exc
    if not math.isfinite(parsed) or not parsed.is_integer():
        raise PDDatasetError(f"Jahr ist nicht ganzzahlig in CSV-Zeile {row_number}")
    year = int(parsed)
    if not 1999 <= year <= 2018:
        raise PDDatasetError(f"Jahr außerhalb 1999–2018 in CSV-Zeile {row_number}")
    return year


def _parse_features(row: Mapping[str, str], row_number: int) -> dict[str, float]:
    """Parse all 18 accounting fields as finite numbers."""
    result = {}
    for field in RAW_FEATURE_FIELDS:
        try:
            value = float(row[field])
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise PDDatasetError(
                f"Ungültiger Wert {field} in CSV-Zeile {row_number}"
            ) from exc
        if not math.isfinite(value):
            raise PDDatasetError(f"Nicht-endlicher Wert {field} in CSV-Zeile {row_number}")
        result[field] = value
    return result


def _read_source_rows(path: Path) -> list[tuple[str, str, int, dict[str, float]]]:
    """Read and validate the raw CSV without yet deriving future labels."""
    rows = []
    seen_keys: set[tuple[str, int]] = set()
    try:
        handle = path.open("r", encoding="utf-8-sig", newline="")
    except OSError as exc:
        raise PDDatasetError(f"CSV kann nicht geöffnet werden: {path}: {exc}") from exc
    with handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or tuple(reader.fieldnames) != EXPECTED_HEADER:
            raise PDDatasetError(
                "CSV-Header stimmt nicht mit der gepinnten 21-Spalten-Version überein"
            )
        for row_number, row in enumerate(reader, start=2):
            if None in row:
                raise PDDatasetError(f"Zu viele Felder in CSV-Zeile {row_number}")
            company = row["company_name"].strip()
            if not company or any(character in company for character in "\r\n\x00"):
                raise PDDatasetError(f"Ungültiger Firmenbezeichner in CSV-Zeile {row_number}")
            status = row["status_label"].strip()
            if status not in {"alive", "failed"}:
                raise PDDatasetError(f"Unbekannter Status in CSV-Zeile {row_number}: {status!r}")
            year = _parse_year(row["year"], row_number)
            key = (company, year)
            if key in seen_keys:
                raise PDDatasetError(f"Doppeltes company-year: {company}/{year}")
            seen_keys.add(key)
            rows.append((company, status, year, _parse_features(row, row_number)))
    if not rows:
        raise PDDatasetError("CSV enthält keine Beobachtungen")
    return rows


def load_observations(
    path: Path | str,
    *,
    require_canonical_hash: bool = False,
    require_canonical_counts: bool = False,
) -> list[BankruptcyObservation]:
    """Load source rows and derive the leakage-safe next-year target.

    ``require_canonical_hash`` is appropriate for the released training run.  The
    count-only option remains useful for a byte-equivalent reserialization while
    still pinning every material population total.
    """
    source = Path(path)
    if require_canonical_hash and sha256_file(source) != CANONICAL_SHA256:
        raise PDDatasetError("SHA-256 stimmt nicht mit der kanonischen Autorenkopie überein")
    source_rows = _read_source_rows(source)
    statuses: dict[str, set[str]] = defaultdict(set)
    final_year: dict[str, int] = {}
    for company, status, year, _ in source_rows:
        statuses[company].add(status)
        final_year[company] = max(year, final_year.get(company, year))
    inconsistent = sorted(company for company, values in statuses.items() if len(values) != 1)
    if inconsistent:
        raise PDDatasetError(
            f"Status wechselt innerhalb eines Unternehmens: {inconsistent[:3]}"
        )
    failed_companies = {
        company for company, values in statuses.items() if values == {"failed"}
    }
    observations = []
    for company, _, year, features in source_rows:
        target = int(company in failed_companies and year == final_year[company])
        observations.append(
            BankruptcyObservation(
                company_name=company,
                fiscal_year=year,
                target_bankruptcy_12m=target,
                implied_event_year=year + 1 if target else None,
                raw_features=features,
            )
        )
    if require_canonical_counts:
        _require_canonical_population(observations, failed_companies)
    return observations


def _require_canonical_population(
    observations: Iterable[BankruptcyObservation], failed_companies: set[str]
) -> None:
    """Pin population totals that detect target-construction mistakes."""
    rows = list(observations)
    if len(rows) != CANONICAL_ROW_COUNT:
        raise PDDatasetError(f"Erwartet {CANONICAL_ROW_COUNT} Zeilen, erhalten {len(rows)}")
    if len({row.company_name for row in rows}) != CANONICAL_COMPANY_COUNT:
        raise PDDatasetError("Unerwartete Anzahl Unternehmen")
    if len(failed_companies) != CANONICAL_FAILED_COMPANY_COUNT:
        raise PDDatasetError("Unerwartete Anzahl ausgefallener Unternehmen")
    if sum(row.target_bankruptcy_12m for row in rows) != CANONICAL_FAILED_COMPANY_COUNT:
        raise PDDatasetError("Jede ausgefallene Firma muss genau ein positives 12M-Label haben")
    splits = split_observations(rows)
    for name, expected in EXPECTED_SPLIT_COUNTS.items():
        if len(splits[name]) != expected["rows"]:
            raise PDDatasetError(f"Unerwartete Zeilenzahl im Split {name}")
        if sum(row.target_bankruptcy_12m for row in splits[name]) != expected["events"]:
            raise PDDatasetError(f"Unerwartete Ereigniszahl im Split {name}")


def split_observations(
    observations: Iterable[BankruptcyObservation],
) -> dict[str, list[BankruptcyObservation]]:
    """Apply the publication's fixed prospective year boundaries."""
    splits = {name: [] for name in SPLIT_RANGES}
    for observation in observations:
        matches = [
            name
            for name, (lower, upper) in SPLIT_RANGES.items()
            if lower <= observation.fiscal_year <= upper
        ]
        if len(matches) != 1:
            raise PDDatasetError(
                f"Beobachtungsjahr {observation.fiscal_year} gehört nicht genau einem Split an"
            )
        splits[matches[0]].append(observation)
    return splits


def build_audit(
    path: Path | str,
    *,
    verify_hash: bool = True,
    require_canonical_counts: bool = True,
) -> dict[str, object]:
    """Return a JSON-ready provenance and target-population audit."""
    source = Path(path)
    observations = load_observations(
        source,
        require_canonical_hash=verify_hash,
        require_canonical_counts=require_canonical_counts,
    )
    splits = split_observations(observations)
    split_summary = {}
    for name, rows in splits.items():
        events = sum(row.target_bankruptcy_12m for row in rows)
        split_summary[name] = {
            "fiscal_years": list(SPLIT_RANGES[name]),
            "rows": len(rows),
            "events": events,
            "event_rate": events / len(rows),
        }
    events_by_year = Counter(
        row.implied_event_year for row in observations if row.target_bankruptcy_12m
    )
    return {
        "source_url": CANONICAL_SOURCE_URL,
        "source_sha256": sha256_file(source),
        "source_bytes": source.stat().st_size,
        "rows": len(observations),
        "companies": len({row.company_name for row in observations}),
        "bankruptcy_events": sum(row.target_bankruptcy_12m for row in observations),
        "target_definition": (
            "1 only on the final observed firm-year of a company whose company-level "
            "status_label is failed; implied bankruptcy year is fiscal_year + 1"
        ),
        "splits": split_summary,
        "events_by_implied_year": {
            str(year): events_by_year[year] for year in sorted(events_by_year)
        },
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Kanonischen Insolvenzdatensatz und leakage-sichere 12M-Labels prüfen."
    )
    parser.add_argument("csv", type=Path)
    parser.add_argument(
        "--allow-noncanonical-hash",
        action="store_true",
        help="Nur für Tests: Populationswerte prüfen, aber SHA-256 nicht festpinnen.",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        audit = build_audit(args.csv, verify_hash=not args.allow_noncanonical_hash)
    except (OSError, PDDatasetError) as exc:
        sys.stderr.write(f"Fehler: {exc}\n")
        return 2
    sys.stdout.write(
        json.dumps(audit, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
