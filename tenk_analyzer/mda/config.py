"""Central, standard-library-only configuration for the 10-K screening pipeline."""

import argparse
import csv
import ctypes
import hashlib
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .. import paths


LOGGER = logging.getLogger(__name__)

PROJECT_NAME = "10k_mda_screening"
SCHEMA_VERSION = 1
FEATURE_VERSION = "1.0.0"
READER_VERSION = "binary_line_json_array_checkpoint_state_v2"
DATE_PARSER_VERSION = "strict_sec_dates_v1"
TEXT_CLEANING_VERSION = "html_entities_tags_separators_nfkc_v1"
PORTABLE_FORMAT_NAME = "10k_mda_jsonl_gzip_shards"
PORTABLE_FORMAT_VERSION = 1
CONVERTER_VERSION = "1.0.0"
RANDOM_SEED = 20250317

PROJECT_DIR = paths.PROJECT_ROOT
LOCAL_WORK_DIR = Path.home() / "10k_ml_analysis_data"
DEFAULT_DATA_DIR = paths.DATA_ROOT
DEFAULT_RAW_10K_DIR = paths.RAW_10K_DIR
DEFAULT_AAER_DIR = paths.AAER_REFERENCE_DIR
DEFAULT_LM_DIR = paths.LM_REFERENCE_DIR
DEFAULT_PROCESSED_10K_DIR = paths.PROCESSED_10K_DIR
DEFAULT_OUTPUT_DIR = LOCAL_WORK_DIR / "out"
DEFAULT_DATABASE_NAME = "features.sqlite3"
DEFAULT_SMOKE_DATABASE_NAME = "features_smoke.sqlite3"
DEFAULT_LOG_NAME = "pipeline.log"

SOURCE_A_NAME = "firm_years.json"
SOURCE_B_NAME = "firm_years_labels.json"
AAER_FILE_NAME = "aaer_mark5.csv"
LM_FILE_NAME = "Loughran-McDonald_MasterDictionary_1993-2025.csv"
LM_GENERIC_FILE_NAME = "LoughranMcDonald_MasterDictionary.csv"
LM_FILE_CANDIDATES = (LM_FILE_NAME, LM_GENERIC_FILE_NAME)
SOURCE_ORDER = ("A", "B")
CHECKSUM_CHUNK_SIZE = 4 * 1024 * 1024
PASS1_RESUME_FINGERPRINTS = ("ingestion", "features", "lm_dictionary_sha256")
PORTABLE_TARGET_MIB = 64
PORTABLE_MAX_RECORDS = 1_000
PORTABLE_GZIP_LEVEL = 6
PORTABLE_FULL_DIR_NAME = "portable_full"
PORTABLE_A_ONLY_DIR_NAME = "portable_a_only"

ZENODO_RECORD_ID = "17121948"
ZENODO_DOI = "10.5281/zenodo.17121948"
ZENODO_VERSION = "1.0.0"
ZENODO_FILES = {
    "firm_years": (SOURCE_A_NAME, 4_907_792_075, "0cb5cf3253e3d7e1c84cb604e819da9f"),
    "firm_years_labels": (
        SOURCE_B_NAME,
        715_865_218,
        "ebb7dd91abc5c6071cd9c544b7e4b8ee",
    ),
    "aaer_labels": (AAER_FILE_NAME, 178_477, "bc525d3dbe1a837fd2776e953d1f18de"),
}

LM_RELEASE = "1993-2025"
LM_EXPECTED_HEADERS = (
    "Word",
    "Seq_num",
    "Word Count",
    "Word Proportion",
    "Average Proportion",
    "Std Dev",
    "Doc Count",
    "Negative",
    "Positive",
    "Uncertainty",
    "Litigious",
    "Strong_Modal",
    "Weak_Modal",
    "Constraining",
    "Complexity",
    "Syllables",
    "Source",
)
LM_CATEGORIES = (
    "negative",
    "positive",
    "uncertainty",
    "litigious",
    "constraining",
    "weak_modal",
    "strong_modal",
)

