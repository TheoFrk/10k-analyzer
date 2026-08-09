"""Build an offline SEC credit-event candidate bundle from submissions.zip."""

import argparse
import csv
import gzip
import hashlib
import json
import logging
import math
import os
import re
import shutil
import sys
import time
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Iterable, Iterator, Optional
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile, ZipInfo

from .. import paths


LOGGER = logging.getLogger(__name__)

FORMAT_NAME = "sec_credit_event_candidates"
DOCUMENT_FORMAT_NAME = "sec_credit_event_source_documents"
SCHEMA_VERSION = 1
EXTRACTOR_VERSION = "1.0.0"
SEC_ARCHIVE_URL = (
    "https://www.sec.gov/Archives/edgar/daily-index/bulkdata/submissions.zip"
)
ITEM_SCHEME_START = date(2004, 8, 23)
DEFAULT_ARCHIVE_NAME = "sec_submissions_2026-08-07.zip"
DEFAULT_BUNDLE_NAME = "sec_credit_events_2026-08-07"
DEFAULT_DOCUMENT_BUNDLE_NAME = "sec_credit_event_documents_2026-08-07"
DEFAULT_SOURCE_LAST_MODIFIED = "Fri, 07 Aug 2026 04:46:11 GMT"
HASH_CHUNK_SIZE = 4 * 1024 * 1024
PROGRESS_INTERVAL = 500
DOCUMENT_PROGRESS_INTERVAL = 100
DOCUMENT_ARCHIVE_NAME = "sec_credit_event_documents.zip"
DOCUMENT_INDEX_NAME = "document_index.csv"
DOCUMENT_CHECKPOINT_NAME = "download_checkpoint.jsonl"
DOCUMENT_RUN_STATE_NAME = "download_run.json"
MAX_DOCUMENT_BYTES = 100 * 1024 * 1024
DOWNLOAD_CHUNK_SIZE = 1024 * 1024
RETRYABLE_HTTP_STATUS = frozenset({429, 500, 502, 503, 504})

ACCESSION_PATTERN = re.compile(r"^\d{10}-\d{2}-\d{6}$")
CIK_MEMBER_PATTERN = re.compile(r"^CIK(\d{10})\.json$")
AUX_MEMBER_PATTERN = re.compile(r"^CIK(\d{10})-submissions-(\d{3})\.json$")
SNAPSHOT_PATTERN = re.compile(r"(\d{4}-\d{2}-\d{2})")

SUPPORTED_8K_FORMS = frozenset(
    {
        "8-K",
        "8-K/A",
        "8-K12B",
        "8-K12B/A",
        "8-K12G3",
        "8-K12G3/A",
        "8-K15D5",
        "8-K15D5/A",
    }
)
PERIODIC_FORMS = frozenset({"10-K", "10-Q", "20-F", "40-F"})
TERMINATION_FORMS = frozenset({"15", "15-12B", "15-12G", "15-15D", "25", "25-NSE"})
ISSUER_EVIDENCE_PREFIXES = ("8-K", "6-K", "10-K", "10-Q", "20-F", "40-F")

# Fachliche Grenze: Die SEC-Items sind Suchhinweise. Erst eine Dokumentprüfung
# darf daraus ein trainierbares Insolvenz- oder Zahlungsausfallereignis machen.
ITEM_DETAILS = {
    "1.03": (
        "bankruptcy_or_receivership_candidate",
        "Mögliche Insolvenz oder Zwangsverwaltung; der konkrete Inhalt muss geprüft werden.",
    ),
    "2.04": (
        "material_financial_obligation_trigger_candidate",
        "Möglicher wesentlicher Schuldentrigger; dies ist nicht automatisch ein Zahlungsausfall.",
    ),
    "3": (
        "legacy_bankruptcy_candidate",
        "Mögliche Insolvenz nach der alten 8-K-Gliederung; manuelle Prüfung ist erforderlich.",
    ),
}

REQUIRED_FILING_COLUMNS = (
    "accessionNumber",
    "filingDate",
    "reportDate",
    "acceptanceDateTime",
    "form",
    "items",
    "primaryDocument",
)

CANDIDATE_FIELDS = (
    "schema_version",
    "cik",
    "entity_name",
    "candidate_event_date",
    "event_date_basis",
    "event_kind",
    "item_code",
    "filing_date",
    "report_date",
    "report_to_filing_days",
    "report_date_quality",
    "acceptance_datetime",
    "form",
    "accession_number",
    "primary_document",
    "primary_document_url",
    "source_document_available",
    "filing_index_url",
    "is_amendment",
    "classification_method",
    "review_status",
    "event_qualifies",
    "affected_entity_scope",
    "episode_id",
    "plain_meaning_de",
)

COVERAGE_FIELDS = (
    "schema_version",
    "cik",
    "entity_name",
    "sec_entity_found",
    "first_filing_date",
    "last_filing_date",
    "first_issuer_evidence_date",
    "last_issuer_evidence_date",
    "last_periodic_filing_date",
    "last_termination_filing_date",
    "modern_item_coverage_start",
    "filing_count",
    "issuer_evidence_count",
    "periodic_filing_count",
    "credit_event_candidate_count",
    "invalid_filing_date_count",
    "source_snapshot_date",
    "coverage_interpretation_de",
)

