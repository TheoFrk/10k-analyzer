"""Validate SEC credit-event candidate bundles and their manifests."""

import argparse
import csv
import json
from collections import Counter
from datetime import date
from pathlib import Path, PurePosixPath
from zipfile import BadZipFile, ZipFile

from .event_extraction import archive_urls, candidate_date, report_date_diagnostics
from .event_schema import (
    ACCESSION_PATTERN,
    CANDIDATE_FIELDS,
    COVERAGE_FIELDS,
    FORMAT_NAME,
    ITEM_DETAILS,
    ITEM_SCHEME_START,
    LOGGER,
    SCHEMA_VERSION,
    SUPPORTED_8K_FORMS,
    ExtractionError,
    FilingRow,
    file_sha256,
    normalize_cik,
    parse_iso_date,
)


def read_manifest(bundle_dir: Path) -> dict:
    """Read and validate the bundle's top-level manifest identity."""
    path = bundle_dir / "manifest.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ExtractionError(f"Manifest nicht lesbar: {path}") from exc
    if not isinstance(value, dict) or value.get("format") != FORMAT_NAME:
        raise ExtractionError("Falsches oder fehlendes Bundle-Format")
    if value.get("schema_version") != SCHEMA_VERSION:
        raise ExtractionError(f"Nicht unterstützte Schema-Version: {value.get('schema_version')}")
    return value


def validate_output_metadata(bundle_dir: Path, metadata: dict) -> Path:
    """Validate one manifest-bound output filename, size, and digest."""
    filename = metadata.get("filename")
    if not isinstance(filename, str) or PurePosixPath(filename).name != filename:
        raise ExtractionError(f"Unsicherer Ausgabedateiname im Manifest: {filename!r}")
    path = bundle_dir / filename
    if not path.is_file() or path.is_symlink():
        raise ExtractionError(f"Ausgabedatei fehlt oder ist ein Symlink: {path}")
    if path.stat().st_size != metadata.get("bytes"):
        raise ExtractionError(f"Dateigröße stimmt nicht: {path.name}")
    if file_sha256(path) != metadata.get("sha256"):
        raise ExtractionError(f"SHA-256 stimmt nicht: {path.name}")
    return path


def validate_manifest_hash(bundle_dir: Path) -> None:
    """Validate the manifest against its one-line SHA-256 sidecar."""
    manifest_path = bundle_dir / "manifest.json"
    sidecar = bundle_dir / "manifest.sha256"
    try:
        parts = sidecar.read_text(encoding="ascii").strip().split()
    except OSError as exc:
        raise ExtractionError(f"Manifest-Prüfsumme fehlt: {sidecar}") from exc
    if len(parts) != 2 or parts[1] != "manifest.json":
        raise ExtractionError("Ungültiges manifest.sha256-Format")
    if parts[0] != file_sha256(manifest_path):
        raise ExtractionError("Manifest-Prüfsumme stimmt nicht")


def validate_padded_cik(value: object, context: str) -> int:
    """Require the portable ten-digit CIK representation."""
    cik = normalize_cik(value, context)
    if str(value) != f"{cik:010d}":
        raise ExtractionError(f"CIK ist nicht zehnstellig in {context}: {value!r}")
    return cik


def candidate_proxy(row: dict) -> FilingRow:
    """Rebuild the date-relevant filing metadata from one candidate CSV row."""
    return FilingRow(
        accession_number=str(row.get("accession_number") or ""),
        filing_date=str(row.get("filing_date") or ""),
        report_date=str(row.get("report_date") or ""),
        acceptance_datetime=str(row.get("acceptance_datetime") or ""),
        form=str(row.get("form") or ""),
        items=str(row.get("item_code") or ""),
        primary_document=str(row.get("primary_document") or ""),
        source_member="candidate_csv",
    )


