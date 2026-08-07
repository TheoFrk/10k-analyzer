"""Render an offline, strictly synthetic probability-interface demonstration."""

import argparse
import hashlib
import json
import logging
import math
import re
import sys
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse


LOGGER = logging.getLogger(__name__)
SCHEMA_VERSION = 1
ANALYSIS_TYPE = "pd_interface_demonstrator"
DEFAULT_CATALOG = Path(__file__).resolve().parent / "examples" / "probability_demo" / "fixture_catalog.json"
DEFAULT_CATALOG_SHA256 = "01756b122f5cb7393e0c86468ea262c8d66f164ba9fe801ca5e6d7364a2bed1b"
CIK_PATTERN = re.compile(r"\d{10}\Z")
CONTROL_PATTERN = re.compile(r"[\x00-\x1f\x7f]")
DISPLAY_QUANTUM = Decimal("0.01")
REQUEST_FIELDS = {
    "schema_version", "request_id", "case_id", "cik", "as_of_date", "horizon_months"
}
ENTITY_FIELDS = {"cik", "name", "is_fictional"}
FILING_FIELDS = {"reporting_date", "filing_date", "form", "source_url"}
CASE_FIELDS = {
    "entity", "filing", "data_provenance", "synthetic_display",
    "synthetic_drivers", "case_explanation_de",
}
SYNTHETIC_DISPLAY_FIELDS = {
    "status", "probability_percent", "interval_percent", "risk_band"
}
INTERVAL_FIELDS = {"lower", "upper"}
DRIVER_FIELDS = {"label_de", "direction", "explanation_de"}
RESPONSE_FIELDS = {
    "schema_version", "analysis_type", "request", "entity", "filing",
    "data_provenance", "aaer_screening", "pd12m", "synthetic_ui_example",
    "synthetic_drivers", "plain_language_summary_de", "warnings_de",
}
RESPONSE_REQUEST_FIELDS = {"request_id", "case_id", "as_of_date", "horizon_months"}
SYNTHETIC_OUTPUT_FIELDS = {
    "status", "horizon_months", "illustrative_probability_percent",
    "illustrative_probability_display_de", "illustrative_interval_percent",
    "display_band", "fixture_version", "eligible_for_credit_decision",
}
RISK_LABELS = {
    "low": "niedrig",
    "elevated": "erhöht",
    "high": "hoch",
    "severe": "sehr hoch",
    "not_available": "nicht verfügbar",
}


class DemoValidationError(ValueError):
    """Represent one controlled request, fixture, or output validation error."""


def reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict:
    """Build one JSON object while rejecting duplicate field names."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise DemoValidationError(f"Doppelter JSON-Schlüssel: {key}")
        result[key] = value
    return result


def reject_nonfinite_constant(value: str) -> None:
    """Reject non-standard JSON constants such as NaN and Infinity."""
    raise DemoValidationError(f"Nicht-endlicher JSON-Wert ist unzulässig: {value}")


def read_json(path: Path) -> dict:
    """Read strict UTF-8 JSON from a local file."""
    try:
        with path.open("r", encoding="utf-8") as handle:
            value = json.load(
                handle,
                object_pairs_hook=reject_duplicate_keys,
                parse_constant=reject_nonfinite_constant,
            )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DemoValidationError(f"JSON kann nicht gelesen werden: {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise DemoValidationError(f"JSON-Wurzel muss ein Objekt sein: {path}")
    return value


def file_sha256(path: Path) -> str:
    """Return the SHA-256 digest of one local file."""
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise DemoValidationError(f"Datei kann nicht gehasht werden: {path}: {exc}") from exc
    return digest.hexdigest()


def load_catalog(path: Path, allow_custom: bool = False) -> tuple[dict, bool]:
    """Load the pinned default catalog or one explicitly allowed custom catalog."""
    resolved = path.resolve()
    default = DEFAULT_CATALOG.resolve()
    is_custom = resolved != default
    if is_custom and not allow_custom:
        raise DemoValidationError("Eigener Katalog benötigt ausdrücklich --allow-custom-catalog")
    if not is_custom and file_sha256(resolved) != DEFAULT_CATALOG_SHA256:
        raise DemoValidationError("Der freigegebene Default-Katalog wurde verändert")
    return read_json(resolved), is_custom


def require_exact_fields(value: dict, expected: set[str], location: str) -> None:
    """Reject missing and unknown object fields."""
    missing = sorted(expected - set(value))
    unknown = sorted(set(value) - expected)
    if missing:
        raise DemoValidationError(f"Pflichtfelder fehlen in {location}: {missing}")
    if unknown:
        raise DemoValidationError(f"Unbekannte Felder in {location}: {unknown}")


def require_string(value: object, location: str, allow_empty: bool = False) -> str:
    """Return one validated string."""
    if not isinstance(value, str):
        raise DemoValidationError(f"{location} muss Text sein")
    if not allow_empty and not value.strip():
        raise DemoValidationError(f"{location} darf nicht leer sein")
    if CONTROL_PATTERN.search(value):
        raise DemoValidationError(f"{location} darf keine Steuerzeichen oder Zeilenumbrüche enthalten")
    return value


def require_boolean(value: object, location: str) -> bool:
    """Return one strict JSON boolean."""
    if not isinstance(value, bool):
        raise DemoValidationError(f"{location} muss true oder false sein")
    return value


def require_number(value: object, location: str) -> float:
    """Return one finite JSON number while rejecting booleans."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DemoValidationError(f"{location} muss eine JSON-Zahl sein")
    try:
        decimal_value = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise DemoValidationError(f"{location} muss eine gültige Zahl sein") from exc
    if not decimal_value.is_finite():
        raise DemoValidationError(f"{location} muss endlich sein")
    try:
        number = float(decimal_value)
    except OverflowError as exc:
        raise DemoValidationError(f"{location} ist außerhalb des unterstützten Bereichs") from exc
    if not math.isfinite(number):
        raise DemoValidationError(f"{location} ist außerhalb des unterstützten Bereichs")
    return number


def require_display_percentage(value: object, location: str) -> Decimal:
    """Return a non-negative percentage with at most two decimal places."""
    require_number(value, location)
    number = Decimal(str(value))
    if number.is_zero() and number.is_signed():
        raise DemoValidationError(f"{location} darf nicht -0 sein")
    if not Decimal("0") <= number <= Decimal("100"):
        raise DemoValidationError(f"{location} muss zwischen 0 und 100 liegen")
    quantized = number.quantize(DISPLAY_QUANTUM, rounding=ROUND_HALF_UP)
    if quantized != number:
        raise DemoValidationError(f"{location} darf höchstens zwei Nachkommastellen haben")
    return quantized


def parse_iso_date(value: object, location: str) -> date:
    """Return one canonical ISO date."""
    text = require_string(value, location)
    try:
        parsed = date.fromisoformat(text)
    except ValueError as exc:
        raise DemoValidationError(f"{location} muss YYYY-MM-DD sein") from exc
    if parsed.isoformat() != text:
        raise DemoValidationError(f"{location} muss kanonisch YYYY-MM-DD sein")
    return parsed


def validate_cik(value: object, location: str) -> str:
    """Require a zero-padded ten-digit CIK string."""
    text = require_string(value, location)
    if not CIK_PATTERN.fullmatch(text):
        raise DemoValidationError(f"{location} muss zehnstelliger Text sein")
    return text


def validate_request(request: dict) -> dict:
    """Validate and return one demo request."""
    require_exact_fields(request, REQUEST_FIELDS, "request")
    version = request["schema_version"]
    if isinstance(version, bool) or not isinstance(version, int) or version != SCHEMA_VERSION:
        raise DemoValidationError("Nicht unterstützte request.schema_version")
    require_string(request["request_id"], "request.request_id")
    require_string(request["case_id"], "request.case_id")
    validate_cik(request["cik"], "request.cik")
    parse_iso_date(request["as_of_date"], "request.as_of_date")
    horizon = request["horizon_months"]
    if isinstance(horizon, bool) or not isinstance(horizon, int) or horizon != 12:
        raise DemoValidationError("request.horizon_months muss für diese Demo 12 sein")
    return request


