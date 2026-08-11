"""Inspection statistics and command-line interface for the streaming reader."""

import argparse
import logging
import time
from pathlib import Path
from typing import Optional

from . import config
from .reader_records import (
    ARRAY_STATES,
    LOGGER,
    InspectionStats,
    SourceInfo,
    StreamEvent,
    clean_mda_text,
)
from .reader_stream import inspect_source, iter_filing_events, validate_resume_offset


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
