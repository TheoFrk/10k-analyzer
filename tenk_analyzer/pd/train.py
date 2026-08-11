"""Train and evaluate a calibrated, interpretable next-year bankruptcy model.

The released model deliberately uses an unweighted logistic regression on the
natural event rate.  Preprocessing is fitted on 1999--2011 only, Platt calibration
is fitted on 2012--2014 only, and 2015--2018 is evaluated once as an untouched
prospective test.  No test observation affects model parameters, preprocessing,
calibration, risk-band thresholds, or model selection.

The tabular training backend uses NumPy, Pandas, and scikit-learn.  It is loaded
only by training operations so released JSON artifacts remain lightweight to score.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import math
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Iterable, Optional, Sequence

from . import dataset as pd_dataset
from . import features as pd_features
from . import model_math as pd_math
from . import training_file as pd_training_file


MODEL_SCHEMA_VERSION = 1
MODEL_ID = "american-listed-bankruptcy-pd12m-v1"
MODEL_VERSION = "1.0.0"
MODEL_DATE = "2026-08-07"
MODEL_L2_PENALTY = 0.01
CALIBRATION_L2_PENALTY = 1.0e-6
CALIBRATION_EDGES = (0.0, 0.0025, 0.005, 0.01, 0.02, 0.05, 0.10, 1.0)
RISK_QUANTILES = (
    ("very_low", 0.20),
    ("low", 0.50),
    ("elevated", 0.80),
    ("high", 0.95),
)


class PDTrainingError(ValueError):
    """Report a controlled training, split, or artifact error."""


def _load_ml_backend():
    """Load optional training dependencies with one controlled user-facing error."""
    try:
        return importlib.import_module("tenk_analyzer.pd.ml_backend")
    except ImportError as exc:
        missing_root = (getattr(exc, "name", "") or "").partition(".")[0]
        if missing_root in pd_math._OPTIONAL_ML_IMPORT_ROOTS:
            raise PDTrainingError(
                "PD-Training benötigt das optionale ML-Profil mit NumPy, pandas "
                "und scikit-learn. Im Projektordner ausführen: "
                f"{pd_math.ML_EXTRA_INSTALL_COMMAND}"
            ) from exc
        detail = getattr(exc, "name", None) or type(exc).__name__
        raise PDTrainingError(
            f"ML-Backend kann wegen eines internen Importfehlers nicht geladen werden: {detail}"
        ) from exc


def _quantile(values: Sequence[float], probability: float) -> float:
    """Return a deterministic linearly interpolated empirical quantile."""
    if not values:
        raise PDTrainingError("Quantil benötigt mindestens einen Wert")
    ordered = sorted(values)
    position = (len(ordered) - 1) * probability
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower == upper:
        return ordered[lower]
    weight = position - lower
    return ordered[lower] * (1.0 - weight) + ordered[upper] * weight


def wilson_interval(events: int, count: int, z: float = 1.959963984540054) -> tuple[float, float]:
    """Return a two-sided Wilson interval for one observed binomial event rate."""
    if (
        isinstance(events, bool)
        or isinstance(count, bool)
        or not isinstance(events, int)
        or not isinstance(count, int)
        or count <= 0
        or not 0 <= events <= count
    ):
        raise PDTrainingError("Wilson-Intervall benötigt 0 <= events <= count")
    rate = events / count
    denominator = 1.0 + z * z / count
    center = (rate + z * z / (2.0 * count)) / denominator
    half_width = z * math.sqrt(
        rate * (1.0 - rate) / count + z * z / (4.0 * count * count)
    ) / denominator
    return max(0.0, center - half_width), min(1.0, center + half_width)


def calibration_table(
    labels: Sequence[int], probabilities: Sequence[float],
    edges: Sequence[float] = CALIBRATION_EDGES,
) -> list[dict[str, object]]:
    """Return bins meaningful for a low-default portfolio."""
    if len(labels) != len(probabilities) or not labels:
        raise PDTrainingError("Kalibrierungstabelle benötigt gleich lange, nichtleere Vektoren")
    if len(edges) < 2 or edges[0] != 0.0 or edges[-1] != 1.0:
        raise PDTrainingError("Kalibrierungsgrenzen müssen bei 0 beginnen und bei 1 enden")
    if any(left >= right for left, right in zip(edges, edges[1:])):
        raise PDTrainingError("Kalibrierungsgrenzen müssen streng steigen")
    bins = []
    for index, (lower, upper) in enumerate(zip(edges, edges[1:])):
        selected = [
            item
            for item, probability in enumerate(probabilities)
            if lower <= probability < upper or (index == len(edges) - 2 and probability == upper)
        ]
        if selected:
            count = len(selected)
            event_count = sum(labels[item] for item in selected)
            mean_probability = math.fsum(probabilities[item] for item in selected) / count
            event_rate = event_count / count
            interval = wilson_interval(event_count, count)
        else:
            count = 0
            event_count = 0
            mean_probability = None
            event_rate = None
            interval = (None, None)
        bins.append(
            {
                "lower_inclusive": lower,
                "upper": upper,
                "upper_inclusive": index == len(edges) - 2,
                "count": count,
                "events": event_count,
                "mean_probability": mean_probability,
                "observed_event_rate": event_rate,
                "observed_rate_wilson95": list(interval),
            }
        )
    if sum(item["count"] for item in bins) != len(labels):
        raise AssertionError("interner Fehler: Kalibrierungsbins decken nicht alle Zeilen ab")
    return bins


def _metrics(
    labels: Sequence[int], raw_probabilities: Sequence[float],
    calibrated_probabilities: Sequence[float], keys: Sequence[str],
) -> dict[str, object]:
    """Build discrimination, probability, calibration, and ranking metrics."""
    count = len(labels)
    events = sum(labels)
    observed_rate = events / count
    predicted_rate = math.fsum(calibrated_probabilities) / count
    fixed_bins = pd_math.calibration_bins(labels, calibrated_probabilities, bin_count=20)
    top_one = pd_math.precision_at_k(
        labels, calibrated_probabilities, 0.01, tie_breakers=keys
    )
    top_five = pd_math.precision_at_k(
        labels, calibrated_probabilities, 0.05, tie_breakers=keys
    )
    base_brier = observed_rate * (1.0 - observed_rate)
    calibrated_brier = pd_math.brier_score(labels, calibrated_probabilities)
    interval = wilson_interval(events, count)
    return {
        "rows": count,
        "events": events,
        "observed_event_rate": observed_rate,
        "observed_event_rate_wilson95": list(interval),
        "mean_predicted_probability": predicted_rate,
        "predicted_events": math.fsum(calibrated_probabilities),
        "observed_to_expected_ratio": events / math.fsum(calibrated_probabilities),
        "mean_prediction_inside_observed_wilson95": interval[0] <= predicted_rate <= interval[1],
        "roc_auc": pd_math.roc_auc(labels, calibrated_probabilities),
        "average_precision": pd_math.pr_auc(labels, calibrated_probabilities),
        "event_rate_baseline_average_precision": observed_rate,
        "brier_score": calibrated_brier,
        "brier_null_constant_observed_rate": base_brier,
        "brier_skill_vs_constant_observed_rate": 1.0 - calibrated_brier / base_brier,
        "log_loss": pd_math.log_loss(labels, calibrated_probabilities),
        "ece_20_equal_width": fixed_bins.expected_calibration_error,
        "precision_top_1_percent": asdict(top_one),
        "precision_top_5_percent": asdict(top_five),
        "uncalibrated": {
            "mean_predicted_probability": math.fsum(raw_probabilities) / count,
            "brier_score": pd_math.brier_score(labels, raw_probabilities),
            "log_loss": pd_math.log_loss(labels, raw_probabilities),
        },
        "low_default_calibration_bins": calibration_table(labels, calibrated_probabilities),
    }


def _risk_reference(calibration_probabilities: Sequence[float]) -> dict[str, object]:
    """Build descriptive, non-decision thresholds without looking at test labels."""
    boundaries = []
    for band, quantile in RISK_QUANTILES:
        boundaries.append(
            {
                "upper_band": band,
                "calibration_population_quantile": quantile,
                "upper_probability_exclusive": _quantile(calibration_probabilities, quantile),
            }
        )
    return {
        "type": "relative_to_2012_2014_calibration_population",
        "boundaries": boundaries,
        "final_band": "very_high",
        "decision_threshold": False,
        "explanation_de": (
            "Die Klasse ordnet den Score relativ zur historischen Kalibrierungspopulation ein. "
            "Sie ist keine Ratingklasse und kein Annahme-/Ablehnungsschwellenwert."
        ),
    }


def train_model(
    source_csv: Path | str,
    *,
    require_canonical_hash: bool = True,
    require_canonical_counts: bool = True,
) -> dict[str, object]:
    """Fit the complete frozen model from the authors' CSV source."""
    source = Path(source_csv)
    observations = pd_dataset.load_observations(
        source,
        require_canonical_hash=require_canonical_hash,
        require_canonical_counts=require_canonical_counts,
    )
    data_audit = pd_dataset.build_audit(
        source,
        verify_hash=require_canonical_hash,
        require_canonical_counts=require_canonical_counts,
    )
    return _train_model_from_loaded(
        observations,
        data_audit,
        canonical_input_verified=require_canonical_hash and require_canonical_counts,
    )


