"""Interpretable accounting features for a future 12-month PD model.

The public American Bankruptcy Dataset stores accounting line items as ``X1``
through ``X18``.  This module converts them into ratios whose economic meaning is
visible in a model report, then applies train-fitted winsorisation and z-scaling.

``X8`` is market capitalisation.  It is deliberately not used: a private borrower
or an offline bank workflow need not have a quoted market value.  All statistical
parameters are fitted from the training iterable only.  Undefined ratios receive a
neutral raw value of zero and are accompanied by data-quality features; neither
``NaN`` nor infinity can leave this module.

Only the Python standard library is used.
"""

from __future__ import annotations

import json
import math
from array import array
from dataclasses import dataclass
from typing import Iterable, Mapping, Optional, Sequence


ARTIFACT_SCHEMA_VERSION = 1
FEATURE_VERSION = "american_bankruptcy_ratios_v1"
DEFAULT_LOWER_QUANTILE = 0.01
DEFAULT_UPPER_QUANTILE = 0.99
NUMERIC_SAFETY_LIMIT = 1.0e100
MIN_SCALE = 1.0e-12


class FeatureDataError(ValueError):
    """Report invalid transformer state or an unusable public API argument."""


RAW_FIELD_DESCRIPTIONS = {
    "X1": "Current assets",
    "X2": "Cost of goods sold",
    "X3": "Depreciation and amortisation",
    "X4": "EBITDA",
    "X5": "Inventory",
    "X6": "Net income",
    "X7": "Total receivables",
    "X8": "Market value (optional and deliberately not modelled)",
    "X9": "Net sales",
    "X10": "Total assets",
    "X11": "Total long-term debt",
    "X12": "EBIT",
    "X13": "Gross profit",
    "X14": "Total current liabilities",
    "X15": "Retained earnings",
    "X16": "Total revenue",
    "X17": "Total liabilities",
    "X18": "Total operating expenses",
}

# X8 is intentionally absent.  The order is a versioned model interface.
REQUIRED_RAW_FIELDS = tuple(f"X{number}" for number in range(1, 19) if number != 8)
POSITIVE_DENOMINATOR_FIELDS = ("X2", "X9", "X10", "X14", "X16")


@dataclass(frozen=True)
class FeatureDefinition:
    """Describe one ordered model input in language suitable for a report."""

    name: str
    label_de: str
    formula: str
    description_de: str

    def to_dict(self) -> dict[str, str]:
        """Return a JSON-compatible description without implementation details."""
        return {
            "name": self.name,
            "label_de": self.label_de,
            "formula": self.formula,
            "description_de": self.description_de,
        }


