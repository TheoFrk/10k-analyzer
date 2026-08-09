"""Stream and normalize line-oriented 10-K JSON without loading whole files."""

import argparse
import html
import json
import logging
import re
import time
import unicodedata
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterator, Optional

from . import config


LOGGER = logging.getLogger(__name__)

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


def inspect_source(path: Path) -> SourceInfo:
    """Read stable source metadata without opening the full file.

    Args:
        path: Raw JSON source path.
    Returns:
        Resolved path, byte size, and nanosecond modification time.
    """
    resolved = config.normalize_path(path)
    stat_result = resolved.stat()
    if not resolved.is_file():
        raise ValueError(f"Quelle ist keine Datei: {resolved}")
    return SourceInfo(resolved, stat_result.st_size, stat_result.st_mtime_ns)


def validate_resume_offset(source: SourceInfo, start_offset: int) -> None:
    """Ensure a resume offset is an EOF or physical line boundary.

    Args:
        source: Source metadata for bounds checking.
        start_offset: Byte position of the first unread byte.
    Returns:
        None.
    """
    if start_offset < 0 or start_offset > source.size:
        raise ValueError("Resume-Offset liegt außerhalb der Quelldatei")
    if start_offset == 0 or start_offset == source.size:
        return
    with source.path.open("rb") as handle:
        handle.seek(start_offset - 1)
        previous_byte = handle.read(1)
    if previous_byte != b"\n":
        raise ValueError("Resume-Offset liegt nicht direkt hinter einer physischen Zeile")


def first_non_whitespace_byte(path: Path) -> Optional[int]:
    """Find the first non-whitespace byte after an optional UTF-8 BOM.

    Args:
        path: File to inspect from the beginning.
    Returns:
        Byte value or None for an empty/whitespace-only file.
    """
    with path.open("rb") as handle:
        prefix = handle.read(len(UTF8_BOM))
        if prefix != UTF8_BOM:
            handle.seek(0)
        chunk = handle.read(4096)
        while chunk:
            for value in chunk:
                if value not in BYTE_WHITESPACE:
                    return value
            chunk = handle.read(4096)
    return None


def last_non_whitespace_byte(path: Path, size: int) -> Optional[int]:
    """Find the last non-whitespace byte using bounded reverse reads.

    Args:
        path: File to inspect from the end.
        size: Known file size in bytes.
    Returns:
        Byte value or None for an empty/whitespace-only file.
    """
    return previous_non_whitespace_byte(path, size)


def previous_non_whitespace_byte(path: Path, end_offset: int) -> Optional[int]:
    """Find the last non-whitespace byte before a selected offset.

    Args:
        path: File to inspect backwards.
        end_offset: Exclusive upper byte boundary.
    Returns:
        Byte value or None when the prefix contains only whitespace or a BOM.
    """
    position = end_offset
    with path.open("rb") as handle:
        has_bom = handle.read(len(UTF8_BOM)) == UTF8_BOM
        while position > 0:
            read_size = min(4096, position)
            position -= read_size
            handle.seek(position)
            chunk = handle.read(read_size)
            for index in range(len(chunk) - 1, -1, -1):
                value = chunk[index]
                if value not in BYTE_WHITESPACE:
                    absolute_position = position + index
                    if has_bom and absolute_position < len(UTF8_BOM):
                        continue
                    return value
    return None


def validate_array_boundaries(source: SourceInfo) -> None:
    """Verify the source begins and ends as a complete JSON array.

    Args:
        source: Source metadata for bounded edge reads.
    Returns:
        None.
    """
    first_byte = first_non_whitespace_byte(source.path)
    last_byte = last_non_whitespace_byte(source.path, source.size)
    if first_byte != ord("["):
        raise ValueError("JSON-Quelle beginnt nicht mit '['")
    if last_byte != ord("]"):
        raise ValueError("JSON-Quelle endet nicht mit ']'")
    validate_line_ending(source.path)