def train_model_from_training_file(
    training_file: Path | str,
    *,
    require_canonical: bool = True,
) -> dict[str, object]:
    """Fit the frozen model from one validated, self-contained training file."""
    manifest, observations = pd_training_file.load_training_file(
        training_file,
        require_canonical=require_canonical,
    )
    return _train_model_from_loaded(
        observations,
        manifest["data_audit"],
        canonical_input_verified=require_canonical,
    )


def _train_model_from_loaded(
    observations: Sequence[pd_dataset.BankruptcyObservation],
    data_audit: dict[str, object],
    *,
    canonical_input_verified: bool,
) -> dict[str, object]:
    """Fit the frozen model from already validated observations and provenance."""
    splits = pd_dataset.split_observations(observations)
    transformer = pd_features.PDFeatureTransformer().fit(
        observation.raw_features for observation in splits["train"]
    )
    ml_backend = _load_ml_backend()
    try:
        tables = ml_backend.build_split_tables(
            splits,
            transformer,
            pd_features.FEATURE_NAMES,
        )
    except ml_backend.MLBackendError as exc:
        raise PDTrainingError(str(exc)) from exc
    vectors = {name: table.features for name, table in tables.items()}
    labels = {
        name: tuple(int(value) for value in table.labels)
        for name, table in tables.items()
    }
    keys = {name: table.observation_ids for name, table in tables.items()}
    classifier = pd_math.fit_logistic_regression(
        vectors["train"],
        labels["train"],
        l2_penalty=MODEL_L2_PENALTY,
        max_iterations=100,
        tolerance=1.0e-8,
    )
    scores = {
        name: pd_math.predict_scores(classifier, split_vectors)
        for name, split_vectors in vectors.items()
    }
    raw_probabilities = {
        name: tuple(pd_math.sigmoid(score) for score in split_scores)
        for name, split_scores in scores.items()
    }
    calibrator = pd_math.fit_platt_calibrator(
        scores["calibration"],
        labels["calibration"],
        l2_penalty=CALIBRATION_L2_PENALTY,
        max_iterations=100,
        tolerance=1.0e-8,
    )
    calibrated = {
        name: pd_math.apply_platt(calibrator, split_scores)
        for name, split_scores in scores.items()
    }
    evaluations = {
        name: _metrics(labels[name], raw_probabilities[name], calibrated[name], keys[name])
        for name in ("train", "calibration", "test")
    }
    artifact = {
        "schema_version": MODEL_SCHEMA_VERSION,
        "model_id": MODEL_ID,
        "model_version": MODEL_VERSION,
        "model_date": MODEL_DATE,
        "target": {
            "name": "bankruptcy_12m",
            "event": "US public-company Chapter 7 or Chapter 11 bankruptcy",
            "horizon": "next year after the fiscal-year observation (12-month approximation)",
            "positive_label_derivation": data_audit["target_definition"],
            "broader_payment_default_covered": False,
            "receivership_covered": False,
        },
        "intended_use": {
            "purpose": "academic early-warning research and model demonstration",
            "eligible_for_credit_decision": False,
            "human_review_required": True,
        },
        "training_design": {
            "classifier": "unweighted L2 logistic regression",
            "implementation": ml_backend.implementation_metadata(),
            "class_weighting": False,
            "resampling": False,
            "l2_penalty_fixed_before_test": MODEL_L2_PENALTY,
            "calibration": "Platt sigmoid on raw classifier logits",
            "calibration_l2_penalty": CALIBRATION_L2_PENALTY,
            "train_years": list(pd_dataset.SPLIT_RANGES["train"]),
            "calibration_years": list(pd_dataset.SPLIT_RANGES["calibration"]),
            "untouched_test_years": list(pd_dataset.SPLIT_RANGES["test"]),
            "test_used_for_fitting_or_selection": False,
        },
        "data_provenance": data_audit,
        "features": {
            "raw_unit": "USD millions, matching the source dataset convention",
            "market_value_required": False,
            "definitions": list(pd_features.describe_features()),
            "transformer": transformer.to_artifact(),
        },
        "classifier": {
            "intercept": classifier.intercept,
            "coefficients": list(classifier.coefficients),
            "coefficient_feature_order": list(pd_features.FEATURE_NAMES),
            "l2_penalty": classifier.l2_penalty,
            "iterations": classifier.iterations,
            "training_objective": classifier.objective,
        },
        "calibrator": {
            "type": "platt_sigmoid",
            "slope": calibrator.slope,
            "intercept": calibrator.intercept,
            "l2_penalty": calibrator.l2_penalty,
            "calibration_count": calibrator.calibration_count,
            "calibration_event_rate": calibrator.calibration_event_rate,
            "iterations": calibrator.iterations,
        },
        "relative_risk_reference": _risk_reference(calibrated["calibration"]),
        "evaluation": {
            "primary_split": "test",
            "primary_split_untouched": True,
            "metric_note": (
                "Average precision uses grouped non-interpolated AP; ECE uses equal-width bins. "
                "Low-default bins are additionally reported at decision-relevant probability ranges."
            ),
            "splits": evaluations,
        },
        "limitations_de": [
            "Das Modell schätzt gerichtliche Chapter-7/11-Insolvenz, nicht jeden Zahlungs-, Covenant- oder Distressed-Exchange-Ausfall.",
            "Die Trainingsunternehmen sind anonymisierte, börsennotierte US-Unternehmen aus 1999–2018.",
            "Scores nach 2018, für nicht-US-Unternehmen oder nicht börsennotierte Kreditnehmer sind zeitlich bzw. populationsseitig außerhalb der Validierung.",
            "Die Zielzeit ist aus Firm-Year-Daten als Folgejahr abgeleitet und kein taggenauer 365-Tage-Endpunkt.",
            "Ein Score ist weder Kreditentscheidung noch regulatorisch freigegebenes Rating und erfordert fachliche Prüfung.",
        ],
    }
    _mark_noncanonical_research_artifact(
        artifact,
        canonical_input_verified=canonical_input_verified,
    )
    try:
        json.dumps(artifact, ensure_ascii=False, sort_keys=True, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise PDTrainingError("Modellartefakt enthält nicht-JSON-fähige Werte") from exc
    return artifact


def _mark_noncanonical_research_artifact(
    artifact: dict[str, object],
    *,
    canonical_input_verified: bool,
) -> None:
    """Make an unverified research run impossible to confuse with the release."""
    if canonical_input_verified:
        return
    artifact["model_id"] = f"{MODEL_ID}-NONCANONICAL-RESEARCH-ONLY"
    artifact["canonical_release_input_verified"] = False


def serialize_artifact(artifact: dict[str, object]) -> bytes:
    """Return deterministic UTF-8 JSON bytes with a final newline."""
    return (
        json.dumps(
            artifact,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")


def write_artifact(artifact: dict[str, object], output: Path | str) -> tuple[Path, Path, str]:
    """Write the model and an adjacent SHA-256 sidecar."""
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = serialize_artifact(artifact)
    target.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    sidecar = target.with_name(target.name + ".sha256")
    sidecar.write_text(f"{digest}  {target.name}\n", encoding="utf-8")
    return target, sidecar, digest


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Kalibriertes 12M-Insolvenzmodell reproduzierbar trainieren."
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--data",
        type=Path,
        help="Kanonische Autoren-CSV (Legacy-Reproduktions-/Konverterpfad).",
    )
    source.add_argument(
        "--training-file",
        type=Path,
        help="Bevorzugt: einzelne, mit 'analyzer.py pd training-file' erzeugte Datei.",
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--allow-noncanonical-data",
        action="store_true",
        help=(
            "Nur für kontrollierte Tests; lockert Release-Pins und markiert das Ergebnis "
            "eindeutig als nichtkanonisches Forschungsartefakt."
        ),
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.training_file is not None:
            artifact = train_model_from_training_file(
                args.training_file,
                require_canonical=not args.allow_noncanonical_data,
            )
        else:
            artifact = train_model(
                args.data,
                require_canonical_hash=not args.allow_noncanonical_data,
                require_canonical_counts=not args.allow_noncanonical_data,
            )
        target, sidecar, digest = write_artifact(artifact, args.output)
    except (
        OSError,
        pd_dataset.PDDatasetError,
        pd_features.FeatureDataError,
        pd_math.PDMathError,
        pd_training_file.PDTrainingFileError,
        PDTrainingError,
    ) as exc:
        sys.stderr.write(f"Training fehlgeschlagen: {exc}\n")
        return 2
    test = artifact["evaluation"]["splits"]["test"]
    summary = {
        "status": "ok",
        "model": str(target),
        "sha256_file": str(sidecar),
        "sha256": digest,
        "test_rows": test["rows"],
        "test_events": test["events"],
        "test_roc_auc": test["roc_auc"],
        "test_average_precision": test["average_precision"],
        "test_mean_pd": test["mean_predicted_probability"],
        "test_observed_rate": test["observed_event_rate"],
    }
    sys.stdout.write(json.dumps(summary, sort_keys=True, allow_nan=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