MIN_MDA_WORDS = 200
AMENDMENT_SUFFIX = "/A"
COMMIT_INTERVAL = 500
SMOKE_SOURCE_SHARE = (0.5, 0.5)
AAER_CIK_ABORT_MIN = 450
RAW_LABEL_RATE_ABORT_MIN = 0.015
EXPECTED_LABEL_RATE_RANGE = (0.02, 0.03)
EXPECTED_MERGED_RECORD_RANGE = (89_000, 95_000)
DUPLICATE_CONFLICT_ABORT_RATE = 0.01
DEDUPLICATION_KEY = ("cik", "reporting_date")
CANONICAL_FILING_RULE = "earliest_filing_date"
DUPLICATE_TEXT_CONFLICT_WINNER = "A"

FRAUD_START_BOUNDARY = "first_day_of_month"
FRAUD_END_BOUNDARY = "last_day_of_month"
FISCAL_YEAR_METHOD = "twelve_months_ending_reporting_date"
FRAUD_END_MONTH_MATCH = "any_fiscal_year_overlap"
MAIN_LABEL_TYPES = ("fsf", "amis", "corruption")
EXCLUDE_POST_AAER_FILINGS = True
# ANNAHME: Bei mehreren passenden Perioden ist die früheste AAER-Veröffentlichung
# die konservative Informationsgrenze; eine spätere Wahl ließe bekannte Fälle im Bestand.
POST_AAER_MATCH_RULE = "earliest_datetime_of_matching_periods"
REVOKED_IS_EXCLUSION = False
DESCRIBE_REVOKED = True
REVOKED_DISTANCE_REFERENCE = "last_filing_date"

TOKEN_PATTERN = r"[A-Za-z]+(?:'[A-Za-z]+)?|\$?(?:\d+(?:[.,]\d+)*)%?"
TABLE_MARKERS = ("##TABLE_START", "##TABLE_END")
SHINGLE_SIZE = 4
SKETCH_SIZE = 128
TOKEN_HASH_CACHE_SIZE = 200_000
SYLLABLE_CACHE_SIZE = 200_000
TOKEN_HASH_ALGORITHM = "zlib_crc32_utf8_v1"
SHINGLE_HASH_ALGORITHM = "fnv1a64_over_four_crc32_v1"
SHINGLE_HASH_OFFSET = 14_695_981_039_346_656_037
SHINGLE_HASH_MULTIPLIER = 1_099_511_628_211
SHINGLE_HASH_MASK = (1 << 64) - 1
SKETCH_ESTIMATOR = "bottom_k_union_membership_v1"
TTR_WINDOW_WORDS = 1_000
TTR_WINDOW_RULE = "first_alphabetic_tokens"
TABLE_CONTENT_POLICY = "retain_content_remove_markers"
TABLE_FEATURES = ("marker_count", "marker_density_per_1000_words")
TONE_EMPTY_VALUE = 0.0
TONE_EMPTY_INDICATOR = True
SELF_REFERENCE_FEATURES = ("personal_rate", "institutional_rate", "rate_difference")
PEER_MIN_SIZE = 20
PEER_MODES = ("same_year_leave_one_out", "prior_year")
PEER_FEATURE_GROUPS = ("A", "B", "C", "D")
PEER_POPULATION = "eligible_after_required_filters"
PEER_STANDARD_DEVIATION = "leave_one_out_sample"
HISTORY_PREVIOUS_RULE = "exact_previous_reporting_year"
HISTORY_DELTA_RULE = "signed_absolute_difference"
HISTORY_MISSING_RULE = "separate_woe_bin"
PRIOR_FILING_COUNT_SCOPE = "earlier_eligible_filings"

PERSONAL_REFERENCES = ("we", "our", "us")
INSTITUTIONAL_REFERENCES = ("the company", "management")
HEDGE_TERMS = (
    "approximately",
    "substantially",
    "generally",
    "primarily",
    "certain",
    "may",
    "could",
)
CAUSAL_PHRASES = ("due to", "as a result of", "attributable to")

# ANNAHME: Diese Listen operationalisieren Zeitbezug ohne linguistische Bibliothek;
# unvollständige Listen schwächen das Merkmal, verändern aber keine anderen Gruppen.
FUTURE_TERMS = ("will", "shall", "expect", "expects", "expected", "anticipate", "plan")
PAST_TERMS = ("was", "were", "had", "did", "previously", "prior", "historically")
PASSIVE_PROXY_PATTERN = (
    r"\b(?:am|is|are|was|were|be|been|being)\s+"
    r"(?:[a-z]+\s+){0,2}(?:[a-z]+(?:ed|en)|known|made|paid|sold|shown|held|given)\b"
)