FEATURE_DEFINITIONS = (
    FeatureDefinition(
        "log_total_assets",
        "Unternehmensgröße (Vermögen)",
        "log(1 + X10)",
        "Logarithmierte Bilanzsumme; reduziert reine Größeneffekte und Ausreißer.",
    ),
    FeatureDefinition(
        "log_total_revenue",
        "Unternehmensgröße (Umsatz)",
        "log(1 + X16)",
        "Logarithmierter Gesamtumsatz als zweite, marktwertfreie Größenkennzahl.",
    ),
    FeatureDefinition(
        "current_ratio",
        "Liquiditätsgrad",
        "X1 / X14",
        "Kurzfristiges Vermögen je Einheit kurzfristiger Verbindlichkeiten.",
    ),
    FeatureDefinition(
        "working_capital_to_assets",
        "Nettoumlaufvermögen zu Vermögen",
        "(X1 - X14) / X10",
        "Kurzfristiger Finanzierungspuffer relativ zur Bilanzsumme.",
    ),
    FeatureDefinition(
        "current_assets_to_assets",
        "Kurzfristiges Vermögen zu Vermögen",
        "X1 / X10",
        "Anteil kurzfristig gebundener Vermögenswerte an der Bilanzsumme.",
    ),
    FeatureDefinition(
        "current_liabilities_to_assets",
        "Kurzfristige Verbindlichkeiten zu Vermögen",
        "X14 / X10",
        "Kurzfristiger Verpflichtungsdruck relativ zur Bilanzsumme.",
    ),
    FeatureDefinition(
        "liabilities_to_assets",
        "Gesamtverschuldungsquote",
        "X17 / X10",
        "Gesamte Verbindlichkeiten relativ zur Bilanzsumme.",
    ),
    FeatureDefinition(
        "long_term_debt_to_assets",
        "Langfristige Schuldenquote",
        "X11 / X10",
        "Langfristige Finanzverbindlichkeiten relativ zur Bilanzsumme.",
    ),
    FeatureDefinition(
        "retained_earnings_to_assets",
        "Gewinnrücklagen zu Vermögen",
        "X15 / X10",
        "Kumulierte Innenfinanzierung relativ zur Bilanzsumme.",
    ),
    FeatureDefinition(
        "ebit_to_assets",
        "Operative Gesamtkapitalrendite",
        "X12 / X10",
        "EBIT relativ zur Bilanzsumme.",
    ),
    FeatureDefinition(
        "ebitda_to_assets",
        "EBITDA zu Vermögen",
        "X4 / X10",
        "Operatives Ergebnis vor Abschreibungen relativ zur Bilanzsumme.",
    ),
    FeatureDefinition(
        "net_income_to_assets",
        "Nettorendite auf Vermögen",
        "X6 / X10",
        "Jahresüberschuss relativ zur Bilanzsumme.",
    ),
    FeatureDefinition(
        "revenue_to_assets",
        "Kapitalumschlag",
        "X16 / X10",
        "Gesamtumsatz je Einheit Vermögen.",
    ),
    FeatureDefinition(
        "net_sales_to_assets",
        "Nettoverkaufsumschlag",
        "X9 / X10",
        "Nettoverkaufserlöse je Einheit Vermögen.",
    ),
    FeatureDefinition(
        "gross_margin",
        "Bruttomarge",
        "X13 / X16",
        "Bruttoergebnis relativ zum Gesamtumsatz.",
    ),
    FeatureDefinition(
        "ebit_margin",
        "EBIT-Marge",
        "X12 / X16",
        "EBIT relativ zum Gesamtumsatz.",
    ),
    FeatureDefinition(
        "ebitda_margin",
        "EBITDA-Marge",
        "X4 / X16",
        "EBITDA relativ zum Gesamtumsatz.",
    ),
    FeatureDefinition(
        "net_margin",
        "Nettomarge",
        "X6 / X16",
        "Jahresüberschuss relativ zum Gesamtumsatz.",
    ),
    FeatureDefinition(
        "cogs_to_revenue",
        "Herstellungskostenquote",
        "X2 / X16",
        "Herstellungskosten relativ zum Gesamtumsatz.",
    ),
    FeatureDefinition(
        "operating_expenses_to_revenue",
        "Betriebsaufwandsquote",
        "X18 / X16",
        "Betriebsaufwendungen relativ zum Gesamtumsatz.",
    ),
    FeatureDefinition(
        "depreciation_to_revenue",
        "Abschreibungsquote",
        "X3 / X16",
        "Abschreibungen und Amortisation relativ zum Gesamtumsatz.",
    ),
    FeatureDefinition(
        "inventory_to_revenue",
        "Vorratsbindung",
        "X5 / X16",
        "Vorräte relativ zum Gesamtumsatz.",
    ),
    FeatureDefinition(
        "receivables_to_revenue",
        "Forderungsbindung",
        "X7 / X16",
        "Forderungen relativ zum Gesamtumsatz.",
    ),
    FeatureDefinition(
        "net_sales_to_revenue",
        "Nettoverkauf zu Gesamtumsatz",
        "X9 / X16",
        "Nettoverkaufserlöse relativ zum ausgewiesenen Gesamtumsatz.",
    ),
    FeatureDefinition(
        "inventory_to_cogs",
        "Vorräte zu Herstellungskosten",
        "X5 / X2",
        "Vorratsbestand relativ zu den jährlichen Herstellungskosten.",
    ),
    FeatureDefinition(
        "receivables_to_net_sales",
        "Forderungen zu Nettoverkauf",
        "X7 / X9",
        "Forderungsbestand relativ zu den Nettoverkaufserlösen.",
    ),
    FeatureDefinition(
        "missing_input_fraction",
        "Anteil fehlender Eingabewerte",
        "missing(X1..X18 ohne X8) / 17",
        "Datenqualitätsindikator; X8 zählt bewusst nicht als fehlend.",
    ),
    FeatureDefinition(
        "invalid_denominator_fraction",
        "Anteil unbrauchbarer Nenner",
        "nonpositive_or_missing(X2,X9,X10,X14,X16) / 5",
        "Kennzeichnet Kennzahlen, die wegen fehlender oder nichtpositiver Nenner neutralisiert wurden.",
    ),
)

