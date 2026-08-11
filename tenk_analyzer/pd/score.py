"""Offline scoring for the released calibrated bankruptcy research model.

Requests use plainly named accounting line items in USD millions.  The output
separates the available legal-bankruptcy probability from the deliberately
unavailable broader payment-default probability and explains both the main model
contributions and validation limitations.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from datetime import date
from pathlib import Path
from typing import Mapping, Optional
from urllib.parse import urlparse

from .. import paths
from . import features as pd_features
from . import model_math as pd_math
from . import simple_request
from .request_fields import INPUT_LABELS_DE, INPUT_TO_X


REQUEST_SCHEMA_VERSION = 1
DEFAULT_MODEL = (
    paths.PD_MODELS_DIR
    / "american_listed_bankruptcy_pd12m_v1.json"
)
DEFAULT_MODEL_SHA256 = "c2dbe6bd6face44bf326244c1b5f2459433d4efa1d56e4a283d15ef3a94ef895"
CIK_PATTERN = re.compile(r"\d{10}\Z")
CONTROL_PATTERN = re.compile(r"[\x00-\x1f\x7f]")

REQUEST_FIELDS = {
    "schema_version",
    "request_id",
    "as_of_date",
    "entity",
    "financial_statement",
    "provenance",
}
ENTITY_FIELDS = {"name", "cik", "is_fictional"}
STATEMENT_FIELDS = {"fiscal_year", "statement_date", "currency", "unit", "values"}
PROVENANCE_FIELDS = {"source_type", "filing_date", "source_url", "notes"}

RISK_LABELS_DE = {
    "very_low": "sehr niedrig (relativ)",
    "low": "niedrig (relativ)",
    "elevated": "erhöht (relativ)",
    "high": "hoch (relativ)",
    "very_high": "sehr hoch (relativ)",
}

MODEL_FIELDS = {
    "schema_version",
    "model_id",
    "model_version",
    "model_date",
    "target",
    "intended_use",
    "training_design",
    "data_provenance",
    "features",
    "classifier",
    "calibrator",
    "relative_risk_reference",
    "evaluation",
    "limitations_de",
}
TARGET_FIELDS = {
    "name",
    "event",
    "horizon",
    "positive_label_derivation",
    "broader_payment_default_covered",
    "receivership_covered",
}
FEATURE_BLOCK_FIELDS = {"raw_unit", "market_value_required", "definitions", "transformer"}
CLASSIFIER_FIELDS = {
    "intercept",
    "coefficients",
    "coefficient_feature_order",
    "l2_penalty",
    "iterations",
    "training_objective",
}
CALIBRATOR_FIELDS = {
    "type",
    "slope",
    "intercept",
    "l2_penalty",
    "calibration_count",
    "calibration_event_rate",
    "iterations",
}


class PDScoreError(ValueError):
    """Report a controlled request, model, or scoring error."""


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise PDScoreError(f"Doppelter JSON-Schlüssel: {key}")
        result[key] = value
    return result


def _reject_nonfinite(value: str) -> None:
    raise PDScoreError(f"Nicht-endliche JSON-Konstante ist unzulässig: {value}")


def read_json(path: Path | str) -> dict[str, object]:
    """Read strict UTF-8 JSON while rejecting duplicate keys and NaN/Infinity."""
    source = Path(path)
    try:
        with source.open("r", encoding="utf-8") as handle:
            value = json.load(
                handle,
                object_pairs_hook=_reject_duplicate_keys,
                parse_constant=_reject_nonfinite,
            )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PDScoreError(f"JSON kann nicht gelesen werden: {source}: {exc}") from exc
    if not isinstance(value, dict):
        raise PDScoreError("JSON-Wurzel muss ein Objekt sein")
    return value


def sha256_file(path: Path | str) -> str:
    digest = hashlib.sha256()
    try:
        with Path(path).open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise PDScoreError(f"Datei kann nicht gehasht werden: {path}: {exc}") from exc
    return digest.hexdigest()


def _exact_fields(value: Mapping[str, object], expected: set[str], location: str) -> None:
    missing = sorted(expected - set(value))
    unknown = sorted(set(value) - expected)
    if missing or unknown:
        raise PDScoreError(
            f"Feldschema in {location} stimmt nicht (fehlend={missing}, unbekannt={unknown})"
        )


def _text(value: object, location: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise PDScoreError(f"{location} muss nichtleerer Text sein")
    if CONTROL_PATTERN.search(value):
        raise PDScoreError(f"{location} darf keine Steuerzeichen enthalten")
    return value


def _date(value: object, location: str) -> date:
    text = _text(value, location)
    try:
        parsed = date.fromisoformat(text)
    except ValueError as exc:
        raise PDScoreError(f"{location} muss YYYY-MM-DD sein") from exc
    if parsed.isoformat() != text:
        raise PDScoreError(f"{location} muss kanonisch YYYY-MM-DD sein")
    return parsed


def _finite_number(value: object, location: str, *, nullable: bool = False) -> Optional[float]:
    if value is None and nullable:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PDScoreError(f"{location} muss eine endliche JSON-Zahl sein")
    number = float(value)
    if not math.isfinite(number):
        raise PDScoreError(f"{location} muss endlich sein")
    return number


def validate_request(request: Mapping[str, object]) -> dict[str, object]:
    """Validate one plain-language scoring request and return normalized dates."""
    if not isinstance(request, Mapping):
        raise PDScoreError("Anfrage muss ein JSON-Objekt sein")
    _exact_fields(request, REQUEST_FIELDS, "request")
    if (
        isinstance(request["schema_version"], bool)
        or not isinstance(request["schema_version"], int)
        or request["schema_version"] != REQUEST_SCHEMA_VERSION
    ):
        raise PDScoreError("Nicht unterstützte request.schema_version")
    _text(request["request_id"], "request.request_id")
    as_of = _date(request["as_of_date"], "request.as_of_date")

    entity = request["entity"]
    if not isinstance(entity, Mapping):
        raise PDScoreError("request.entity muss ein Objekt sein")
    _exact_fields(entity, ENTITY_FIELDS, "request.entity")
    _text(entity["name"], "request.entity.name")
    if not isinstance(entity["is_fictional"], bool):
        raise PDScoreError("request.entity.is_fictional muss true oder false sein")
    cik = entity["cik"]
    if entity["is_fictional"]:
        if cik is not None:
            raise PDScoreError("Fiktionale Fälle dürfen keine reale CIK tragen")
    elif not isinstance(cik, str) or not CIK_PATTERN.fullmatch(cik):
        raise PDScoreError("Reale Fälle benötigen eine zehnstellige CIK als Text")

    statement = request["financial_statement"]
    if not isinstance(statement, Mapping):
        raise PDScoreError("request.financial_statement muss ein Objekt sein")
    _exact_fields(statement, STATEMENT_FIELDS, "request.financial_statement")
    year = statement["fiscal_year"]
    if isinstance(year, bool) or not isinstance(year, int) or not 1900 <= year <= 2200:
        raise PDScoreError("fiscal_year muss eine plausible Ganzzahl sein")
    statement_date = _date(statement["statement_date"], "financial_statement.statement_date")
    if abs(statement_date.year - year) > 1:
        raise PDScoreError("fiscal_year und statement_date passen nicht zusammen")
    if statement["currency"] != "USD" or statement["unit"] != "millions":
        raise PDScoreError("Das Modell erwartet currency=USD und unit=millions")
    values = statement["values"]
    if not isinstance(values, Mapping):
        raise PDScoreError("financial_statement.values muss ein Objekt sein")
    _exact_fields(values, set(INPUT_TO_X), "financial_statement.values")
    for name, value in values.items():
        _finite_number(value, f"financial_statement.values.{name}", nullable=True)

    provenance = request["provenance"]
    if not isinstance(provenance, Mapping):
        raise PDScoreError("request.provenance muss ein Objekt sein")
    _exact_fields(provenance, PROVENANCE_FIELDS, "request.provenance")
    _text(provenance["source_type"], "provenance.source_type")
    _text(provenance["notes"], "provenance.notes", allow_empty=True)
    filing_date = provenance["filing_date"]
    source_url = provenance["source_url"]
    if entity["is_fictional"]:
        if filing_date is not None or source_url is not None:
            raise PDScoreError("Fiktionale Fälle dürfen kein reales Filing vortäuschen")
    else:
        filing = _date(filing_date, "provenance.filing_date")
        url = _text(source_url, "provenance.source_url")
        parsed = urlparse(url)
        required_path = f"/Archives/edgar/data/{int(cik)}/"
        if (
            parsed.scheme != "https"
            or parsed.netloc != "www.sec.gov"
            or not parsed.path.startswith(required_path)
        ):
            raise PDScoreError("SEC-URL passt nicht zur CIK oder zu www.sec.gov")
        if not statement_date <= filing <= as_of:
            raise PDScoreError("Es muss statement_date <= filing_date <= as_of_date gelten")
    if statement_date > as_of:
        raise PDScoreError("statement_date darf nicht nach as_of_date liegen")
    return {
        "as_of": as_of,
        "statement_date": statement_date,
        "fiscal_year": year,
    }


def _build_models(artifact: Mapping[str, object]) -> tuple[
    pd_features.PDFeatureTransformer, pd_math.LogisticModel, pd_math.PlattCalibrator
]:
    """Strictly reconstruct the three executable model components."""
    if not isinstance(artifact, Mapping):
        raise PDScoreError("Modellartefakt muss ein Objekt sein")
    _exact_fields(artifact, MODEL_FIELDS, "model")
    if (
        isinstance(artifact.get("schema_version"), bool)
        or not isinstance(artifact.get("schema_version"), int)
        or artifact.get("schema_version") != 1
    ):
        raise PDScoreError("Unbekannte Modellartefakt-Schemaversion")
    if artifact.get("model_id") != "american-listed-bankruptcy-pd12m-v1":
        raise PDScoreError("Unbekannte model_id")
    if artifact.get("model_version") != "1.0.0" or artifact.get("model_date") != "2026-08-07":
        raise PDScoreError("Unbekannte Modellversion oder Modelldatum")
    try:
        target = artifact["target"]
        if not isinstance(target, Mapping):
            raise PDScoreError("target muss ein Objekt sein")
        _exact_fields(target, TARGET_FIELDS, "model.target")
        if (
            target["name"] != "bankruptcy_12m"
            or target["event"] != "US public-company Chapter 7 or Chapter 11 bankruptcy"
            or target["broader_payment_default_covered"] is not False
            or target["receivership_covered"] is not False
        ):
            raise PDScoreError("Zieldefinition stimmt nicht mit dieser Modellversion überein")
        intended_use = artifact["intended_use"]
        if (
            not isinstance(intended_use, Mapping)
            or intended_use.get("eligible_for_credit_decision") is not False
            or intended_use.get("human_review_required") is not True
        ):
            raise PDScoreError("Schutzstatus des Forschungsmodells wurde verändert")
        training_design = artifact["training_design"]
        if (
            not isinstance(training_design, Mapping)
            or training_design.get("test_used_for_fitting_or_selection") is not False
            or training_design.get("untouched_test_years") != [2015, 2018]
        ):
            raise PDScoreError("Zeitlicher Testschutz des Modells wurde verändert")
        feature_block = artifact["features"]
        classifier_block = artifact["classifier"]
        calibrator_block = artifact["calibrator"]
        if not isinstance(feature_block, Mapping):
            raise PDScoreError("features muss ein Objekt sein")
        _exact_fields(feature_block, FEATURE_BLOCK_FIELDS, "model.features")
        if (
            feature_block["market_value_required"] is not False
            or feature_block["raw_unit"]
            != "USD millions, matching the source dataset convention"
            or feature_block["definitions"] != list(pd_features.describe_features())
        ):
            raise PDScoreError("Featuredefinition oder Einheit wurde verändert")
        if not isinstance(classifier_block, Mapping):
            raise PDScoreError("classifier muss ein Objekt sein")
        _exact_fields(classifier_block, CLASSIFIER_FIELDS, "model.classifier")
        if not isinstance(calibrator_block, Mapping):
            raise PDScoreError("calibrator muss ein Objekt sein")
        _exact_fields(calibrator_block, CALIBRATOR_FIELDS, "model.calibrator")
        if calibrator_block["type"] != "platt_sigmoid":
            raise PDScoreError("Unbekannter Kalibratortyp")
        if classifier_block["coefficient_feature_order"] != list(pd_features.FEATURE_NAMES):
            raise PDScoreError("Koeffizienten-Reihenfolge stimmt nicht")
        transformer = pd_features.PDFeatureTransformer.from_artifact(
            feature_block["transformer"]
        )
        coefficients = tuple(
            _finite_number(value, "classifier.coefficient")
            for value in classifier_block["coefficients"]
        )
        if len(coefficients) != len(pd_features.FEATURE_NAMES):
            raise PDScoreError("Falsche Koeffizientenzahl")
        classifier = pd_math.LogisticModel(
            intercept=_finite_number(classifier_block["intercept"], "classifier.intercept"),
            coefficients=coefficients,
            l2_penalty=_finite_number(classifier_block["l2_penalty"], "classifier.l2_penalty"),
            iterations=classifier_block["iterations"],
            objective=_finite_number(
                classifier_block["training_objective"], "classifier.training_objective"
            ),
        )
        calibrator = pd_math.PlattCalibrator(
            slope=_finite_number(calibrator_block["slope"], "calibrator.slope"),
            intercept=_finite_number(calibrator_block["intercept"], "calibrator.intercept"),
            l2_penalty=_finite_number(
                calibrator_block["l2_penalty"], "calibrator.l2_penalty"
            ),
            calibration_count=calibrator_block["calibration_count"],
            calibration_event_rate=_finite_number(
                calibrator_block["calibration_event_rate"],
                "calibrator.calibration_event_rate",
            ),
            iterations=calibrator_block["iterations"],
        )
        # Public functions perform the remaining dataclass invariants.
        pd_math.predict_scores(classifier, ((0.0,) * len(coefficients),))
        pd_math.apply_platt(calibrator, (0.0,))
    except PDScoreError:
        raise
    except (KeyError, TypeError, pd_features.FeatureDataError, pd_math.PDMathError) as exc:
        raise PDScoreError(f"Modellartefakt ist unvollständig oder ungültig: {exc}") from exc
    return transformer, classifier, calibrator


def load_model(path: Path | str, *, verify_default_hash: bool = True) -> dict[str, object]:
    """Load a model and pin the bundled default model's exact bytes."""
    model_path = Path(path)
    is_default = model_path.resolve() == DEFAULT_MODEL.resolve()
    if verify_default_hash and not is_default:
        raise PDScoreError("Ein eigener Modellpfad benötigt ausdrücklich --allow-custom-model")
    if verify_default_hash and is_default and not model_path.is_file():
        raise PDScoreError(
            "Das Default-Modell fehlt. Das Projekt ist für einen Repository-Checkout "
            "beziehungsweise eine editierbare Installation ausgelegt: "
            "python -m pip install -e .; alternativ TENK_ANALYZER_HOME auf den "
            "geprüften Checkout setzen. Ein reines Code-Wheel enthält keine "
            "Daten- oder Modellartefakte."
        )
    if verify_default_hash and sha256_file(model_path) != DEFAULT_MODEL_SHA256:
        raise PDScoreError("Das gebündelte Default-Modell wurde verändert")
    artifact = read_json(model_path)
    _build_models(artifact)
    return artifact