TRAIN_END_YEAR = 2008
TEST_YEAR = 2011
ROLLING_GAP_YEARS = 3
ROLLING_LAST_TEST_YEAR = 2018
INNER_VALIDATION_GAP_YEARS = 3
INNER_VALIDATION_LAST_YEAR = TRAIN_END_YEAR
TRAIN_TEST_FIRM_RULE = "keep_test_remove_same_ciks_from_training"
ALLOW_TEST_FIRM_HISTORY = True
EXPECTED_TRAIN_LABEL_RATE = 0.05
EXPECTED_TEST_LABEL_RATE = 0.027
CALIBRATION_BINS = 10
CALIBRATION_SCOPE = "study_sample_score_diagnostic"
PRECISION_AT = (0.01, 0.05, 0.10)
PRECISION_AT_ROUNDING = "ceil"
SCORE_TIE_BREAKERS = ("cik", "reporting_date")
BOOTSTRAP_DRAWS = 1_000
BOOTSTRAP_CONFIDENCE = 0.95
BOOTSTRAP_UNIT = "cik"
BOOTSTRAP_INTERVAL = "percentile"
BOOTSTRAP_RETRAIN = False
BOOTSTRAP_PAIRED_MODEL_STAGES = True

WOE_INITIAL_BINS = 10
WOE_MIN_BIN_FRACTION = 0.05
WOE_SMOOTHING = 0.5
WOE_DEFINITION = "log_event_share_over_non_event_share"

# ANNAHME: Das zeitliche Innensampling wählt aus diesem konservativen Gitter;
# ist das Gitter zu eng, kann die Regularisierung außerhalb des Optimums liegen.
L2_CANDIDATES = (0.0001, 0.001, 0.01, 0.1, 1.0)
LEARNING_RATE_CANDIDATES = (0.01, 0.05, 0.1)
MAX_MODEL_ITERATIONS = 1_000
MODEL_TOLERANCE = 1e-7
USE_CLASS_WEIGHTS = False
REGULARIZE_INTERCEPT = False
F1_THRESHOLD_RULE = "inner_temporal_validation"
MAX_ESTIMATED_PASS1_HOURS = 2.0

MODEL_STAGES = (
    ("metadata_only", ("F",)),
    ("text_only", ("A", "B", "C", "D")),
    ("text_relative", ("A", "B", "C", "D", "E")),
    ("all_features", ("A", "B", "C", "D", "E", "F")),
)
LABEL_VARIANTS = ("all_misconduct", "certain_periods", "fsf_only")
CERTAIN_PERIOD_RULE = "certainty_start_and_end_equal_1"
FSF_ONLY_RULE = "fsf_equal_1"
PRIMARY_SCORE_SCOPE = "out_of_time"
IN_SAMPLE_SCORE_SCOPE = "appendix_only"

OUTPUT_FILES = {
    "report": "report.md",
    "scores": "scores.csv",
    "metrics": "metrics.csv",
    "calibration": "calibration.csv",
    "feature_table": "feature_table.csv",
}

CASE_CONTROL_WARNING = (
    "Der zusammengeführte Bestand ist ein Fall-Kontroll-Design ohne definierte "
    "Grundgesamtheit. Diskriminierung (AUC, Gini, Rangordnung) ist interpretierbar und "
    "übertragbar. Prävalenzabhängige Größen — Precision, PPV, Kalibrierung und "
    "Achsenabschnitt — sind es nicht. Precision@k ist eine stichprobeninterne Diagnostik, "
    "kein erwarteter Prüfungsertrag."
)
PU_WARNING = (
    "Unter der Annahme, dass gelabelte Positive valide sind und zufällig aus allen wahren "
    "Positiven gezogen wurden (SCAR), gilt: gemessene Precision und F1 sind untere "
    "Schranken; Recall ist näherungsweise unverzerrt; AUC ist eine Mischung aus wahrer AUC "
    "und dem Zufallswert 0,5 und damit zur Mitte hin gestaucht, bei wahrer AUC über 0,5 "
    "also zu niedrig; für den Brier-Score ist eine Richtungsangabe nicht sinnvoll, er wird "
    "lediglich verschlechtert. Die SCAR-Annahme ist hier zusätzlich verletzt: Aufgedeckt "
    "werden bevorzugt große, öffentlich sichtbare und gravierende Fälle. Das Modell lernt "
    "daher entdeckbares Fehlverhalten, nicht Fehlverhalten."
)
CONSTRUCT_WARNING = (
    "Der Auffälligkeitsscore misst Sprache während später festgestellter "
    "Rechnungslegungs-Fehlverhaltensperioden. Er ist weder PD-Schätzung noch "
    "Betrugswahrscheinlichkeit und belegt keine Vorhersage vor Erstbekanntgabe."
)
TEMPORAL_WARNING = (
    "Wegen der Aufdeckungsverzögerung sind Berichtsjahre ab 2019 als Negativmenge "
    "faktisch unbrauchbar."
)
LM_LICENSE_WARNING = (
    "Das Loughran-McDonald-Wörterbuch ist laut Herausgeber für akademische Forschung "
    "frei; kommerzielle Nutzung erfordert eine gesonderte Lizenzklärung."
)
REPORT_WARNINGS = (
    CASE_CONTROL_WARNING,
    PU_WARNING,
    CONSTRUCT_WARNING,
    TEMPORAL_WARNING,
    LM_LICENSE_WARNING,
)

