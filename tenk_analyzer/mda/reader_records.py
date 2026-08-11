"""Models plus record, date, and MD&A text parsing for the streaming reader."""

import html
import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

from . import config


LOGGER = logging.getLogger("tenk_analyzer.mda.reader")

DAY_DATE_PATTERN = re.compile(r"\d{2}-\d{2}-\d{4}\Z")
MONTH_PERIOD_PATTERN = re.compile(r"\d{2}-\d{4}\Z")
DAY_MONTH_PATTERN = re.compile(r"\d{2}-\d{2}\Z")
HTML_COMMENT_PATTERN = re.compile(r"<!--.*?-->", re.DOTALL)
HTML_TAG_PATTERN = re.compile(r"</?[A-Za-z][^>]*>")
SEPARATOR_LINE_PATTERN = re.compile(r"^[ \t]*(?:-[ \t]*){4,}\r?$", re.MULTILINE)
WHITESPACE_PATTERN = re.compile(r"\s+")
BYTE_WHITESPACE = b" \t\r\n"
UTF8_BOM = b"\xef\xbb\xbf"
UTF8_REPLACEMENT = b"\xef\xbf\xbd"
ARRAY_BEFORE = "before"
ARRAY_INSIDE = "inside"
ARRAY_CLOSED = "closed"
ARRAY_STATES = (ARRAY_BEFORE, ARRAY_INSIDE, ARRAY_CLOSED)

# ANNAHME: Typografische Apostrophe sind lexikalisch mit ASCII-Apostrophen identisch;
# ohne Vereinheitlichung würde die spätere Worttokenisierung Kontraktionen aufspalten.
PUNCTUATION_TRANSLATION = str.maketrans({"‘": "'", "’": "'", "‐": "-", "‑": "-"})
FORMAT_CHARACTER_TRANSLATION = str.maketrans(
    {"\u200b": None, "\u200c": None, "\u200d": None, "\ufeff": None}
)


class RecordDataError(ValueError):
    """Represent one expected schema or field-validation problem."""

    def __init__(self, code: str, message: str) -> None:
        """Store a stable error code and content-free explanation.

        Args:
            code: Machine-readable audit counter name.
            message: Safe explanation without MD&A content.
        Returns:
            None.
        """
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class SourceInfo:
    """Describe immutable file attributes used by later checkpoint validation."""

    path: Path
    size: int
    mtime_ns: int


@dataclass(frozen=True)
class FilingRecord:
    """Represent one validated filing while its MD&A is being processed."""

    cik: int
    name: str
    city: str
    state: str
    incorp_state: str
    sic: Optional[str]
    filing_type: str
    fye: str
    filing_date: date
    reporting_date: date
    url: str
    mda: str


@dataclass(frozen=True)
class CleanedText:
    """Hold cleaned MD&A text and table-marker audit values."""

    text: str
    table_marker_count: int
    table_count: int
    unbalanced_table_markers: int


@dataclass(frozen=True)
class StreamEvent:
    """Describe one physical input line and its parsing outcome."""

    kind: str
    source: str
    line_number: int
    start_offset: int
    end_offset: int
    record: Optional[FilingRecord] = None
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    replacement_count: int = 0
    array_state_after: Optional[str] = None


@dataclass
class InspectionStats:
    """Accumulate bounded counters for the standalone reader command."""

    events: int = 0
    object_lines: int = 0
    records: int = 0
    parse_errors: int = 0
    array_starts: int = 0
    array_ends: int = 0
    blank_lines: int = 0
    replacement_characters: int = 0
    table_markers: int = 0
    cleaned_characters: int = 0
    last_offset: int = 0


def remove_format_characters(value: str) -> str:
    """Remove Unicode format characters from short metadata values.

    Args:
        value: Metadata string that may contain invisible separators.
    Returns:
        String without characters in Unicode category Cf.
    """
    characters = []
    for character in value:
        if unicodedata.category(character) != "Cf":
            characters.append(character)
    return "".join(characters)


