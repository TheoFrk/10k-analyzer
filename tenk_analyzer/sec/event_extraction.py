"""Extract deterministic SEC credit-event candidates and coverage records."""

import argparse
import csv
import gzip
import hashlib
import json
import os
import shutil
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Iterable, Iterator, Optional
from zipfile import BadZipFile, ZipFile

from .event_schema import (
    ACCESSION_PATTERN,
    AUX_MEMBER_PATTERN,
    CANDIDATE_FIELDS,
    COVERAGE_FIELDS,
    EXTRACTOR_VERSION,
    FORMAT_NAME,
    ISSUER_EVIDENCE_PREFIXES,
    ITEM_DETAILS,
    ITEM_SCHEME_START,
    LOGGER,
    PERIODIC_FORMS,
    PROGRESS_INTERVAL,
    REQUIRED_FILING_COLUMNS,
    SCHEMA_VERSION,
    SEC_ARCHIVE_URL,
    SUPPORTED_8K_FORMS,
    TERMINATION_FORMS,
    CoverageState,
    ExtractionError,
    ExtractionStats,
    FilingRow,
    base_form,
    canonical_json_bytes,
    file_sha256,
    infer_snapshot_date,
    normalize_cik,
    normalize_form,
    parse_iso_date,
    split_item_codes,
)


def iter_portable_shards(portable_dir: Path, source_scope: str) -> list[Path]:
    """Return deterministic portable shard paths for the requested population."""
    shard_dir = portable_dir / "shards"
    prefixes = ("A",) if source_scope == "A" else ("A", "B")
    paths = [path for prefix in prefixes for path in sorted(shard_dir.glob(f"{prefix}-*.jsonl.gz"))]
    if not paths:
        raise ExtractionError(f"Keine passenden Portable-Shards in {shard_dir}")
    return paths


def load_portable_ciks(portable_dir: Path, source_scope: str) -> tuple[set[int], int]:
    """Collect target CIKs from portable JSONL shards using bounded memory."""
    ciks: set[int] = set()
    row_count = 0
    for path in iter_portable_shards(portable_dir, source_scope):
        with gzip.open(path, "rt", encoding="utf-8", errors="replace") as handle:
            for line_number, line in enumerate(handle, 1):
                row_count += 1
                try:
                    record = json.loads(line)
                    ciks.add(normalize_cik(record["cik"], f"{path.name}:{line_number}"))
                except (KeyError, json.JSONDecodeError) as exc:
                    raise ExtractionError(f"Ungültiger Portable-Satz {path.name}:{line_number}") from exc
    if not ciks:
        raise ExtractionError("Portable-Daten enthalten keine CIK")
    return ciks, row_count


def load_cik_list(path: Path) -> set[int]:
    """Read CIKs from a one-column text or CSV file."""
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as handle:
        rows = list(csv.reader(handle))
    if not rows:
        raise ExtractionError(f"Leere CIK-Datei: {path}")
    start = 1 if rows[0] and rows[0][0].strip().lower() == "cik" else 0
    ciks = {normalize_cik(row[0], f"{path.name}:{index + 1}") for index, row in enumerate(rows[start:], start) if row}
    if not ciks:
        raise ExtractionError(f"CIK-Datei enthält keine CIK: {path}")
    return ciks


def target_cik_digest(ciks: Iterable[int]) -> str:
    """Hash the ordered target population independently from its container."""
    payload = "".join(f"{cik:010d}\n" for cik in sorted(ciks)).encode("ascii")
    return hashlib.sha256(payload).hexdigest()


def read_json_member(archive: ZipFile, member_name: str) -> dict:
    """Read and validate one bounded SEC JSON member."""
    try:
        payload = archive.read(member_name)
    except KeyError as exc:
        raise ExtractionError(f"ZIP-Member fehlt: {member_name}") from exc
    try:
        value = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ExtractionError(f"Ungültiges JSON in {member_name}") from exc
    if not isinstance(value, dict):
        raise ExtractionError(f"JSON-Objekt erwartet in {member_name}")
    return value