def expected_risk_band(probability: float) -> str:
    """Map a synthetic percentage to one display-only risk band."""
    value = Decimal(str(probability)).quantize(DISPLAY_QUANTUM, rounding=ROUND_HALF_UP)
    if value < Decimal("2.00"):
        return "low"
    if value < Decimal("10.00"):
        return "elevated"
    if value < Decimal("30.00"):
        return "high"
    return "severe"


def validate_interval(value: object, probability: float, location: str) -> dict:
    """Validate one synthetic uncertainty interval."""
    if not isinstance(value, dict):
        raise DemoValidationError(f"{location} muss ein Objekt sein")
    require_exact_fields(value, INTERVAL_FIELDS, location)
    lower = require_display_percentage(value["lower"], f"{location}.lower")
    upper = require_display_percentage(value["upper"], f"{location}.upper")
    middle = require_display_percentage(probability, f"{location}.probability")
    if not (Decimal("0") <= lower <= middle <= upper <= Decimal("100")):
        raise DemoValidationError(f"{location} muss 0 <= lower <= PD <= upper <= 100 erfüllen")
    return {"lower": float(lower), "upper": float(upper)}


def validate_driver(value: object, index: int) -> dict:
    """Validate one plain-language synthetic driver."""
    location = f"case.synthetic_drivers[{index}]"
    if not isinstance(value, dict):
        raise DemoValidationError(f"{location} muss ein Objekt sein")
    require_exact_fields(value, DRIVER_FIELDS, location)
    require_string(value["label_de"], f"{location}.label_de")
    require_string(value["explanation_de"], f"{location}.explanation_de")
    if value["direction"] not in {"higher", "lower", "neutral"}:
        raise DemoValidationError(f"{location}.direction ist ungültig")
    return value


def validate_filing(value: object, as_of: date, cik: str, is_fictional: bool) -> dict:
    """Validate filing metadata without using it as a model estimate."""
    if not isinstance(value, dict):
        raise DemoValidationError("case.filing muss ein Objekt sein")
    require_exact_fields(value, FILING_FIELDS, "case.filing")
    reporting = parse_iso_date(value["reporting_date"], "case.filing.reporting_date")
    filing = parse_iso_date(value["filing_date"], "case.filing.filing_date")
    require_string(value["form"], "case.filing.form")
    source_url = value["source_url"]
    if is_fictional and source_url is not None:
        raise DemoValidationError("Fiktionale Fälle dürfen keine reale source_url tragen")
    if not is_fictional:
        text = require_string(source_url, "case.filing.source_url")
        parsed = urlparse(text)
        prefix = f"/Archives/edgar/data/{int(cik)}/"
        if parsed.scheme != "https" or parsed.netloc != "www.sec.gov" or not parsed.path.startswith(prefix):
            raise DemoValidationError("Reale Filing-URL muss zum CIK-Pfad auf www.sec.gov passen")
    if not reporting <= filing <= as_of:
        raise DemoValidationError("Es muss reporting_date <= filing_date <= as_of_date gelten")
    return value


