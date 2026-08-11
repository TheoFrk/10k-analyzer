"""Bounded byte-stream and line-oriented JSON-array parsing."""

import json
from dataclasses import replace
from pathlib import Path
from typing import Iterator, Optional

from . import config
from .reader_records import (
    ARRAY_BEFORE,
    ARRAY_CLOSED,
    ARRAY_INSIDE,
    BYTE_WHITESPACE,
    UTF8_BOM,
    UTF8_REPLACEMENT,
    RecordDataError,
    SourceInfo,
    StreamEvent,
    parse_filing_record,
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