def validate_line_ending(path: Path) -> None:
    """Reject line conventions that binary readline cannot stream safely.

    Args:
        path: Line-oriented JSON-array source.
    Returns:
        None.
    """
    with path.open("rb") as handle:
        prefix = handle.read(4096)
    # ANNAHME: Die Zenodo-JSONs verwenden LF oder CRLF. Bei reinem CR würde
    # binary readline die gesamte 4,9-GB-Datei als eine Zeile einlesen.
    if b"\n" not in prefix:
        raise ValueError("JSON-Quelle benötigt LF- oder CRLF-Zeilentrennung")


def simple_event(
    kind: str, source: str, line_number: int, start: int, end: int, replacements: int
) -> StreamEvent:
    """Build a non-record stream event.

    Args:
        kind: Event kind such as array_start or blank.
        source: Short source identifier.
        line_number: Physical line number.
        start: Inclusive byte offset.
        end: First unread byte offset.
        replacements: UTF-8 replacement character count.
    Returns:
        Immutable stream event.
    """
    return StreamEvent(kind, source, line_number, start, end, replacement_count=replacements)


def error_event(event: StreamEvent, code: str, message: str) -> StreamEvent:
    """Convert line metadata into a safe parse-error event.

    Args:
        event: Existing event supplying offsets and source metadata.
        code: Stable machine-readable error code.
        message: Content-free explanation.
    Returns:
        Parse-error event retaining the same byte range.
    """
    return StreamEvent(
        "parse_error",
        event.source,
        event.line_number,
        event.start_offset,
        event.end_offset,
        error_code=code,
        error_message=message,
        replacement_count=event.replacement_count,
    )


def parse_json_object(payload_text: str) -> dict:
    """Decode one JSON object and normalize decoder failures.

    Args:
        payload_text: One physical object line without its array comma.
    Returns:
        Parsed JSON object.
    """
    try:
        payload = json.loads(payload_text)
    except json.JSONDecodeError as exc:
        detail = f"JSON-Syntaxfehler Zeile {exc.lineno}, Spalte {exc.colno}: {exc.msg}"
        raise RecordDataError("invalid_json", detail) from exc
    except (ValueError, RecursionError) as exc:
        detail = f"JSON-Dekodierung fehlgeschlagen ({type(exc).__name__})"
        raise RecordDataError("invalid_json", detail) from exc
    if not isinstance(payload, dict):
        raise RecordDataError("non_object_json", "JSON-Zeile ist kein Objekt")
    return payload


def parse_physical_line(
    raw_line: bytes, source: str, line_number: int, start: int, end: int
) -> StreamEvent:
    """Parse one complete physical JSON-array line into an event.

    Args:
        raw_line: Bytes returned by exactly one readline call.
        source: Short source identifier.
        line_number: Physical line number.
        start: Inclusive byte offset.
        end: First unread byte offset.
    Returns:
        Wrapper, record, blank, or structured parse-error event.
    """
    decoded, replacements = decode_utf8_line(raw_line)
    stripped = decoded.strip().lstrip("\ufeff").strip()
    base = simple_event("blank", source, line_number, start, end, replacements)
    if not stripped:
        return base
    if stripped == "[":
        return simple_event("array_start", source, line_number, start, end, replacements)
    if stripped == "]":
        return simple_event("array_end", source, line_number, start, end, replacements)
    payload_text = stripped[:-1].rstrip() if stripped.endswith(",") else stripped
    try:
        payload = parse_json_object(payload_text)
        record = parse_filing_record(payload)
    except RecordDataError as exc:
        return error_event(base, exc.code, str(exc))
    return StreamEvent("record", source, line_number, start, end, record=record,
                       replacement_count=replacements)


def decode_utf8_line(raw_line: bytes) -> tuple[str, int]:
    """Decode one line and count only replacement marks inserted for invalid bytes.

    Args:
        raw_line: Complete physical line in bytes.
    Returns:
        Decoded text and number of inserted replacement characters.
    """
    decoded = raw_line.decode("utf-8", errors="replace")
    existing_marks = raw_line.count(UTF8_REPLACEMENT)
    inserted_marks = max(0, decoded.count("\ufffd") - existing_marks)
    return decoded, inserted_marks


