"""Validate downloaded SEC document bundles and their content hashes."""

import argparse
import csv
import hashlib
import json
import re
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from .document_bundle import document_member, document_tree_sha256, full_submission_url
from .event_schema import (
    ACCESSION_PATTERN,
    DOCUMENT_FORMAT_NAME,
    DOCUMENT_INDEX_FIELDS,
    DOWNLOAD_CHUNK_SIZE,
    LOGGER,
    SCHEMA_VERSION,
    ExtractionError,
    parse_iso_date,
)
from .event_validation import (
    parse_nonnegative_integer,
    required_mapping,
    validate_manifest_hash,
    validate_output_metadata,
    validate_padded_cik,
)


def read_document_manifest(bundle_dir: Path) -> dict:
    """Read and validate a document bundle manifest identity."""
    path = bundle_dir / "manifest.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ExtractionError(f"Dokument-Manifest nicht lesbar: {path}") from exc
    if not isinstance(value, dict) or value.get("format") != DOCUMENT_FORMAT_NAME:
        raise ExtractionError("Falsches oder fehlendes Dokument-Bundle-Format")
    if value.get("schema_version") != SCHEMA_VERSION:
        raise ExtractionError("Nicht unterstützte Dokument-Schema-Version")
    return value


def validate_document_index(path: Path, metadata: dict) -> list[dict]:
    """Validate the portable document index and its aggregate counts."""
    rows = []
    keys = set()
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if tuple(reader.fieldnames or ()) != DOCUMENT_INDEX_FIELDS:
            raise ExtractionError("Dokumentindex hat ein unerwartetes Schema")
        for line_number, row in enumerate(reader, 2):
            key = validate_document_index_row(row, line_number)
            if key in keys:
                raise ExtractionError(f"Doppeltes Dokument im Index: {key}")
            keys.add(key)
            rows.append(row)
    if len(rows) != metadata.get("rows"):
        raise ExtractionError("Dokumentanzahl stimmt nicht mit dem Manifest überein")
    return rows


def validate_document_location(
    row: dict, cik: int, accession: str, context: str
) -> None:
    """Bind each source URL and ZIP path to its CIK and accession."""
    kind = str(row.get("document_kind") or "")
    source_url = str(row.get("source_url") or "")
    member = str(row.get("zip_member") or "")
    fallback_kinds = {"full_submission_fallback", "full_submission_after_primary_404"}
    if kind in fallback_kinds:
        expected_url = full_submission_url(cik, accession)
        expected_member = document_member(f"{cik:010d}", accession, accession + ".txt")
        if (source_url, member) != (expected_url, expected_member):
            raise ExtractionError(f"Fallback-Quelle stimmt nicht in {context}")
        return
    compact = accession.replace("-", "")
    prefix = f"https://www.sec.gov/Archives/edgar/data/{cik}/{compact}/"
    filename = source_url.rsplit("/", 1)[-1]
    if not filename or not source_url.startswith(prefix):
        raise ExtractionError(f"Primärquelle stimmt nicht in {context}")
    if member != document_member(f"{cik:010d}", accession, filename):
        raise ExtractionError(f"Primärdokument-Pfad stimmt nicht in {context}")


def validate_document_index_row(row: dict, line_number: int) -> tuple[str, str]:
    """Validate one downloaded document's portable index record."""
    context = f"Dokumentindex-Zeile {line_number}"
    cik = validate_padded_cik(row.get("cik"), context)
    if row.get("schema_version") != str(SCHEMA_VERSION):
        raise ExtractionError(f"Schema-Version stimmt nicht in {context}")
    accession = str(row.get("accession_number") or "")
    if not ACCESSION_PATTERN.fullmatch(accession):
        raise ExtractionError(f"Ungültige Accession in {context}")
    parse_iso_date(str(row.get("filing_date") or ""), "filing_date")
    items = tuple(str(row.get("item_codes") or "").split("|"))
    item_order = tuple(item for item in ("1.03", "2.04", "3") if item in set(items))
    if not items or items != item_order:
        raise ExtractionError(f"Ungültige Items in {context}")
    allowed_kinds = {
        "primary_document", "full_submission_fallback", "full_submission_after_primary_404"
    }
    if row.get("document_kind") not in allowed_kinds:
        raise ExtractionError(f"Ungültige Dokumentart in {context}")
    validate_document_location(row, cik, accession, context)
    if row.get("http_status") != "200" or row.get("download_status") != "downloaded":
        raise ExtractionError(f"Unvollständiger Download in {context}")
    if parse_nonnegative_integer(row.get("bytes"), context) <= 0:
        raise ExtractionError(f"Leeres Dokument in {context}")
    if not re.fullmatch(r"[0-9a-f]{64}", str(row.get("sha256") or "")):
        raise ExtractionError(f"Ungültiger Dokument-Hash in {context}")
    return f"{cik:010d}", accession