def _raw_values(request: Mapping[str, object]) -> dict[str, Optional[float]]:
    values = request["financial_statement"]["values"]
    return {
        x_name: _finite_number(values[input_name], input_name, nullable=True)
        for input_name, x_name in INPUT_TO_X.items()
    }


def _relative_band(probability: float, reference: Mapping[str, object]) -> str:
    for boundary in reference["boundaries"]:
        if probability < boundary["upper_probability_exclusive"]:
            return boundary["upper_band"]
    return reference["final_band"]


def _clipped_features(
    raw: Mapping[str, object], transformer: pd_features.PDFeatureTransformer
) -> list[str]:
    transformed_raw = pd_features.transform_raw(raw)
    return [
        name
        for name, value, stats in zip(
            pd_features.FEATURE_NAMES, transformed_raw, transformer.statistics
        )
        if value < stats.winsor_lower or value > stats.winsor_upper
    ]


def _decimal_de(value: float, places: int) -> str:
    """Format one finite number with a German decimal comma."""
    return f"{value:.{places}f}".replace(".", ",")


def score_request(
    request: Mapping[str, object], artifact: Mapping[str, object]
) -> dict[str, object]:
    """Calculate one calibrated score and a self-contained explanation."""
    try:
        scoring_request, request_normalization = simple_request.normalize_request(request)
    except simple_request.SimpleRequestError as exc:
        raise PDScoreError(str(exc)) from exc
    normalized = validate_request(scoring_request)
    transformer, classifier, calibrator = _build_models(artifact)
    raw = _raw_values(scoring_request)
    vector = transformer.transform(raw)
    score = pd_math.predict_scores(classifier, (vector,))[0]
    raw_probability = pd_math.sigmoid(score)
    probability = pd_math.apply_platt(calibrator, (score,))[0]
    band = _relative_band(probability, artifact["relative_risk_reference"])
    contributions = pd_features.explain_contributions(
        vector, classifier.coefficients, top_n=8
    )
    clipped = _clipped_features(raw, transformer)
    named_raw = pd_features.transform_raw_named(raw)
    missing_count = sum(value is None for value in raw.values())
    test_metrics = artifact["evaluation"]["splits"]["test"]
    fiscal_year = normalized["fiscal_year"]
    temporal_ood = fiscal_year < 1999 or fiscal_year > 2018
    warnings = list(artifact["limitations_de"])
    if temporal_ood:
        warnings.insert(
            0,
            f"Das Eingabejahr {fiscal_year} liegt außerhalb der validierten Jahre 1999–2018.",
        )
    if missing_count:
        warnings.insert(0, f"{missing_count} von 17 Finanzwerten fehlen und wurden neutralisiert.")
    if clipped:
        warnings.insert(
            0,
            f"{len(clipped)} Modellmerkmale wurden auf den historischen Trainingsbereich begrenzt.",
        )
    percent = probability * 100.0
    per_thousand = probability * 1000.0
    result = {
        "schema_version": 1,
        "analysis_type": "calibrated_bankruptcy_pd12m_research",
        "request_id": scoring_request["request_id"],
        "entity": scoring_request["entity"],
        "as_of_date": scoring_request["as_of_date"],
        "financial_statement": {
            "fiscal_year": fiscal_year,
            "statement_date": scoring_request["financial_statement"]["statement_date"],
            "currency": "USD",
            "unit": "millions",
        },
        "bankruptcy_pd12m": {
            "status": "available_research_estimate",
            "event": artifact["target"]["event"],
            "horizon": artifact["target"]["horizon"],
            "probability": probability,
            "probability_percent": percent,
            "probability_display_de": f"{percent:.2f} %".replace(".", ","),
            "approximately_events_per_1000_comparable_cases": per_thousand,
            "relative_risk_band": band,
            "relative_risk_band_de": RISK_LABELS_DE[band],
            "relative_band_is_decision_threshold": False,
            "plain_language_de": (
                f"Das Modell schätzt rund {_decimal_de(per_thousand, 1)} gerichtliche "
                "Insolvenzen je "
                "1.000 vergleichbare historische Firm-Year-Fälle. Das ist eine "
                "statistische Häufigkeit, keine sichere Vorhersage für dieses Unternehmen."
            ),
        },
        "broader_payment_default_pd12m": {
            "status": "not_available",
            "probability": None,
            "reason_de": (
                "Die Trainingslabels decken Chapter 7/11 ab, aber nicht vollständig "
                "verpasste Zins-/Tilgungszahlungen, Distressed Exchanges oder Covenant Defaults."
            ),
        },
        "model": {
            "model_id": artifact["model_id"],
            "model_version": artifact["model_version"],
            "model_date": artifact["model_date"],
            "raw_uncalibrated_probability": raw_probability,
            "eligible_for_credit_decision": False,
            "human_review_required": True,
        },
        "validation": {
            "untouched_test_years": artifact["training_design"]["untouched_test_years"],
            "test_rows": test_metrics["rows"],
            "test_events": test_metrics["events"],
            "test_roc_auc": test_metrics["roc_auc"],
            "test_average_precision": test_metrics["average_precision"],
            "test_mean_predicted_probability": test_metrics["mean_predicted_probability"],
            "test_observed_event_rate": test_metrics["observed_event_rate"],
            "test_observed_to_expected_ratio": test_metrics["observed_to_expected_ratio"],
        },
        "data_quality": {
            "missing_financial_values": missing_count,
            "invalid_denominator_fraction": named_raw["invalid_denominator_fraction"],
            "features_clipped_to_training_range": clipped,
            "temporal_out_of_domain": temporal_ood,
            "population_out_of_domain_not_machine_verifiable": True,
        },
        "main_model_contributions": list(contributions),
        "warnings_de": warnings,
    }
    if request_normalization is not None:
        result["request_normalization"] = request_normalization
    json.dumps(result, ensure_ascii=False, sort_keys=True, allow_nan=False)
    return result