def parse_day_date(value: str, field_name: str = "date") -> date:
    """Parse one strict SEC day date in DD-MM-YYYY format.

    Args:
        value: Date text to parse.
        field_name: Field name used in a safe error message.
    Returns:
        Parsed calendar date.
    """
    cleaned = remove_format_characters(value).strip()
    if DAY_DATE_PATTERN.fullmatch(cleaned) is None:
        raise ValueError(f"{field_name}: Format muss DD-MM-YYYY sein")
    try:
        return datetime.strptime(cleaned, "%d-%m-%Y").date()
    except ValueError as exc:
        raise ValueError(f"{field_name}: ungültiges Kalenderdatum") from exc


def parse_month_period(value: str) -> tuple[date, date]:
    """Convert a strict MM-YYYY value to its inclusive month interval.

    Args:
        value: Month period in MM-YYYY format.
    Returns:
        First and last calendar day of the month.
    """
    cleaned = remove_format_characters(value).strip()
    if MONTH_PERIOD_PATTERN.fullmatch(cleaned) is None:
        raise ValueError("Monatsperiode: Format muss MM-YYYY sein")
    month = int(cleaned[:2])
    year = int(cleaned[3:])
    try:
        first_day = date(year, month, 1)
    except ValueError as exc:
        raise ValueError("Monatsperiode: ungültiger Kalendermonat") from exc
    next_month = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    return first_day, next_month - timedelta(days=1)


def parse_day_month(value: str) -> tuple[int, int]:
    """Parse a strict fiscal year-end value in DD-MM format.

    Args:
        value: Fiscal year-end text.
    Returns:
        Day and month as integers.
    """
    cleaned = remove_format_characters(value).strip()
    if DAY_MONTH_PATTERN.fullmatch(cleaned) is None:
        raise ValueError("fye: Format muss DD-MM sein")
    day = int(cleaned[:2])
    month = int(cleaned[3:])
    try:
        date(2000, month, day)
    except ValueError as exc:
        raise ValueError("fye: ungültiger Kalendertag") from exc
    return day, month


def parse_iso_datetime(value: str, field_name: str = "dateTime") -> datetime:
    """Parse an ISO timestamp after removing hidden format marks.

    Args:
        value: ISO-8601 timestamp, optionally ending in Z.
        field_name: Field name used in a safe error message.
    Returns:
        Parsed datetime, preserving whether the source supplied a timezone.
    """
    cleaned = remove_format_characters(value).strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValueError(f"{field_name}: ungültiger ISO-Zeitstempel") from exc
    # ANNAHME: Bei naiven AAER-Zeitstempeln ist der angegebene Kalendertag maßgeblich;
    # die spätere Leakage-Prüfung ist ohnehin nur auf Tagesebene möglich.
    return parsed


def fiscal_year_bounds(reporting_date: date) -> tuple[date, date]:
    """Build the approved twelve-month fiscal interval ending on a report date.

    Args:
        reporting_date: Inclusive fiscal year-end date.
    Returns:
        Inclusive fiscal year start and end dates.
    """
    try:
        prior_anniversary = reporting_date.replace(year=reporting_date.year - 1)
    except ValueError:
        prior_anniversary = date(reporting_date.year - 1, 2, 28)
    return prior_anniversary + timedelta(days=1), reporting_date


def text_field(payload: dict, field_name: str, required: bool = False) -> str:
    """Read and normalize one string metadata field.

    Args:
        payload: Parsed JSON object.
        field_name: Field to retrieve.
        required: Whether an empty or absent value is invalid.
    Returns:
        Trimmed metadata string.
    """
    if field_name not in payload or payload[field_name] is None:
        if required:
            raise RecordDataError(f"missing_{field_name}", f"Pflichtfeld fehlt: {field_name}")
        return ""
    value = payload[field_name]
    if not isinstance(value, str):
        raise RecordDataError(f"invalid_{field_name}_type", f"Feld ist kein String: {field_name}")
    cleaned = remove_format_characters(value).strip()
    if required and not cleaned:
        raise RecordDataError(f"empty_{field_name}", f"Pflichtfeld ist leer: {field_name}")
    return cleaned