def validate_synthetic_display(value: object) -> Optional[dict]:
    """Validate one visible but explicitly synthetic probability fixture."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise DemoValidationError("case.synthetic_display muss ein Objekt oder null sein")
    require_exact_fields(value, SYNTHETIC_DISPLAY_FIELDS, "case.synthetic_display")
    if value["status"] != "synthetic_display_only":
        raise DemoValidationError("Synthetische Anzeige benötigt status=synthetic_display_only")
    probability = require_display_percentage(
        value["probability_percent"], "case.synthetic_display.probability_percent"
    )
    validate_interval(
        value["interval_percent"], float(probability), "case.synthetic_display.interval_percent"
    )
    if value["risk_band"] != expected_risk_band(float(probability)):
        raise DemoValidationError("Synthetische Risikoklasse passt nicht zum Testwert")
    return value


def validate_case(case: object, request: dict) -> dict:
    """Validate the selected fixture case and its request binding."""
    if not isinstance(case, dict):
        raise DemoValidationError("Ausgewählter Katalogfall muss ein Objekt sein")
    require_exact_fields(case, CASE_FIELDS, "case")
    entity = case["entity"]
    if not isinstance(entity, dict):
        raise DemoValidationError("case.entity muss ein Objekt sein")
    require_exact_fields(entity, ENTITY_FIELDS, "case.entity")
    cik = validate_cik(entity["cik"], "case.entity.cik")
    require_string(entity["name"], "case.entity.name")
    require_boolean(entity["is_fictional"], "case.entity.is_fictional")
    if cik != request["cik"]:
        raise DemoValidationError("Request-CIK passt nicht zum ausgewählten Katalogfall")
    as_of = parse_iso_date(request["as_of_date"], "request.as_of_date")
    filing = validate_filing(case["filing"], as_of, cik, entity["is_fictional"])
    if filing["filing_date"] != request["as_of_date"]:
        raise DemoValidationError("Demo-as_of_date muss exakt dem Fixture-Filing-Datum entsprechen")
    synthetic = validate_synthetic_display(case["synthetic_display"])
    require_string(case["data_provenance"], "case.data_provenance")
    require_string(case["case_explanation_de"], "case.case_explanation_de")
    if not isinstance(case["synthetic_drivers"], list):
        raise DemoValidationError("case.synthetic_drivers muss eine Liste sein")
    if synthetic is None and case["synthetic_drivers"]:
        raise DemoValidationError("Ohne synthetische Anzeige sind keine Testtreiber zulässig")
    if synthetic is not None and not case["synthetic_drivers"]:
        raise DemoValidationError("Eine synthetische Anzeige benötigt mindestens einen Testtreiber")
    for index, driver in enumerate(case["synthetic_drivers"]):
        validate_driver(driver, index)
    return case


def load_selected_case(catalog: dict, request: dict) -> tuple[str, dict]:
    """Return catalog version and the request-selected fixture."""
    require_exact_fields(catalog, {"schema_version", "catalog_version", "cases"}, "catalog")
    version_value = catalog["schema_version"]
    if isinstance(version_value, bool) or not isinstance(version_value, int) or version_value != SCHEMA_VERSION:
        raise DemoValidationError("Nicht unterstützte catalog.schema_version")
    version = require_string(catalog["catalog_version"], "catalog.catalog_version")
    cases = catalog["cases"]
    if not isinstance(cases, dict):
        raise DemoValidationError("catalog.cases muss ein Objekt sein")
    case_id = request["case_id"]
    if case_id not in cases:
        raise DemoValidationError(f"Unbekannter Demo-Fall: {case_id}")
    return version, validate_case(cases[case_id], request)


def format_percent(value: float) -> str:
    """Format one percentage for a German-language human display."""
    number = Decimal(str(value)).quantize(DISPLAY_QUANTUM, rounding=ROUND_HALF_UP)
    return f"{number:.2f}".replace(".", ",") + " %"


def synthetic_warning(case: dict) -> str:
    """Return the entity-specific synthetic-data warning."""
    if case["entity"]["is_fictional"]:
        return "Unternehmen, Wahrscheinlichkeit, Intervall und Treiber sind vollständig fiktional."
    name = case["entity"]["name"]
    return (
        f"Bei {name} sind nur Identität und Filing-Metadaten real; "
        "Wahrscheinlichkeit, Intervall und Treiber sind erfundene Testwerte."
    )


def build_pd_output() -> dict:
    """Build the truthful current PD block, which is always unavailable."""
    return {
        "status": "not_available_uncalibrated", "horizon_months": 12,
        "probability_percent": None, "probability_display_de": "nicht verfügbar",
        "interval_percent": None,
        "risk_band": {"code": "not_available", "label_de": RISK_LABELS["not_available"]},
        "model_version": None, "eligible_for_credit_decision": False,
    }


def build_synthetic_output(case: dict, catalog_version: str) -> Optional[dict]:
    """Build a separately named synthetic UI example, never a model PD."""
    source = case["synthetic_display"]
    if source is None:
        return None
    probability = float(require_display_percentage(
        source["probability_percent"], "case.synthetic_display.probability_percent"
    ))
    interval = source["interval_percent"]
    return {
        "status": source["status"], "horizon_months": 12,
        "illustrative_probability_percent": probability,
        "illustrative_probability_display_de": format_percent(probability),
        "illustrative_interval_percent": {
            "lower": float(interval["lower"]), "upper": float(interval["upper"])
        },
        "display_band": {
            "code": source["risk_band"], "label_de": RISK_LABELS[source["risk_band"]]
        },
        "fixture_version": catalog_version,
        "eligible_for_credit_decision": False,
    }


def build_warnings(case: dict) -> list[str]:
    """Build mandatory methodological warnings for every response."""
    warnings = []
    if case["synthetic_display"] is not None:
        warnings.append(
            "SYNTHETISCHES TESTBEISPIEL: Die sichtbare Wahrscheinlichkeit stammt aus "
            "einer Fixture, nicht aus einem trainierten oder kalibrierten Modell."
        )
        warnings.append(synthetic_warning(case))
    else:
        warnings.append(
            "Es liegt noch kein fachlich geprüftes Default-Labelset und kein "
            "kalibriertes Insolvenz- oder Zahlungsausfallmodell vor."
        )
    warnings.append("AAER-Auffälligkeit und Insolvenz-/Zahlungsausfall sind getrennte Zielgrößen.")
    warnings.append("Nicht für Kreditentscheidungen, Limits, Pricing oder regulatorische Meldungen verwenden.")
    return warnings


def build_response(request: dict, catalog: dict) -> dict:
    """Build one deterministic, plain-language demo response."""
    validate_request(request)
    catalog_version, case = load_selected_case(catalog, request)
    response = {
        "schema_version": SCHEMA_VERSION,
        "analysis_type": ANALYSIS_TYPE,
        "request": {
            "request_id": request["request_id"], "case_id": request["case_id"],
            "as_of_date": request["as_of_date"], "horizon_months": request["horizon_months"],
        },
        "entity": case["entity"],
        "filing": case["filing"],
        "data_provenance": case["data_provenance"],
        "aaer_screening": {
            "status": "separate_target_not_evaluated", "score": None,
            "explanation_de": "Der AAER-Auffälligkeitsscore ist keine Ausfallwahrscheinlichkeit.",
        },
        "pd12m": build_pd_output(),
        "synthetic_ui_example": build_synthetic_output(case, catalog_version),
        "synthetic_drivers": case["synthetic_drivers"],
        "plain_language_summary_de": case["case_explanation_de"],
        "warnings_de": build_warnings(case),
    }
    return validate_response(response)


def validate_synthetic_output(value: object) -> Optional[dict]:
    """Validate a separately named illustrative UI block."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise DemoValidationError("synthetic_ui_example muss ein Objekt oder null sein")
    require_exact_fields(value, SYNTHETIC_OUTPUT_FIELDS, "synthetic_ui_example")
    if value["status"] != "synthetic_display_only" or value["horizon_months"] != 12:
        raise DemoValidationError("Ungültiger Status oder Horizont der UI-Fixture")
    probability = require_display_percentage(
        value["illustrative_probability_percent"],
        "synthetic_ui_example.illustrative_probability_percent",
    )
    expected_display = format_percent(float(probability))
    if value["illustrative_probability_display_de"] != expected_display:
        raise DemoValidationError("Synthetische Prozentanzeige ist inkonsistent")
    validate_interval(
        value["illustrative_interval_percent"], float(probability),
        "synthetic_ui_example.illustrative_interval_percent",
    )
    band = value["display_band"]
    if not isinstance(band, dict) or set(band) != {"code", "label_de"}:
        raise DemoValidationError("synthetic_ui_example.display_band ist ungültig")
    expected_band = expected_risk_band(float(probability))
    if band != {"code": expected_band, "label_de": RISK_LABELS[expected_band]}:
        raise DemoValidationError("Synthetische UI-Testklasse ist inkonsistent")
    require_string(value["fixture_version"], "synthetic_ui_example.fixture_version")
    if value["eligible_for_credit_decision"] is not False:
        raise DemoValidationError("Eine UI-Fixture darf nie kreditentscheidungsfähig sein")
    return value


