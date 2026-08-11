"""Stable parameter mappings used by pipeline fingerprints."""

from .config_constants import *  # noqa: F403 - parameters intentionally mirror constants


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