def render_human(result: Mapping[str, object]) -> str:
    """Render a compact explanation that can be read without model expertise."""
    estimate = result["bankruptcy_pd12m"]
    validation = result["validation"]
    quality = result["data_quality"]
    entity = result["entity"]
    lines = [
        f"Unternehmen: {entity['name']}",
        f"12M-Insolvenz-PD: {estimate['probability_display_de']}",
        f"Relative historische Risikoklasse: {estimate['relative_risk_band_de']}",
        estimate["plain_language_de"],
        "Breitere Zahlungsausfall-PD: nicht verfügbar (dafür fehlen vollständige Labels).",
    ]
    normalization = result.get("request_normalization")
    if isinstance(normalization, Mapping):
        missing = len(normalization["missing_financial_fields"])
        if missing:
            lines.append(
                "Eingabe: vereinfachtes Format; "
                f"{missing} fehlende Finanzfelder wurden offen ausgewiesen."
            )
        else:
            lines.append("Eingabe: vereinfachtes Format; alle 17 Finanzfelder vorhanden.")
    lines.extend([
        "",
        "Validierung:",
        (
            f"  Unangetasteter Test {validation['untouched_test_years'][0]}–"
            f"{validation['untouched_test_years'][1]}: {validation['test_rows']} Fälle, "
            f"{validation['test_events']} Insolvenzen, ROC-AUC "
            f"{_decimal_de(validation['test_roc_auc'], 3)}."
        ),
        (
            f"  Mittlere Test-PD "
            f"{_decimal_de(validation['test_mean_predicted_probability'] * 100, 3)} %; "
            f"beobachtet {_decimal_de(validation['test_observed_event_rate'] * 100, 3)} %."
        ),
        "",
        "Wichtigste Modellbeiträge (keine Kausalaussagen):",
    ])
    for item in result["main_model_contributions"][:5]:
        lines.append(
            f"  - {item['label_de']}: {item['direction_de']} den Modellscore "
            f"({item['log_odds_contribution']:+.3f})"
        )
    lines.extend(
        [
            "",
            "Daten-/Geltungsbereich:",
            f"  Fehlende Finanzwerte: {quality['missing_financial_values']}",
            f"  Begrenzte Ausreißermerkmale: {len(quality['features_clipped_to_training_range'])}",
            f"  Zeitlich außerhalb der Validierung: {'ja' if quality['temporal_out_of_domain'] else 'nein'}",
            "  Forschungsmodell; nicht für automatische Kreditentscheidungen freigegeben.",
        ]
    )
    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Kalibrierte Insolvenz-PD offline aus einer JSON-Anfrage berechnen."
    )
    parser.add_argument("request", type=Path)
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL)
    parser.add_argument("--human", action="store_true")
    parser.add_argument(
        "--allow-custom-model",
        action="store_true",
        help="Eigenes Modell laden; der gebündelte Modellhash wird dann nicht vorausgesetzt.",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        request = read_json(args.request)
        artifact = load_model(
            args.model,
            verify_default_hash=not args.allow_custom_model,
        )
        result = score_request(request, artifact)
    except (OSError, PDScoreError, pd_features.FeatureDataError, pd_math.PDMathError) as exc:
        sys.stderr.write(f"Scoring fehlgeschlagen: {exc}\n")
        return 2
    if args.human:
        sys.stdout.write(render_human(result))
    else:
        sys.stdout.write(
            json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
            + "\n"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