DOCUMENT_INDEX_FIELDS = (
    "schema_version",
    "cik",
    "entity_name",
    "accession_number",
    "filing_date",
    "item_codes",
    "document_kind",
    "source_url",
    "zip_member",
    "http_status",
    "content_type",
    "bytes",
    "sha256",
    "download_status",
)


class ExtractionError(ValueError):
    """Represent an invalid input, extraction, or verification state."""


class DocumentDownloadError(ExtractionError):
    """Represent a failed document request with an optional HTTP status."""

    def __init__(self, message: str, status: Optional[int] = None) -> None:
        """Store the terminal HTTP status for an auditable fallback decision."""
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class FilingRow:
    """Store the SEC submission fields needed by this extractor."""

    accession_number: str
    filing_date: str
    report_date: str
    acceptance_datetime: str
    form: str
    items: str
    primary_document: str
    source_member: str


@dataclass
class CoverageState:
    """Accumulate conservative filing coverage evidence for one CIK."""

    cik: int
    entity_name: str = ""
    sec_entity_found: bool = False
    first_filing_date: Optional[date] = None
    last_filing_date: Optional[date] = None
    first_issuer_evidence_date: Optional[date] = None
    last_issuer_evidence_date: Optional[date] = None
    last_periodic_filing_date: Optional[date] = None
    last_termination_filing_date: Optional[date] = None
    filing_count: int = 0
    issuer_evidence_count: int = 0
    periodic_filing_count: int = 0
    candidate_count: int = 0
    invalid_filing_date_count: int = 0


@dataclass
class ExtractionStats:
    """Collect auditable counts for a complete extraction run."""

    portable_rows: int = 0
    archive_members: int = 0
    base_members_processed: int = 0
    base_members_missing: int = 0
    auxiliary_members_processed: int = 0
    filings_processed: int = 0
    duplicate_filings: int = 0
    duplicate_candidates: int = 0
    invalid_filing_dates: int = 0
    item_counts: Counter = field(default_factory=Counter)
    kind_counts: Counter = field(default_factory=Counter)


@dataclass(frozen=True)
class DocumentRequest:
    """Describe one unique SEC filing source document to mirror."""

    cik: str
    entity_name: str
    accession_number: str
    filing_date: str
    item_codes: tuple[str, ...]
    document_kind: str
    source_url: str
    zip_member: str
    fallback_url: str = ""
    fallback_zip_member: str = ""


@dataclass
class RateLimiter:
    """Keep all SEC requests below one explicit per-process rate."""

    interval_seconds: float
    next_allowed: float = 0.0

    def wait(self) -> None:
        """Sleep only until the next request slot and advance the schedule."""
        now = time.monotonic()
        if now < self.next_allowed:
            time.sleep(self.next_allowed - now)
        self.next_allowed = time.monotonic() + self.interval_seconds