def validate_candidate_dates(row: dict, filing_date: date, context: str) -> None:
    """Recompute and validate every derived event-date diagnostic."""
    proxy = candidate_proxy(row)
    expected_date, expected_basis = candidate_date(proxy, filing_date)
    expected_lag, expected_quality = report_date_diagnostics(proxy, filing_date)
    actual = (
        row.get("candidate_event_date"), row.get("event_date_basis"),
        row.get("report_to_filing_days"), row.get("report_date_quality"),
    )
    expected = (
        expected_date.isoformat(), expected_basis, expected_lag, expected_quality,
    )
    if actual != expected:
        raise ExtractionError(f"Abgeleitete Datumsfelder stimmen nicht in {context}")


def validate_candidate_semantics(row: dict, item: str, filing_date: date, context: str) -> None:
    """Validate fixed raw-candidate semantics and the item-code regime."""
    if row.get("schema_version") != str(SCHEMA_VERSION):
        raise ExtractionError(f"Schema-Version stimmt nicht in {context}")
    if row.get("event_kind") != ITEM_DETAILS[item][0]:
        raise ExtractionError(f"Event-Art stimmt nicht in {context}")
    if row.get("plain_meaning_de") != ITEM_DETAILS[item][1]:
        raise ExtractionError(f"Klartextbedeutung stimmt nicht in {context}")
    if (item == "3") != (filing_date < ITEM_SCHEME_START):
        raise ExtractionError(f"Item-Code passt nicht zur 8-K-Zeitregel in {context}")
    if row.get("form") not in SUPPORTED_8K_FORMS:
        raise ExtractionError(f"Unerwartete 8-K-Form in {context}")
    if row.get("is_amendment") != str(int(str(row.get("form")).endswith("/A"))):
        raise ExtractionError(f"Amendment-Kennzeichen stimmt nicht in {context}")
    if row.get("classification_method") != "sec_item_metadata_exact_match_v1":
        raise ExtractionError(f"Klassifikationsmethode stimmt nicht in {context}")
    if row.get("review_status") != "unreviewed" or row.get("event_qualifies"):
        raise ExtractionError(f"Unzulässiger Review-Status in {context}")


def validate_candidate_source_fields(
    row: dict, cik: int, accession: str, context: str
) -> None:
    """Validate document identity, availability, and deterministic SEC URLs."""
    document = str(row.get("primary_document") or "")
    if document and PurePosixPath(document).name != document:
        raise ExtractionError(f"Unsicherer Dokumentname in {context}")
    expected_document, expected_index = archive_urls(cik, accession, document)
    if row.get("primary_document_url") != expected_document:
        raise ExtractionError(f"Primärdokument-URL stimmt nicht in {context}")
    if row.get("filing_index_url") != expected_index:
        raise ExtractionError(f"Filing-Index-URL stimmt nicht in {context}")
    if row.get("source_document_available") != str(int(bool(document))):
        raise ExtractionError(f"Dokument-Kennzeichen stimmt nicht in {context}")


def validate_candidate_row(row: dict, line_number: int) -> tuple[str, str, str]:
    """Validate one unreviewed candidate row and return its uniqueness key."""
    context = f"Kandidatenzeile {line_number}"
    cik = validate_padded_cik(row.get("cik"), context)
    accession = str(row.get("accession_number") or "")
    item = str(row.get("item_code") or "")
    if not ACCESSION_PATTERN.fullmatch(accession) or item not in ITEM_DETAILS:
        raise ExtractionError(f"Ungültiger Schlüssel in {context}")
    filing_date = parse_iso_date(str(row.get("filing_date") or ""), "filing_date")
    assert filing_date is not None
    validate_candidate_dates(row, filing_date, context)
    validate_candidate_semantics(row, item, filing_date, context)
    validate_candidate_source_fields(row, cik, accession, context)
    return f"{cik:010d}", accession, item


