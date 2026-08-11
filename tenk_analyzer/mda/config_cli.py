"""Configuration fingerprints, input auditing, and command-line entry point."""

import csv
import hashlib
import json
import logging
from pathlib import Path
from typing import Optional

from .config_constants import *  # noqa: F403 - compatibility-oriented config surface
from .config_parameters import *  # noqa: F403 - fingerprint inputs
from .config_runtime import *  # noqa: F403 - CLI configuration builders


def parameter_fingerprint(parameters: dict) -> str:
    """Create a stable SHA-256 digest for a parameter mapping.

    Args:
        parameters: JSON-serializable parameter mapping.
    Returns:
        Hexadecimal SHA-256 digest.
    """
    encoded = json.dumps(parameters, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def file_sha256(path: Path) -> str:
    """Compute a streaming SHA-256 fingerprint for a local source file.

    Args:
        path: File whose bytes should be fingerprinted.
    Returns:
        Hexadecimal SHA-256 digest, or ``missing`` when absent.
    """
    if not path.is_file():
        return "missing"
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        chunk = handle.read(CHECKSUM_CHUNK_SIZE)
        while chunk:
            digest.update(chunk)
            chunk = handle.read(CHECKSUM_CHUNK_SIZE)
    return digest.hexdigest()


def ingestion_fingerprint() -> str:
    """Hash settings that define the persisted filing population.

    Args:
        None.
    Returns:
        Hexadecimal ingestion fingerprint.
    """
    parameters = ingestion_parameter_values()
    parameters.update({"schema_version": SCHEMA_VERSION, "source_order": SOURCE_ORDER})
    return parameter_fingerprint(parameters)


def feature_fingerprint() -> str:
    """Hash settings that define persisted text and relative features.

    Args:
        None.
    Returns:
        Hexadecimal feature fingerprint.
    """
    return parameter_fingerprint(feature_parameter_values())


def experiment_fingerprint(config: PipelineConfig) -> str:
    """Hash model settings without blocking safe ingestion resume.

    Args:
        config: Active pipeline configuration.
    Returns:
        Hexadecimal experiment fingerprint.
    """
    parameters = model_parameter_values()
    parameters["seed"] = config.seed
    return parameter_fingerprint(parameters)


def configuration_fingerprint(config: PipelineConfig) -> str:
    """Combine the three independently versioned configuration digests.

    Args:
        config: Active pipeline configuration.
    Returns:
        Hexadecimal overall configuration fingerprint.
    """
    # Pass 1 vergleicht nur PASS1_RESUME_FINGERPRINTS; der Seed darf Resume nicht sperren.
    fingerprints = {
        "ingestion": ingestion_fingerprint(),
        "features": feature_fingerprint(),
        "experiment": experiment_fingerprint(config),
        "lm_dictionary_sha256": file_sha256(config.paths.lm_dictionary),
    }
    return parameter_fingerprint(fingerprints)


def find_input_issues(config: PipelineConfig) -> list[str]:
    """Check input presence, exact Zenodo sizes, and dictionary headers.

    Args:
        config: Configuration whose inputs should be inspected.
    Returns:
        Human-readable validation problems; empty means success.
    """
    issues = []
    path_by_key = {
        "firm_years": config.paths.firm_years,
        "firm_years_labels": config.paths.firm_years_labels,
        "aaer_labels": config.paths.aaer_labels,
    }
    for key, path in path_by_key.items():
        if not path.is_file():
            issues.append(f"Datei fehlt: {path}")
            continue
        expected_size = ZENODO_FILES[key][1]
        if path.stat().st_size != expected_size:
            issues.append(f"Unerwartete Dateigröße: {path}")
    issues.extend(find_dictionary_issues(config.paths.lm_dictionary))
    return issues


def file_md5(path: Path) -> str:
    """Compute a streaming MD5 checksum for Zenodo integrity checks.

    Args:
        path: File whose bytes should be hashed.
    Returns:
        Lower-case hexadecimal MD5 checksum.
    """
    # MD5 dient nur dem Vergleich mit Zenodo, nicht kryptografischer Sicherheit.
    try:
        digest = hashlib.md5(usedforsecurity=False)
    except TypeError:
        digest = hashlib.md5()
    with path.open("rb") as handle:
        chunk = handle.read(CHECKSUM_CHUNK_SIZE)
        while chunk:
            digest.update(chunk)
            chunk = handle.read(CHECKSUM_CHUNK_SIZE)
    return digest.hexdigest()


def find_checksum_issues(config: PipelineConfig) -> list[str]:
    """Verify all three Zenodo files against published MD5 values.

    Args:
        config: Configuration whose Zenodo inputs should be hashed.
    Returns:
        Human-readable checksum mismatches; empty means success.
    """
    issues = []
    path_by_key = {
        "firm_years": config.paths.firm_years,
        "firm_years_labels": config.paths.firm_years_labels,
        "aaer_labels": config.paths.aaer_labels,
    }
    for key, path in path_by_key.items():
        LOGGER.info("Berechne MD5: %s", path)
        actual = file_md5(path)
        expected = ZENODO_FILES[key][2]
        if actual != expected:
            issues.append(f"MD5 stimmt nicht: {path}; ist {actual}, erwartet {expected}")
    return issues


def find_dictionary_issues(path: Path) -> list[str]:
    """Check dictionary presence and its exact current header.

    Args:
        path: Local Loughran-McDonald CSV path.
    Returns:
        Human-readable dictionary validation problems.
    """
    if not path.is_file():
        return [f"Datei fehlt: {path}"]
    try:
        with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as handle:
            headers = next(csv.reader(handle), [])
    except (OSError, csv.Error) as exc:
        return [f"Wörterbuch nicht lesbar: {path}: {exc}"]
    if tuple(headers) != LM_EXPECTED_HEADERS:
        return [f"Unerwartete Wörterbuchspalten: {path}"]
    return []


def prepare_output_directories(paths: PipelinePaths) -> None:
    """Create the explicitly configured local output directories.

    Args:
        paths: Resolved pipeline paths.
    Returns:
        None.
    """
    directories = (paths.output_dir, paths.database.parent, paths.log_file.parent)
    for directory in directories:
        directory.mkdir(parents=True, exist_ok=True)


def log_config(config: PipelineConfig) -> None:
    """Log the resolved configuration without writing project artifacts.

    Args:
        config: Configuration to display.
    Returns:
        None.
    """
    LOGGER.info("Datei A: %s", config.paths.firm_years)
    LOGGER.info("Datei B: %s", config.paths.firm_years_labels)
    LOGGER.info("AAER-Labels: %s", config.paths.aaer_labels)
    LOGGER.info("LM-Wörterbuch: %s", config.paths.lm_dictionary)
    LOGGER.info("Ausgabe: %s", config.paths.output_dir)
    LOGGER.info("SQLite: %s", config.paths.database)
    LOGGER.info("Seed: %d; Limit: %s; Resume: %s", config.seed, config.limit, config.resume)
    LOGGER.info("Ingestion-Fingerprint: %s", ingestion_fingerprint())
    LOGGER.info("Feature-Fingerprint: %s", feature_fingerprint())
    LOGGER.info("Experiment-Fingerprint: %s", experiment_fingerprint(config))
    LOGGER.info("Gesamtfingerprint (nur Audit): %s", configuration_fingerprint(config))


def main(argv: Optional[list[str]] = None) -> int:
    """Run the standalone configuration display and optional checks.

    Args:
        argv: Optional command-line arguments for tests or embedding.
    Returns:
        Process exit code; zero means the requested checks passed.
    """
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        config = build_config(args)
        if args.prepare_output:
            prepare_output_directories(config.paths)
        log_config(config)
        check_inputs = args.check_inputs or args.verify_checksums
        issues = find_input_issues(config) if check_inputs else []
        if args.verify_checksums and not issues:
            issues.extend(find_checksum_issues(config))
    except (OSError, ValueError) as exc:
        LOGGER.error("Ungültige Konfiguration: %s", exc)
        return 2
    for issue in issues:
        LOGGER.error("Eingabeprüfung: %s", issue)
    if issues:
        return 2
    if args.check_inputs or args.verify_checksums:
        LOGGER.info("Eingabeprüfung erfolgreich")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
