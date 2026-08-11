"""Resolved pipeline paths, runtime options, and their validation."""

import argparse
import ctypes
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .config_constants import *  # noqa: F403 - shared versioned configuration


@dataclass(frozen=True)
class PipelinePaths:
    """Hold all input and output paths used by the pipeline."""

    data_dir: Path
    firm_years: Path
    firm_years_labels: Path
    aaer_labels: Path
    lm_dictionary: Path
    output_dir: Path
    database: Path
    log_file: Path


@dataclass(frozen=True)
class PipelineConfig:
    """Hold resolved paths and run-specific options."""

    paths: PipelinePaths
    seed: int
    limit: Optional[int]
    resume: bool


def normalize_path(path: Path) -> Path:
    """Return an absolute normalized path.

    Args:
        path: User-supplied or default filesystem path.
    Returns:
        Absolute path without requiring the target to exist.
    """
    return path.expanduser().resolve(strict=False)


def default_lm_dictionary_path(data_dir: Path) -> Path:
    """Select the official or generic supported dictionary filename.

    Args:
        data_dir: Directory containing locally supplied inputs.
    Returns:
        Existing supported dictionary path or the official current default.
    """
    for file_name in LM_FILE_CANDIDATES:
        candidate = data_dir / file_name
        if candidate.is_file():
            return candidate
    return data_dir / LM_FILE_NAME


def is_windows_remote_drive(path: Path) -> bool:
    """Detect Windows drives mapped to a remote share.

    Args:
        path: Output path whose drive should be inspected.
    Returns:
        True for a Windows DRIVE_REMOTE result.
    """
    if os.name != "nt" or not path.drive:
        return False
    root = f"{path.drive}\\"
    try:
        root_pointer = ctypes.c_wchar_p(root)
        return ctypes.windll.kernel32.GetDriveTypeW(root_pointer) == 4
    except (AttributeError, OSError) as exc:
        LOGGER.warning("Windows-Laufwerkstyp nicht bestimmbar: %s", exc)
        return False


def is_synced_or_network_path(path: Path) -> bool:
    """Detect common synchronized or network path forms.

    Args:
        path: Output path to inspect.
    Returns:
        True when the path is likely synchronized or remote.
    """
    path_text = str(path).casefold()
    if path_text.startswith("\\\\"):
        return True
    if is_windows_remote_drive(path):
        return True
    for marker in SYNC_PATH_MARKERS:
        if marker in path_text:
            return True
    return False


def add_path_arguments(parser: argparse.ArgumentParser) -> None:
    """Add path overrides to an argument parser.

    Args:
        parser: Parser receiving the path arguments.
    Returns:
        None.
    """
    parser.add_argument(
        "--data-dir",
        type=Path,
        help=(
            "Legacy: gemeinsamer flacher Eingabeordner; ohne Angabe werden "
            "data/raw und data/reference verwendet"
        ),
    )
    parser.add_argument("--firm-years", type=Path, help="Pfad zu firm_years.json")
    parser.add_argument("--firm-years-labels", type=Path, help="Pfad zur ergänzenden JSON-Datei")
    parser.add_argument("--aaer-labels", type=Path, help="Pfad zu aaer_mark5.csv")
    parser.add_argument("--lm-dictionary", type=Path, help="Pfad zum LM-Wörterbuch")
    parser.add_argument("--output-dir", type=Path, help="Lokaler Ausgabeordner")
    parser.add_argument("--database", type=Path, help="Optionaler SQLite-Pfad")
    parser.add_argument("--log-file", type=Path, help="Optionaler Logdateipfad")