def validate_candidates(path: Path, metadata: dict) -> tuple[Counter, Counter, set[str], Counter]:
    """Validate candidate schema, content, uniqueness, and manifest counts."""
    item_counts: Counter = Counter()
    kind_counts: Counter = Counter()
    cik_counts: Counter = Counter()
    keys = set()
    ciks = set()
    event_dates = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if tuple(reader.fieldnames or ()) != CANDIDATE_FIELDS:
            raise ExtractionError("Kandidaten-CSV hat ein unerwartetes Schema")
        for line_number, row in enumerate(reader, 2):
            key = validate_candidate_row(row, line_number)
            if key in keys:
                raise ExtractionError(f"Doppelter Kandidat: {key}")
            keys.add(key)
            ciks.add(key[0])
            cik_counts[key[0]] += 1
            item_counts[row["item_code"]] += 1
            kind_counts[row["event_kind"]] += 1
            event_dates.append(row["candidate_event_date"])
    if len(keys) != metadata.get("rows") or len(ciks) != metadata.get("unique_ciks"):
        raise ExtractionError("Kandidaten-Zählungen stimmen nicht mit dem Manifest überein")
    if dict(sorted(item_counts.items())) != metadata.get("item_counts"):
        raise ExtractionError("Item-Zählungen stimmen nicht mit dem Manifest überein")
    if dict(sorted(kind_counts.items())) != metadata.get("event_kind_counts"):
        raise ExtractionError("Event-Art-Zählungen stimmen nicht mit dem Manifest überein")
    expected_range = {
        "minimum": min(event_dates) if event_dates else None,
        "maximum": max(event_dates) if event_dates else None,
    }
    if expected_range != metadata.get("candidate_event_date_range"):
        raise ExtractionError("Kandidaten-Datumsbereich stimmt nicht mit dem Manifest überein")
    return item_counts, kind_counts, ciks, cik_counts


def parse_nonnegative_integer(value: object, context: str) -> int:
    """Parse a canonical nonnegative integer from one CSV field."""
    text = str(value or "")
    if not text.isdigit() or (len(text) > 1 and text.startswith("0")):
        raise ExtractionError(f"Ungültiger Zähler in {context}: {text!r}")
    return int(text)


def validate_coverage_row(row: dict, line_number: int, snapshot: str) -> tuple[str, bool, int]:
    """Validate one conservative issuer coverage record."""
    context = f"Coverage-Zeile {line_number}"
    cik = validate_padded_cik(row.get("cik"), context)
    if row.get("schema_version") != str(SCHEMA_VERSION):
        raise ExtractionError(f"Schema-Version stimmt nicht in {context}")
    if row.get("source_snapshot_date") != snapshot:
        raise ExtractionError(f"Snapshot-Datum stimmt nicht in {context}")
    for field_name in COVERAGE_FIELDS[4:11]:
        value = row.get(field_name) or ""
        if value:
            parse_iso_date(value, field_name)
    for field_name in COVERAGE_FIELDS[11:16]:
        parse_nonnegative_integer(row.get(field_name), f"{context}/{field_name}")
    found = row.get("sec_entity_found")
    if found not in {"0", "1"}:
        raise ExtractionError(f"Ungültiges sec_entity_found in {context}")
    candidate_count = parse_nonnegative_integer(
        row.get("credit_event_candidate_count"), f"{context}/credit_event_candidate_count"
    )
    return f"{cik:010d}", found == "1", candidate_count


def validate_coverage(path: Path, metadata: dict, snapshot: str) -> tuple[set[str], Counter]:
    """Validate coverage schema, uniqueness, counts, and dates."""
    ciks = set()
    found_count = 0
    candidate_entities = 0
    candidate_counts: Counter = Counter()
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if tuple(reader.fieldnames or ()) != COVERAGE_FIELDS:
            raise ExtractionError("Coverage-CSV hat ein unerwartetes Schema")
        for line_number, row in enumerate(reader, 2):
            cik, found, candidate_count = validate_coverage_row(row, line_number, snapshot)
            if cik in ciks:
                raise ExtractionError(f"Doppelte Coverage-CIK: {cik}")
            ciks.add(cik)
            found_count += int(found)
            candidate_counts[cik] = candidate_count
            candidate_entities += int(candidate_count > 0)
    expected = (metadata.get("rows"), metadata.get("sec_entities_found"), metadata.get("entities_with_candidates"))
    if (len(ciks), found_count, candidate_entities) != expected:
        raise ExtractionError("Coverage-Zählungen stimmen nicht mit dem Manifest überein")
    return ciks, candidate_counts


