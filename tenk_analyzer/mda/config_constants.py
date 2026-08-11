"""Versioned constants for the 10-K screening pipeline."""

import logging
from pathlib import Path

from .. import paths


LOGGER = logging.getLogger("tenk_analyzer.mda.config")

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
