"""Build and verify one deterministic offline training file for the PD model.

The transport format is UTF-8 JSON Lines compressed with a reproducible gzip
header.  Line one is a provenance manifest.  Every following line is one
firm-year observation.  The canonical artifact therefore has one manifest and
exactly 78,682 observation records, while retaining the same observation order
and floating-point values returned by :mod:`tenk_analyzer.pd.dataset`.

Only the Python standard library is required.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import os
import sys
import tempfile
import zlib
from collections import Counter
from pathlib import Path
from typing import BinaryIO, Mapping, Optional

from . import dataset as pd_dataset


FORMAT_NAME = "bankruptcy_pd_training_jsonl_gzip"
FORMAT_VERSION = 1
GENERATOR = "pd_training_file.py/v1"
MAX_LINE_BYTES = 1_048_576
MAX_RECORD_COUNT = 1_000_000
MAX_COMPRESSED_BYTES = 64 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 64 * 1024 * 1024

SOURCE_COMMIT = "6317c5a9a9acfb9bbd34efb111ca6fb9711c1e96"
SOURCE_REPOSITORY_URL = "https://github.com/sowide/bankruptcy_dataset"
SOURCE_LICENSE_URL = (
    "https://github.com/sowide/bankruptcy_dataset/blob/"
    f"{SOURCE_COMMIT}/LICENSE.md"
)
SOURCE_PAPER_URL = "https://doi.org/10.3390/fi14080244"

# Filled from the reproducible canonical build.  The records digest protects the
# logical payload; the whole-file digest also pins the gzip container and manifest.
CANONICAL_RECORDS_SHA256 = "0f87654d841582cfe10001b0b040aae397d3ba035e629ca36f020f4fa9c8456e"
CANONICAL_RECORDS_UNCOMPRESSED_BYTES = 32_505_984
CANONICAL_TRAINING_FILE_SHA256 = "9226a9749ae7d1349eaacfd79b090bad84b4286a5e459036aabc1ef002fc8d51"
CANONICAL_TRAINING_FILE_BYTES = 7_044_363

OBSERVATION_FIELDS = (
    "observation_id",
    "company_name",
    "fiscal_year",
    "prediction_year",
    "split",
    "target_bankruptcy_12m",
    "implied_event_year",
) + pd_dataset.RAW_FEATURE_FIELDS

MANIFEST_FIELDS = {
    "canonical_source_verified",
    "data_audit",
    "format",
    "format_version",
    "generator",
    "observation_fields",
    "ordering",
    "provenance",
    "record_count",
    "record_type",
    "records_sha256",
    "records_uncompressed_bytes",
    "serialization",
}

PROVENANCE = {
    "attribution": (
        "Gianfranco Lombardo, Mattia Pellegrino, George Adosoglou, Stefano Cagnoni, "
        "Panos M. Pardalos, and Agostino Poggi (2022), Machine Learning for Bankruptcy "
        "Prediction in the American Stock Market: Dataset and Benchmarks, CC BY 4.0"
    ),
    "creators": [
        "Gianfranco Lombardo",
        "Mattia Pellegrino",
        "George Adosoglou",
        "Stefano Cagnoni",
        "Panos M. Pardalos",
        "Agostino Poggi",
    ],
    "dataset_name": "American Company Bankruptcy Dataset",
    "license": "CC BY 4.0",
    "license_url": SOURCE_LICENSE_URL,
    "paper_doi": "10.3390/fi14080244",
    "paper_title": (
        "Machine Learning for Bankruptcy Prediction in the American Stock Market: "
        "Dataset and Benchmarks"
    ),
    "paper_url": SOURCE_PAPER_URL,
    "repository_url": SOURCE_REPOSITORY_URL,
    "source_commit": SOURCE_COMMIT,
    "transformation": (
        "status_label is not exported; target_bankruptcy_12m is 1 only on the "
        "final observed firm-year of a company whose company-level source status "
        "is failed; prediction_year is fiscal_year + 1"
    ),
}

SERIALIZATION = {
    "compression": "gzip",
    "encoding": "UTF-8",
    "gzip_filename": "",
    "gzip_mtime": 0,
    "json_allow_nan": False,
    "json_ensure_ascii": False,
    "json_separators": [",", ":"],
    "json_sort_keys": True,
    "line_ending": "LF",
}

ORDERING = {
    "description": (
        "Canonical source order; each company occupies one contiguous block and "
        "fiscal_year is strictly increasing inside that block"
    ),
    "source_order_preserved": True,
}


class PDTrainingFileError(ValueError):
    """Report a controlled build, container, schema, or integrity error."""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise PDTrainingFileError(f"Datei kann nicht gelesen werden: {path}: {exc}") from exc
    return digest.hexdigest()


def _json_line(value: object) -> bytes:
    """Return the one allowed JSONL representation, including its LF."""
    try:
        text = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError, OverflowError) as exc:
        raise PDTrainingFileError(f"Wert ist nicht kanonisch als JSON serialisierbar: {exc}") from exc
    return text.encode("utf-8") + b"\n"


def _split_for_year(year: int) -> str:
    matches = [
        name
        for name, (lower, upper) in pd_dataset.SPLIT_RANGES.items()
        if lower <= year <= upper
    ]
    if len(matches) != 1:
        raise PDTrainingFileError(f"Jahr {year} gehört nicht genau einem Split an")
    return matches[0]


def _observation_record(
    observation: pd_dataset.BankruptcyObservation,
) -> dict[str, object]:
    record: dict[str, object] = {
        "observation_id": observation.observation_id,
        "company_name": observation.company_name,
        "fiscal_year": observation.fiscal_year,
        "prediction_year": observation.fiscal_year + 1,
        "split": _split_for_year(observation.fiscal_year),
        "target_bankruptcy_12m": observation.target_bankruptcy_12m,
        "implied_event_year": observation.implied_event_year,
    }
    for field in pd_dataset.RAW_FEATURE_FIELDS:
        record[field] = observation.raw_features[field]
    return record


def _records_digest(
    observations: list[pd_dataset.BankruptcyObservation],
) -> tuple[str, int]:
    digest = hashlib.sha256()
    byte_count = 0
    for observation in observations:
        line = _json_line(_observation_record(observation))
        digest.update(line)
        byte_count += len(line)
    return digest.hexdigest(), byte_count


def _build_manifest(
    data_audit: dict[str, object],
    records_sha256: str,
    records_uncompressed_bytes: int,
    *,
    canonical_source_verified: bool,
) -> dict[str, object]:
    return {
        "canonical_source_verified": canonical_source_verified,
        "data_audit": data_audit,
        "format": FORMAT_NAME,
        "format_version": FORMAT_VERSION,
        "generator": GENERATOR,
        "observation_fields": list(OBSERVATION_FIELDS),
        "ordering": ORDERING,
        "provenance": PROVENANCE,
        "record_count": data_audit["rows"],
        "record_type": "manifest",
        "records_sha256": records_sha256,
        "records_uncompressed_bytes": records_uncompressed_bytes,
        "serialization": SERIALIZATION,
    }


def _publish_temp_file(temp_path: Path, output_path: Path, force: bool) -> None:
    """Publish a complete temp file without a partially visible destination."""
    if force:
        os.replace(temp_path, output_path)
        return
    try:
        # A hard link is an atomic no-clobber publish on the same filesystem.
        os.link(temp_path, output_path)
    except FileExistsError as exc:
        raise PDTrainingFileError(
            f"Zieldatei existiert bereits (für Überschreiben --force nutzen): {output_path}"
        ) from exc
    except OSError as exc:
        raise PDTrainingFileError(f"Zieldatei kann nicht atomar publiziert werden: {exc}") from exc
    temp_path.unlink()


def build_training_file(
    source_csv: Path | str,
    output_path: Path | str,
    *,
    force: bool = False,
    require_canonical: bool = True,
) -> dict[str, object]:
    """Build an atomic deterministic JSONL.GZ file and return its verified summary."""
    source = Path(source_csv)
    output = Path(output_path)
    if output.exists() and not force:
        raise PDTrainingFileError(
            f"Zieldatei existiert bereits (für Überschreiben --force nutzen): {output}"
        )
    try:
        observations = pd_dataset.load_observations(
            source,
            require_canonical_hash=require_canonical,
            require_canonical_counts=require_canonical,
        )
        data_audit = pd_dataset.build_audit(
            source,
            verify_hash=require_canonical,
            require_canonical_counts=require_canonical,
        )
    except (OSError, pd_dataset.PDDatasetError) as exc:
        raise PDTrainingFileError(f"Quelldatensatz ist ungültig: {exc}") from exc

    if len(observations) > MAX_RECORD_COUNT:
        raise PDTrainingFileError("Quelldatensatz überschreitet das Record-Sicherheitslimit")
    records_sha256, records_uncompressed_bytes = _records_digest(observations)
    if records_uncompressed_bytes > MAX_UNCOMPRESSED_BYTES:
        raise PDTrainingFileError("Quelldatensatz überschreitet das Größen-Sicherheitslimit")
    manifest = _build_manifest(
        data_audit,
        records_sha256,
        records_uncompressed_bytes,
        canonical_source_verified=require_canonical,
    )
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temp_name = tempfile.mkstemp(
            prefix=f".{output.name}.", suffix=".tmp", dir=output.parent
        )
    except OSError as exc:
        raise PDTrainingFileError(f"Temporäre Ausgabedatei kann nicht angelegt werden: {exc}") from exc
    temp_path = Path(temp_name)
    try:
        with os.fdopen(descriptor, "wb") as raw_handle:
            with gzip.GzipFile(
                filename="",
                mode="wb",
                compresslevel=9,
                fileobj=raw_handle,
                mtime=0,
            ) as compressed:
                compressed.write(_json_line(manifest))
                for observation in observations:
                    compressed.write(_json_line(_observation_record(observation)))
            raw_handle.flush()
            os.fsync(raw_handle.fileno())
        summary = verify_training_file(temp_path, require_canonical=require_canonical)
        _publish_temp_file(temp_path, output, force)
    except PDTrainingFileError:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    except OSError as exc:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise PDTrainingFileError(f"Trainingsdatei konnte nicht geschrieben werden: {exc}") from exc
    return summary


def _reject_constant(value: str) -> object:
    raise PDTrainingFileError(f"Nicht-endliche JSON-Zahl ist unzulässig: {value}")


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise PDTrainingFileError(f"Doppelter JSON-Schlüssel: {key}")
        result[key] = value
    return result


def _parse_json_line(line: bytes, line_number: int) -> dict[str, object]:
    if not line.endswith(b"\n"):
        raise PDTrainingFileError(f"JSONL-Zeile {line_number} endet nicht mit LF")
    try:
        text = line[:-1].decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PDTrainingFileError(f"JSONL-Zeile {line_number} ist nicht UTF-8") from exc
    try:
        value = json.loads(
            text,
            object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
        )
    except PDTrainingFileError:
        raise
    except (json.JSONDecodeError, TypeError, ValueError, OverflowError) as exc:
        raise PDTrainingFileError(f"Ungültiges JSON in Zeile {line_number}: {exc}") from exc
    if not isinstance(value, dict):
        raise PDTrainingFileError(f"JSONL-Zeile {line_number} muss ein Objekt sein")
    if _json_line(value) != line:
        raise PDTrainingFileError(
            f"JSONL-Zeile {line_number} entspricht nicht der kanonischen Serialisierung"
        )
    return value


def _bounded_readline(handle: BinaryIO, line_number: int) -> bytes:
    line = handle.readline(MAX_LINE_BYTES + 1)
    if len(line) > MAX_LINE_BYTES:
        raise PDTrainingFileError(f"JSONL-Zeile {line_number} überschreitet das Größenlimit")
    return line


def _require_exact_keys(
    value: Mapping[str, object], expected: set[str], label: str
) -> None:
    actual = set(value)
    if actual != expected:
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        raise PDTrainingFileError(
            f"{label} hat falsches Schema; fehlend={missing}, zusätzlich={extra}"
        )


def _require_plain_int(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise PDTrainingFileError(f"{label} muss eine Ganzzahl sein")
    return value


def _validate_manifest(manifest: dict[str, object], require_canonical: bool) -> int:
    _require_exact_keys(manifest, MANIFEST_FIELDS, "Manifest")
    if manifest["record_type"] != "manifest":
        raise PDTrainingFileError("Erste JSONL-Zeile ist kein Manifest")
    if manifest["format"] != FORMAT_NAME or manifest["format_version"] != FORMAT_VERSION:
        raise PDTrainingFileError("Unbekanntes Trainingsdateiformat")
    if manifest["generator"] != GENERATOR:
        raise PDTrainingFileError("Unbekannte Generatorversion")
    if manifest["observation_fields"] != list(OBSERVATION_FIELDS):
        raise PDTrainingFileError("Manifest enthält nicht das erwartete Beobachtungsschema")
    if manifest["ordering"] != ORDERING or manifest["serialization"] != SERIALIZATION:
        raise PDTrainingFileError("Manifest enthält unerwartete Ordnungs-/Serialisierungsregeln")
    if manifest["provenance"] != PROVENANCE:
        raise PDTrainingFileError("Manifest-Provenienz ist unvollständig oder verändert")
    if not isinstance(manifest["canonical_source_verified"], bool):
        raise PDTrainingFileError("canonical_source_verified muss boolesch sein")
    if require_canonical and manifest["canonical_source_verified"] is not True:
        raise PDTrainingFileError("Manifest bestätigt die kanonische Quelle nicht")
    record_count = _require_plain_int(manifest["record_count"], "record_count")
    if not 1 <= record_count <= MAX_RECORD_COUNT:
        raise PDTrainingFileError("record_count liegt außerhalb des erlaubten Bereichs")
    byte_count = _require_plain_int(
        manifest["records_uncompressed_bytes"], "records_uncompressed_bytes"
    )
    if byte_count <= 0:
        raise PDTrainingFileError("records_uncompressed_bytes muss positiv sein")
    if byte_count > MAX_UNCOMPRESSED_BYTES:
        raise PDTrainingFileError("records_uncompressed_bytes überschreitet das Sicherheitslimit")
    digest = manifest["records_sha256"]
    if (
        not isinstance(digest, str)
        or len(digest) != 64
        or any(character not in "0123456789abcdef" for character in digest)
    ):
        raise PDTrainingFileError("records_sha256 ist kein kleingeschriebener SHA-256")
    if not isinstance(manifest["data_audit"], dict):
        raise PDTrainingFileError("data_audit muss ein Objekt sein")
    return record_count


def _validate_gzip_header(path: Path) -> None:
    try:
        with path.open("rb") as handle:
            header = handle.read(10)
    except OSError as exc:
        raise PDTrainingFileError(f"Trainingsdatei kann nicht geöffnet werden: {exc}") from exc
    if len(header) != 10 or header[:3] != b"\x1f\x8b\x08":
        raise PDTrainingFileError("Datei besitzt keinen gültigen gzip-Header")
    flags = header[3]
    if flags != 0:
        raise PDTrainingFileError("gzip-Header-Flags müssen exakt 0 sein")
    if header[4:8] != b"\x00\x00\x00\x00":
        raise PDTrainingFileError("gzip-Header muss mtime=0 verwenden")


def _validate_record(
    record: dict[str, object], line_number: int
) -> tuple[pd_dataset.BankruptcyObservation, str, int]:
    _require_exact_keys(record, set(OBSERVATION_FIELDS), f"Beobachtung in Zeile {line_number}")
    company = record["company_name"]
    if (
        not isinstance(company, str)
        or not company
        or company != company.strip()
        or any(character in company for character in "\r\n\x00")
    ):
        raise PDTrainingFileError(f"Ungültiger Firmenbezeichner in Zeile {line_number}")
    fiscal_year = _require_plain_int(record["fiscal_year"], f"fiscal_year in Zeile {line_number}")
    if not 1999 <= fiscal_year <= 2018:
        raise PDTrainingFileError(f"fiscal_year außerhalb 1999–2018 in Zeile {line_number}")
    prediction_year = _require_plain_int(
        record["prediction_year"], f"prediction_year in Zeile {line_number}"
    )
    if prediction_year != fiscal_year + 1:
        raise PDTrainingFileError(f"prediction_year ist nicht fiscal_year + 1 in Zeile {line_number}")
    split = record["split"]
    expected_split = _split_for_year(fiscal_year)
    if split != expected_split:
        raise PDTrainingFileError(f"Falscher Split in Zeile {line_number}")
    target = _require_plain_int(
        record["target_bankruptcy_12m"], f"target_bankruptcy_12m in Zeile {line_number}"
    )
    if target not in (0, 1):
        raise PDTrainingFileError(f"Target muss 0 oder 1 sein in Zeile {line_number}")
    implied = record["implied_event_year"]
    if target == 1:
        if _require_plain_int(implied, f"implied_event_year in Zeile {line_number}") != prediction_year:
            raise PDTrainingFileError(f"Falsches implied_event_year in Zeile {line_number}")
    elif implied is not None:
        raise PDTrainingFileError(f"Negatives Target darf kein implied_event_year haben in Zeile {line_number}")
    observation_id = record["observation_id"]
    if observation_id != f"{company}:{fiscal_year}":
        raise PDTrainingFileError(f"Falsche observation_id in Zeile {line_number}")
    features: dict[str, float] = {}
    for field in pd_dataset.RAW_FEATURE_FIELDS:
        value = record[field]
        if not isinstance(value, float) or not math.isfinite(value):
            raise PDTrainingFileError(f"{field} muss eine endliche Fließkommazahl sein in Zeile {line_number}")
        features[field] = value
    observation = pd_dataset.BankruptcyObservation(
        company_name=company,
        fiscal_year=fiscal_year,
        target_bankruptcy_12m=target,
        implied_event_year=implied if target else None,
        raw_features=features,
    )
    return observation, expected_split, prediction_year


def _reconstructed_audit(
    original: Mapping[str, object],
    observations: list[pd_dataset.BankruptcyObservation],
    split_counts: Mapping[str, Counter[str]],
) -> dict[str, object]:
    required = {
        "source_url",
        "source_sha256",
        "source_bytes",
        "rows",
        "companies",
        "bankruptcy_events",
        "target_definition",
        "splits",
        "events_by_implied_year",
    }
    _require_exact_keys(original, required, "data_audit")
    if not isinstance(original["source_url"], str):
        raise PDTrainingFileError("data_audit.source_url muss Text sein")
    source_sha = original["source_sha256"]
    if (
        not isinstance(source_sha, str)
        or len(source_sha) != 64
        or any(character not in "0123456789abcdef" for character in source_sha)
    ):
        raise PDTrainingFileError("data_audit.source_sha256 ist ungültig")
    source_bytes = _require_plain_int(original["source_bytes"], "data_audit.source_bytes")
    if source_bytes <= 0:
        raise PDTrainingFileError("data_audit.source_bytes muss positiv sein")
    for field in ("rows", "companies", "bankruptcy_events"):
        if _require_plain_int(original[field], f"data_audit.{field}") < 0:
            raise PDTrainingFileError(f"data_audit.{field} darf nicht negativ sein")
    target_definition = (
        "1 only on the final observed firm-year of a company whose company-level "
        "status_label is failed; implied bankruptcy year is fiscal_year + 1"
    )
    if original["target_definition"] != target_definition:
        raise PDTrainingFileError("data_audit.target_definition ist verändert")
    original_splits = original["splits"]
    if not isinstance(original_splits, dict):
        raise PDTrainingFileError("data_audit.splits muss ein Objekt sein")
    _require_exact_keys(original_splits, set(pd_dataset.SPLIT_RANGES), "data_audit.splits")
    split_fields = {"fiscal_years", "rows", "events", "event_rate"}
    for name, year_range in pd_dataset.SPLIT_RANGES.items():
        source_split = original_splits[name]
        if not isinstance(source_split, dict):
            raise PDTrainingFileError(f"data_audit.splits.{name} muss ein Objekt sein")
        _require_exact_keys(source_split, split_fields, f"data_audit.splits.{name}")
        if source_split["fiscal_years"] != list(year_range):
            raise PDTrainingFileError(f"data_audit.splits.{name}.fiscal_years ist falsch")
        rows_value = _require_plain_int(
            source_split["rows"], f"data_audit.splits.{name}.rows"
        )
        events_value = _require_plain_int(
            source_split["events"], f"data_audit.splits.{name}.events"
        )
        if rows_value <= 0 or not 0 <= events_value <= rows_value:
            raise PDTrainingFileError(f"data_audit.splits.{name} enthält ungültige Counts")
        rate = source_split["event_rate"]
        if (
            not isinstance(rate, float)
            or not math.isfinite(rate)
            or not 0.0 <= rate <= 1.0
        ):
            raise PDTrainingFileError(f"data_audit.splits.{name}.event_rate ist ungültig")
    original_events_by_year = original["events_by_implied_year"]
    if not isinstance(original_events_by_year, dict):
        raise PDTrainingFileError("data_audit.events_by_implied_year muss ein Objekt sein")
    for year, count in original_events_by_year.items():
        if (
            not isinstance(year, str)
            or len(year) != 4
            or not year.isascii()
            or not year.isdigit()
            or not 2000 <= int(year) <= 2019
            or _require_plain_int(count, f"data_audit.events_by_implied_year.{year}") <= 0
        ):
            raise PDTrainingFileError("data_audit.events_by_implied_year ist ungültig")
    split_summary: dict[str, object] = {}
    for name in pd_dataset.SPLIT_RANGES:
        rows = split_counts[name]["rows"]
        events = split_counts[name]["events"]
        split_summary[name] = {
            "fiscal_years": list(pd_dataset.SPLIT_RANGES[name]),
            "rows": rows,
            "events": events,
            "event_rate": events / rows,
        }
    events_by_year = Counter(
        row.implied_event_year for row in observations if row.target_bankruptcy_12m
    )
    return {
        "source_url": original["source_url"],
        "source_sha256": source_sha,
        "source_bytes": source_bytes,
        "rows": len(observations),
        "companies": len({row.company_name for row in observations}),
        "bankruptcy_events": sum(row.target_bankruptcy_12m for row in observations),
        "target_definition": target_definition,
        "splits": split_summary,
        "events_by_implied_year": {
            str(year): events_by_year[year] for year in sorted(events_by_year)
        },
    }


def _load_and_verify(
    path: Path,
    *,
    require_canonical: bool,
) -> tuple[dict[str, object], list[pd_dataset.BankruptcyObservation], dict[str, object]]:
    if not path.is_file():
        raise PDTrainingFileError(f"Trainingsdatei existiert nicht: {path}")
    _validate_gzip_header(path)
    file_bytes = path.stat().st_size
    if file_bytes > MAX_COMPRESSED_BYTES:
        raise PDTrainingFileError("Komprimierte Datei überschreitet das Sicherheitslimit")
    file_sha256 = _sha256_file(path)
    if require_canonical:
        if file_bytes != CANONICAL_TRAINING_FILE_BYTES:
            raise PDTrainingFileError("Komprimierte Bytezahl weicht vom kanonischen Artefakt ab")
        if file_sha256 != CANONICAL_TRAINING_FILE_SHA256:
            raise PDTrainingFileError("SHA-256 der Trainingsdatei weicht vom kanonischen Artefakt ab")

    observations: list[pd_dataset.BankruptcyObservation] = []
    record_digest = hashlib.sha256()
    records_uncompressed_bytes = 0
    split_counts = {name: Counter(rows=0, events=0) for name in pd_dataset.SPLIT_RANGES}
    seen_ids: set[str] = set()
    seen_keys: set[tuple[str, int]] = set()
    closed_companies: set[str] = set()
    current_company: Optional[str] = None
    current_last_year: Optional[int] = None
    current_positive_year: Optional[int] = None

    try:
        with path.open("rb") as raw_handle:
            with gzip.GzipFile(fileobj=raw_handle, mode="rb") as compressed:
                manifest_line = _bounded_readline(compressed, 1)
                if not manifest_line:
                    raise PDTrainingFileError("Trainingsdatei enthält kein Manifest")
                total_uncompressed_bytes = len(manifest_line)
                if total_uncompressed_bytes > MAX_UNCOMPRESSED_BYTES:
                    raise PDTrainingFileError("Entpackte Daten überschreiten das Sicherheitslimit")
                manifest = _parse_json_line(manifest_line, 1)
                record_count = _validate_manifest(manifest, require_canonical)
                for index in range(record_count):
                    line_number = index + 2
                    line = _bounded_readline(compressed, line_number)
                    if not line:
                        raise PDTrainingFileError(
                            f"Trainingsdatei endet vor Beobachtung {index + 1}"
                        )
                    record_digest.update(line)
                    records_uncompressed_bytes += len(line)
                    total_uncompressed_bytes += len(line)
                    if total_uncompressed_bytes > MAX_UNCOMPRESSED_BYTES:
                        raise PDTrainingFileError("Entpackte Daten überschreiten das Sicherheitslimit")
                    record = _parse_json_line(line, line_number)
                    observation, split, _ = _validate_record(record, line_number)
                    key = (observation.company_name, observation.fiscal_year)
                    if observation.observation_id in seen_ids or key in seen_keys:
                        raise PDTrainingFileError(
                            f"Doppelte Beobachtung in Zeile {line_number}: {observation.observation_id}"
                        )
                    seen_ids.add(observation.observation_id)
                    seen_keys.add(key)

                    if observation.company_name != current_company:
                        if current_company is not None:
                            if current_positive_year is not None and current_positive_year != current_last_year:
                                raise PDTrainingFileError(
                                    f"Positives Target ist nicht das letzte Firmenjahr von {current_company}"
                                )
                            closed_companies.add(current_company)
                        if observation.company_name in closed_companies:
                            raise PDTrainingFileError(
                                f"Unternehmen erscheint in mehreren Blöcken: {observation.company_name}"
                            )
                        current_company = observation.company_name
                        current_last_year = None
                        current_positive_year = None
                    if current_last_year is not None and observation.fiscal_year <= current_last_year:
                        raise PDTrainingFileError(
                            f"Firmenjahre sind nicht streng aufsteigend: {observation.observation_id}"
                        )
                    current_last_year = observation.fiscal_year
                    if observation.target_bankruptcy_12m:
                        if current_positive_year is not None:
                            raise PDTrainingFileError(
                                f"Unternehmen hat mehr als ein positives Target: {observation.company_name}"
                            )
                        current_positive_year = observation.fiscal_year
                    split_counts[split]["rows"] += 1
                    split_counts[split]["events"] += observation.target_bankruptcy_12m
                    observations.append(observation)
                extra = _bounded_readline(compressed, record_count + 2)
                if extra:
                    total_uncompressed_bytes += len(extra)
                    if total_uncompressed_bytes > MAX_UNCOMPRESSED_BYTES:
                        raise PDTrainingFileError("Entpackte Daten überschreiten das Sicherheitslimit")
                    raise PDTrainingFileError("Trainingsdatei enthält zusätzliche JSONL-Zeilen")
                # Reading to b"" above forces gzip trailer/CRC validation.
    except PDTrainingFileError:
        raise
    except (OSError, EOFError, gzip.BadGzipFile, zlib.error) as exc:
        raise PDTrainingFileError(f"gzip-Container ist beschädigt oder unvollständig: {exc}") from exc

    if current_company is not None and current_positive_year is not None:
        if current_positive_year != current_last_year:
            raise PDTrainingFileError(
                f"Positives Target ist nicht das letzte Firmenjahr von {current_company}"
            )
    actual_records_sha = record_digest.hexdigest()
    if actual_records_sha != manifest["records_sha256"]:
        raise PDTrainingFileError("records_sha256 stimmt nicht mit den Beobachtungszeilen überein")
    if records_uncompressed_bytes != manifest["records_uncompressed_bytes"]:
        raise PDTrainingFileError(
            "records_uncompressed_bytes stimmt nicht mit den Beobachtungszeilen überein"
        )
    audit = manifest["data_audit"]
    assert isinstance(audit, dict)
    reconstructed = _reconstructed_audit(audit, observations, split_counts)
    if audit != reconstructed:
        raise PDTrainingFileError("data_audit stimmt nicht mit den Beobachtungszeilen überein")
    if manifest["record_count"] != len(observations):
        raise PDTrainingFileError("record_count stimmt nicht mit den Beobachtungszeilen überein")

    if require_canonical:
        if len(observations) != pd_dataset.CANONICAL_ROW_COUNT:
            raise PDTrainingFileError("Kanonische Zeilenzahl stimmt nicht")
        if actual_records_sha != CANONICAL_RECORDS_SHA256:
            raise PDTrainingFileError("Kanonischer Records-SHA-256 stimmt nicht")
        if records_uncompressed_bytes != CANONICAL_RECORDS_UNCOMPRESSED_BYTES:
            raise PDTrainingFileError("Kanonische unkomprimierte Records-Bytezahl stimmt nicht")
        if audit["source_url"] != pd_dataset.CANONICAL_SOURCE_URL:
            raise PDTrainingFileError("Kanonische Quell-URL stimmt nicht")
        if audit["source_sha256"] != pd_dataset.CANONICAL_SHA256:
            raise PDTrainingFileError("Kanonischer Quell-SHA-256 stimmt nicht")
        if audit["source_bytes"] != pd_dataset.CANONICAL_BYTE_COUNT:
            raise PDTrainingFileError("Kanonische Quell-Bytezahl stimmt nicht")
        actual_splits = {
            name: {"rows": counts["rows"], "events": counts["events"]}
            for name, counts in split_counts.items()
        }
        if actual_splits != pd_dataset.EXPECTED_SPLIT_COUNTS:
            raise PDTrainingFileError("Kanonische Split-/Eventzahlen stimmen nicht")
        if len({row.company_name for row in observations}) != pd_dataset.CANONICAL_COMPANY_COUNT:
            raise PDTrainingFileError("Kanonische Unternehmenszahl stimmt nicht")
        if sum(row.target_bankruptcy_12m for row in observations) != pd_dataset.CANONICAL_FAILED_COMPANY_COUNT:
            raise PDTrainingFileError("Kanonische Ereigniszahl stimmt nicht")

    summary = {
        "canonical_source_verified": manifest["canonical_source_verified"],
        "companies": audit["companies"],
        "events": audit["bankruptcy_events"],
        "file_bytes": file_bytes,
        "file_sha256": file_sha256,
        "format": manifest["format"],
        "format_version": manifest["format_version"],
        "record_count": len(observations),
        "records_sha256": actual_records_sha,
        "records_uncompressed_bytes": records_uncompressed_bytes,
        "splits": audit["splits"],
        "verified": True,
    }
    return manifest, observations, summary


def load_training_file(
    path: Path | str,
    *,
    require_canonical: bool = True,
) -> tuple[dict[str, object], list[pd_dataset.BankruptcyObservation]]:
    """Strictly verify and load the manifest plus all model observations."""
    manifest, observations, _ = _load_and_verify(
        Path(path), require_canonical=require_canonical
    )
    return manifest, observations


def verify_training_file(
    path: Path | str,
    *,
    require_canonical: bool = True,
) -> dict[str, object]:
    """Strictly verify a file without exposing its observation list."""
    _, _, summary = _load_and_verify(Path(path), require_canonical=require_canonical)
    return summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Deterministische, einzelne Trainingsdatei für das Insolvenz-PD-Modell."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    build = subparsers.add_parser("build", help="CSV in eine atomare JSONL.GZ-Datei konvertieren")
    build.add_argument("source_csv", type=Path)
    build.add_argument("output", type=Path)
    build.add_argument("--force", action="store_true", help="Vorhandenes Ziel atomar ersetzen")
    build.add_argument("--allow-noncanonical", action="store_true", help=argparse.SUPPRESS)
    for command in ("verify", "summary"):
        child = subparsers.add_parser(command, help=f"Trainingsdatei {command}")
        child.add_argument("training_file", type=Path)
        child.add_argument("--allow-noncanonical", action="store_true", help=argparse.SUPPRESS)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "build":
            result = build_training_file(
                args.source_csv,
                args.output,
                force=args.force,
                require_canonical=not args.allow_noncanonical,
            )
        else:
            result = verify_training_file(
                args.training_file,
                require_canonical=not args.allow_noncanonical,
            )
            if args.command == "summary":
                result = {
                    key: result[key]
                    for key in (
                        "verified",
                        "format",
                        "format_version",
                        "record_count",
                        "companies",
                        "events",
                        "splits",
                        "file_bytes",
                        "file_sha256",
                    )
                }
    except PDTrainingFileError as exc:
        sys.stderr.write(f"Fehler: {exc}\n")
        return 2
    sys.stdout.write(
        json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        + "\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