FEATURE_NAMES = tuple(definition.name for definition in FEATURE_DEFINITIONS)
FEATURE_INDEX = {name: index for index, name in enumerate(FEATURE_NAMES)}


def describe_features() -> tuple[dict[str, str], ...]:
    """Return descriptions in exactly the same order as model vectors."""
    return tuple(definition.to_dict() for definition in FEATURE_DEFINITIONS)


def _number(value: object) -> Optional[float]:
    """Parse one CSV-like numeric value, treating non-finite data as unavailable."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return None
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if math.isfinite(parsed) else None


def _bounded(value: float) -> float:
    """Enforce a very wide numerical safety rail, not a statistical winsor limit."""
    if not math.isfinite(value):
        return 0.0
    return max(-NUMERIC_SAFETY_LIMIT, min(NUMERIC_SAFETY_LIMIT, value))


def _positive_log(value: Optional[float]) -> float:
    """Return a finite log-size feature or a neutral value for invalid size data."""
    if value is None or value <= 0.0:
        return 0.0
    return _bounded(math.log1p(min(value, NUMERIC_SAFETY_LIMIT)))


def _ratio(numerator: Optional[float], denominator: Optional[float]) -> float:
    """Divide only by an economically valid positive denominator."""
    if numerator is None or denominator is None or denominator <= 0.0:
        return 0.0
    try:
        result = numerator / denominator
    except (OverflowError, ZeroDivisionError):
        return 0.0
    return _bounded(result)


def _difference(left: Optional[float], right: Optional[float]) -> Optional[float]:
    """Subtract two available values while preventing an infinite intermediate."""
    if left is None or right is None:
        return None
    result = left - right
    return _bounded(result) if math.isfinite(result) else None


def transform_raw(row: Mapping[str, object]) -> tuple[float, ...]:
    """Convert one X1..X18 mapping into the stable raw feature vector.

    The function accepts CSV strings or numeric values.  Missing, malformed, NaN and
    infinite values never propagate.  ``X8`` may be absent and never affects the
    result.  Ratios with an unusable numerator or denominator are set to zero; the
    final two features disclose the associated data-quality limitation.
    """
    if not isinstance(row, Mapping):
        raise FeatureDataError("row muss ein Mapping mit X1..X18-Feldern sein")
    values = {field: _number(row.get(field)) for field in REQUIRED_RAW_FIELDS}
    assets = values["X10"]
    current_liabilities = values["X14"]
    revenue = values["X16"]
    cogs = values["X2"]
    net_sales = values["X9"]

    missing_fraction = sum(values[field] is None for field in REQUIRED_RAW_FIELDS) / len(
        REQUIRED_RAW_FIELDS
    )
    invalid_denominator_fraction = sum(
        values[field] is None or values[field] <= 0.0
        for field in POSITIVE_DENOMINATOR_FIELDS
    ) / len(POSITIVE_DENOMINATOR_FIELDS)

    raw = (
        _positive_log(assets),
        _positive_log(revenue),
        _ratio(values["X1"], current_liabilities),
        _ratio(_difference(values["X1"], current_liabilities), assets),
        _ratio(values["X1"], assets),
        _ratio(current_liabilities, assets),
        _ratio(values["X17"], assets),
        _ratio(values["X11"], assets),
        _ratio(values["X15"], assets),
        _ratio(values["X12"], assets),
        _ratio(values["X4"], assets),
        _ratio(values["X6"], assets),
        _ratio(revenue, assets),
        _ratio(net_sales, assets),
        _ratio(values["X13"], revenue),
        _ratio(values["X12"], revenue),
        _ratio(values["X4"], revenue),
        _ratio(values["X6"], revenue),
        _ratio(cogs, revenue),
        _ratio(values["X18"], revenue),
        _ratio(values["X3"], revenue),
        _ratio(values["X5"], revenue),
        _ratio(values["X7"], revenue),
        _ratio(net_sales, revenue),
        _ratio(values["X5"], cogs),
        _ratio(values["X7"], net_sales),
        missing_fraction,
        invalid_denominator_fraction,
    )
    if len(raw) != len(FEATURE_NAMES) or not all(math.isfinite(value) for value in raw):
        raise AssertionError("interner Fehler: Raw-Featurevektor ist nicht endlich")
    return raw


def transform_raw_named(row: Mapping[str, object]) -> dict[str, float]:
    """Return ``transform_raw`` as an insertion-ordered name/value mapping."""
    return dict(zip(FEATURE_NAMES, transform_raw(row)))


def _quantile(sorted_values: Sequence[float], probability: float) -> float:
    """Compute a deterministic linearly interpolated empirical quantile."""
    if not sorted_values:
        raise FeatureDataError("Quantil kann nicht aus einer leeren Stichprobe berechnet werden")
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    position = (len(sorted_values) - 1) * probability
    lower_index = int(math.floor(position))
    upper_index = int(math.ceil(position))
    if lower_index == upper_index:
        return float(sorted_values[lower_index])
    weight = position - lower_index
    return float(
        sorted_values[lower_index] * (1.0 - weight) + sorted_values[upper_index] * weight
    )


@dataclass(frozen=True)
class FeatureStatistics:
    """Train-fitted limits and z-scaling parameters for one ordered feature."""

    name: str
    winsor_lower: float
    winsor_upper: float
    mean: float
    scale: float

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-compatible representation."""
        return {
            "name": self.name,
            "winsor_lower": self.winsor_lower,
            "winsor_upper": self.winsor_upper,
            "mean": self.mean,
            "scale": self.scale,
        }


