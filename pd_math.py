"""Deterministic standard-library mathematics for binary PD-style models."""

import argparse
import json
import logging
import math
import sys
from dataclasses import dataclass
from typing import Iterable, Optional, Sequence


LOGGER = logging.getLogger(__name__)


class PDMathError(ValueError):
    """Represent a controlled numeric, schema, or convergence failure."""


class PDMathConvergenceError(PDMathError):
    """Represent failure of a deterministic optimizer to converge."""


@dataclass(frozen=True)
class LogisticModel:
    """Hold one fitted unweighted L2-logistic regression model."""

    intercept: float
    coefficients: tuple[float, ...]
    l2_penalty: float
    iterations: int
    objective: float
    converged: bool = True


@dataclass(frozen=True)
class PlattCalibrator:
    """Hold a sigmoid calibration fitted on a separate score sample."""

    slope: float
    intercept: float
    l2_penalty: float
    calibration_count: int
    calibration_event_rate: float
    iterations: int


@dataclass(frozen=True)
class CalibrationBin:
    """Describe one fixed-width probability calibration bin."""

    index: int
    lower_bound: float
    upper_bound: float
    upper_inclusive: bool
    count: int
    mean_probability: Optional[float]
    event_rate: Optional[float]
    absolute_gap: Optional[float]


@dataclass(frozen=True)
class CalibrationSummary:
    """Hold fixed-width bins and expected calibration error."""

    bins: tuple[CalibrationBin, ...]
    expected_calibration_error: float
    observation_count: int


@dataclass(frozen=True)
class PrecisionAtKResult:
    """Describe deterministic top-k selection and precision."""

    selected_count: int
    observation_count: int
    positive_count: int
    precision: float
    boundary_score: float
    boundary_tied: bool