def validate_response(response: object) -> dict:
    """Reject a mutated or internally inconsistent demo response."""
    if not isinstance(response, dict):
        raise DemoValidationError("Response muss ein Objekt sein")
    require_exact_fields(response, RESPONSE_FIELDS, "response")
    version = response["schema_version"]
    if isinstance(version, bool) or not isinstance(version, int) or version != SCHEMA_VERSION:
        raise DemoValidationError("Ungültige response.schema_version")
    if response["analysis_type"] != ANALYSIS_TYPE:
        raise DemoValidationError("Ungültiger response.analysis_type")
    request = response["request"]
    if not isinstance(request, dict):
        raise DemoValidationError("response.request muss ein Objekt sein")
    require_exact_fields(request, RESPONSE_REQUEST_FIELDS, "response.request")
    require_string(request["request_id"], "response.request.request_id")
    require_string(request["case_id"], "response.request.case_id")
    as_of = parse_iso_date(request["as_of_date"], "response.request.as_of_date")
    if request["horizon_months"] != 12 or isinstance(request["horizon_months"], bool):
        raise DemoValidationError("response.request.horizon_months muss 12 sein")
    validate_response_body(response, as_of)
    return response


def validate_response_body(response: dict, as_of: date) -> None:
    """Validate entity, evidence, PD guardrails, drivers, and warnings."""
    entity = response["entity"]
    if not isinstance(entity, dict):
        raise DemoValidationError("response.entity muss ein Objekt sein")
    require_exact_fields(entity, ENTITY_FIELDS, "response.entity")
    cik = validate_cik(entity["cik"], "response.entity.cik")
    require_string(entity["name"], "response.entity.name")
    is_fictional = require_boolean(entity["is_fictional"], "response.entity.is_fictional")
    filing = validate_filing(response["filing"], as_of, cik, is_fictional)
    if filing["filing_date"] != as_of.isoformat():
        raise DemoValidationError("Response-Stichtag passt nicht zur Fixture")
    require_string(response["data_provenance"], "response.data_provenance")
    require_string(response["plain_language_summary_de"], "response.plain_language_summary_de")
    expected_aaer = {
        "status": "separate_target_not_evaluated", "score": None,
        "explanation_de": "Der AAER-Auffälligkeitsscore ist keine Ausfallwahrscheinlichkeit.",
    }
    if response["aaer_screening"] != expected_aaer:
        raise DemoValidationError("AAER- und PD-Namensräume wurden verändert")
    if response["pd12m"] != build_pd_output():
        raise DemoValidationError("Der echte PD-Block muss unkalibriert und null bleiben")
    synthetic = validate_synthetic_output(response["synthetic_ui_example"])
    validate_response_drivers_and_warnings(response, synthetic)