def initial_array_flags(start_offset: int, state: Optional[str]) -> tuple[bool, bool]:
    """Validate a persisted checkpoint state and return its boolean flags.

    Args:
        start_offset: First unread byte offset.
        state: Persisted state after the previously consumed event.
    Returns:
        Flags indicating an open array and an already closed array.
    """
    if start_offset == 0:
        if state not in (None, ARRAY_BEFORE):
            raise ValueError("Arrayzustand passt nicht zu Resume-Offset 0")
        return False, False
    if state is None:
        raise ValueError("Resume mit Offset > 0 benötigt --start-array-state")
    if state == ARRAY_BEFORE:
        return False, False
    if state == ARRAY_INSIDE:
        return True, False
    if state == ARRAY_CLOSED:
        return False, True
    raise ValueError(f"Unbekannter Arrayzustand: {state}")


def array_state_name(inside_array: bool, array_closed: bool) -> str:
    """Convert internal array flags to the persisted checkpoint value.

    Args:
        inside_array: Whether the opening bracket has been consumed.
        array_closed: Whether the closing bracket has been consumed.
    Returns:
        Stable state name for a checkpoint.
    """
    if inside_array:
        return ARRAY_INSIDE
    if array_closed:
        return ARRAY_CLOSED
    return ARRAY_BEFORE


def enforce_array_structure(
    event: StreamEvent, inside_array: bool, array_closed: bool
) -> tuple[StreamEvent, bool, bool]:
    """Validate wrapper ordering without hiding line-level parse errors.

    Args:
        event: Parsed physical-line event.
        inside_array: Whether an opening bracket has been consumed.
        array_closed: Whether a closing bracket has been consumed.
    Returns:
        Original event and updated structure flags.
    """
    if event.kind == "blank":
        return event, inside_array, array_closed
    if event.kind == "array_start":
        if inside_array or array_closed:
            raise ValueError(f"Unerwartetes '[' in physischer Zeile {event.line_number}")
        return event, True, False
    if event.kind == "array_end":
        if not inside_array or array_closed:
            raise ValueError(f"Unerwartetes ']' in physischer Zeile {event.line_number}")
        return event, False, True
    if not inside_array:
        location = "nach Arrayende" if array_closed else "vor Arrayanfang"
        raise ValueError(f"Inhalt {location} in physischer Zeile {event.line_number}")
    return event, inside_array, array_closed


def iter_filing_events(
    path: Path, source: str, start_offset: int = 0, start_line_number: int = 0,
    start_array_state: Optional[str] = None,
) -> Iterator[StreamEvent]:
    """Yield bounded events from a line-oriented JSON array.

    Args:
        path: Raw JSON source path.
        source: Short source identifier used in audit logs.
        start_offset: First unread byte stored in a checkpoint.
        start_line_number: Number of physical lines already consumed.
        start_array_state: Persisted state from the preceding stream event.
    Returns:
        Iterator of wrapper, record, blank, and parse-error events.
    """
    source_info = inspect_source(path)
    validate_resume_offset(source_info, start_offset)
    validate_array_boundaries(source_info)
    inside_array, array_closed = initial_array_flags(start_offset, start_array_state)
    if start_offset == source_info.size and array_closed:
        return
    line_number = start_line_number
    with source_info.path.open("rb") as handle:
        handle.seek(start_offset)
        raw_line = handle.readline()
        while raw_line:
            start = handle.tell() - len(raw_line)
            end = handle.tell()
            line_number += 1
            event = parse_physical_line(raw_line, source, line_number, start, end)
            event, inside_array, array_closed = enforce_array_structure(
                event, inside_array, array_closed
            )
            state = array_state_name(inside_array, array_closed)
            event = replace(event, array_state_after=state)
            yield event
            raw_line = handle.readline()
    if not array_closed:
        raise ValueError("JSON-Quelle endete ohne abschließendes ']'")