def column_lengths(table: dict, member_name: str) -> int:
    """Validate required column arrays and return their common length."""
    lengths = {}
    for key in REQUIRED_FILING_COLUMNS:
        value = table.get(key)
        if not isinstance(value, list):
            raise ExtractionError(f"Spalte {key!r} fehlt in {member_name}")
        lengths[key] = len(value)
    if len(set(lengths.values())) != 1:
        raise ExtractionError(f"Ungleiche Spaltenlängen in {member_name}: {lengths}")
    return next(iter(lengths.values()))


def iter_filing_rows(table: dict, member_name: str) -> Iterator[FilingRow]:
    """Yield filing rows from the SEC column-oriented representation."""
    length = column_lengths(table, member_name)
    for index in range(length):
        values = {key: table[key][index] for key in REQUIRED_FILING_COLUMNS}
        yield FilingRow(
            accession_number=str(values["accessionNumber"] or "").strip(),
            filing_date=str(values["filingDate"] or "").strip(),
            report_date=str(values["reportDate"] or "").strip(),
            acceptance_datetime=str(values["acceptanceDateTime"] or "").strip(),
            form=normalize_form(values["form"]),
            items=str(values["items"] or "").strip(),
            primary_document=str(values["primaryDocument"] or "").strip(),
            source_member=member_name,
        )


def validate_auxiliary_name(name: object, cik: int) -> str:
    """Validate one referenced historical submissions member name."""
    text = str(name or "").strip()
    if PurePosixPath(text).name != text:
        raise ExtractionError(f"Unsicherer historischer Membername: {text!r}")
    match = AUX_MEMBER_PATTERN.fullmatch(text)
    if not match or int(match.group(1)) != cik:
        raise ExtractionError(f"Unerwarteter historischer Membername für CIK {cik}: {text!r}")
    return text


def auxiliary_names(base: dict, cik: int) -> list[str]:
    """Return validated historical files referenced by one base submission."""
    filings = base.get("filings")
    if not isinstance(filings, dict):
        raise ExtractionError(f"filings fehlt für CIK {cik}")
    values = filings.get("files", [])
    if not isinstance(values, list):
        raise ExtractionError(f"filings.files ist ungültig für CIK {cik}")
    names = {validate_auxiliary_name(value.get("name"), cik) for value in values if isinstance(value, dict)}
    if len(names) != len(values):
        raise ExtractionError(f"Ungültige oder doppelte filings.files-Einträge für CIK {cik}")
    return sorted(names)


def filing_identity(row: FilingRow) -> tuple[str, str]:
    """Return a stable key for duplicate suppression within one issuer."""
    return row.accession_number, row.form


def filing_signature(row: FilingRow) -> tuple[str, ...]:
    """Return fields that must agree when a filing is repeated."""
    return (
        row.filing_date,
        row.report_date,
        row.acceptance_datetime,
        row.items,
        row.primary_document,
    )


def update_date_bounds(state: CoverageState, filing_date: date) -> None:
    """Update all-filing date bounds for one issuer."""
    if state.first_filing_date is None or filing_date < state.first_filing_date:
        state.first_filing_date = filing_date
    if state.last_filing_date is None or filing_date > state.last_filing_date:
        state.last_filing_date = filing_date


def is_issuer_evidence(form: str) -> bool:
    """Return whether a form is conservative evidence of issuer activity."""
    normalized = base_form(form)
    return normalized in PERIODIC_FORMS or normalized.startswith(ISSUER_EVIDENCE_PREFIXES)


def update_coverage(state: CoverageState, row: FilingRow) -> Optional[date]:
    """Add one unique filing to conservative issuer coverage statistics."""
    state.filing_count += 1
    try:
        filing_date = parse_iso_date(row.filing_date, "filingDate")
    except ExtractionError:
        state.invalid_filing_date_count += 1
        return None
    assert filing_date is not None
    update_date_bounds(state, filing_date)
    normalized = base_form(row.form)
    if is_issuer_evidence(row.form):
        state.issuer_evidence_count += 1
        if state.first_issuer_evidence_date is None or filing_date < state.first_issuer_evidence_date:
            state.first_issuer_evidence_date = filing_date
        if state.last_issuer_evidence_date is None or filing_date > state.last_issuer_evidence_date:
            state.last_issuer_evidence_date = filing_date
    update_special_coverage_dates(state, normalized, filing_date)
    return filing_date


