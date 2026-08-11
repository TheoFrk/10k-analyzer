"""Command-line parsing and orchestration for portable 10-K bundles."""

import argparse
import logging
import time
from pathlib import Path
from typing import Optional

from . import config
from .portable_conversion import (
    acquire_lock,
    convert_all_sources,
    load_or_create_checkpoint,
    prepare_output_directory,
    prepare_shard_directory,
    release_lock,
)
from .portable_core import (
    ConversionError,
    build_source_specs,
    conversion_fingerprint,
    conversion_options,
)
from .portable_manifest import (
    build_manifest,
    finalize_bundle,
    remove_completed_checkpoint,
)
from .portable_verification import verify_bundle


LOGGER = logging.getLogger("tenk_analyzer.mda.portable")


def positive_int(value: str) -> int:
    """Parse a strictly positive command-line integer."""
    parsed = int(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("Wert muss größer als 0 sein")
    return parsed


def compression_level(value: str) -> int:
    """Parse a gzip compression level from zero through nine."""
    parsed = int(value)
    if parsed < 0 or parsed > 9:
        raise argparse.ArgumentTypeError("gzip-Level muss zwischen 0 und 9 liegen")
    return parsed


def add_conversion_arguments(parser: argparse.ArgumentParser) -> None:
    """Add portable conversion options to one subcommand parser."""
    source_group = parser.add_mutually_exclusive_group(required=True)
    source_group.add_argument("--sources", nargs="+", choices=config.SOURCE_ORDER)
    source_group.add_argument(
        "--json-only", action="store_true", help="Nur die Hauptdatei A konvertieren"
    )
    parser.add_argument(
        "--firm-years",
        type=Path,
        default=config.DEFAULT_RAW_10K_DIR / config.SOURCE_A_NAME,
    )
    parser.add_argument(
        "--firm-years-labels",
        type=Path,
        default=config.DEFAULT_RAW_10K_DIR / config.SOURCE_B_NAME,
    )
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument(
        "--target-mib", type=positive_int, default=config.PORTABLE_TARGET_MIB
    )
    parser.add_argument(
        "--max-records", type=positive_int, default=config.PORTABLE_MAX_RECORDS
    )
    parser.add_argument(
        "--compression-level",
        type=compression_level,
        default=config.PORTABLE_GZIP_LEVEL,
    )
    parser.add_argument("--limit", type=positive_int, help="Datensätze je Quelle")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--verify-after", action="store_true")
    parser.add_argument("--skip-source-md5", action="store_true")
    parser.add_argument("--allow-custom-sources", action="store_true")
    parser.add_argument("--clear-stale-lock", action="store_true")


def build_parser() -> argparse.ArgumentParser:
    """Build the converter and verifier command-line parser."""
    parser = argparse.ArgumentParser(
        description="10-K-JSON verlustfrei in portable gzip-JSONL-Shards konvertieren."
    )
    parser.add_argument(
        "--log-level", choices=("DEBUG", "INFO", "WARNING"), default="INFO"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    convert_parser = commands.add_parser("convert", help="Portables Bundle erzeugen")
    add_conversion_arguments(convert_parser)
    verify_parser = commands.add_parser(
        "verify", help="Portables Bundle vollständig prüfen"
    )
    verify_parser.add_argument("manifest", type=Path)
    verify_parser.add_argument("--allow-sample", action="store_true")
    return parser


def normalize_sources(values: list[str]) -> tuple[str, ...]:
    """Normalize source selection to the fixed provenance order."""
    selected = set(values)
    if len(selected) != len(values):
        raise ConversionError("Quellen dürfen nicht doppelt angegeben werden")
    if selected == {"A"}:
        return ("A",)
    if selected == {"A", "B"}:
        return config.SOURCE_ORDER
    raise ConversionError("Erlaubt sind nur --sources A oder --sources A B")


def default_output_dir(sources: tuple[str, ...], limit: Optional[int]) -> Path:
    """Choose a non-overlapping default bundle directory."""
    name = (
        config.PORTABLE_A_ONLY_DIR_NAME
        if sources == ("A",)
        else config.PORTABLE_FULL_DIR_NAME
    )
    if limit is not None:
        name += "_sample"
    return config.DEFAULT_PROCESSED_10K_DIR / name


def validate_conversion_arguments(args: argparse.Namespace) -> tuple[str, ...]:
    """Validate cross-option constraints before any output mutation."""
    sources = ("A",) if args.json_only else normalize_sources(args.sources)
    if args.skip_source_md5 and args.limit is None:
        raise ConversionError("--skip-source-md5 ist nur für einen --limit-Test erlaubt")
    return sources


def run_conversion(args: argparse.Namespace) -> int:
    """Create, finalize, and optionally verify one portable bundle."""
    sources = validate_conversion_arguments(args)
    requested_output = args.output_dir or default_output_dir(sources, args.limit)
    if requested_output.is_symlink():
        raise ConversionError(
            f"Ausgabeordner darf kein symbolischer Link sein: {requested_output}"
        )
    output_dir = config.normalize_path(requested_output)
    specs = build_source_specs(args, sources)
    options = conversion_options(args, sources)
    fingerprint = conversion_fingerprint(specs, options)
    prepare_output_directory(output_dir, args.resume, args.clear_stale_lock)
    lock_path = acquire_lock(output_dir)
    started = time.perf_counter()
    issues = []
    try:
        checkpoint = load_or_create_checkpoint(
            output_dir, specs, options, fingerprint, args.resume
        )
        prepare_shard_directory(output_dir)
        convert_all_sources(specs, checkpoint, output_dir, options)
        manifest = build_manifest(specs, checkpoint, options)
        manifest_path = finalize_bundle(output_dir, manifest)
        if args.verify_after:
            issues = verify_bundle(manifest_path, allow_sample=args.limit is not None)
        if not issues:
            remove_completed_checkpoint(output_dir)
    finally:
        release_lock(lock_path)
    elapsed = time.perf_counter() - started
    LOGGER.info("Konvertierung abgeschlossen in %.1f Sekunden: %s", elapsed, manifest_path)
    for issue in issues:
        LOGGER.error("Bundle-Prüfung: %s", issue)
    return 1 if issues else 0


def run_verification(args: argparse.Namespace) -> int:
    """Run the standalone read-only bundle verification command."""
    issues = verify_bundle(args.manifest, args.allow_sample)
    for issue in issues:
        LOGGER.error("Bundle-Prüfung: %s", issue)
    if issues:
        return 1
    LOGGER.info("Bundle vollständig verifiziert: %s", args.manifest)
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    """Run a converter subcommand with safe fatal-error handling."""
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level), format="%(levelname)s %(message)s"
    )
    try:
        if args.command == "convert":
            return run_conversion(args)
        return run_verification(args)
    except (OSError, ConversionError, KeyError, TypeError, ValueError) as exc:
        LOGGER.error("Konverter abgebrochen: %s", exc)
        return 2


__all__ = (
    "add_conversion_arguments",
    "build_parser",
    "compression_level",
    "default_output_dir",
    "main",
    "normalize_sources",
    "positive_int",
    "run_conversion",
    "run_verification",
    "validate_conversion_arguments",
)