def positive_int(value: str) -> int:
    """Parse a strictly positive command-line integer.

    Args:
        value: Argument text supplied by argparse.
    Returns:
        Positive integer.
    """
    parsed = int(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("Wert muss größer als 0 sein")
    return parsed


def nonnegative_int(value: str) -> int:
    """Parse a non-negative command-line integer.

    Args:
        value: Argument text supplied by argparse.
    Returns:
        Non-negative integer.
    """
    parsed = int(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError("Wert darf nicht negativ sein")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    """Build the standalone streaming-reader command-line parser.

    Args:
        None.
    Returns:
        Configured argument parser.
    """
    default_path = config.DEFAULT_RAW_10K_DIR / config.SOURCE_A_NAME
    parser = argparse.ArgumentParser(
        description="10-K-JSON mit einer begrenzten Streaming-Inspektion prüfen."
    )
    parser.add_argument("path", nargs="?", type=Path, default=default_path)
    parser.add_argument("--source", choices=("A", "B"))
    parser.add_argument("--start-offset", type=nonnegative_int, default=0)
    parser.add_argument("--start-line-number", type=nonnegative_int, default=0)
    parser.add_argument("--start-array-state", choices=ARRAY_STATES)
    parser.add_argument(
        "--limit", type=positive_int, default=10, help="Objektzeilen prüfen (Standard: 10)"
    )
    parser.add_argument("--clean-text", action="store_true")
    parser.add_argument("--log-level", choices=("DEBUG", "INFO", "WARNING"), default="INFO")
    return parser


def infer_source_name(path: Path, explicit_source: Optional[str]) -> str:
    """Infer source A or B from a filename unless explicitly supplied.

    Args:
        path: Selected JSON source path.
        explicit_source: Optional user-supplied source identifier.
    Returns:
        Source identifier used in events and logs.
    """
    if explicit_source:
        return explicit_source
    if path.name == config.SOURCE_B_NAME:
        return "B"
    if path.name == config.SOURCE_A_NAME:
        return "A"
    raise ValueError("Für eine unbekannte Datei muss --source A oder --source B gesetzt sein")


def update_inspection_stats(
    stats: InspectionStats, event: StreamEvent, clean_text: bool
) -> None:
    """Update standalone counters for one stream event.

    Args:
        stats: Mutable bounded counter collection.
        event: Current stream event.
        clean_text: Whether to exercise MD&A cleaning.
    Returns:
        None.
    """
    stats.events += 1
    stats.last_offset = event.end_offset
    stats.replacement_characters += event.replacement_count
    if event.kind in ("record", "parse_error"):
        stats.object_lines += 1
    if event.kind == "record":
        stats.records += 1
        if clean_text and event.record is not None:
            cleaned = clean_mda_text(event.record.mda)
            stats.table_markers += cleaned.table_marker_count
            stats.cleaned_characters += len(cleaned.text)
    elif event.kind == "parse_error":
        stats.parse_errors += 1
    elif event.kind == "array_start":
        stats.array_starts += 1
    elif event.kind == "array_end":
        stats.array_ends += 1
    elif event.kind == "blank":
        stats.blank_lines += 1


def log_event_error(event: StreamEvent) -> None:
    """Log one content-free structured reader error.

    Args:
        event: Parse-error event to report.
    Returns:
        None.
    """
    LOGGER.warning(
        "Readerfehler source=%s line=%d bytes=%d:%d code=%s detail=%s",
        event.source,
        event.line_number,
        event.start_offset,
        event.end_offset,
        event.error_code,
        event.error_message,
    )


def log_inspection_summary(
    source_info: SourceInfo, stats: InspectionStats, start_offset: int, elapsed: float
) -> None:
    """Log bounded reader counters and measured throughput.

    Args:
        source_info: Inspected source metadata.
        stats: Completed inspection counters.
        start_offset: Initial byte offset.
        elapsed: Wall-clock runtime in seconds.
    Returns:
        None.
    """
    rate, mib_per_second, remaining_hours = inspection_throughput(
        source_info, stats, start_offset, elapsed
    )
    LOGGER.info("Quelle: %s (%d Bytes)", source_info.path, source_info.size)
    LOGGER.info(
        "Objektzeilen=%d gültig=%d Fehler=%d Rate=%.1f Sätze/s",
        stats.object_lines,
        stats.records,
        stats.parse_errors,
        rate,
    )
    LOGGER.info(
        "Events=%d ArrayStart=%d ArrayEnd=%d Leer=%d Bytes=%d:%d UTF8-Ersatz=%d",
        stats.events,
        stats.array_starts,
        stats.array_ends,
        stats.blank_lines,
        start_offset,
        stats.last_offset,
        stats.replacement_characters,
    )
    LOGGER.info(
        "BereinigteZeichen=%d Tabellenmarker=%d", stats.cleaned_characters, stats.table_markers
    )
    log_inspection_throughput(mib_per_second, remaining_hours)


def log_inspection_throughput(mib_per_second: float, remaining_hours: float) -> None:
    """Log byte throughput and a reader-only remaining-time estimate.

    Args:
        mib_per_second: Processed binary mebibytes per second.
        remaining_hours: Estimated reader time for the remaining bytes.
    Returns:
        None.
    """
    LOGGER.info(
        "Reader-Durchsatz=%.2f MiB/s geschätzte Restzeit=%.3f h "
        "(ohne Merkmalsberechnung)",
        mib_per_second,
        remaining_hours,
    )


def inspection_throughput(
    source_info: SourceInfo, stats: InspectionStats, start_offset: int, elapsed: float
) -> tuple[float, float, float]:
    """Calculate reader rate, byte throughput, and a byte-based remaining time.

    Args:
        source_info: Inspected source metadata.
        stats: Completed inspection counters.
        start_offset: Initial byte offset.
        elapsed: Wall-clock runtime in seconds.
    Returns:
        Object rate, MiB per second, and estimated remaining hours.
    """
    if elapsed <= 0.0:
        return 0.0, 0.0, 0.0
    processed_bytes = max(0, stats.last_offset - start_offset)
    byte_rate = processed_bytes / elapsed
    remaining_bytes = max(0, source_info.size - stats.last_offset)
    remaining_hours = remaining_bytes / byte_rate / 3600.0 if byte_rate else 0.0
    object_rate = stats.object_lines / elapsed
    return object_rate, byte_rate / (1024.0 * 1024.0), remaining_hours


def run_inspection(args: argparse.Namespace) -> int:
    """Run a bounded standalone inspection of one raw JSON source.

    Args:
        args: Parsed standalone command-line arguments.
    Returns:
        Zero on clean input, one when record errors were observed.
    """
    source_info = inspect_source(args.path)
    validate_resume_offset(source_info, args.start_offset)
    source_name = infer_source_name(source_info.path, args.source)
    stats = InspectionStats(last_offset=args.start_offset)
    started = time.perf_counter()
    events = iter_filing_events(
        source_info.path,
        source_name,
        args.start_offset,
        args.start_line_number,
        args.start_array_state,
    )
    for event in events:
        update_inspection_stats(stats, event, args.clean_text)
        if event.kind == "parse_error":
            log_event_error(event)
        if stats.object_lines >= args.limit:
            break
    elapsed = time.perf_counter() - started
    log_inspection_summary(source_info, stats, args.start_offset, elapsed)
    return 1 if stats.parse_errors else 0


def main(argv: Optional[list[str]] = None) -> int:
    """Run the standalone reader command with safe fatal-error handling.

    Args:
        argv: Optional command-line arguments for tests or embedding.
    Returns:
        Process exit code: zero clean, one data errors, two fatal setup errors.
    """
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level), format="%(levelname)s %(message)s"
    )
    try:
        return run_inspection(args)
    except (OSError, ValueError) as exc:
        LOGGER.error("Reader abgebrochen: %s", exc)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