def update_special_coverage_dates(state: CoverageState, form: str, filing_date: date) -> None:
    """Update periodic and termination filing dates."""
    if form in PERIODIC_FORMS:
        state.periodic_filing_count += 1
        if state.last_periodic_filing_date is None or filing_date > state.last_periodic_filing_date:
            state.last_periodic_filing_date = filing_date
    if form in TERMINATION_FORMS:
        current = state.last_termination_filing_date
        if current is None or filing_date > current:
            state.last_termination_filing_date = filing_date


def relevant_item_codes(row: FilingRow, filing_date: date) -> tuple[str, ...]:
    """Return exact modern or legacy event item codes for one 8-K filing."""
    if row.form not in SUPPORTED_8K_FORMS:
        return ()
    tokens = set(split_item_codes(row.items))
    if filing_date >= ITEM_SCHEME_START:
        return tuple(code for code in ("1.03", "2.04") if code in tokens)
    return ("3",) if "3" in tokens else ()


def candidate_date(row: FilingRow, filing_date: date) -> tuple[date, str]:
    """Choose a transparent metadata proxy for later document review."""
    try:
        report_date = parse_iso_date(row.report_date, "reportDate", allow_blank=True)
    except ExtractionError:
        return filing_date, "filing_date_invalid_report_date"
    if report_date is None:
        return filing_date, "filing_date_missing_report_date"
    if report_date > filing_date:
        return filing_date, "filing_date_future_report_date"
    return report_date, "report_date"


def report_date_diagnostics(row: FilingRow, filing_date: date) -> tuple[str, str]:
    """Explain whether the SEC report date is a plausible event-date proxy."""
    try:
        report_date = parse_iso_date(row.report_date, "reportDate", allow_blank=True)
    except ExtractionError:
        return "", "invalid"
    if report_date is None:
        return "", "missing"
    lag = (filing_date - report_date).days
    if lag < 0:
        return str(lag), "after_filing"
    if lag > 366:
        return str(lag), "stale_over_366_days"
    return str(lag), "plausible_metadata_proxy"


def archive_urls(cik: int, accession: str, document: str) -> tuple[str, str]:
    """Build the primary-document and filing-index archive URLs."""
    accession_compact = accession.replace("-", "")
    base = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession_compact}"
    index_url = f"{base}/{accession}-index.htm"
    document_url = f"{base}/{document}" if document else ""
    return document_url, index_url


def validate_candidate_source(row: FilingRow, cik: int) -> None:
    """Reject candidate metadata that cannot support an auditable source link."""
    if not ACCESSION_PATTERN.fullmatch(row.accession_number):
        raise ExtractionError(
            f"Ungültige Accession für Kandidat CIK {cik} in {row.source_member}: "
            f"{row.accession_number!r}"
        )
    if row.primary_document and PurePosixPath(row.primary_document).name != row.primary_document:
        raise ExtractionError(f"Unsicherer primaryDocument-Pfad: {row.primary_document!r}")


def make_candidate(cik: int, name: str, row: FilingRow, filing_date: date, item: str) -> dict:
    """Create one unreviewed event candidate with explicit limitations."""
    validate_candidate_source(row, cik)
    event_date, date_basis = candidate_date(row, filing_date)
    report_lag, report_quality = report_date_diagnostics(row, filing_date)
    event_kind, plain_meaning = ITEM_DETAILS[item]
    document_url, index_url = archive_urls(cik, row.accession_number, row.primary_document)
    return {
        "schema_version": SCHEMA_VERSION,
        "cik": f"{cik:010d}",
        "entity_name": name,
        "candidate_event_date": event_date.isoformat(),
        "event_date_basis": date_basis,
        "event_kind": event_kind,
        "item_code": item,
        "filing_date": filing_date.isoformat(),
        "report_date": row.report_date,
        "report_to_filing_days": report_lag,
        "report_date_quality": report_quality,
        "acceptance_datetime": row.acceptance_datetime,
        "form": row.form,
        "accession_number": row.accession_number,
        "primary_document": row.primary_document,
        "primary_document_url": document_url,
        "source_document_available": int(bool(row.primary_document)),
        "filing_index_url": index_url,
        "is_amendment": int(row.form.endswith("/A")),
        "classification_method": "sec_item_metadata_exact_match_v1",
        "review_status": "unreviewed",
        "event_qualifies": "",
        "affected_entity_scope": "unknown",
        "episode_id": "",
        "plain_meaning_de": plain_meaning,
    }