def add_run_arguments(parser: argparse.ArgumentParser) -> None:
    """Add run controls to an argument parser.

    Args:
        parser: Parser receiving run-control arguments.
    Returns:
        None.
    """
    parser.add_argument("--seed", type=int, default=RANDOM_SEED, help="Reproduzierbarer Seed")
    parser.add_argument("--limit", type=int, help="Gesamtlimit, hälftig auf A und B verteilt")
    parser.add_argument(
        "--resume", action="store_true", help="Von konsistentem Checkpoint fortsetzen"
    )
    parser.add_argument("--check-inputs", action="store_true", help="Größen und CSV-Header prüfen")
    parser.add_argument(
        "--verify-checksums", action="store_true", help="Zusätzlich Zenodo-MD5 prüfen"
    )
    parser.add_argument(
        "--prepare-output", action="store_true", help="Lokale Ausgabeordner anlegen"
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the standalone configuration command-line parser.

    Args:
        None.
    Returns:
        Parser supporting path checks and configuration display.
    """
    parser = argparse.ArgumentParser(
        description="Zentrale Konfiguration der 10-K-MD&A-Screening-Pipeline."
    )
    add_path_arguments(parser)
    add_run_arguments(parser)
    return parser


def build_paths(args: argparse.Namespace) -> PipelinePaths:
    """Resolve defaults and explicit path overrides.

    Args:
        args: Parsed command-line arguments.
    Returns:
        Fully resolved pipeline paths.
    """
    data_dir = normalize_path(args.data_dir or DEFAULT_DATA_DIR)
    raw_10k_dir = data_dir if args.data_dir is not None else DEFAULT_RAW_10K_DIR
    aaer_dir = data_dir if args.data_dir is not None else DEFAULT_AAER_DIR
    lm_dir = data_dir if args.data_dir is not None else DEFAULT_LM_DIR
    output_dir = normalize_path(args.output_dir or DEFAULT_OUTPUT_DIR)
    database_name = DEFAULT_SMOKE_DATABASE_NAME if args.limit else DEFAULT_DATABASE_NAME
    return PipelinePaths(
        data_dir=data_dir,
        firm_years=normalize_path(args.firm_years or raw_10k_dir / SOURCE_A_NAME),
        firm_years_labels=normalize_path(args.firm_years_labels or raw_10k_dir / SOURCE_B_NAME),
        aaer_labels=normalize_path(args.aaer_labels or aaer_dir / AAER_FILE_NAME),
        lm_dictionary=normalize_path(
            args.lm_dictionary or default_lm_dictionary_path(lm_dir)
        ),
        output_dir=output_dir,
        database=normalize_path(args.database or output_dir / database_name),
        log_file=normalize_path(args.log_file or output_dir / DEFAULT_LOG_NAME),
    )


def build_config(args: argparse.Namespace) -> PipelineConfig:
    """Create and validate a pipeline configuration.

    Args:
        args: Parsed command-line arguments.
    Returns:
        Immutable validated configuration.
    """
    config = PipelineConfig(
        paths=build_paths(args),
        seed=args.seed,
        limit=args.limit,
        resume=args.resume,
    )
    validate_config(config)
    return config


def validate_config(config: PipelineConfig) -> None:
    """Reject unsafe paths and inconsistent run options.

    Args:
        config: Configuration to validate.
    Returns:
        None.
    """
    if config.limit is not None and config.limit < 2:
        raise ValueError("--limit muss mindestens 2 sein, damit beide Quellen getestet werden")
    output_paths = (config.paths.output_dir, config.paths.database, config.paths.log_file)
    for output_path in output_paths:
        if is_synced_or_network_path(output_path):
            raise ValueError(f"Ausgabepfad ist synchronisiert oder remote: {output_path}")
    input_paths = (
        config.paths.firm_years,
        config.paths.firm_years_labels,
        config.paths.aaer_labels,
        config.paths.lm_dictionary,
    )
    if len(set(input_paths)) != len(input_paths):
        raise ValueError("Die vier Eingabepfade müssen verschieden sein")
    output_files = (config.paths.database, config.paths.log_file)
    if len(set(output_files)) != len(output_files):
        raise ValueError("SQLite- und Logdatei dürfen nicht identisch sein")
    protected_paths = set(input_paths)
    protected_paths.add(config.paths.output_dir)
    for output_file in output_files:
        if output_file in protected_paths:
            raise ValueError(f"Ausgabedatei kollidiert mit geschütztem Pfad: {output_file}")
    if config.paths.output_dir in set(input_paths):
        raise ValueError("Der Ausgabeordner darf keine Eingabedatei sein")
