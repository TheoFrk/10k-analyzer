"""Training-only NumPy/Pandas/scikit-learn backend for the PD model.

This module is deliberately not imported by the scoring path.  Released JSON
artifacts remain plain-data models that :mod:`tenk_analyzer.pd.model_math` can
score with the Python standard library alone.
"""

from __future__ import annotations

import math
import warnings
from dataclasses import dataclass
from typing import Mapping, Sequence

import numpy as np
import pandas as pd
import sklearn
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score


class MLBackendError(ValueError):
    """Report one controlled array, table, estimator, or metric failure."""


class MLBackendConvergenceError(MLBackendError):
    """Report failure of the deterministic sklearn estimator to converge."""


@dataclass(frozen=True)
class LogisticFitResult:
    """Hold the portable values extracted from a fitted sklearn estimator."""

    intercept: float
    coefficients: tuple[float, ...]
    iterations: int


@dataclass(frozen=True)
class SplitTable:
    """Hold one column-checked pandas split as immutable NumPy arrays."""

    features: np.ndarray
    labels: np.ndarray
    observation_ids: tuple[str, ...]


def build_split_tables(
    splits: Mapping[str, Sequence[object]],
    transformer: object,
    feature_names: Sequence[str],
) -> dict[str, SplitTable]:
    """Materialize validated observations with explicit, ordered feature columns."""
    names = tuple(feature_names)
    if not names or len(set(names)) != len(names):
        raise MLBackendError("Merkmalsnamen müssen eindeutig und nichtleer sein")
    transform = getattr(transformer, "transform", None)
    if not callable(transform):
        raise MLBackendError("transformer muss eine transform-Methode bereitstellen")

    result = {}
    for split_name, observations in splits.items():
        rows = tuple(observations)
        if not rows:
            raise MLBackendError(f"Split {split_name} darf nicht leer sein")
        try:
            frame = pd.DataFrame.from_records(
                (transform(observation.raw_features) for observation in rows),
                columns=names,
                coerce_float=True,
            )
            frame.insert(
                0,
                "observation_id",
                [str(observation.observation_id) for observation in rows],
            )
            frame["target_bankruptcy_12m"] = [
                observation.target_bankruptcy_12m for observation in rows
            ]
            features = frame.loc[:, list(names)].to_numpy(dtype=np.float64, copy=True)
            labels = frame["target_bankruptcy_12m"].to_numpy(dtype=np.int8, copy=True)
            identifiers = tuple(frame["observation_id"].astype(str).tolist())
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise MLBackendError(f"Split {split_name} kann nicht tabellarisiert werden") from exc
        if features.shape != (len(rows), len(names)) or not np.isfinite(features).all():
            raise MLBackendError(f"Split {split_name} enthält keine endliche Merkmalsmatrix")
        if labels.shape != (len(rows),) or not np.isin(labels, (0, 1)).all():
            raise MLBackendError(f"Split {split_name} enthält ungültige Zielwerte")
        if len(set(identifiers)) != len(identifiers) or any(not value for value in identifiers):
            raise MLBackendError(f"Split {split_name} enthält ungültige Beobachtungs-IDs")
        features.setflags(write=False)
        labels.setflags(write=False)
        result[str(split_name)] = SplitTable(features, labels, identifiers)
    return result