SYNC_PATH_MARKERS = ("onedrive", "clouddocs", "icloud", "dropbox", "google drive")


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


def ingestion_parameter_values() -> dict:
    """Return ingestion and labeling parameters for resume checks.

    Args:
        None.
    Returns:
        JSON-serializable ingestion parameter mapping.
    """
    return {
        "min_mda_words": MIN_MDA_WORDS,
        "amendment_suffix": AMENDMENT_SUFFIX,
        "deduplication_key": DEDUPLICATION_KEY,
        "canonical_filing_rule": CANONICAL_FILING_RULE,
        "duplicate_text_conflict_winner": DUPLICATE_TEXT_CONFLICT_WINNER,
        "fraud_start_boundary": FRAUD_START_BOUNDARY,
        "fraud_end_boundary": FRAUD_END_BOUNDARY,
        "fiscal_year_method": FISCAL_YEAR_METHOD,
        "fraud_end_month_match": FRAUD_END_MONTH_MATCH,
        "main_label_types": MAIN_LABEL_TYPES,
        "exclude_post_aaer_filings": EXCLUDE_POST_AAER_FILINGS,
        "post_aaer_match_rule": POST_AAER_MATCH_RULE,
        "revoked_is_exclusion": REVOKED_IS_EXCLUSION,
        "reader_version": READER_VERSION,
        "date_parser_version": DATE_PARSER_VERSION,
    }


def text_feature_parameter_values() -> dict:
    """Return document-level text feature parameters.

    Args:
        None.
    Returns:
        JSON-serializable text feature parameter mapping.
    """
    return {
        "feature_version": FEATURE_VERSION,
        "text_cleaning_version": TEXT_CLEANING_VERSION,
        "lm_release": LM_RELEASE,
        "lm_expected_headers": LM_EXPECTED_HEADERS,
        "lm_categories": LM_CATEGORIES,
        "token_pattern": TOKEN_PATTERN,
        "table_markers": TABLE_MARKERS,
        "table_content_policy": TABLE_CONTENT_POLICY,
        "table_features": TABLE_FEATURES,
        "shingle_size": SHINGLE_SIZE,
        "sketch_size": SKETCH_SIZE,
        "token_hash_algorithm": TOKEN_HASH_ALGORITHM,
        "shingle_hash_algorithm": SHINGLE_HASH_ALGORITHM,
        "shingle_hash_offset": SHINGLE_HASH_OFFSET,
        "shingle_hash_multiplier": SHINGLE_HASH_MULTIPLIER,
        "shingle_hash_mask": SHINGLE_HASH_MASK,
        "sketch_estimator": SKETCH_ESTIMATOR,
        "ttr_window_words": TTR_WINDOW_WORDS,
        "ttr_window_rule": TTR_WINDOW_RULE,
        "tone_empty_value": TONE_EMPTY_VALUE,
        "tone_empty_indicator": TONE_EMPTY_INDICATOR,
        "self_reference_features": SELF_REFERENCE_FEATURES,
        "personal_references": PERSONAL_REFERENCES,
        "institutional_references": INSTITUTIONAL_REFERENCES,
        "hedge_terms": HEDGE_TERMS,
        "causal_phrases": CAUSAL_PHRASES,
        "future_terms": FUTURE_TERMS,
        "past_terms": PAST_TERMS,
        "passive_proxy_pattern": PASSIVE_PROXY_PATTERN,
    }


