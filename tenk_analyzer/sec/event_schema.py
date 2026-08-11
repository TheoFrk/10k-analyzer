"""Shared schema, models, constants, and primitive SEC event helpers."""

import hashlib
import json
import logging
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Optional


LOGGER = logging.getLogger("tenk_analyzer.sec.default_events")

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