def append_candidates(
    target: dict, cik: int, name: str, row: FilingRow, filing_date: date, stats: ExtractionStats
) -> int:
    """Add exact item candidates and return the number newly accepted."""
    added = 0
    for item in relevant_item_codes(row, filing_date):
        candidate = make_candidate(cik, name, row, filing_date, item)
        key = (cik, row.accession_number, item)
        previous = target.get(key)
        if previous is not None:
            if previous != candidate:
                raise ExtractionError(f"Widersprüchlicher Kandidat: {key}")
            stats.duplicate_candidates += 1
            continue
        target[key] = candidate
        stats.item_counts[item] += 1
        stats.kind_counts[candidate["event_kind"]] += 1
        added += 1
    return added


def process_filing_table(
    table: dict, member_name: str, cik: int, name: str, state: CoverageState,
    seen: dict, candidates: dict, stats: ExtractionStats,
) -> None:
    """Process one recent or historical SEC column table."""
    for row in iter_filing_rows(table, member_name):
        identity = filing_identity(row)
        signature = filing_signature(row)
        if identity in seen:
            if seen[identity] != signature:
                raise ExtractionError(f"Widersprüchliche Filing-Wiederholung für CIK {cik}: {identity}")
            stats.duplicate_filings += 1
            continue
        seen[identity] = signature
        stats.filings_processed += 1
        filing_date = update_coverage(state, row)
        if filing_date is None:
            stats.invalid_filing_dates += 1
            possible_items = set(split_item_codes(row.items)) & set(ITEM_DETAILS)
            if row.form in SUPPORTED_8K_FORMS and possible_items:
                raise ExtractionError(f"Kandidat mit ungültigem filingDate in {member_name}")
            continue
        state.candidate_count += append_candidates(
            candidates, cik, name, row, filing_date, stats
        )


def process_issuer(
    archive: ZipFile, cik: int, candidates: dict, stats: ExtractionStats
) -> CoverageState:
    """Read one target issuer and every referenced historical submissions file."""
    state = CoverageState(cik=cik)
    base_name = f"CIK{cik:010d}.json"
    try:
        archive.getinfo(base_name)
    except KeyError:
        stats.base_members_missing += 1
        return state
    base = read_json_member(archive, base_name)
    state.sec_entity_found = True
    state.entity_name = str(base.get("name") or "").strip()
    if normalize_cik(base.get("cik"), base_name) != cik:
        raise ExtractionError(f"CIK-Konflikt in {base_name}")
    filings = base.get("filings")
    if not isinstance(filings, dict) or not isinstance(filings.get("recent"), dict):
        raise ExtractionError(f"filings.recent fehlt in {base_name}")
    seen: dict = {}
    process_filing_table(
        filings["recent"], base_name, cik, state.entity_name, state,
        seen, candidates, stats,
    )
    stats.base_members_processed += 1
    for aux_name in auxiliary_names(base, cik):
        table = read_json_member(archive, aux_name)
        process_filing_table(
            table, aux_name, cik, state.entity_name, state, seen, candidates, stats
        )
        stats.auxiliary_members_processed += 1
    return state


def format_optional_date(value: Optional[date]) -> str:
    """Return a stable blank-or-ISO CSV value."""
    return value.isoformat() if value else ""


