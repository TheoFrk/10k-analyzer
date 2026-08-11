"""Schema, provenance, and integrity constants for PD training files.

This module deliberately contains no file-system or gzip handling.  Keeping the
format contract separate makes the streaming implementation in
``training_file`` easier to audit without changing the canonical JSON bytes.
"""

from __future__ import annotations

from collections.abc import Mapping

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
        raise PDTrainingFileError(
            "Manifest enthält unerwartete Ordnungs-/Serialisierungsregeln"
        )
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
        raise PDTrainingFileError(
            "records_uncompressed_bytes überschreitet das Sicherheitslimit"
        )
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