class PDFeatureTransformer:
    """Fit train-only winsor limits and standardisation for ordered PD features."""

    def __init__(
        self,
        lower_quantile: float = DEFAULT_LOWER_QUANTILE,
        upper_quantile: float = DEFAULT_UPPER_QUANTILE,
    ) -> None:
        lower = _validated_probability(lower_quantile, "lower_quantile")
        upper = _validated_probability(upper_quantile, "upper_quantile")
        if lower >= upper:
            raise FeatureDataError("lower_quantile muss kleiner als upper_quantile sein")
        self.lower_quantile = lower
        self.upper_quantile = upper
        self.training_rows = 0
        self.statistics: tuple[FeatureStatistics, ...] = ()

    @property
    def is_fitted(self) -> bool:
        """Whether train statistics are available."""
        return bool(self.statistics)

    def fit(self, training_rows: Iterable[Mapping[str, object]]) -> "PDFeatureTransformer":
        """Fit all preprocessing parameters from the supplied training rows only."""
        if self.is_fitted:
            raise FeatureDataError("Transformer ist bereits gefittet; für einen neuen Split neu erzeugen")
        columns = [array("d") for _ in FEATURE_NAMES]
        row_count = 0
        for row in training_rows:
            raw = transform_raw(row)
            for column, value in zip(columns, raw):
                column.append(value)
            row_count += 1
        if row_count == 0:
            raise FeatureDataError("Training enthält keine Zeilen")

        fitted = []
        for name, column in zip(FEATURE_NAMES, columns):
            ordered = sorted(column)
            lower = _quantile(ordered, self.lower_quantile)
            upper = _quantile(ordered, self.upper_quantile)
            if lower == upper:
                # Avoid a tiny non-zero z-value caused only by summing the same
                # inexact float repeatedly (for example log(801)).
                mean = lower
                scale = 1.0
            else:
                clipped = [max(lower, min(upper, value)) for value in column]
                mean = math.fsum(clipped) / row_count
                variance = math.fsum((value - mean) ** 2 for value in clipped) / row_count
                scale = math.sqrt(max(0.0, variance))
                if not math.isfinite(scale) or scale < MIN_SCALE:
                    scale = 1.0
            stats = FeatureStatistics(name, lower, upper, mean, scale)
            _validate_statistics(stats)
            fitted.append(stats)
        self.training_rows = row_count
        self.statistics = tuple(fitted)
        return self

    def transform(self, row: Mapping[str, object]) -> tuple[float, ...]:
        """Apply immutable train-fitted clipping and scaling to one raw row."""
        self._require_fitted()
        transformed = []
        for value, stats in zip(transform_raw(row), self.statistics):
            clipped = max(stats.winsor_lower, min(stats.winsor_upper, value))
            standardized = (clipped - stats.mean) / stats.scale
            transformed.append(_bounded(standardized))
        result = tuple(transformed)
        if not all(math.isfinite(value) for value in result):
            raise AssertionError("interner Fehler: transformierte Features sind nicht endlich")
        return result

    def transform_named(self, row: Mapping[str, object]) -> dict[str, float]:
        """Return a transformed vector as an ordered name/value mapping."""
        return dict(zip(FEATURE_NAMES, self.transform(row)))

    def transform_many(
        self, rows: Iterable[Mapping[str, object]]
    ) -> Iterable[tuple[float, ...]]:
        """Lazily transform rows without retaining the dataset in memory."""
        for row in rows:
            yield self.transform(row)

    def to_artifact(self) -> dict[str, object]:
        """Export train parameters in a JSON-compatible, ordered structure."""
        self._require_fitted()
        artifact = {
            "schema_version": ARTIFACT_SCHEMA_VERSION,
            "feature_version": FEATURE_VERSION,
            "feature_names": list(FEATURE_NAMES),
            "market_value_x8_required": False,
            "winsor_quantiles": {
                "lower": self.lower_quantile,
                "upper": self.upper_quantile,
            },
            "training_rows": self.training_rows,
            "statistics": [stats.to_dict() for stats in self.statistics],
        }
        # ``allow_nan=False`` is an inexpensive invariant check; the returned object
        # remains a normal dictionary for callers that write a larger model artifact.
        json.dumps(artifact, allow_nan=False)
        return artifact

    def to_json(self) -> str:
        """Serialize the fitted artifact deterministically."""
        return json.dumps(
            self.to_artifact(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )

    @classmethod
    def from_artifact(cls, artifact: Mapping[str, object]) -> "PDFeatureTransformer":
        """Restore and strictly validate a previously exported artifact."""
        if not isinstance(artifact, Mapping):
            raise FeatureDataError("Feature-Artefakt muss ein Mapping sein")
        expected_keys = {
            "schema_version",
            "feature_version",
            "feature_names",
            "market_value_x8_required",
            "winsor_quantiles",
            "training_rows",
            "statistics",
        }
        if set(artifact) != expected_keys:
            raise FeatureDataError("Feature-Artefakt hat unbekannte oder fehlende Felder")
        schema_version = artifact["schema_version"]
        if (
            isinstance(schema_version, bool)
            or not isinstance(schema_version, int)
            or schema_version != ARTIFACT_SCHEMA_VERSION
        ):
            raise FeatureDataError("Unbekannte Artefakt-Schemaversion")
        if artifact["feature_version"] != FEATURE_VERSION:
            raise FeatureDataError("Unbekannte Feature-Version")
        if artifact["feature_names"] != list(FEATURE_NAMES):
            raise FeatureDataError("Feature-Reihenfolge stimmt nicht mit dieser Version überein")
        if artifact["market_value_x8_required"] is not False:
            raise FeatureDataError("X8 darf in diesem Feature-Artefakt nicht verpflichtend sein")
        quantiles = artifact["winsor_quantiles"]
        if not isinstance(quantiles, Mapping) or set(quantiles) != {"lower", "upper"}:
            raise FeatureDataError("Winsor-Quantile fehlen oder sind ungültig")
        transformer = cls(quantiles["lower"], quantiles["upper"])
        row_count = artifact["training_rows"]
        if isinstance(row_count, bool) or not isinstance(row_count, int) or row_count <= 0:
            raise FeatureDataError("training_rows muss eine positive Ganzzahl sein")
        raw_statistics = artifact["statistics"]
        if not isinstance(raw_statistics, list) or len(raw_statistics) != len(FEATURE_NAMES):
            raise FeatureDataError("Falsche Zahl von Feature-Statistiken")
        statistics = []
        required_stats = {"name", "winsor_lower", "winsor_upper", "mean", "scale"}
        for expected_name, raw_stats in zip(FEATURE_NAMES, raw_statistics):
            if not isinstance(raw_stats, Mapping) or set(raw_stats) != required_stats:
                raise FeatureDataError("Ungültige Feature-Statistik")
            if raw_stats["name"] != expected_name:
                raise FeatureDataError("Statistiken stehen nicht in der festen Feature-Reihenfolge")
            stats = FeatureStatistics(
                expected_name,
                _finite_float(raw_stats["winsor_lower"], "winsor_lower"),
                _finite_float(raw_stats["winsor_upper"], "winsor_upper"),
                _finite_float(raw_stats["mean"], "mean"),
                _finite_float(raw_stats["scale"], "scale"),
            )
            _validate_statistics(stats)
            statistics.append(stats)
        transformer.training_rows = row_count
        transformer.statistics = tuple(statistics)
        return transformer

    @classmethod
    def from_json(cls, text: str) -> "PDFeatureTransformer":
        """Restore an artifact from strict JSON text."""
        try:
            artifact = json.loads(
                text,
                parse_constant=_reject_json_constant,
                object_pairs_hook=_unique_json_object,
            )
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise FeatureDataError("Feature-Artefakt ist kein gültiges JSON") from exc
        return cls.from_artifact(artifact)

    def _require_fitted(self) -> None:
        if not self.is_fitted:
            raise FeatureDataError("Transformer muss zuerst auf Trainingsdaten gefittet werden")


# Short alias for callers that do not want to repeat the domain prefix.
FeatureTransformer = PDFeatureTransformer


def explain_contributions(
    transformed_features: Sequence[float],
    coefficients: Sequence[float] | Mapping[str, float],
    top_n: Optional[int] = 5,
) -> tuple[dict[str, object], ...]:
    """Build plain-language, model-specific log-odds contribution rows.

    The caller supplies already transformed features and fitted linear-model
    coefficients.  Contributions are ``standardized value * coefficient`` and are
    sorted by absolute magnitude.  They explain the model calculation, not causality.
    """
    if len(transformed_features) != len(FEATURE_NAMES):
        raise FeatureDataError("Featurevektor hat die falsche Länge")
    feature_values = tuple(
        _finite_float(value, f"transformed_features[{index}]")
        for index, value in enumerate(transformed_features)
    )
    if isinstance(coefficients, Mapping):
        if set(coefficients) != set(FEATURE_NAMES):
            raise FeatureDataError("Koeffizienten-Mapping muss exakt alle Features enthalten")
        coefficient_values = tuple(
            _finite_float(coefficients[name], f"coefficient[{name}]") for name in FEATURE_NAMES
        )
    else:
        if len(coefficients) != len(FEATURE_NAMES):
            raise FeatureDataError("Koeffizientenvektor hat die falsche Länge")
        coefficient_values = tuple(
            _finite_float(value, f"coefficients[{index}]")
            for index, value in enumerate(coefficients)
        )
    if top_n is not None:
        if isinstance(top_n, bool) or not isinstance(top_n, int) or top_n <= 0:
            raise FeatureDataError("top_n muss None oder eine positive Ganzzahl sein")

    rows = []
    for definition, value, coefficient in zip(
        FEATURE_DEFINITIONS, feature_values, coefficient_values
    ):
        contribution = _bounded(value * coefficient)
        if contribution > 0.0:
            direction = "erhöht"
        elif contribution < 0.0:
            direction = "senkt"
        else:
            direction = "neutral"
        rows.append(
            {
                "feature": definition.name,
                "label_de": definition.label_de,
                "standardized_value": value,
                "coefficient": coefficient,
                "log_odds_contribution": contribution,
                "direction_de": direction,
                "explanation_de": (
                    f"{definition.label_de}: Der Modellbeitrag {contribution:+.4f} "
                    f"{direction} den modellierten Log-Odds-Wert; dies ist keine Kausalaussage."
                ),
            }
        )
    rows.sort(key=lambda item: (-abs(item["log_odds_contribution"]), FEATURE_INDEX[item["feature"]]))
    selected = rows if top_n is None else rows[:top_n]
    return tuple(selected)


def _validated_probability(value: object, field_name: str) -> float:
    parsed = _finite_float(value, field_name)
    if not 0.0 <= parsed <= 1.0:
        raise FeatureDataError(f"{field_name} muss zwischen 0 und 1 liegen")
    return parsed


def _finite_float(value: object, field_name: str) -> float:
    if isinstance(value, bool):
        raise FeatureDataError(f"{field_name} muss eine endliche Zahl sein")
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise FeatureDataError(f"{field_name} muss eine endliche Zahl sein") from exc
    if not math.isfinite(parsed):
        raise FeatureDataError(f"{field_name} muss eine endliche Zahl sein")
    return parsed


def _validate_statistics(stats: FeatureStatistics) -> None:
    values = (stats.winsor_lower, stats.winsor_upper, stats.mean, stats.scale)
    if not all(math.isfinite(value) for value in values):
        raise FeatureDataError(f"Nicht-endliche Statistik für {stats.name}")
    if stats.winsor_lower > stats.winsor_upper:
        raise FeatureDataError(f"Winsor-Grenzen sind vertauscht für {stats.name}")
    if stats.scale <= 0.0:
        raise FeatureDataError(f"Standardabweichung ist nicht positiv für {stats.name}")


def _reject_json_constant(value: str) -> None:
    raise FeatureDataError(f"Nicht-endliche JSON-Konstante ist unzulässig: {value}")


def _unique_json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Reject duplicate JSON keys instead of silently retaining the last value."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise FeatureDataError(f"Doppeltes JSON-Feld im Feature-Artefakt: {key}")
        result[key] = value
    return result


__all__ = (
    "ARTIFACT_SCHEMA_VERSION",
    "FEATURE_VERSION",
    "RAW_FIELD_DESCRIPTIONS",
    "REQUIRED_RAW_FIELDS",
    "FEATURE_DEFINITIONS",
    "FEATURE_NAMES",
    "FeatureDataError",
    "FeatureStatistics",
    "PDFeatureTransformer",
    "FeatureTransformer",
    "describe_features",
    "transform_raw",
    "transform_raw_named",
    "explain_contributions",
)