def file_sha256(path: Path) -> str:
    """Return the SHA-256 digest of a file without loading it into memory."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(HASH_CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_json_bytes(value: object) -> bytes:
    """Serialize JSON deterministically with a trailing newline."""
    text = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)
    return (text + "\n").encode("utf-8")


def parse_iso_date(value: str, field_name: str, allow_blank: bool = False) -> Optional[date]:
    """Parse one strict ISO calendar date."""
    text = str(value or "").strip()
    if not text and allow_blank:
        return None
    try:
        parsed = date.fromisoformat(text)
    except ValueError as exc:
        raise ExtractionError(f"Ungültiges {field_name}: {text!r}") from exc
    if parsed.isoformat() != text:
        raise ExtractionError(f"Nicht-kanonisches {field_name}: {text!r}")
    return parsed


def normalize_cik(value: object, context: str) -> int:
    """Return a positive SEC CIK that fits the ten-digit member convention."""
    text = str(value).strip()
    if not text.isdigit():
        raise ExtractionError(f"Ungültige CIK in {context}: {value!r}")
    cik = int(text)
    if cik <= 0 or cik >= 10_000_000_000:
        raise ExtractionError(f"CIK außerhalb des gültigen Bereichs in {context}: {cik}")
    return cik


def normalize_form(value: object) -> str:
    """Normalize an SEC form identifier for exact comparisons."""
    return " ".join(str(value or "").strip().upper().split())


def base_form(form: str) -> str:
    """Remove only the terminal amendment marker from a normalized form."""
    return form[:-2] if form.endswith("/A") else form


def split_item_codes(value: object) -> tuple[str, ...]:
    """Split SEC item metadata on commas without substring matching."""
    return tuple(part.strip() for part in str(value or "").split(",") if part.strip())


def infer_snapshot_date(archive: Path, explicit: Optional[str]) -> date:
    """Resolve the immutable snapshot date from CLI input or archive filename."""
    if explicit:
        parsed = parse_iso_date(explicit, "Snapshot-Datum")
        assert parsed is not None
        return parsed
    match = SNAPSHOT_PATTERN.search(archive.stem)
    if not match:
        raise ExtractionError("--snapshot-date fehlt und ist nicht aus dem Dateinamen ableitbar")
    parsed = parse_iso_date(match.group(1), "Snapshot-Datum")
    assert parsed is not None
    return parsed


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


def candidate_rows_for_documents(bundle_dir: Path) -> tuple[list[dict], dict]:
    """Return fully verified candidate rows and their source manifest."""
    validate_manifest_hash(bundle_dir)
    manifest = read_manifest(bundle_dir)
    candidate_meta = required_mapping(manifest, "candidates", "manifest")
    path = validate_output_metadata(bundle_dir, candidate_meta)
    validate_candidates(path, candidate_meta)
    with path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    return rows, manifest


def full_submission_url(cik: int, accession: str) -> str:
    """Return the SEC full-submission text URL for a metadata fallback."""
    compact = accession.replace("-", "")
    return (
        f"https://www.sec.gov/Archives/edgar/data/{cik}/{compact}/"
        f"{accession}.txt"
    )


def document_member(cik: str, accession: str, filename: str) -> str:
    """Build and validate one deterministic archive member path."""
    safe_name = PurePosixPath(filename).name
    if not safe_name or safe_name != filename:
        raise ExtractionError(f"Unsicherer Dokumentname: {filename!r}")
    member = f"documents/{cik}/{accession.replace('-', '')}/{safe_name}"
    validate_zip_member(member)
    return member


def validate_zip_member(member: str) -> None:
    """Reject absolute or traversing document archive paths."""
    path = PurePosixPath(member)
    if path.is_absolute() or not path.parts or any(part in {"", ".", ".."} for part in path.parts):
        raise ExtractionError(f"Unsicherer ZIP-Pfad: {member!r}")
    if path.as_posix() != member:
        raise ExtractionError(f"Nicht-kanonischer ZIP-Pfad: {member!r}")


def request_from_group(group: list[dict]) -> DocumentRequest:
    """Collapse multiple item rows from one accession into one source request."""
    first = group[0]
    cik_int = normalize_cik(first["cik"], "Dokumentanforderung")
    primary_name = first["primary_document"]
    primary_url = first["primary_document_url"]
    fallback_url = full_submission_url(cik_int, first["accession_number"])
    fallback_name = first["accession_number"] + ".txt"
    if primary_url:
        source_url = primary_url
        kind = "primary_document"
        filename = primary_name
    else:
        source_url = fallback_url
        kind = "full_submission_fallback"
        filename = fallback_name
    item_order = {"1.03": 0, "2.04": 1, "3": 2}
    items = tuple(sorted({row["item_code"] for row in group}, key=item_order.__getitem__))
    return DocumentRequest(
        cik=f"{cik_int:010d}", entity_name=first["entity_name"],
        accession_number=first["accession_number"], filing_date=first["filing_date"],
        item_codes=items, document_kind=kind, source_url=source_url,
        zip_member=document_member(f"{cik_int:010d}", first["accession_number"], filename),
        fallback_url=fallback_url if primary_url else "",
        fallback_zip_member=(
            document_member(f"{cik_int:010d}", first["accession_number"], fallback_name)
            if primary_url else ""
        ),
    )


def build_document_requests(rows: list[dict]) -> list[DocumentRequest]:
    """Create one deterministic download request per unique filing accession."""
    groups: dict[tuple[str, str], list[dict]] = {}
    for row in rows:
        key = (row["cik"], row["accession_number"])
        groups.setdefault(key, []).append(row)
    requests = []
    for key, group in groups.items():
        stable = ("entity_name", "filing_date", "primary_document", "primary_document_url")
        if any(any(row[field] != group[0][field] for field in stable) for row in group[1:]):
            raise ExtractionError(f"Widersprüchliche Dokumentmetadaten für {key}")
        requests.append(request_from_group(group))
    requests.sort(key=lambda item: (item.cik, item.filing_date, item.accession_number))
    if len({item.zip_member for item in requests}) != len(requests):
        raise ExtractionError("Doppelte ZIP-Member in Dokumentanforderungen")
    return requests


def document_key(request: DocumentRequest) -> str:
    """Return the stable checkpoint identity for one request."""
    return f"{request.cik}/{request.accession_number}"


def document_source_identity(bundle_dir: Path, manifest: dict) -> dict:
    """Bind a resumable download run to one immutable candidate bundle."""
    manifest_path = bundle_dir / "manifest.json"
    candidate_meta = required_mapping(manifest, "candidates", "manifest")
    source_meta = required_mapping(manifest, "source", "manifest")
    return {
        "candidate_bundle": bundle_dir.name,
        "candidate_manifest_sha256": file_sha256(manifest_path),
        "candidate_csv_sha256": candidate_meta.get("sha256"),
        "source_snapshot_date": source_meta.get("snapshot_date"),
    }


def prepare_document_work(output_dir: Path, resume: bool, identity: dict) -> Path:
    """Create or validate a resumable document staging directory."""
    if output_dir.exists() or output_dir.is_symlink():
        raise ExtractionError(f"Dokument-Bundle existiert bereits: {output_dir}")
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    work_dir = output_dir.with_name(output_dir.name + ".part")
    state_path = work_dir / DOCUMENT_RUN_STATE_NAME
    if work_dir.exists():
        if not resume or work_dir.is_symlink():
            raise ExtractionError(f"Unvollständiger Dokumentlauf existiert: {work_dir}; --resume nutzen")
        try:
            existing = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ExtractionError("Download-Status für Resume ist ungültig") from exc
        if existing != identity:
            raise ExtractionError("Resume-Quelle stimmt nicht mit dem Kandidaten-Bundle überein")
        return work_dir
    work_dir.mkdir()
    (work_dir / "staging").mkdir()
    state_path.write_bytes(canonical_json_bytes(identity))
    return work_dir


def staging_path(work_dir: Path, member: str) -> Path:
    """Map one validated ZIP member to its private staging path."""
    validate_zip_member(member)
    root = work_dir / "staging"
    path = root.joinpath(*PurePosixPath(member).parts)
    if root.resolve() not in path.resolve().parents:
        raise ExtractionError(f"Staging-Pfad verlässt das Arbeitsverzeichnis: {member}")
    return path


def fallback_request(request: DocumentRequest) -> Optional[DocumentRequest]:
    """Return the full-submission fallback for a primary-document request."""
    if not request.fallback_url or not request.fallback_zip_member:
        return None
    return replace(
        request,
        document_kind="full_submission_after_primary_404",
        source_url=request.fallback_url,
        zip_member=request.fallback_zip_member,
        fallback_url="",
        fallback_zip_member="",
    )


def allowed_request_variants(request: DocumentRequest) -> list[DocumentRequest]:
    """Return primary and permitted full-submission checkpoint variants."""
    fallback = fallback_request(request)
    return [request] + ([fallback] if fallback else [])


def validate_checkpoint_record(record: dict, request: DocumentRequest, work_dir: Path) -> None:
    """Validate one completed checkpoint and its staged file."""
    if record.get("download_status") != "downloaded":
        raise ExtractionError(f"Ungültiger Checkpoint-Status für {document_key(request)}")
    variants = allowed_request_variants(request)
    matches = any(
        record.get("zip_member") == item.zip_member
        and record.get("source_url") == item.source_url
        and record.get("document_kind") == item.document_kind
        for item in variants
    )
    if not matches:
        raise ExtractionError(f"Checkpoint passt nicht zu {document_key(request)}")
    path = staging_path(work_dir, str(record["zip_member"]))
    if not path.is_file() or path.is_symlink():
        raise ExtractionError(f"Checkpoint-Datei fehlt: {path}")
    if path.stat().st_size != record.get("bytes") or file_sha256(path) != record.get("sha256"):
        raise ExtractionError(f"Checkpoint-Datei ist verändert: {path}")


def load_download_checkpoint(
    work_dir: Path, requests: list[DocumentRequest]
) -> dict[str, dict]:
    """Load and fully validate completed document downloads for resume."""
    path = work_dir / DOCUMENT_CHECKPOINT_NAME
    if not path.exists():
        return {}
    request_map = {document_key(item): item for item in requests}
    records = {}
    with path.open("r", encoding="utf-8", errors="strict") as handle:
        for line_number, line in enumerate(handle, 1):
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ExtractionError(f"Ungültiger Download-Checkpoint in Zeile {line_number}") from exc
            key = str(record.get("key") or "")
            if key not in request_map or key in records:
                raise ExtractionError(f"Unbekannter oder doppelter Checkpoint-Schlüssel: {key!r}")
            validate_checkpoint_record(record, request_map[key], work_dir)
            records[key] = record
    return records


def stream_response_body(response: object, part_path: Path) -> tuple[int, str]:
    """Stream one bounded HTTP response to disk and return size and SHA-256."""
    digest = hashlib.sha256()
    size = 0
    with part_path.open("xb") as handle:
        while True:
            chunk = response.read(DOWNLOAD_CHUNK_SIZE)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_DOCUMENT_BYTES:
                raise ExtractionError(f"SEC-Dokument überschreitet {MAX_DOCUMENT_BYTES} Bytes")
            handle.write(chunk)
            digest.update(chunk)
        handle.flush()
        os.fsync(handle.fileno())
    if size == 0:
        raise ExtractionError("SEC-Dokument ist leer")
    return size, digest.hexdigest()


def checkpoint_record(
    request: DocumentRequest, status: int, content_type: str, size: int, digest: str
) -> dict:
    """Build one successful resumable download record."""
    return {
        "key": document_key(request),
        "schema_version": SCHEMA_VERSION,
        "cik": request.cik,
        "entity_name": request.entity_name,
        "accession_number": request.accession_number,
        "filing_date": request.filing_date,
        "item_codes": "|".join(request.item_codes),
        "document_kind": request.document_kind,
        "source_url": request.source_url,
        "zip_member": request.zip_member,
        "http_status": status,
        "content_type": content_type,
        "bytes": size,
        "sha256": digest,
        "download_status": "downloaded",
    }


def download_once(
    request: DocumentRequest, target: Path, user_agent: str, timeout: float
) -> dict:
    """Download one SEC source document atomically."""
    target.parent.mkdir(parents=True, exist_ok=True)
    part_path = target.with_name(target.name + ".download")
    if part_path.exists() and not part_path.is_symlink():
        part_path.unlink()
    headers = {"User-Agent": user_agent, "Accept-Encoding": "identity"}
    http_request = Request(request.source_url, headers=headers)
    try:
        with urlopen(http_request, timeout=timeout) as response:
            status = int(getattr(response, "status", 200))
            if status != 200:
                raise ExtractionError(f"Unerwarteter HTTP-Status {status}")
            declared = response.headers.get("Content-Length")
            if declared and int(declared) > MAX_DOCUMENT_BYTES:
                raise ExtractionError(f"SEC-Dokument laut Header zu groß: {declared} Bytes")
            size, digest = stream_response_body(response, part_path)
            content_type = str(response.headers.get("Content-Type") or "").split(";", 1)[0]
        os.replace(part_path, target)
        return checkpoint_record(request, status, content_type, size, digest)
    except BaseException:
        if part_path.exists() and not part_path.is_symlink():
            part_path.unlink()
        raise


def retry_wait_seconds(attempt: int, error: BaseException) -> float:
    """Return a bounded retry delay, honoring a short Retry-After header."""
    if isinstance(error, HTTPError):
        value = error.headers.get("Retry-After")
        if value and str(value).isdigit():
            return min(float(value), 60.0)
    return min(float(2 ** attempt), 30.0)


def download_source_with_retries(
    request: DocumentRequest, work_dir: Path, args: argparse.Namespace, limiter: RateLimiter
) -> dict:
    """Download one source with bounded retries for transient network failures."""
    target = staging_path(work_dir, request.zip_member)
    last_error: Optional[BaseException] = None
    for attempt in range(1, args.retries + 1):
        limiter.wait()
        try:
            return download_once(request, target, args.user_agent, args.timeout)
        except HTTPError as exc:
            last_error = exc
            if exc.code not in RETRYABLE_HTTP_STATUS or attempt == args.retries:
                break
        except (URLError, TimeoutError) as exc:
            last_error = exc
            if attempt == args.retries:
                break
        delay = retry_wait_seconds(attempt, last_error)
        LOGGER.warning("Temporärer SEC-Fehler für %s; neuer Versuch in %.1fs", document_key(request), delay)
        time.sleep(delay)
    status = last_error.code if isinstance(last_error, HTTPError) else None
    raise DocumentDownloadError(
        f"Download fehlgeschlagen für {document_key(request)}: {last_error}", status=status
    )


def download_with_retries(
    request: DocumentRequest, work_dir: Path, args: argparse.Namespace, limiter: RateLimiter
) -> dict:
    """Use a full-submission fallback only when a primary document is absent."""
    try:
        return download_source_with_retries(request, work_dir, args, limiter)
    except DocumentDownloadError as exc:
        fallback = fallback_request(request)
        if exc.status != 404 or fallback is None:
            raise
        LOGGER.warning("Primärdokument fehlt; vollständige Submission wird genutzt: %s", document_key(request))
        return download_source_with_retries(fallback, work_dir, args, limiter)


def append_checkpoint(handle: object, record: dict, force_sync: bool) -> None:
    """Append one canonical checkpoint record and optionally force it to disk."""
    handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    handle.flush()
    if force_sync:
        os.fsync(handle.fileno())


def run_document_downloads(
    work_dir: Path, requests: list[DocumentRequest], records: dict, args: argparse.Namespace
) -> dict:
    """Download every missing source and durably checkpoint progress."""
    checkpoint_path = work_dir / DOCUMENT_CHECKPOINT_NAME
    limiter = RateLimiter(1.0 / args.requests_per_second)
    with checkpoint_path.open("a", encoding="utf-8", newline="") as handle:
        for index, request in enumerate(requests, 1):
            key = document_key(request)
            if key in records:
                continue
            record = download_with_retries(request, work_dir, args, limiter)
            records[key] = record
            append_checkpoint(handle, record, index % 10 == 0)
            if len(records) % DOCUMENT_PROGRESS_INTERVAL == 0:
                size = sum(item["bytes"] for item in records.values())
                LOGGER.info("SEC-Dokumente: %s/%s, %.1f MiB", len(records), len(requests), size / 2**20)
        handle.flush()
        os.fsync(handle.fileno())
    if len(records) != len(requests):
        raise ExtractionError("Nicht alle Dokumentanforderungen wurden abgeschlossen")
    return records


def deterministic_zip_info(member: str) -> ZipInfo:
    """Return stable ZIP metadata independent of download time and platform."""
    validate_zip_member(member)
    info = ZipInfo(member, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = ZIP_DEFLATED
    info.create_system = 3
    info.external_attr = 0o100644 << 16
    info.flag_bits |= 0x800
    return info


def package_documents(work_dir: Path, records: list[dict]) -> Path:
    """Compress staged sources into one deterministic portable ZIP."""
    final_path = work_dir / DOCUMENT_ARCHIVE_NAME
    part_path = final_path.with_name(final_path.name + ".part")
    for path in (final_path, part_path):
        if path.exists() and not path.is_symlink():
            path.unlink()
    with ZipFile(part_path, "x", compression=ZIP_DEFLATED, compresslevel=6, allowZip64=True) as archive:
        for record in sorted(records, key=lambda item: item["zip_member"]):
            source = staging_path(work_dir, record["zip_member"])
            info = deterministic_zip_info(record["zip_member"])
            with source.open("rb") as input_handle, archive.open(info, "w", force_zip64=True) as output_handle:
                shutil.copyfileobj(input_handle, output_handle, DOWNLOAD_CHUNK_SIZE)
    os.replace(part_path, final_path)
    with ZipFile(final_path) as archive:
        failure = archive.testzip()
    if failure:
        raise ExtractionError(f"CRC-Fehler im Dokument-ZIP: {failure}")
    return final_path


def document_index_row(record: dict) -> dict:
    """Remove checkpoint-only fields for the portable CSV index."""
    return {field: record[field] for field in DOCUMENT_INDEX_FIELDS}


def document_tree_sha256(records: Iterable[dict]) -> str:
    """Hash the ordered mapping from ZIP paths to uncompressed source bytes."""
    digest = hashlib.sha256()
    for record in sorted(records, key=lambda item: item["zip_member"]):
        line = f"{record['sha256']}  {record['zip_member']}\n".encode("utf-8")
        digest.update(line)
    return digest.hexdigest()


def document_manifest(
    identity: dict, args: argparse.Namespace, records: list[dict], work_dir: Path
) -> dict:
    """Build the portable document bundle manifest."""
    index_path = work_dir / DOCUMENT_INDEX_NAME
    archive_path = work_dir / DOCUMENT_ARCHIVE_NAME
    return {
        "format": DOCUMENT_FORMAT_NAME,
        "schema_version": SCHEMA_VERSION,
        "extractor_version": EXTRACTOR_VERSION,
        "source_candidate_bundle": identity,
        "retrieval": {
            "source_host": "www.sec.gov",
            "completed_date": date.today().isoformat(),
            "requests_per_second": args.requests_per_second,
            "user_agent": args.user_agent,
        },
        "documents": {
            "rows": len(records),
            "primary_documents": sum(item["document_kind"] == "primary_document" for item in records),
            "full_submission_fallbacks": sum(
                item["document_kind"].startswith("full_submission") for item in records
            ),
            "metadata_missing_fallbacks": sum(
                item["document_kind"] == "full_submission_fallback" for item in records
            ),
            "primary_404_fallbacks": sum(
                item["document_kind"] == "full_submission_after_primary_404" for item in records
            ),
            "uncompressed_bytes": sum(item["bytes"] for item in records),
            "tree_sha256": document_tree_sha256(records),
            "index": output_file_metadata(index_path),
            "archive": output_file_metadata(archive_path),
        },
        "warning_de": (
            "Die Dokumente belegen SEC-Meldungen, sind aber bis zur inhaltlichen Prüfung "
            "keine fertigen Insolvenz- oder Zahlungsausfall-Labels."
        ),
    }


def write_document_manifest(work_dir: Path, manifest: dict) -> None:
    """Write the document manifest and its SHA-256 sidecar."""
    path = work_dir / "manifest.json"
    path.write_bytes(canonical_json_bytes(manifest))
    with path.open("rb") as handle:
        os.fsync(handle.fileno())
    digest = file_sha256(path)
    sidecar = work_dir / "manifest.sha256"
    sidecar.write_text(f"{digest}  manifest.json\n", encoding="ascii")
    with sidecar.open("rb") as handle:
        os.fsync(handle.fileno())


def cleanup_document_staging(work_dir: Path) -> None:
    """Remove only resumable internals after all final artifacts verify."""
    staging = work_dir / "staging"
    if staging.is_dir() and not staging.is_symlink():
        shutil.rmtree(staging)
    for name in (DOCUMENT_CHECKPOINT_NAME, DOCUMENT_RUN_STATE_NAME):
        path = work_dir / name
        if path.is_file() and not path.is_symlink():
            path.unlink()


def clear_partial_final_artifacts(work_dir: Path) -> None:
    """Remove only known derived artifacts before a resumed finalization."""
    names = (DOCUMENT_INDEX_NAME, "manifest.json", "manifest.sha256")
    for name in names:
        path = work_dir / name
        if path.is_file() and not path.is_symlink():
            path.unlink()


def finalize_document_bundle(
    work_dir: Path, output_dir: Path, identity: dict, records: dict, args: argparse.Namespace
) -> dict:
    """Package, index, verify, and atomically publish all mirrored sources."""
    ordered = sorted(records.values(), key=lambda item: (item["cik"], item["filing_date"], item["accession_number"]))
    clear_partial_final_artifacts(work_dir)
    package_documents(work_dir, ordered)
    write_csv(work_dir / DOCUMENT_INDEX_NAME, DOCUMENT_INDEX_FIELDS, map(document_index_row, ordered))
    manifest = document_manifest(identity, args, ordered, work_dir)
    write_document_manifest(work_dir, manifest)
    validate_document_artifacts(work_dir, manifest, verify_content=True)
    cleanup_document_staging(work_dir)
    os.replace(work_dir, output_dir)
    return manifest


def validate_user_agent(value: str) -> str:
    """Require an identifiable SEC user agent with a contact address."""
    text = " ".join(value.strip().split())
    if len(text) < 10 or "@" not in text:
        raise ExtractionError("--user-agent muss Anwendung und Kontakt-E-Mail enthalten")
    return text


def download_documents(args: argparse.Namespace) -> int:
    """Mirror every unique candidate filing for completely offline review."""
    args.user_agent = validate_user_agent(args.user_agent)
    bundle_dir = args.candidate_bundle.resolve()
    output_dir = args.output_dir.resolve()
    rows, source_manifest_value = candidate_rows_for_documents(bundle_dir)
    requests = build_document_requests(rows)
    identity = document_source_identity(bundle_dir, source_manifest_value)
    work_dir = prepare_document_work(output_dir, args.resume, identity)
    records = load_download_checkpoint(work_dir, requests)
    LOGGER.info("Dokumentanforderungen: %s; bereits vorhanden: %s", len(requests), len(records))
    records = run_document_downloads(work_dir, requests, records, args)
    manifest = finalize_document_bundle(work_dir, output_dir, identity, records, args)
    LOGGER.info(
        "Offline-Dokumente erstellt: %s Dateien, %.1f MiB roh, %.1f MiB komprimiert",
        manifest["documents"]["rows"], manifest["documents"]["uncompressed_bytes"] / 2**20,
        manifest["documents"]["archive"]["bytes"] / 2**20,
    )
    return 0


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


def self_test() -> int:
    """Run isolated parsing and boundary tests without project data."""
    modern = FilingRow(
        "0000000001-24-000001", "2024-01-04", "2024-01-03",
        "2024-01-04T12:00:00.000Z", "8-K", "1.03, 2.04, 11.03", "x.htm", "test",
    )
    checks = [
        (relevant_item_codes(modern, date(2024, 1, 4)), ("1.03", "2.04"), "modern items"),
    ]
    legacy = FilingRow(
        "0000000001-04-000001", "2004-08-22", "", "", "8-K", "3", "x.htm", "test",
    )
    checks.extend(
        [
            (relevant_item_codes(legacy, date(2004, 8, 22)), ("3",), "legacy item"),
            (relevant_item_codes(legacy, ITEM_SCHEME_START), (), "item cutover"),
            (split_item_codes("1.03,2.04"), ("1.03", "2.04"), "item split"),
            (candidate_date(modern, date(2024, 1, 4)), (date(2024, 1, 3), "report_date"), "event date"),
        ]
    )
    future = FilingRow(**{**modern.__dict__, "report_date": "2024-01-05"})
    checks.append(
        (candidate_date(future, date(2024, 1, 4))[1], "filing_date_future_report_date", "future report date")
    )
    checks.append(
        (archive_urls(1800, modern.accession_number, "x.htm")[0].endswith("/x.htm"), True, "archive URL")
    )
    for actual, expected, label in checks:
        if actual != expected:
            raise ExtractionError(f"Selbsttest fehlgeschlagen ({label}): {actual!r} != {expected!r}")
    LOGGER.info("Selbsttest bestanden")
    return 0


def add_common_logging(parser: argparse.ArgumentParser) -> None:
    """Add the shared logging option to one subcommand."""
    parser.add_argument(
        "--log-level", choices=("DEBUG", "INFO", "WARNING", "ERROR"), default="INFO"
    )


def request_rate(value: str) -> float:
    """Parse a positive SEC request rate below the published limit."""
    try:
        rate = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Rate muss eine Zahl sein") from exc
    if not math.isfinite(rate) or rate <= 0 or rate > 9:
        raise argparse.ArgumentTypeError("Rate muss größer 0 und höchstens 9 sein")
    return rate


def positive_number(value: str) -> float:
    """Parse a finite strictly positive CLI number."""
    try:
        number = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Positive Zahl erwartet") from exc
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("Wert muss endlich und größer als null sein")
    return number


def positive_integer(value: str) -> int:
    """Parse a strictly positive CLI integer."""
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Positive Ganzzahl erwartet") from exc
    if number <= 0:
        raise argparse.ArgumentTypeError("Wert muss größer als null sein")
    return number


def add_extract_parser(subparsers: object, project_dir: Path) -> None:
    """Add the offline metadata extraction command."""
    data_root = project_dir / "data"
    extract = subparsers.add_parser("extract", help="SEC-Bulkarchiv offline extrahieren")
    extract.add_argument(
        "--archive",
        type=Path,
        default=data_root / "raw" / "sec" / "2026-08-07" / DEFAULT_ARCHIVE_NAME,
    )
    extract.add_argument(
        "--portable-dir", type=Path, default=data_root / "processed" / "10k" / "portable_full"
    )
    extract.add_argument("--cik-list", type=Path, help="Optionale CSV/Textdatei mit CIK statt Portable-Shards")
    extract.add_argument("--source-scope", choices=("A", "AB"), default="A")
    extract.add_argument(
        "--output-dir",
        type=Path,
        default=data_root / "processed" / "sec" / "credit_events" / "2026-08-07",
    )
    extract.add_argument("--snapshot-date", help="SEC-Snapshot als YYYY-MM-DD; sonst aus Dateiname")
    extract.add_argument("--source-last-modified", default=DEFAULT_SOURCE_LAST_MODIFIED)
    add_common_logging(extract)


def add_verify_parser(subparsers: object, project_dir: Path) -> None:
    """Add the compact metadata verification command."""
    verify = subparsers.add_parser("verify", help="Kompaktes Bundle und optional Roh-ZIP prüfen")
    verify.add_argument(
        "--bundle",
        type=Path,
        default=project_dir / "data" / "processed" / "sec" / "credit_events" / "2026-08-07",
    )
    verify.add_argument("--archive", type=Path, help="Optional auch das 1,56-GB-Roharchiv hashen")
    add_common_logging(verify)


def add_document_download_parser(subparsers: object, project_dir: Path) -> None:
    """Add the one-time online source mirroring command."""
    download = subparsers.add_parser(
        "download-documents", help="SEC-Quelldokumente einmalig für Offline-Nutzung spiegeln"
    )
    download.add_argument(
        "--candidate-bundle",
        type=Path,
        default=project_dir / "data" / "processed" / "sec" / "credit_events" / "2026-08-07",
    )
    download.add_argument(
        "--output-dir", type=Path,
        default=(
            project_dir
            / "data"
            / "processed"
            / "sec"
            / "credit_event_documents"
            / "2026-08-07"
        ),
    )
    download.add_argument(
        "--user-agent", required=True,
        help="Identifizierbare Anwendung plus Kontakt-E-Mail gemäß SEC Fair Access",
    )
    download.add_argument("--requests-per-second", type=request_rate, default=5.0)
    download.add_argument("--timeout", type=positive_number, default=60.0)
    download.add_argument("--retries", type=positive_integer, default=4)
    download.add_argument("--resume", action="store_true")
    add_common_logging(download)


def add_document_verify_parser(subparsers: object, project_dir: Path) -> None:
    """Add the fully offline document verification command."""
    verify_documents = subparsers.add_parser(
        "verify-documents", help="Offline-Dokumentpaket samt Inhalten prüfen"
    )
    verify_documents.add_argument(
        "--bundle",
        type=Path,
        default=(
            project_dir
            / "data"
            / "processed"
            / "sec"
            / "credit_event_documents"
            / "2026-08-07"
        ),
    )
    verify_documents.add_argument(
        "--skip-content-hash", action="store_true",
        help="Nur ZIP/Index-Dateihashes prüfen, nicht jedes entpackte Dokument",
    )
    add_common_logging(verify_documents)


def build_parser() -> argparse.ArgumentParser:
    """Create the command-line interface."""
    project_dir = paths.PROJECT_ROOT
    parser = argparse.ArgumentParser(
        description="Erzeugt offline nutzbare SEC-8-K-Kreditereignis-Kandidaten."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    add_extract_parser(subparsers, project_dir)
    add_verify_parser(subparsers, project_dir)
    add_document_download_parser(subparsers, project_dir)
    add_document_verify_parser(subparsers, project_dir)
    test_parser = subparsers.add_parser("self-test", help="Isolierte Parser-Grenztests ausführen")
    add_common_logging(test_parser)
    return parser


def configure_logging(level: str) -> None:
    """Configure concise deterministic console logging."""
    logging.basicConfig(level=getattr(logging, level), format="%(levelname)s %(message)s")


def main(argv: Optional[list[str]] = None) -> int:
    """Run the requested CLI action and return a process status code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(args.log_level)
    try:
        if args.command == "extract":
            return extract_bundle(args)
        if args.command == "verify":
            return verify_bundle(args)
        if args.command == "download-documents":
            return download_documents(args)
        if args.command == "verify-documents":
            return verify_document_bundle(args)
        return self_test()
    except (ExtractionError, OSError) as exc:
        LOGGER.error("%s", exc)
        return 2
    except (KeyError, TypeError, IndexError) as exc:
        LOGGER.error("Ungültige Datenstruktur: %s", exc)
        return 2


if __name__ == "__main__":
    sys.exit(main())