def relative_feature_parameter_values() -> dict:
    """Return history and peer feature parameters.

    Args:
        None.
    Returns:
        JSON-serializable relative feature parameter mapping.
    """
    return {
        "peer_min_size": PEER_MIN_SIZE,
        "peer_modes": PEER_MODES,
        "peer_feature_groups": PEER_FEATURE_GROUPS,
        "peer_population": PEER_POPULATION,
        "peer_standard_deviation": PEER_STANDARD_DEVIATION,
        "history_previous_rule": HISTORY_PREVIOUS_RULE,
        "history_delta_rule": HISTORY_DELTA_RULE,
        "history_missing_rule": HISTORY_MISSING_RULE,
        "prior_filing_count_scope": PRIOR_FILING_COUNT_SCOPE,
    }


def feature_parameter_values() -> dict:
    """Combine all feature parameters used for resume checks.

    Args:
        None.
    Returns:
        JSON-serializable combined feature parameter mapping.
    """
    parameters = text_feature_parameter_values()
    parameters.update(relative_feature_parameter_values())
    return parameters


def model_fit_parameter_values() -> dict:
    """Return split, WOE, and logistic-regression parameters.

    Args:
        None.
    Returns:
        JSON-serializable model-fit parameter mapping.
    """
    return {
        "train_end_year": TRAIN_END_YEAR,
        "test_year": TEST_YEAR,
        "rolling_gap_years": ROLLING_GAP_YEARS,
        "rolling_last_test_year": ROLLING_LAST_TEST_YEAR,
        "inner_validation_gap_years": INNER_VALIDATION_GAP_YEARS,
        "inner_validation_last_year": INNER_VALIDATION_LAST_YEAR,
        "train_test_firm_rule": TRAIN_TEST_FIRM_RULE,
        "allow_test_firm_history": ALLOW_TEST_FIRM_HISTORY,
        "woe_initial_bins": WOE_INITIAL_BINS,
        "woe_min_bin_fraction": WOE_MIN_BIN_FRACTION,
        "woe_smoothing": WOE_SMOOTHING,
        "woe_definition": WOE_DEFINITION,
        "l2_candidates": L2_CANDIDATES,
        "learning_rate_candidates": LEARNING_RATE_CANDIDATES,
        "max_model_iterations": MAX_MODEL_ITERATIONS,
        "model_tolerance": MODEL_TOLERANCE,
        "use_class_weights": USE_CLASS_WEIGHTS,
        "regularize_intercept": REGULARIZE_INTERCEPT,
        "f1_threshold_rule": F1_THRESHOLD_RULE,
    }


def evaluation_parameter_values() -> dict:
    """Return metric, bootstrap, and output-scope parameters.

    Args:
        None.
    Returns:
        JSON-serializable evaluation parameter mapping.
    """
    return {
        "bootstrap_draws": BOOTSTRAP_DRAWS,
        "bootstrap_confidence": BOOTSTRAP_CONFIDENCE,
        "bootstrap_unit": BOOTSTRAP_UNIT,
        "bootstrap_interval": BOOTSTRAP_INTERVAL,
        "bootstrap_retrain": BOOTSTRAP_RETRAIN,
        "bootstrap_paired_model_stages": BOOTSTRAP_PAIRED_MODEL_STAGES,
        "calibration_bins": CALIBRATION_BINS,
        "calibration_scope": CALIBRATION_SCOPE,
        "precision_at": PRECISION_AT,
        "precision_at_rounding": PRECISION_AT_ROUNDING,
        "score_tie_breakers": SCORE_TIE_BREAKERS,
        "model_stages": MODEL_STAGES,
        "label_variants": LABEL_VARIANTS,
        "certain_period_rule": CERTAIN_PERIOD_RULE,
        "fsf_only_rule": FSF_ONLY_RULE,
    }


def model_parameter_values() -> dict:
    """Combine model-fit and evaluation parameters.

    Args:
        None.
    Returns:
        JSON-serializable combined model parameter mapping.
    """
    parameters = model_fit_parameter_values()
    parameters.update(evaluation_parameter_values())
    return parameters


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