def fit_logistic_regression(
    features: Sequence[Sequence[float]],
    labels: Sequence[int],
    *,
    l2_penalty: float,
    max_iterations: int,
    tolerance: float,
) -> LogisticFitResult:
    """Fit the existing mean-loss L2 objective with sklearn deterministically.

    sklearn minimizes summed loss plus ``||w||² / (2 C)``.  The historical
    artifact minimizes mean loss plus ``l2_penalty * ||w||² / 2``; therefore
    ``C = 1 / (n * l2_penalty)`` preserves the statistical specification.
    """
    matrix = np.asarray(features, dtype=np.float64)
    outcomes = np.asarray(labels, dtype=np.int64)
    if matrix.ndim != 2 or outcomes.ndim != 1 or matrix.shape[0] != outcomes.shape[0]:
        raise MLBackendError("Merkmalsmatrix und Zielvektor haben inkompatible Formen")
    if matrix.shape[0] == 0 or not np.isfinite(matrix).all():
        raise MLBackendError("Merkmalsmatrix muss nichtleer und endlich sein")
    if not np.isin(outcomes, (0, 1)).all() or np.unique(outcomes).size != 2:
        raise MLBackendError("logistische Regression benötigt beide binären Zielklassen")
    if not math.isfinite(l2_penalty) or l2_penalty < 0.0:
        raise MLBackendError("l2_penalty muss endlich und nichtnegativ sein")
    if max_iterations <= 0 or not math.isfinite(tolerance) or tolerance <= 0.0:
        raise MLBackendError("Iterationslimit und Toleranz müssen positiv sein")

    event_rate = int(outcomes.sum()) / outcomes.size
    initial_intercept = math.log(event_rate) - math.log1p(-event_rate)
    if matrix.shape[1] == 0:
        return LogisticFitResult(initial_intercept, (), 0)

    inverse_strength = (
        np.inf if l2_penalty == 0.0 else 1.0 / (outcomes.size * l2_penalty)
    )
    estimator = LogisticRegression(
        C=inverse_strength,
        class_weight=None,
        fit_intercept=True,
        max_iter=max_iterations,
        random_state=0,
        solver="newton-cholesky",
        tol=tolerance,
        warm_start=True,
    )
    # Match the historical optimizer's deterministic starting point.  This also
    # materially tightens parity for low-default samples versus sklearn's zero
    # intercept default.
    estimator.classes_ = np.asarray((0, 1), dtype=np.int64)
    estimator.coef_ = np.zeros((1, matrix.shape[1]), dtype=np.float64)
    estimator.intercept_ = np.asarray((initial_intercept,), dtype=np.float64)
    estimator.n_features_in_ = matrix.shape[1]
    try:
        with warnings.catch_warnings():
            # sklearn 1.6 can emit NumPy matmul RuntimeWarnings on this
            # well-conditioned low-default fit despite returning the same finite
            # Newton solution; final parameters and the local objective are checked.
            warnings.simplefilter("ignore", RuntimeWarning)
            warnings.simplefilter("error", ConvergenceWarning)
            estimator.fit(matrix, outcomes)
    except ConvergenceWarning as exc:
        raise MLBackendConvergenceError(
            f"logistische Regression konvergiert nicht in {max_iterations} Iterationen"
        ) from exc
    except (FloatingPointError, OverflowError, TypeError, ValueError) as exc:
        raise MLBackendError("scikit-learn kann die logistische Regression nicht fitten") from exc

    intercept = float(estimator.intercept_[0])
    coefficients = tuple(float(value) for value in estimator.coef_[0])
    iterations = int(estimator.n_iter_[0])
    if (
        not math.isfinite(intercept)
        or not all(math.isfinite(value) for value in coefficients)
        or not 0 <= iterations <= max_iterations
    ):
        raise MLBackendError("scikit-learn lieferte ungültige Modellparameter")
    return LogisticFitResult(intercept, coefficients, iterations)


def roc_auc(labels: Sequence[int], scores: Sequence[float]) -> float:
    """Return sklearn's tie-aware ROC AUC as a plain finite float."""
    return _finite_metric(roc_auc_score(labels, scores), "ROC AUC")


def average_precision(labels: Sequence[int], scores: Sequence[float]) -> float:
    """Return sklearn's grouped non-interpolated average precision."""
    return _finite_metric(average_precision_score(labels, scores), "Average Precision")


def brier_score(labels: Sequence[int], probabilities: Sequence[float]) -> float:
    """Return sklearn's mean binary Brier score."""
    return _finite_metric(brier_score_loss(labels, probabilities), "Brier Score")


def implementation_metadata() -> dict[str, str]:
    """Return JSON-safe backend provenance for newly trained artifacts."""
    return {
        "backend": "numpy-pandas-scikit-learn",
        "numpy_version": np.__version__,
        "pandas_version": pd.__version__,
        "scikit_learn_version": sklearn.__version__,
        "solver": "newton-cholesky",
    }


def _finite_metric(value: object, name: str) -> float:
    """Convert a third-party metric result into portable validated JSON data."""
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise MLBackendError(f"{name} ist nicht numerisch") from exc
    if not math.isfinite(result):
        raise MLBackendError(f"{name} ist nicht endlich")
    return result


__all__ = (
    "LogisticFitResult",
    "MLBackendConvergenceError",
    "MLBackendError",
    "SplitTable",
    "average_precision",
    "brier_score",
    "build_split_tables",
    "fit_logistic_regression",
    "implementation_metadata",
    "roc_auc",
)
