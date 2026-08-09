"""Canonical repository paths shared by code, tests, and offline bundles."""

from __future__ import annotations

import os
from pathlib import Path


def _project_root() -> Path:
    override = os.environ.get("TENK_ANALYZER_HOME")
    if override:
        return Path(override).expanduser().resolve()
    return Path(__file__).resolve().parent.parent


PROJECT_ROOT = _project_root()
DATA_ROOT = PROJECT_ROOT / "data"

RAW_ROOT = DATA_ROOT / "raw"
RAW_10K_DIR = RAW_ROOT / "10k" / "zenodo-17121948"
RAW_SEC_DIR = RAW_ROOT / "sec" / "2026-08-07"
RAW_PD_DIR = RAW_ROOT / "pd" / "american-bankruptcy-v1"
RAW_LOPUCKI_DIR = RAW_ROOT / "pd" / "lopucki"

REFERENCE_ROOT = DATA_ROOT / "reference"
AAER_REFERENCE_DIR = REFERENCE_ROOT / "aaer"
LM_REFERENCE_DIR = REFERENCE_ROOT / "loughran_mcdonald"

PROCESSED_ROOT = DATA_ROOT / "processed"
PROCESSED_10K_DIR = PROCESSED_ROOT / "10k"
PROCESSED_SEC_DIR = PROCESSED_ROOT / "sec"
SEC_EVENT_DIR = PROCESSED_SEC_DIR / "credit_events" / "2026-08-07"
SEC_DOCUMENT_DIR = PROCESSED_SEC_DIR / "credit_event_documents" / "2026-08-07"

TRAINING_ROOT = DATA_ROOT / "training"
PD_TRAINING_DIR = TRAINING_ROOT / "pd"
RELEASES_ROOT = DATA_ROOT / "releases"

MODELS_ROOT = PROJECT_ROOT / "models"
PD_MODELS_DIR = MODELS_ROOT / "pd"
EXAMPLES_ROOT = PROJECT_ROOT / "examples"