def validate_response_drivers_and_warnings(response: dict, synthetic: Optional[dict]) -> None:
    """Validate synthetic drivers and mandatory warnings."""
    drivers = response["synthetic_drivers"]
    if not isinstance(drivers, list):
        raise DemoValidationError("response.synthetic_drivers muss eine Liste sein")
    if synthetic is None and drivers:
        raise DemoValidationError("Ohne UI-Fixture sind keine synthetischen Treiber zulässig")
    if synthetic is not None and not drivers:
        raise DemoValidationError("UI-Fixture benötigt mindestens einen synthetischen Treiber")
    for index, driver in enumerate(drivers):
        validate_driver(driver, index)
    warnings = response["warnings_de"]
    if not isinstance(warnings, list) or not warnings:
        raise DemoValidationError("response.warnings_de muss eine nichtleere Liste sein")
    for index, warning in enumerate(warnings):
        require_string(warning, f"response.warnings_de[{index}]")
    joined = " ".join(warnings)
    if "getrennte Zielgrößen" not in joined or "Nicht für Kreditentscheidungen" not in joined:
        raise DemoValidationError("Methodische Pflichtwarnungen fehlen")
    if synthetic is not None and "SYNTHETISCHES TESTBEISPIEL" not in joined:
        raise DemoValidationError("Synthetische Pflichtwarnung fehlt")