def modern_coverage_start(state: CoverageState) -> str:
    """Return the earliest defensible start for modern exact item codes."""
    if state.first_filing_date is None or state.last_filing_date is None:
        return ""
    if state.last_filing_date < ITEM_SCHEME_START:
        return ""
    return max(state.first_filing_date, ITEM_SCHEME_START).isoformat()


def coverage_row(state: CoverageState, snapshot_date: date) -> dict:
    """Convert one coverage accumulator into an explanatory CSV row."""
    # Ein fehlendes Positivereignis ist nur bei belegter Nachbeobachtung ein Negativfall.
    meaning = (
        "Nur Beobachtungsnachweis. Ein fehlender Kandidat ist nicht automatisch ein Nicht-Ausfall."
        if state.sec_entity_found
        else "Kein SEC-Submissions-Objekt gefunden; keine Negativklassifikation zulässig."
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "cik": f"{state.cik:010d}",
        "entity_name": state.entity_name,
        "sec_entity_found": int(state.sec_entity_found),
        "first_filing_date": format_optional_date(state.first_filing_date),
        "last_filing_date": format_optional_date(state.last_filing_date),
        "first_issuer_evidence_date": format_optional_date(state.first_issuer_evidence_date),
        "last_issuer_evidence_date": format_optional_date(state.last_issuer_evidence_date),
        "last_periodic_filing_date": format_optional_date(state.last_periodic_filing_date),
        "last_termination_filing_date": format_optional_date(state.last_termination_filing_date),
        "modern_item_coverage_start": modern_coverage_start(state),
        "filing_count": state.filing_count,
        "issuer_evidence_count": state.issuer_evidence_count,
        "periodic_filing_count": state.periodic_filing_count,
        "credit_event_candidate_count": state.candidate_count,
        "invalid_filing_date_count": state.invalid_filing_date_count,
        "source_snapshot_date": snapshot_date.isoformat(),
        "coverage_interpretation_de": meaning,
    }


def candidate_sort_key(row: dict) -> tuple:
    """Return deterministic chronological ordering for candidate rows."""
    return (
        row["cik"], row["candidate_event_date"], row["filing_date"],
        row["accession_number"], row["item_code"],
    )