def hash_zip_member(archive: ZipFile, member: str) -> tuple[int, str]:
    """Stream one compressed member and return uncompressed size and SHA-256."""
    digest = hashlib.sha256()
    size = 0
    with archive.open(member, "r") as handle:
        while True:
            chunk = handle.read(DOWNLOAD_CHUNK_SIZE)
            if not chunk:
                break
            size += len(chunk)
            digest.update(chunk)
    return size, digest.hexdigest()


def validate_document_zip(path: Path, rows: list[dict], verify_content: bool) -> None:
    """Validate ZIP membership and optionally every uncompressed document hash."""
    expected = {row["zip_member"]: row for row in rows}
    try:
        with ZipFile(path) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)) or set(names) != set(expected):
                raise ExtractionError("Dokument-ZIP-Member stimmen nicht mit dem Index überein")
            if verify_content:
                for member, row in expected.items():
                    size, digest = hash_zip_member(archive, member)
                    if size != int(row["bytes"]) or digest != row["sha256"]:
                        raise ExtractionError(f"Dokumentinhalt stimmt nicht: {member}")
    except BadZipFile as exc:
        raise ExtractionError("Dokumentarchiv ist kein gültiges ZIP") from exc


def validate_document_aggregates(rows: list[dict], metadata: dict) -> None:
    """Validate document type, size, and tree-hash manifest aggregates."""
    primary = sum(row["document_kind"] == "primary_document" for row in rows)
    fallback = sum(row["document_kind"].startswith("full_submission") for row in rows)
    missing = sum(row["document_kind"] == "full_submission_fallback" for row in rows)
    missing_404 = sum(row["document_kind"] == "full_submission_after_primary_404" for row in rows)
    size = sum(int(row["bytes"]) for row in rows)
    expected = (
        metadata.get("primary_documents"), metadata.get("full_submission_fallbacks"),
        metadata.get("metadata_missing_fallbacks"), metadata.get("primary_404_fallbacks"),
        metadata.get("uncompressed_bytes"), metadata.get("tree_sha256"),
    )
    actual = (primary, fallback, missing, missing_404, size, document_tree_sha256(rows))
    if actual != expected:
        raise ExtractionError("Dokument-Aggregate stimmen nicht mit dem Manifest überein")


def validate_document_artifacts(
    bundle_dir: Path, manifest: dict, verify_content: bool
) -> None:
    """Validate final document files, index semantics, and archive contents."""
    documents = manifest.get("documents")
    if not isinstance(documents, dict):
        raise ExtractionError("Dokument-Metadaten fehlen im Manifest")
    index_meta = required_mapping(documents, "index", "documents")
    archive_meta = required_mapping(documents, "archive", "documents")
    index_path = validate_output_metadata(bundle_dir, index_meta)
    archive_path = validate_output_metadata(bundle_dir, archive_meta)
    rows = validate_document_index(index_path, documents)
    validate_document_aggregates(rows, documents)
    validate_document_zip(archive_path, rows, verify_content)


def verify_document_bundle(args: argparse.Namespace) -> int:
    """Verify the complete portable source-document bundle offline."""
    bundle_dir = args.bundle.resolve()
    if not bundle_dir.is_dir() or bundle_dir.is_symlink():
        raise ExtractionError(f"Dokument-Bundle fehlt oder ist ein Symlink: {bundle_dir}")
    validate_manifest_hash(bundle_dir)
    manifest = read_document_manifest(bundle_dir)
    validate_document_artifacts(bundle_dir, manifest, verify_content=not args.skip_content_hash)
    LOGGER.info("Dokument-Bundle vollständig geprüft: %s", bundle_dir)
    return 0