def canonical_json_bytes(value: dict) -> bytes:
    """Serialize a deterministic UTF-8 JSON response."""
    validate_response(value)
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return (text + "\n").encode("utf-8")


def render_human(response: dict) -> str:
    """Render the response for readers without ML knowledge."""
    validate_response(response)
    entity = response["entity"]
    pd = response["pd12m"]
    synthetic = response["synthetic_ui_example"]
    lines = [
        f"Unternehmen: {entity['name']} (CIK {entity['cik']})",
        f"Stand / Horizont: {response['request']['as_of_date']} / 12 Monate",
        "Status: KEIN KALIBRIERTES PD-MODELL – ECHTE PD NICHT VERFÜGBAR",
        f"Kalibrierte 12-Monats-PD: {pd['probability_display_de']}",
    ]
    if synthetic is not None:
        interval = synthetic["illustrative_interval_percent"]
        lines.append(
            "SYNTHETISCHE UI-TEST-PD: "
            f"{synthetic['illustrative_probability_display_de']} – ERFUNDENER WERT"
        )
        lines.append(f"Frei gewählte UI-Testklasse: {synthetic['display_band']['label_de']}")
        lines.append(
            "Synthetisches Darstellungsintervall: "
            f"{format_percent(interval['lower'])} bis {format_percent(interval['upper'])}"
        )
    lines.append(f"Datenherkunft: {response['data_provenance']}")
    lines.append(f"Einordnung: {response['plain_language_summary_de']}")
    if response["synthetic_drivers"]:
        lines.append("Synthetische Treiber im Testbeispiel:")
        for driver in response["synthetic_drivers"]:
            lines.append(f"- {driver['label_de']}: {driver['explanation_de']}")
    lines.append("Warnungen:")
    for warning in response["warnings_de"]:
        lines.append(f"- {warning}")
    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser."""
    parser = argparse.ArgumentParser(
        description="Offline-PD-Schnittstelle mit ausschließlich synthetischen Testwerten."
    )
    parser.add_argument("request", type=Path, help="JSON-Anfrage aus examples/probability_demo")
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG)
    parser.add_argument(
        "--allow-custom-catalog", action="store_true",
        help="Unsicheren eigenen Fixture-Katalog ausdrücklich zulassen",
    )
    parser.add_argument("--human", action="store_true", help="Verständliche Textansicht statt JSON")
    parser.add_argument("--log-level", choices=("DEBUG", "INFO", "WARNING", "ERROR"), default="WARNING")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    """Run the offline interface demonstrator."""
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=getattr(logging, args.log_level), format="%(levelname)s %(message)s")
    try:
        request = read_json(args.request)
        catalog, is_custom = load_catalog(args.catalog, args.allow_custom_catalog)
        response = build_response(request, catalog)
        if is_custom:
            response["warnings_de"].insert(
                0, "NICHT FREIGEGEBENER EIGENER KATALOG: Alle Werte erneut fachlich prüfen."
            )
            validate_response(response)
    except DemoValidationError as exc:
        LOGGER.error("%s", exc)
        return 2
    if args.human:
        sys.stdout.write(render_human(response))
    else:
        sys.stdout.buffer.write(canonical_json_bytes(response))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