def verify_archive(archive: Path, source: dict) -> None:
    """Optionally bind a local raw archive to the recorded source identity."""
    if not archive.is_file() or archive.is_symlink():
        raise ExtractionError(f"SEC-Archiv fehlt oder ist ein Symlink: {archive}")
    if archive.stat().st_size != source.get("archive_bytes"):
        raise ExtractionError("SEC-Archivgröße stimmt nicht mit dem Manifest überein")
    if file_sha256(archive) != source.get("archive_sha256"):
        raise ExtractionError("SEC-Archiv-SHA-256 stimmt nicht mit dem Manifest überein")
    try:
        with ZipFile(archive) as handle:
            if len(handle.infolist()) != source.get("archive_members"):
                raise ExtractionError("SEC-ZIP-Memberzahl stimmt nicht mit dem Manifest überein")
    except BadZipFile as exc:
        raise ExtractionError("SEC-Archiv ist kein gültiges ZIP") from exc


def required_mapping(parent: object, key: str, context: str) -> dict:
    """Return one required nested manifest mapping with a controlled error."""
    if not isinstance(parent, dict) or not isinstance(parent.get(key), dict):
        raise ExtractionError(f"Manifest-Abschnitt fehlt oder ist ungültig: {context}.{key}")
    return parent[key]


def verify_bundle(args: argparse.Namespace) -> int:
    """Verify every compact bundle artifact and optionally the raw SEC archive."""
    bundle_dir = args.bundle.resolve()
    if not bundle_dir.is_dir() or bundle_dir.is_symlink():
        raise ExtractionError(f"Bundle fehlt oder ist ein Symlink: {bundle_dir}")
    validate_manifest_hash(bundle_dir)
    manifest = read_manifest(bundle_dir)
    candidate_meta = required_mapping(manifest, "candidates", "manifest")
    coverage_meta = required_mapping(manifest, "coverage", "manifest")
    source_meta = required_mapping(manifest, "source", "manifest")
    population_meta = required_mapping(manifest, "target_population", "manifest")
    candidate_path = validate_output_metadata(bundle_dir, candidate_meta)
    coverage_path = validate_output_metadata(bundle_dir, coverage_meta)
    _, _, candidate_ciks, candidate_counts = validate_candidates(candidate_path, candidate_meta)
    coverage_ciks, coverage_counts = validate_coverage(
        coverage_path, coverage_meta, str(source_meta.get("snapshot_date") or "")
    )
    if not candidate_ciks.issubset(coverage_ciks):
        raise ExtractionError("Kandidaten enthalten CIKs ohne Coverage-Zeile")
    mismatches = [
        cik for cik in coverage_ciks if coverage_counts[cik] != candidate_counts.get(cik, 0)
    ]
    if mismatches:
        raise ExtractionError(f"Coverage-Kandidatenzahl stimmt nicht für CIK {mismatches[0]}")
    if len(coverage_ciks) != population_meta.get("target_ciks"):
        raise ExtractionError("Ziel-CIK-Zahl stimmt nicht mit der Coverage-Datei überein")
    if args.archive:
        verify_archive(args.archive.resolve(), source_meta)
    LOGGER.info("Bundle vollständig geprüft: %s", bundle_dir)
    LOGGER.warning("Prüfsummen bestätigen Integrität, nicht die fachliche Qualifikation der Kandidaten.")
    return 0