def parse_cik(payload: dict) -> int:
    """Read a strictly positive integer CIK from a JSON object.

    Args:
        payload: Parsed JSON object.
    Returns:
        Positive integer company identifier.
    """
    if "cik" not in payload:
        raise RecordDataError("missing_cik", "Pflichtfeld fehlt: cik")
    value = payload["cik"]
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise RecordDataError("invalid_cik", "cik muss eine positive Ganzzahl sein")
    return value


def parse_record_date(payload: dict, field_name: str) -> date:
    """Read one required filing date with a field-specific error code.

    Args:
        payload: Parsed JSON object.
        field_name: Date field to parse.
    Returns:
        Parsed date.
    """
    value = text_field(payload, field_name, required=True)
    try:
        return parse_day_date(value, field_name)
    except ValueError as exc:
        raise RecordDataError(f"invalid_{field_name}", str(exc)) from exc


def parse_mda(payload: dict) -> str:
    """Read the current MD&A without copying or trimming its content.

    Args:
        payload: Parsed JSON object.
    Returns:
        Raw MD&A string for immediate processing.
    """
    if "mda" not in payload or payload["mda"] is None:
        raise RecordDataError("missing_mda", "Pflichtfeld fehlt: mda")
    value = payload["mda"]
    if not isinstance(value, str):
        raise RecordDataError("invalid_mda_type", "mda ist kein String")
    return value


def parse_filing_record(payload: dict) -> FilingRecord:
    """Validate and normalize one parsed filing object.

    Args:
        payload: JSON object from one physical source line.
    Returns:
        Validated filing record.
    """
    fye = text_field(payload, "fye")
    if fye:
        try:
            parse_day_month(fye)
        except ValueError as exc:
            raise RecordDataError("invalid_fye", str(exc)) from exc
    sic = text_field(payload, "sic") or None
    return FilingRecord(
        cik=parse_cik(payload),
        name=text_field(payload, "name"),
        city=text_field(payload, "city"),
        state=text_field(payload, "state"),
        incorp_state=text_field(payload, "incorp_state"),
        sic=sic,
        filing_type=text_field(payload, "filing_type", required=True).upper(),
        fye=fye,
        filing_date=parse_record_date(payload, "filing_date"),
        reporting_date=parse_record_date(payload, "reporting_date"),
        url=text_field(payload, "url"),
        mda=parse_mda(payload),
    )

def clean_mda_text(text: str) -> CleanedText:
    """Clean known extraction artifacts while preserving table content.

    Args:
        text: Raw MD&A text from one filing.
    Returns:
        Cleaned text and table-marker audit counts.
    """
    start_count = text.count(config.TABLE_MARKERS[0])
    end_count = text.count(config.TABLE_MARKERS[1])
    # ANNAHME: Verbliebene Tags und Kommentare sind Extraktionsartefakte; würden sie
    # erhalten, gingen Tag-Namen fälschlich als Wörter in die Textmerkmale ein.
    cleaned = html.unescape(text)
    # ANNAHME: NFKC und typografische Varianten ändern hier keine Fachbedeutung;
    # ohne Normalisierung würden gleiche Wörter unterschiedliche Tokens erzeugen.
    cleaned = unicodedata.normalize("NFKC", cleaned)
    cleaned = cleaned.translate(PUNCTUATION_TRANSLATION)
    cleaned = cleaned.translate(FORMAT_CHARACTER_TRANSLATION)
    for marker in config.TABLE_MARKERS:
        cleaned = cleaned.replace(marker, " ")
    cleaned = HTML_COMMENT_PATTERN.sub(" ", cleaned)
    cleaned = HTML_TAG_PATTERN.sub(" ", cleaned)
    cleaned = SEPARATOR_LINE_PATTERN.sub(" ", cleaned)
    cleaned = WHITESPACE_PATTERN.sub(" ", cleaned).strip()
    return CleanedText(
        text=cleaned,
        table_marker_count=start_count + end_count,
        table_count=start_count,
        unbalanced_table_markers=abs(start_count - end_count),
    )
