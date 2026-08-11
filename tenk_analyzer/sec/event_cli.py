"""Command-line interface for SEC event and source-document bundles."""

import argparse
import logging
import math
import sys
from datetime import date
from pathlib import Path
from typing import Optional

from .. import paths
from .document_bundle import download_documents
from .document_validation import verify_document_bundle
from .event_extraction import archive_urls, candidate_date, extract_bundle, relevant_item_codes
from .event_schema import (
    DEFAULT_ARCHIVE_NAME,
    DEFAULT_SOURCE_LAST_MODIFIED,
    ITEM_SCHEME_START,
    LOGGER,
    ExtractionError,
    FilingRow,
    split_item_codes,
)
from .event_validation import verify_bundle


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