def write_csv(path: Path, fieldnames: tuple[str, ...], rows: Iterable[dict]) -> int:
    """Write a deterministic UTF-8 CSV and return its row count."""
    count = 0
    with path.open("x", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
            count += 1
        handle.flush()
        os.fsync(handle.fileno())
    return count


def portable_manifest_metadata(portable_dir: Path) -> dict:
    """Record the portable bundle identity when its manifest is available."""
    manifest_path = portable_dir / "manifest.json"
    if not manifest_path.is_file():
        return {"path": portable_dir.name, "manifest_sha256": None}
    return {
        "path": portable_dir.name,
        "manifest_sha256": file_sha256(manifest_path),
    }


def output_file_metadata(path: Path) -> dict:
    """Return immutable metadata for one generated file."""
    return {
        "filename": path.name,
        "bytes": path.stat().st_size,
        "sha256": file_sha256(path),
    }


def date_range(rows: list[dict], field_name: str) -> dict:
    """Return inclusive minimum and maximum ISO dates for a nonempty value set."""
    values = [row[field_name] for row in rows if row[field_name]]
    return {"minimum": min(values) if values else None, "maximum": max(values) if values else None}


def source_manifest(
    args: argparse.Namespace, archive_path: Path, snapshot: date, stats: ExtractionStats
) -> dict:
    """Return the immutable SEC source identity."""
    return {
        "url": SEC_ARCHIVE_URL,
        "snapshot_date": snapshot.isoformat(),
        "last_modified": args.source_last_modified,
        "archive_filename": archive_path.name,
        "archive_bytes": archive_path.stat().st_size,
        "archive_sha256": file_sha256(archive_path),
        "archive_members": stats.archive_members,
    }


def population_manifest(args: argparse.Namespace, ciks: set[int], stats: ExtractionStats) -> dict:
    """Return the target-population identity and selection rule."""
    return {
        "definition": "portable_source_A" if not args.cik_list else "provided_cik_list",
        "source_scope": args.source_scope,
        "target_ciks": len(ciks),
        "target_ciks_sha256": target_cik_digest(ciks),
        "portable_rows_scanned": stats.portable_rows,
        "portable_bundle": portable_manifest_metadata(args.portable_dir),
    }


def processing_manifest(stats: ExtractionStats) -> dict:
    """Return complete extraction counters."""
    return {
        "base_members_processed": stats.base_members_processed,
        "base_members_missing": stats.base_members_missing,
        "auxiliary_members_processed": stats.auxiliary_members_processed,
        "filings_processed": stats.filings_processed,
        "duplicate_filings_ignored": stats.duplicate_filings,
        "duplicate_candidates_ignored": stats.duplicate_candidates,
        "invalid_filing_dates": stats.invalid_filing_dates,
    }


def candidate_manifest(path: Path, rows: list[dict], stats: ExtractionStats) -> dict:
    """Return candidate-file integrity and semantic counts."""
    return {
        **output_file_metadata(path),
        "rows": len(rows),
        "unique_ciks": len({row["cik"] for row in rows}),
        "item_counts": dict(sorted(stats.item_counts.items())),
        "event_kind_counts": dict(sorted(stats.kind_counts.items())),
        "candidate_event_date_range": date_range(rows, "candidate_event_date"),
    }


def coverage_manifest(path: Path, rows: list[dict]) -> dict:
    """Return coverage-file integrity and population counts."""
    return {
        **output_file_metadata(path),
        "rows": len(rows),
        "sec_entities_found": sum(int(row["sec_entity_found"]) for row in rows),
        "entities_with_candidates": sum(
            int(row["credit_event_candidate_count"]) > 0 for row in rows
        ),
    }


def build_manifest(
    args: argparse.Namespace, archive_path: Path, snapshot: date, ciks: set[int],
    stats: ExtractionStats, candidates: list[dict], coverage: list[dict], work_dir: Path,
) -> dict:
    """Build the complete auditable extraction manifest."""
    candidate_path = work_dir / "sec_credit_event_candidates.csv"
    coverage_path = work_dir / "sec_issuer_coverage.csv"
    return {
        "format": FORMAT_NAME,
        "schema_version": SCHEMA_VERSION,
        "extractor_version": EXTRACTOR_VERSION,
        "source": source_manifest(args, archive_path, snapshot, stats),
        "target_population": population_manifest(args, ciks, stats),
        "processing": processing_manifest(stats),
        "candidates": candidate_manifest(candidate_path, candidates, stats),
        "coverage": coverage_manifest(coverage_path, coverage),
        "methodology": methodology_manifest(args.source_scope),
    }


def methodology_manifest(source_scope: str) -> dict:
    """Return machine-readable interpretation rules and mandatory warnings."""
    warnings = [
        "Alle Zeilen sind ungeprüfte Kandidaten, keine fertigen Default-Labels.",
        "Item 1.03 kann Folge- oder Planbestätigungsberichte enthalten.",
        "Item 2.04 umfasst auch Covenant-, Beschleunigungs- oder strittige Trigger und ist nicht automatisch ein Zahlungsausfall.",
        "Eine fehlende Kandidatenzeile darf nur mit ausreichendem Coverage-Nachweis als negativ verwendet werden.",
        "AAER-Auffälligkeit und Kreditereignisse sind getrennte Zielgrößen.",
    ]
    if source_scope != "A":
        warnings.append("Quelle B ist AAER-fallangereichert und für PD-Kalibrierung ungeeignet.")
    return {
        "item_mapping": {
            "1.03": "bankruptcy_or_receivership_candidate",
            "2.04": "material_financial_obligation_trigger_candidate",
            "legacy_3_before_2004-08-23": "legacy_bankruptcy_candidate",
        },
        "item_matching": "exact_comma_separated_tokens",
        "modern_item_scheme_start": ITEM_SCHEME_START.isoformat(),
        "candidate_event_date_rule": "valid_report_date_not_after_filing_date_else_filing_date",
        "report_date_quality_rule": "flag_missing_invalid_future_or_more_than_366_days_stale",
        "review_status": "unreviewed",
        "event_qualifies": None,
        "warnings_de": warnings,
    }


def publish_bundle(work_dir: Path, output_dir: Path, manifest: dict) -> None:
    """Write manifest integrity files and atomically publish the bundle directory."""
    manifest_path = work_dir / "manifest.json"
    manifest_path.write_bytes(canonical_json_bytes(manifest))
    with manifest_path.open("rb") as handle:
        os.fsync(handle.fileno())
    digest = file_sha256(manifest_path)
    hash_path = work_dir / "manifest.sha256"
    hash_path.write_text(f"{digest}  manifest.json\n", encoding="ascii")
    with hash_path.open("rb") as handle:
        os.fsync(handle.fileno())
    os.replace(work_dir, output_dir)


def prepare_output(output_dir: Path) -> Path:
    """Create a sibling work directory without overwriting existing user data."""
    if output_dir.exists() or output_dir.is_symlink():
        raise ExtractionError(f"Ausgabe existiert bereits: {output_dir}")
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    work_dir = output_dir.with_name(output_dir.name + ".part")
    if work_dir.exists() or work_dir.is_symlink():
        raise ExtractionError(f"Unvollständige Ausgabe existiert bereits: {work_dir}")
    work_dir.mkdir()
    return work_dir


def extract_bundle(args: argparse.Namespace) -> int:
    """Run the complete offline extraction and publish its verified inputs."""
    archive_path = args.archive.resolve()
    if not archive_path.is_file():
        raise ExtractionError(f"SEC-Archiv fehlt: {archive_path}")
    snapshot = infer_snapshot_date(archive_path, args.snapshot_date)
    if args.cik_list:
        ciks = load_cik_list(args.cik_list)
        portable_rows = 0
    else:
        ciks, portable_rows = load_portable_ciks(args.portable_dir, args.source_scope)
    stats = ExtractionStats(portable_rows=portable_rows)
    candidates: dict = {}
    coverage_states = []
    try:
        with ZipFile(archive_path) as archive:
            stats.archive_members = len(archive.infolist())
            for index, cik in enumerate(sorted(ciks), 1):
                coverage_states.append(process_issuer(archive, cik, candidates, stats))
                if index % PROGRESS_INTERVAL == 0:
                    LOGGER.info("SEC-Unternehmen: %s/%s, Kandidaten: %s", index, len(ciks), len(candidates))
    except BadZipFile as exc:
        raise ExtractionError(f"Ungültiges SEC-ZIP: {archive_path}") from exc
    candidate_rows = sorted(candidates.values(), key=candidate_sort_key)
    coverage_rows = [coverage_row(state, snapshot) for state in coverage_states]
    work_dir = prepare_output(args.output_dir)
    try:
        write_csv(work_dir / "sec_credit_event_candidates.csv", CANDIDATE_FIELDS, candidate_rows)
        write_csv(work_dir / "sec_issuer_coverage.csv", COVERAGE_FIELDS, coverage_rows)
        manifest = build_manifest(
            args, archive_path, snapshot, ciks, stats, candidate_rows, coverage_rows, work_dir
        )
        publish_bundle(work_dir, args.output_dir, manifest)
    except BaseException:
        if work_dir.exists() and not work_dir.is_symlink():
            shutil.rmtree(work_dir)
        raise
    log_extraction_summary(args.output_dir, manifest)
    return 0


def log_extraction_summary(output_dir: Path, manifest: dict) -> None:
    """Log concise counts and the interpretation boundary in German."""
    candidates = manifest["candidates"]
    coverage = manifest["coverage"]
    LOGGER.info("Offline-Bundle erstellt: %s", output_dir)
    LOGGER.info(
        "Kandidaten: %s Zeilen, %s CIK; Items: %s",
        candidates["rows"], candidates["unique_ciks"], candidates["item_counts"],
    )
    LOGGER.info(
        "Coverage: %s Ziel-CIK, %s SEC-Objekte gefunden",
        coverage["rows"], coverage["sec_entities_found"],
    )
    LOGGER.warning("Die Kandidaten sind ungeprüft und noch keine Insolvenz-/Default-Labels.")