def _numeric_value(value: object, location: str, finite: bool = True) -> float:
    """Return a validated real number while rejecting JSON-like booleans."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PDMathError(f"{location} muss eine Zahl sein")
    try:
        number = float(value)
    except (OverflowError, ValueError) as exc:
        raise PDMathError(f"{location} liegt außerhalb des Zahlenbereichs") from exc
    if math.isnan(number) or (finite and not math.isfinite(number)):
        raise PDMathError(f"{location} muss endlich sein")
    return number


def _positive_float(value: object, location: str, allow_zero: bool = False) -> float:
    """Return a finite positive parameter value."""
    number = _numeric_value(value, location)
    if number < 0.0 or (not allow_zero and number == 0.0):
        operator = "nichtnegativ" if allow_zero else "größer als null"
        raise PDMathError(f"{location} muss {operator} sein")
    return number


def _positive_integer(value: object, location: str) -> int:
    """Return a strict positive integer parameter."""
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise PDMathError(f"{location} muss eine positive Ganzzahl sein")
    return value


def _materialize_labels(values: Iterable[int], location: str = "labels") -> tuple[int, ...]:
    """Return strict binary integer labels."""
    try:
        labels = tuple(values)
    except TypeError as exc:
        raise PDMathError(f"{location} muss iterierbar sein") from exc
    if not labels:
        raise PDMathError(f"{location} darf nicht leer sein")
    for index, value in enumerate(labels):
        if isinstance(value, bool) or not isinstance(value, int) or value not in (0, 1):
            raise PDMathError(f"{location}[{index}] muss die Ganzzahl 0 oder 1 sein")
    return labels


def _materialize_vector(values: Iterable[float], location: str) -> tuple[float, ...]:
    """Return one non-empty finite numeric vector."""
    try:
        raw_values = tuple(values)
    except TypeError as exc:
        raise PDMathError(f"{location} muss iterierbar sein") from exc
    if not raw_values:
        raise PDMathError(f"{location} darf nicht leer sein")
    return tuple(
        _numeric_value(value, f"{location}[{index}]")
        for index, value in enumerate(raw_values)
    )


def _materialize_matrix(
    values: Iterable[Iterable[float]], location: str, expected_columns: Optional[int] = None
) -> tuple[tuple[float, ...], ...]:
    """Return a finite rectangular matrix, allowing zero feature columns."""
    try:
        raw_rows = tuple(values)
    except TypeError as exc:
        raise PDMathError(f"{location} muss iterierbar sein") from exc
    if not raw_rows:
        raise PDMathError(f"{location} darf nicht leer sein")
    rows = []
    width = expected_columns
    for row_index, raw_row in enumerate(raw_rows):
        try:
            row_values = tuple(raw_row)
        except TypeError as exc:
            raise PDMathError(f"{location}[{row_index}] muss iterierbar sein") from exc
        if width is None:
            width = len(row_values)
        if len(row_values) != width:
            raise PDMathError(f"{location} muss rechteckig sein")
        rows.append(tuple(
            _numeric_value(value, f"{location}[{row_index}][{column_index}]")
            for column_index, value in enumerate(row_values)
        ))
    return tuple(rows)


def _validate_pair_lengths(labels: Sequence[int], scores: Sequence[float]) -> None:
    """Reject mismatched label and score lengths."""
    if len(labels) != len(scores):
        raise PDMathError("labels und scores müssen gleich lang sein")


def _probabilities(values: Iterable[float], location: str = "probabilities") -> tuple[float, ...]:
    """Return probabilities in the closed unit interval."""
    probabilities = _materialize_vector(values, location)
    for index, value in enumerate(probabilities):
        if not 0.0 <= value <= 1.0:
            raise PDMathError(f"{location}[{index}] muss zwischen 0 und 1 liegen")
    return probabilities


def sigmoid(value: float) -> float:
    """Return a numerically stable logistic sigmoid, including infinite limits."""
    number = _numeric_value(value, "value", finite=False)
    if number == math.inf:
        return 1.0
    if number == -math.inf:
        return 0.0
    if number >= 0.0:
        exponent = math.exp(-number)
        return 1.0 / (1.0 + exponent)
    exponent = math.exp(number)
    return exponent / (1.0 + exponent)


def logit(probability: float) -> float:
    """Return the stable natural log-odds for a probability strictly inside (0, 1)."""
    value = _numeric_value(probability, "probability")
    if not 0.0 < value < 1.0:
        raise PDMathError("probability muss strikt zwischen 0 und 1 liegen")
    return math.log(value) - math.log1p(-value)


def solve_linear_system(
    matrix: Iterable[Iterable[float]],
    right_hand_side: Iterable[float],
    *,
    pivot_tolerance: float = 1e-12,
) -> tuple[float, ...]:
    """Solve a square linear system by partial-pivot Gaussian elimination."""
    rows = _materialize_matrix(matrix, "matrix")
    vector = _materialize_vector(right_hand_side, "right_hand_side")
    size = len(rows)
    if any(len(row) != size for row in rows) or len(vector) != size:
        raise PDMathError("matrix muss quadratisch und zum Vektor passend sein")
    tolerance = _positive_float(pivot_tolerance, "pivot_tolerance")
    scale = max(abs(value) for row in rows for value in row)
    if scale == 0.0:
        raise PDMathError("matrix ist singulär")
    augmented = [list(row) + [vector[index]] for index, row in enumerate(rows)]
    for column in range(size):
        pivot_row = max(range(column, size), key=lambda index: abs(augmented[index][column]))
        if abs(augmented[pivot_row][column]) <= tolerance * scale:
            raise PDMathError("matrix ist singulär oder numerisch nicht lösbar")
        augmented[column], augmented[pivot_row] = augmented[pivot_row], augmented[column]
        pivot = augmented[column][column]
        for row_index in range(column + 1, size):
            factor = augmented[row_index][column] / pivot
            augmented[row_index][column] = 0.0
            for item_index in range(column + 1, size + 1):
                augmented[row_index][item_index] -= factor * augmented[column][item_index]
    return _back_substitution(augmented, scale, tolerance)


def _back_substitution(
    augmented: list[list[float]], scale: float, tolerance: float
) -> tuple[float, ...]:
    """Complete Gaussian elimination with validated back substitution."""
    size = len(augmented)
    solution = [0.0] * size
    for row_index in range(size - 1, -1, -1):
        pivot = augmented[row_index][row_index]
        if abs(pivot) <= tolerance * scale:
            raise PDMathError("matrix ist bei der Rückwärtssubstitution singulär")
        remainder = math.fsum(
            augmented[row_index][column] * solution[column]
            for column in range(row_index + 1, size)
        )
        solution[row_index] = (augmented[row_index][-1] - remainder) / pivot
        if not math.isfinite(solution[row_index]):
            raise PDMathError("lineares Gleichungssystem erzeugt keinen endlichen Wert")
    return tuple(solution)


def _linear_score(parameters: Sequence[float], row: Sequence[float]) -> float:
    """Return intercept plus coefficient contributions with a stable summation."""
    if len(parameters) != len(row) + 1:
        raise PDMathError("Parameterzahl passt nicht zur Merkmalszahl")
    try:
        score = parameters[0] + math.fsum(
            parameters[index + 1] * value for index, value in enumerate(row)
        )
    except (OverflowError, ValueError) as exc:
        raise PDMathError("linearer Score ist numerisch nicht darstellbar") from exc
    if not math.isfinite(score):
        raise PDMathError("linearer Score muss endlich sein")
    return score


def _logistic_objective(
    parameters: Sequence[float], rows: Sequence[Sequence[float]], labels: Sequence[int], l2: float
) -> float:
    """Return mean binary log loss plus coefficient-only L2 penalty."""
    losses = []
    for row, label in zip(rows, labels):
        score = _linear_score(parameters, row)
        losses.append(max(score, 0.0) - label * score + math.log1p(math.exp(-abs(score))))
    penalty = 0.5 * l2 * math.fsum(value * value for value in parameters[1:])
    objective = math.fsum(losses) / len(labels) + penalty
    if not math.isfinite(objective):
        raise PDMathError("logistische Zielfunktion ist nicht endlich")
    return objective


def _gradient_hessian(
    parameters: Sequence[float], rows: Sequence[Sequence[float]], labels: Sequence[int], l2: float
) -> tuple[list[float], list[list[float]]]:
    """Return the unweighted mean gradient and Hessian for Newton updates."""
    size = len(parameters)
    gradient = [0.0] * size
    hessian = [[0.0] * size for _ in range(size)]
    for row, label in zip(rows, labels):
        augmented = (1.0,) + tuple(row)
        probability = sigmoid(_linear_score(parameters, row))
        error = probability - label
        weight = probability * (1.0 - probability)
        for left in range(size):
            gradient[left] += error * augmented[left]
            for right in range(left + 1):
                hessian[left][right] += weight * augmented[left] * augmented[right]
    _finish_gradient_hessian(gradient, hessian, len(labels), l2, parameters)
    return gradient, hessian


def _finish_gradient_hessian(
    gradient: list[float], hessian: list[list[float]], count: int, l2: float,
    parameters: Sequence[float],
) -> None:
    """Average derivatives, mirror the Hessian, and add coefficient-only L2."""
    size = len(gradient)
    for left in range(size):
        gradient[left] /= count
        if left > 0:
            gradient[left] += l2 * parameters[left]
        for right in range(left + 1):
            hessian[left][right] /= count
            hessian[right][left] = hessian[left][right]
    for index in range(1, size):
        hessian[index][index] += l2


def _newton_candidate(
    parameters: Sequence[float], step: Sequence[float], scale: float
) -> tuple[float, ...]:
    """Return one damped Newton candidate and reject non-finite parameters."""
    candidate = tuple(value - scale * change for value, change in zip(parameters, step))
    if not all(math.isfinite(value) for value in candidate):
        raise PDMathConvergenceError("Newton-Schritt erzeugt nicht-endliche Parameter")
    return candidate


def _line_search(
    parameters: Sequence[float], step: Sequence[float], gradient: Sequence[float],
    rows: Sequence[Sequence[float]], labels: Sequence[int], l2: float, current: float,
) -> tuple[tuple[float, ...], float, float]:
    """Find a deterministic Armijo-damped Newton update."""
    directional = math.fsum(left * right for left, right in zip(gradient, step))
    if not math.isfinite(directional) or directional <= 0.0:
        raise PDMathConvergenceError("Newton-Richtung ist keine Abstiegsrichtung")
    scale = 1.0
    for _ in range(50):
        try:
            candidate = _newton_candidate(parameters, step, scale)
            candidate_objective = _logistic_objective(candidate, rows, labels, l2)
        except PDMathError:
            scale *= 0.5
            continue
        if candidate_objective <= current - 1e-4 * scale * directional:
            return candidate, candidate_objective, scale
        scale *= 0.5
    raise PDMathConvergenceError("Newton-Line-Search findet keinen stabilen Schritt")


def fit_logistic_regression(
    features: Iterable[Iterable[float]], labels: Iterable[int], *, l2_penalty: float = 0.01,
    max_iterations: int = 100, tolerance: float = 1e-8,
) -> LogisticModel:
    """Fit deterministic unweighted L2-logistic regression by damped Newton updates."""
    rows = _materialize_matrix(features, "features")
    outcomes = _materialize_labels(labels)
    if len(rows) != len(outcomes):
        raise PDMathError("features und labels müssen gleich viele Zeilen haben")
    if len(set(outcomes)) != 2:
        raise PDMathError("logistische Regression benötigt beide Zielklassen")
    l2 = _positive_float(l2_penalty, "l2_penalty", allow_zero=True)
    iterations_limit = _positive_integer(max_iterations, "max_iterations")
    threshold = _positive_float(tolerance, "tolerance")
    event_rate = math.fsum(outcomes) / len(outcomes)
    parameters = (logit(event_rate),) + (0.0,) * len(rows[0])
    objective = _logistic_objective(parameters, rows, outcomes, l2)
    for iteration in range(1, iterations_limit + 1):
        gradient, hessian = _gradient_hessian(parameters, rows, outcomes, l2)
        if max(abs(value) for value in gradient) <= threshold:
            return _build_logistic_model(parameters, l2, iteration - 1, objective)
        step = solve_linear_system(hessian, gradient)
        candidate, next_objective, _ = _line_search(
            parameters, step, gradient, rows, outcomes, l2, objective
        )
        parameters, objective = candidate, next_objective
    gradient, _ = _gradient_hessian(parameters, rows, outcomes, l2)
    if max(abs(value) for value in gradient) <= threshold:
        return _build_logistic_model(parameters, l2, iterations_limit, objective)
    raise PDMathConvergenceError(
        f"logistische Regression konvergiert nicht in {iterations_limit} Iterationen"
    )


def _build_logistic_model(
    parameters: Sequence[float], l2: float, iterations: int, objective: float
) -> LogisticModel:
    """Build a validated immutable logistic model."""
    if not all(math.isfinite(value) for value in parameters):
        raise PDMathError("Modellparameter müssen endlich sein")
    return LogisticModel(
        intercept=parameters[0], coefficients=tuple(parameters[1:]), l2_penalty=l2,
        iterations=iterations, objective=objective,
    )


def _validate_model(model: LogisticModel) -> None:
    """Reject malformed or manually mutated logistic model objects."""
    if not isinstance(model, LogisticModel) or model.converged is not True:
        raise PDMathError("model muss ein konvergiertes LogisticModel sein")
    _numeric_value(model.intercept, "model.intercept")
    _positive_float(model.l2_penalty, "model.l2_penalty", allow_zero=True)
    _positive_float(model.objective, "model.objective", allow_zero=True)
    if (
        isinstance(model.iterations, bool)
        or not isinstance(model.iterations, int)
        or model.iterations < 0
    ):
        raise PDMathError("model.iterations muss eine nichtnegative Ganzzahl sein")
    if not isinstance(model.coefficients, tuple):
        raise PDMathError("model.coefficients muss ein Tupel sein")
    for index, value in enumerate(model.coefficients):
        _numeric_value(value, f"model.coefficients[{index}]")


def predict_scores(model: LogisticModel, features: Iterable[Iterable[float]]) -> tuple[float, ...]:
    """Return deterministic linear predictor scores for feature rows."""
    _validate_model(model)
    rows = _materialize_matrix(features, "features", len(model.coefficients))
    parameters = (model.intercept,) + model.coefficients
    return tuple(_linear_score(parameters, row) for row in rows)


def predict(model: LogisticModel, features: Iterable[Iterable[float]]) -> tuple[float, ...]:
    """Return logistic probabilities for feature rows."""
    return tuple(sigmoid(score) for score in predict_scores(model, features))


def fit_platt_calibrator(
    calibration_scores: Iterable[float], calibration_labels: Iterable[int], *,
    l2_penalty: float = 1e-6, max_iterations: int = 100, tolerance: float = 1e-8,
) -> PlattCalibrator:
    """Fit sigmoid calibration on scores from a separate calibration sample."""
    scores = _materialize_vector(calibration_scores, "calibration_scores")
    labels = _materialize_labels(calibration_labels, "calibration_labels")
    _validate_pair_lengths(labels, scores)
    model = fit_logistic_regression(
        ((score,) for score in scores), labels, l2_penalty=l2_penalty,
        max_iterations=max_iterations, tolerance=tolerance,
    )
    return PlattCalibrator(
        slope=model.coefficients[0], intercept=model.intercept,
        l2_penalty=model.l2_penalty, calibration_count=len(labels),
        calibration_event_rate=math.fsum(labels) / len(labels), iterations=model.iterations,
    )


def apply_platt(calibrator: PlattCalibrator, scores: Iterable[float]) -> tuple[float, ...]:
    """Apply a validated Platt sigmoid to arbitrary finite model scores."""
    slope, intercept = _validate_calibrator(calibrator)
    values = _materialize_vector(scores, "scores")
    return tuple(sigmoid(intercept + slope * value) for value in values)


def _validate_calibrator(calibrator: PlattCalibrator) -> tuple[float, float]:
    """Validate a calibration artifact before applying it."""
    if not isinstance(calibrator, PlattCalibrator):
        raise PDMathError("calibrator muss ein PlattCalibrator sein")
    slope = _numeric_value(calibrator.slope, "calibrator.slope")
    intercept = _numeric_value(calibrator.intercept, "calibrator.intercept")
    _positive_float(calibrator.l2_penalty, "calibrator.l2_penalty", allow_zero=True)
    if (
        isinstance(calibrator.calibration_count, bool)
        or not isinstance(calibrator.calibration_count, int)
        or calibrator.calibration_count < 2
    ):
        raise PDMathError("calibrator.calibration_count muss mindestens 2 sein")
    event_rate = _numeric_value(
        calibrator.calibration_event_rate, "calibrator.calibration_event_rate"
    )
    if not 0.0 < event_rate < 1.0:
        raise PDMathError("calibrator.calibration_event_rate muss in (0, 1) liegen")
    if (
        isinstance(calibrator.iterations, bool)
        or not isinstance(calibrator.iterations, int)
        or calibrator.iterations < 0
    ):
        raise PDMathError("calibrator.iterations muss nichtnegativ sein")
    return slope, intercept


def roc_auc(labels: Iterable[int], scores: Iterable[float]) -> float:
    """Return ROC AUC by average ranks with exact handling of tied scores."""
    outcomes = _materialize_labels(labels)
    values = _materialize_vector(scores, "scores")
    _validate_pair_lengths(outcomes, values)
    positives = sum(outcomes)
    negatives = len(outcomes) - positives
    if positives == 0 or negatives == 0:
        raise PDMathError("ROC AUC benötigt beide Zielklassen")
    ordered = sorted(range(len(values)), key=lambda index: values[index])
    positive_rank_sum = 0.0
    start = 0
    while start < len(ordered):
        end = start + 1
        while end < len(ordered) and values[ordered[end]] == values[ordered[start]]:
            end += 1
        average_rank = ((start + 1) + end) / 2.0
        positive_rank_sum += average_rank * sum(
            outcomes[ordered[index]] for index in range(start, end)
        )
        start = end
    return (positive_rank_sum - positives * (positives + 1) / 2.0) / (positives * negatives)


def brier_score(labels: Iterable[int], probabilities: Iterable[float]) -> float:
    """Return mean squared error of binary probability predictions."""
    outcomes = _materialize_labels(labels)
    values = _probabilities(probabilities)
    _validate_pair_lengths(outcomes, values)
    squared_errors = ((value - label) ** 2 for label, value in zip(outcomes, values))
    return math.fsum(squared_errors) / len(outcomes)


def log_loss(
    labels: Iterable[int], probabilities: Iterable[float], *, epsilon: float = 1e-15
) -> float:
    """Return clipped mean binary logarithmic loss."""
    outcomes = _materialize_labels(labels)
    values = _probabilities(probabilities)
    _validate_pair_lengths(outcomes, values)
    clipping = _positive_float(epsilon, "epsilon")
    if clipping >= 0.5:
        raise PDMathError("epsilon muss kleiner als 0,5 sein")
    losses = []
    for label, value in zip(outcomes, values):
        probability = min(max(value, clipping), 1.0 - clipping)
        losses.append(-(label * math.log(probability) + (1 - label) * math.log1p(-probability)))
    return math.fsum(losses) / len(losses)


def pr_auc(labels: Iterable[int], scores: Iterable[float]) -> float:
    """Return grouped non-interpolated average precision as PR-AUC."""
    outcomes = _materialize_labels(labels)
    values = _materialize_vector(scores, "scores")
    _validate_pair_lengths(outcomes, values)
    positives = sum(outcomes)
    if positives == 0:
        raise PDMathError("PR AUC benötigt mindestens ein positives Label")
    ordered = sorted(range(len(values)), key=lambda index: values[index], reverse=True)
    true_positives = 0
    selected = 0
    area = 0.0
    start = 0
    while start < len(ordered):
        end = start + 1
        while end < len(ordered) and values[ordered[end]] == values[ordered[start]]:
            end += 1
        group_positives = sum(outcomes[ordered[index]] for index in range(start, end))
        true_positives += group_positives
        selected += end - start
        area += (group_positives / positives) * (true_positives / selected)
        start = end
    return area


def calibration_bins(
    labels: Iterable[int], probabilities: Iterable[float], *, bin_count: int = 10
) -> CalibrationSummary:
    """Return equal-width calibration bins and count-weighted absolute ECE."""
    outcomes = _materialize_labels(labels)
    values = _probabilities(probabilities)
    _validate_pair_lengths(outcomes, values)
    number_of_bins = _positive_integer(bin_count, "bin_count")
    if number_of_bins > 10_000:
        raise PDMathError("bin_count darf höchstens 10.000 sein")
    probability_sums = [0.0] * number_of_bins
    event_sums = [0] * number_of_bins
    counts = [0] * number_of_bins
    for label, probability in zip(outcomes, values):
        index = min(int(probability * number_of_bins), number_of_bins - 1)
        probability_sums[index] += probability
        event_sums[index] += label
        counts[index] += 1
    bins = _build_calibration_bins(probability_sums, event_sums, counts)
    ece = math.fsum(
        item.count * (item.absolute_gap or 0.0) for item in bins
    ) / len(outcomes)
    return CalibrationSummary(tuple(bins), ece, len(outcomes))


def _build_calibration_bins(
    probability_sums: Sequence[float], event_sums: Sequence[int], counts: Sequence[int]
) -> list[CalibrationBin]:
    """Build fixed-width bin records including explicit empty bins."""
    number_of_bins = len(counts)
    bins = []
    for index, count in enumerate(counts):
        mean = probability_sums[index] / count if count else None
        event_rate = event_sums[index] / count if count else None
        gap = abs(mean - event_rate) if count else None
        bins.append(CalibrationBin(
            index=index, lower_bound=index / number_of_bins,
            upper_bound=(index + 1) / number_of_bins,
            upper_inclusive=index == number_of_bins - 1, count=count,
            mean_probability=mean, event_rate=event_rate, absolute_gap=gap,
        ))
    return bins


def precision_at_k(
    labels: Iterable[int], scores: Iterable[float], k: object, *,
    tie_breakers: Optional[Iterable[str]] = None,
) -> PrecisionAtKResult:
    """Return deterministic precision for an integer count or fractional top-k."""
    outcomes = _materialize_labels(labels)
    values = _materialize_vector(scores, "scores")
    _validate_pair_lengths(outcomes, values)
    selected_count = _selected_count(k, len(outcomes))
    keys = _tie_breaker_keys(tie_breakers, len(outcomes))
    ordered = sorted(range(len(values)), key=lambda index: (-values[index], keys[index]))
    selected = ordered[:selected_count]
    positives = sum(outcomes[index] for index in selected)
    boundary_score = values[ordered[selected_count - 1]]
    boundary_tied = (
        selected_count < len(ordered) and values[ordered[selected_count]] == boundary_score
    )
    return PrecisionAtKResult(
        selected_count=selected_count, observation_count=len(outcomes),
        positive_count=positives, precision=positives / selected_count,
        boundary_score=boundary_score, boundary_tied=boundary_tied,
    )


def _selected_count(k: object, observation_count: int) -> int:
    """Resolve integer k or a top fraction using deterministic ceiling."""
    if isinstance(k, bool):
        raise PDMathError("k darf kein boolescher Wert sein")
    if isinstance(k, int):
        if not 1 <= k <= observation_count:
            raise PDMathError("Ganzzahliges k muss zwischen 1 und n liegen")
        return k
    if isinstance(k, float) and math.isfinite(k) and 0.0 < k <= 1.0:
        return min(observation_count, math.ceil(k * observation_count))
    raise PDMathError("k muss eine positive Ganzzahl oder ein Anteil in (0, 1] sein")


def _tie_breaker_keys(values: Optional[Iterable[str]], count: int) -> tuple[str, ...]:
    """Return unique deterministic ranking keys or stable original indices."""
    if values is None:
        width = len(str(max(0, count - 1)))
        return tuple(f"{index:0{width}d}" for index in range(count))
    try:
        keys = tuple(values)
    except TypeError as exc:
        raise PDMathError("tie_breakers muss iterierbar sein") from exc
    if len(keys) != count or any(not isinstance(value, str) or not value for value in keys):
        raise PDMathError("tie_breakers muss je Beobachtung einen nichtleeren Text enthalten")
    if len(set(keys)) != len(keys):
        raise PDMathError("tie_breakers müssen eindeutig sein")
    return keys


def _assert_close(actual: float, expected: float, tolerance: float = 1e-9) -> None:
    """Raise an assertion with concise numeric evidence."""
    if not math.isclose(actual, expected, rel_tol=tolerance, abs_tol=tolerance):
        raise AssertionError(f"{actual!r} != {expected!r}")


def _assert_raises(callable_object: object) -> None:
    """Require a callable to raise the controlled public error type."""
    try:
        callable_object()
    except PDMathError:
        return
    raise AssertionError("PDMathError wurde erwartet")


def run_self_tests() -> dict:
    """Run deterministic smoke tests without external packages or files."""
    _assert_close(sigmoid(1000.0), 1.0)
    _assert_close(sigmoid(-1000.0), 0.0)
    _assert_close(logit(0.5), 0.0)
    solution = solve_linear_system(((3.0, 2.0), (1.0, 2.0)), (5.0, 5.0))
    _assert_close(solution[0], 0.0)
    _assert_close(solution[1], 2.5)
    rows = ((-2.0,), (-1.0,), (1.0,), (2.0,))
    labels = (0, 0, 1, 1)
    model = fit_logistic_regression(rows, labels, l2_penalty=0.1)
    probabilities = predict(model, rows)
    if not all(left < right for left, right in zip(probabilities, probabilities[1:])):
        raise AssertionError("Logistic predictions are not monotonic")
    intercept_only = fit_logistic_regression(((), (), (), ()), (0, 0, 0, 1), l2_penalty=100.0)
    _assert_close(intercept_only.intercept, logit(0.25), 1e-7)
    calibrator = fit_platt_calibrator((-2.0, -1.0, 1.0, 2.0), labels, l2_penalty=0.1)
    calibrated = apply_platt(calibrator, (-2.0, 2.0))
    if not calibrated[0] < calibrated[1]:
        raise AssertionError("Platt calibration is not monotonic")
    return _metric_self_tests(model, calibrator)


def _metric_self_tests(model: LogisticModel, calibrator: PlattCalibrator) -> dict:
    """Pin metric definitions and selected validation failures."""
    labels = (0, 0, 1, 1)
    probabilities = (0.1, 0.4, 0.35, 0.8)
    _assert_close(roc_auc(labels, probabilities), 0.75)
    _assert_close(brier_score(labels, probabilities), 0.158125)
    _assert_close(log_loss(labels, probabilities), 0.47228795380917615)
    _assert_close(pr_auc(labels, probabilities), 5.0 / 6.0)
    summary = calibration_bins(labels, probabilities, bin_count=2)
    _assert_close(summary.expected_calibration_error, 0.0875)
    top = precision_at_k(labels, probabilities, 0.5)
    _assert_close(top.precision, 0.5)
    tied = precision_at_k((1, 0), (0.5, 0.5), 1, tie_breakers=("b", "a"))
    if tied.precision != 0.0 or not tied.boundary_tied:
        raise AssertionError("Precision@k tie rule is inconsistent")
    _assert_raises(lambda: logit(1.0))
    _assert_raises(lambda: solve_linear_system(((1.0, 1.0), (2.0, 2.0)), (1.0, 2.0)))
    return {
        "status": "ok", "checks": 19, "logistic_iterations": model.iterations,
        "platt_iterations": calibrator.iterations, "roc_auc_expected": 0.75,
        "pr_auc_definition": "grouped_non_interpolated_average_precision",
    }


def build_parser() -> argparse.ArgumentParser:
    """Build the standalone command-line parser."""
    parser = argparse.ArgumentParser(
        description="Deterministische Standardbibliothek-Mathematik für binäre Modelle."
    )
    parser.add_argument(
        "--log-level", choices=("DEBUG", "INFO", "WARNING", "ERROR"),
        default="WARNING",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("self-test", help="Numerische feste Erwartungswerte prüfen")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    """Run the requested standalone command and return a process status."""
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=getattr(logging, args.log_level), format="%(levelname)s %(message)s")
    try:
        result = run_self_tests()
    except (AssertionError, PDMathError) as exc:
        LOGGER.error("Self-test fehlgeschlagen: %s", exc)
        return 2
    sys.stdout.write(json.dumps(result, sort_keys=True, separators=(",", ":")) + "\n")
    return 0


__all__ = (
    "CalibrationBin", "CalibrationSummary", "LogisticModel", "PDMathConvergenceError",
    "PDMathError", "PlattCalibrator", "PrecisionAtKResult", "apply_platt", "brier_score",
    "calibration_bins", "fit_logistic_regression", "fit_platt_calibrator", "log_loss",
    "logit", "pr_auc", "precision_at_k", "predict", "predict_scores", "roc_auc",
    "sigmoid", "solve_linear_system",
)


if __name__ == "__main__":
    raise SystemExit(main())
