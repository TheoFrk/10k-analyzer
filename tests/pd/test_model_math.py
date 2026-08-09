"""Expected-value, validation, and determinism tests for :mod:`pd_math`."""

import io
import math
import random
import unittest
from contextlib import redirect_stdout

from tenk_analyzer.pd import model_math as pdm


SYMMETRIC_ROWS = ((-2.0,), (-1.0,), (-0.5,), (0.5,), (1.0,), (2.0,))
SYMMETRIC_LABELS = (0, 0, 0, 1, 1, 1)


class StableTransformTests(unittest.TestCase):
    """Pin stable sigmoid and logit behavior at ordinary and extreme values."""

    def test_sigmoid_has_stable_finite_and_infinite_limits(self) -> None:
        self.assertEqual(1.0, pdm.sigmoid(1000.0))
        self.assertEqual(0.0, pdm.sigmoid(-1000.0))
        self.assertEqual(1.0, pdm.sigmoid(math.inf))
        self.assertEqual(0.0, pdm.sigmoid(-math.inf))
        self.assertEqual(0.5, pdm.sigmoid(0.0))

    def test_logit_and_sigmoid_round_trip(self) -> None:
        for probability in (0.01, 0.2, 0.5, 0.8, 0.99):
            with self.subTest(probability=probability):
                self.assertAlmostEqual(
                    probability,
                    pdm.sigmoid(pdm.logit(probability)),
                    places=14,
                )

    def test_invalid_transform_inputs_raise_controlled_errors(self) -> None:
        for value in (0.0, 1.0, -0.1, 1.1, math.nan, True):
            with self.subTest(function="logit", value=value):
                with self.assertRaises(pdm.PDMathError):
                    pdm.logit(value)
        for value in (math.nan, True, "1", 10**400):
            with self.subTest(function="sigmoid", value=repr(value)[:30]):
                with self.assertRaises(pdm.PDMathError):
                    pdm.sigmoid(value)


class LinearSolverTests(unittest.TestCase):
    """Check exact systems, deterministic random systems, and singular guards."""

    def test_known_system_has_expected_solution(self) -> None:
        solution = pdm.solve_linear_system(((3.0, 2.0), (1.0, 2.0)), (5.0, 5.0))
        self.assertAlmostEqual(0.0, solution[0], places=14)
        self.assertAlmostEqual(2.5, solution[1], places=14)

    def test_seeded_positive_definite_systems_recover_known_vectors(self) -> None:
        generator = random.Random(20260807)
        for size in range(1, 7):
            base = [
                [generator.uniform(-1.0, 1.0) for _ in range(size)]
                for _ in range(size)
            ]
            matrix = [
                [
                    math.fsum(base[row][left] * base[row][right] for row in range(size))
                    + (1.0 if left == right else 0.0)
                    for right in range(size)
                ]
                for left in range(size)
            ]
            expected = [generator.uniform(-2.0, 2.0) for _ in range(size)]
            right_hand_side = [
                math.fsum(matrix[row][column] * expected[column] for column in range(size))
                for row in range(size)
            ]
            actual = pdm.solve_linear_system(matrix, right_hand_side)
            with self.subTest(size=size):
                for observed, target in zip(actual, expected):
                    self.assertAlmostEqual(target, observed, places=10)

    def test_invalid_systems_raise_controlled_errors(self) -> None:
        invalid_calls = (
            lambda: pdm.solve_linear_system(((1.0, 1.0), (2.0, 2.0)), (1.0, 2.0)),
            lambda: pdm.solve_linear_system(((1.0, 2.0, 3.0), (4.0, 5.0, 6.0)), (1.0, 2.0)),
            lambda: pdm.solve_linear_system(((1.0, 0.0), (0.0, 1.0)), (1.0,)),
            lambda: pdm.solve_linear_system(((1.0, math.nan), (0.0, 1.0)), (1.0, 2.0)),
            lambda: pdm.solve_linear_system(((1.0,),), (1.0,), pivot_tolerance=0.0),
        )
        for index, call in enumerate(invalid_calls):
            with self.subTest(case=index), self.assertRaises(pdm.PDMathError):
                call()


class LogisticOptimizerTests(unittest.TestCase):
    """Pin Newton fitting, coefficient-only L2, prediction, and determinism."""

    def test_fixed_fit_matches_expected_optimizer_values(self) -> None:
        model = pdm.fit_logistic_regression(
            SYMMETRIC_ROWS,
            SYMMETRIC_LABELS,
            l2_penalty=0.1,
        )
        self.assertTrue(model.converged)
        self.assertEqual(5, model.iterations)
        self.assertAlmostEqual(0.0, model.intercept, places=14)
        self.assertAlmostEqual(1.482110165724485, model.coefficients[0], places=12)
        self.assertAlmostEqual(0.32475376563018327, model.objective, places=14)

    def test_intercept_is_not_regularized(self) -> None:
        labels = (0, 0, 0, 1)
        model = pdm.fit_logistic_regression(
            ((), (), (), ()),
            labels,
            l2_penalty=1.0e9,
        )
        self.assertEqual((), model.coefficients)
        self.assertEqual(0, model.iterations)
        self.assertAlmostEqual(pdm.logit(0.25), model.intercept, places=14)

    def test_stronger_l2_shrinks_the_coefficient(self) -> None:
        weak = pdm.fit_logistic_regression(
            SYMMETRIC_ROWS,
            SYMMETRIC_LABELS,
            l2_penalty=0.001,
        )
        strong = pdm.fit_logistic_regression(
            SYMMETRIC_ROWS,
            SYMMETRIC_LABELS,
            l2_penalty=10.0,
        )
        self.assertGreater(abs(weak.coefficients[0]), abs(strong.coefficients[0]))
        self.assertAlmostEqual(6.550120829209787, weak.coefficients[0], places=11)
        self.assertAlmostEqual(0.05589020313789985, strong.coefficients[0], places=13)

    def test_predictions_match_linear_scores_and_are_monotonic(self) -> None:
        model = pdm.fit_logistic_regression(
            SYMMETRIC_ROWS,
            SYMMETRIC_LABELS,
            l2_penalty=0.1,
        )
        scores = pdm.predict_scores(model, SYMMETRIC_ROWS)
        probabilities = pdm.predict(model, SYMMETRIC_ROWS)
        self.assertTrue(all(left < right for left, right in zip(scores, scores[1:])))
        self.assertTrue(
            all(left < right for left, right in zip(probabilities, probabilities[1:]))
        )
        for row, score, probability in zip(SYMMETRIC_ROWS, scores, probabilities):
            expected_score = model.intercept + model.coefficients[0] * row[0]
            self.assertAlmostEqual(expected_score, score, places=14)
            self.assertAlmostEqual(pdm.sigmoid(score), probability, places=14)

    def test_repeated_fits_are_exactly_deterministic(self) -> None:
        first = pdm.fit_logistic_regression(
            iter(SYMMETRIC_ROWS),
            iter(SYMMETRIC_LABELS),
            l2_penalty=0.1,
        )
        second = pdm.fit_logistic_regression(
            iter(SYMMETRIC_ROWS),
            iter(SYMMETRIC_LABELS),
            l2_penalty=0.1,
        )
        self.assertEqual(first, second)
        self.assertEqual(
            pdm.predict(first, SYMMETRIC_ROWS),
            pdm.predict(second, SYMMETRIC_ROWS),
        )

    def test_optimizer_and_model_validation_failures_are_controlled(self) -> None:
        invalid_calls = (
            lambda: pdm.fit_logistic_regression(((0.0,), (1.0,)), (0, 0)),
            lambda: pdm.fit_logistic_regression(((0.0,),), (0, 1)),
            lambda: pdm.fit_logistic_regression(((0.0,), (1.0, 2.0)), (0, 1)),
            lambda: pdm.fit_logistic_regression(((0.0,), (math.nan,)), (0, 1)),
            lambda: pdm.fit_logistic_regression(((0.0,), (1.0,)), (0, True)),
            lambda: pdm.fit_logistic_regression(
                ((0.0,), (1.0,)),
                (0, 1),
                l2_penalty=-1.0,
            ),
            lambda: pdm.fit_logistic_regression(
                ((0.0,), (1.0,)),
                (0, 1),
                max_iterations=0,
            ),
            lambda: pdm.fit_logistic_regression(
                SYMMETRIC_ROWS,
                SYMMETRIC_LABELS,
                max_iterations=1,
                tolerance=1.0e-15,
            ),
            lambda: pdm.predict_scores(
                pdm.LogisticModel(0.0, [1.0], 0.1, 1, 0.5),
                ((1.0,),),
            ),
            lambda: pdm.predict_scores(
                pdm.LogisticModel(0.0, (1.0,), 0.1, 1, 0.5, converged=False),
                ((1.0,),),
            ),
        )
        for index, call in enumerate(invalid_calls):
            with self.subTest(case=index), self.assertRaises(pdm.PDMathError):
                call()


class PlattCalibrationTests(unittest.TestCase):
    """Pin separate-sample sigmoid calibration and artifact validation."""

    def test_fixed_calibrator_matches_expected_values(self) -> None:
        calibrator = pdm.fit_platt_calibrator(
            (-3.0, -2.0, -1.0, 1.0, 2.0, 3.0),
            SYMMETRIC_LABELS,
            l2_penalty=0.1,
        )
        self.assertEqual(6, calibrator.calibration_count)
        self.assertEqual(5, calibrator.iterations)
        self.assertEqual(0.5, calibrator.calibration_event_rate)
        self.assertAlmostEqual(0.0, calibrator.intercept, places=14)
        self.assertAlmostEqual(1.3247316196608692, calibrator.slope, places=12)
        calibrated = pdm.apply_platt(calibrator, (-3.0, 0.0, 3.0))
        expected = (0.01844771335659424, 0.5, 0.9815522866434058)
        for actual, target in zip(calibrated, expected):
            self.assertAlmostEqual(target, actual, places=13)

    def test_apply_platt_is_the_documented_sigmoid_formula(self) -> None:
        calibrator = pdm.PlattCalibrator(2.0, -0.5, 0.0, 4, 0.5, 1)
        scores = (-1.0, 0.0, 1.0)
        self.assertEqual(
            tuple(pdm.sigmoid(-0.5 + 2.0 * score) for score in scores),
            pdm.apply_platt(calibrator, scores),
        )

    def test_repeated_calibrator_fits_are_exactly_deterministic(self) -> None:
        arguments = ((-3.0, -2.0, -1.0, 1.0, 2.0, 3.0), SYMMETRIC_LABELS)
        first = pdm.fit_platt_calibrator(*arguments, l2_penalty=0.1)
        second = pdm.fit_platt_calibrator(*arguments, l2_penalty=0.1)
        self.assertEqual(first, second)
        self.assertEqual(
            pdm.apply_platt(first, (-4.0, 4.0)),
            pdm.apply_platt(second, (-4.0, 4.0)),
        )

    def test_invalid_calibration_inputs_and_artifacts_are_rejected(self) -> None:
        invalid_calls = (
            lambda: pdm.fit_platt_calibrator((0.0,), (0, 1)),
            lambda: pdm.fit_platt_calibrator((0.0, 1.0), (1, 1)),
            lambda: pdm.fit_platt_calibrator((0.0, math.inf), (0, 1)),
            lambda: pdm.apply_platt("not-a-calibrator", (0.0,)),
            lambda: pdm.apply_platt(
                pdm.PlattCalibrator(1.0, 0.0, 0.0, 1, 0.5, 1),
                (0.0,),
            ),
            lambda: pdm.apply_platt(
                pdm.PlattCalibrator(1.0, 0.0, 0.0, 2, 1.0, 1),
                (0.0,),
            ),
            lambda: pdm.apply_platt(
                pdm.PlattCalibrator(1.0, 0.0, 0.0, 2, 0.5, True),
                (0.0,),
            ),
        )
        for index, call in enumerate(invalid_calls):
            with self.subTest(case=index), self.assertRaises(pdm.PDMathError):
                call()


class RankingMetricTests(unittest.TestCase):
    """Pin tie-aware ROC AUC, grouped average precision, and precision at k."""

    def test_roc_auc_expected_values_and_ties(self) -> None:
        labels = (0, 0, 1, 1)
        self.assertEqual(0.75, pdm.roc_auc(labels, (0.1, 0.4, 0.35, 0.8)))
        self.assertEqual(1.0, pdm.roc_auc(labels, (0.1, 0.2, 0.8, 0.9)))
        self.assertEqual(0.0, pdm.roc_auc(labels, (0.8, 0.9, 0.1, 0.2)))
        self.assertEqual(0.5, pdm.roc_auc(labels, (0.5, 0.5, 0.5, 0.5)))

    def test_pr_auc_expected_values_and_grouped_ties(self) -> None:
        labels = (0, 0, 1, 1)
        self.assertAlmostEqual(5.0 / 6.0, pdm.pr_auc(labels, (0.1, 0.4, 0.35, 0.8)))
        self.assertEqual(1.0, pdm.pr_auc(labels, (0.1, 0.2, 0.8, 0.9)))
        self.assertEqual(0.5, pdm.pr_auc(labels, (0.5, 0.5, 0.5, 0.5)))

    def test_precision_at_k_supports_count_fraction_and_explicit_ties(self) -> None:
        labels = (1, 0, 1, 0, 0)
        scores = (0.9, 0.8, 0.8, 0.2, 0.1)
        tied = pdm.precision_at_k(
            labels,
            scores,
            2,
            tie_breakers=("z", "b", "a", "x", "y"),
        )
        self.assertEqual(2, tied.selected_count)
        self.assertEqual(2, tied.positive_count)
        self.assertEqual(1.0, tied.precision)
        self.assertEqual(0.8, tied.boundary_score)
        self.assertTrue(tied.boundary_tied)
        fractional = pdm.precision_at_k(labels, scores, 0.21)
        self.assertEqual(2, fractional.selected_count)
        self.assertEqual(0.5, fractional.precision)

    def test_ranking_metric_invalid_inputs_raise_controlled_errors(self) -> None:
        invalid_calls = (
            lambda: pdm.roc_auc((0, 0), (0.1, 0.2)),
            lambda: pdm.roc_auc((0, 1), (0.1,)),
            lambda: pdm.pr_auc((0, 0), (0.1, 0.2)),
            lambda: pdm.pr_auc((0, 1), (0.1, math.nan)),
            lambda: pdm.precision_at_k((0, 1), (0.1, 0.2), 0),
            lambda: pdm.precision_at_k((0, 1), (0.1, 0.2), 1.1),
            lambda: pdm.precision_at_k((0, 1), (0.1, 0.2), True),
            lambda: pdm.precision_at_k((0, 1), (0.1, 0.2), 1, tie_breakers=("a",)),
            lambda: pdm.precision_at_k(
                (0, 1),
                (0.1, 0.2),
                1,
                tie_breakers=("a", "a"),
            ),
        )
        for index, call in enumerate(invalid_calls):
            with self.subTest(case=index), self.assertRaises(pdm.PDMathError):
                call()


class ProbabilityMetricTests(unittest.TestCase):
    """Pin Brier score, clipped logarithmic loss, and probability guards."""

    def test_brier_and_log_loss_match_fixed_expected_values(self) -> None:
        labels = (0, 0, 1, 1)
        probabilities = (0.1, 0.4, 0.35, 0.8)
        self.assertAlmostEqual(0.158125, pdm.brier_score(labels, probabilities), places=15)
        self.assertAlmostEqual(
            0.47228795380917615,
            pdm.log_loss(labels, probabilities),
            places=15,
        )

    def test_log_loss_clips_probability_endpoints_to_finite_values(self) -> None:
        perfect = pdm.log_loss((0, 1), (0.0, 1.0))
        completely_wrong = pdm.log_loss((1, 0), (0.0, 1.0))
        self.assertTrue(math.isfinite(perfect))
        self.assertTrue(math.isfinite(completely_wrong))
        self.assertLess(perfect, 1.0e-12)
        expected = 0.5 * (
            -math.log(1.0e-15) - math.log1p(-(1.0 - 1.0e-15))
        )
        self.assertAlmostEqual(expected, completely_wrong, places=14)

    def test_probability_metric_invalid_inputs_raise_controlled_errors(self) -> None:
        invalid_calls = (
            lambda: pdm.brier_score((0, 1), (-0.1, 0.5)),
            lambda: pdm.brier_score((0, 1), (0.5, 1.1)),
            lambda: pdm.brier_score((0, 1), (0.5, math.nan)),
            lambda: pdm.brier_score((0, 1), (0.5,)),
            lambda: pdm.log_loss((0, True), (0.1, 0.9)),
            lambda: pdm.log_loss((0, 1), (0.1, 0.9), epsilon=0.0),
            lambda: pdm.log_loss((0, 1), (0.1, 0.9), epsilon=0.5),
        )
        for index, call in enumerate(invalid_calls):
            with self.subTest(case=index), self.assertRaises(pdm.PDMathError):
                call()


class CalibrationBinTests(unittest.TestCase):
    """Pin fixed-width bins, endpoint assignment, empty bins, and ECE."""

    def test_two_bin_summary_matches_expected_values(self) -> None:
        summary = pdm.calibration_bins(
            (0, 0, 1, 1),
            (0.1, 0.4, 0.35, 0.8),
            bin_count=2,
        )
        self.assertEqual(4, summary.observation_count)
        self.assertAlmostEqual(0.0875, summary.expected_calibration_error, places=15)
        low, high = summary.bins
        self.assertEqual((0, 0.0, 0.5, False, 3), (
            low.index,
            low.lower_bound,
            low.upper_bound,
            low.upper_inclusive,
            low.count,
        ))
        self.assertAlmostEqual(0.85 / 3.0, low.mean_probability, places=15)
        self.assertAlmostEqual(1.0 / 3.0, low.event_rate, places=15)
        self.assertAlmostEqual(0.05, low.absolute_gap, places=15)
        self.assertEqual((1, 0.5, 1.0, True, 1), (
            high.index,
            high.lower_bound,
            high.upper_bound,
            high.upper_inclusive,
            high.count,
        ))
        self.assertEqual(0.8, high.mean_probability)
        self.assertEqual(1.0, high.event_rate)
        self.assertAlmostEqual(0.2, high.absolute_gap, places=15)

    def test_endpoints_and_empty_bins_are_explicit(self) -> None:
        summary = pdm.calibration_bins((0, 1), (0.0, 1.0), bin_count=4)
        self.assertEqual((1, 0, 0, 1), tuple(item.count for item in summary.bins))
        self.assertEqual(0.0, summary.expected_calibration_error)
        self.assertFalse(summary.bins[0].upper_inclusive)
        self.assertTrue(summary.bins[-1].upper_inclusive)
        for item in summary.bins[1:3]:
            self.assertIsNone(item.mean_probability)
            self.assertIsNone(item.event_rate)
            self.assertIsNone(item.absolute_gap)

    def test_calibration_invalid_inputs_raise_controlled_errors(self) -> None:
        invalid_calls = (
            lambda: pdm.calibration_bins((0, 1), (0.2,), bin_count=2),
            lambda: pdm.calibration_bins((0, 1), (-0.1, 0.8), bin_count=2),
            lambda: pdm.calibration_bins((0, 1), (0.2, 1.1), bin_count=2),
            lambda: pdm.calibration_bins((0, 1), (0.2, 0.8), bin_count=0),
            lambda: pdm.calibration_bins((0, 1), (0.2, 0.8), bin_count=10_001),
        )
        for index, call in enumerate(invalid_calls):
            with self.subTest(case=index), self.assertRaises(pdm.PDMathError):
                call()


class PublicContractTests(unittest.TestCase):
    """Protect the import surface and runnable built-in diagnostic."""

    def test_public_export_names_are_pinned(self) -> None:
        expected = {
            "CalibrationBin",
            "CalibrationSummary",
            "LogisticModel",
            "PDMathConvergenceError",
            "PDMathError",
            "PlattCalibrator",
            "PrecisionAtKResult",
            "apply_platt",
            "brier_score",
            "calibration_bins",
            "fit_logistic_regression",
            "fit_platt_calibrator",
            "log_loss",
            "logit",
            "pr_auc",
            "precision_at_k",
            "predict",
            "predict_scores",
            "roc_auc",
            "sigmoid",
            "solve_linear_system",
        }
        self.assertEqual(expected, set(pdm.__all__))
        self.assertTrue(issubclass(pdm.PDMathConvergenceError, pdm.PDMathError))

    def test_builtin_self_test_and_cli_are_deterministic(self) -> None:
        first = pdm.run_self_tests()
        second = pdm.run_self_tests()
        self.assertEqual(first, second)
        self.assertEqual("ok", first["status"])
        self.assertEqual(19, first["checks"])
        output = io.StringIO()
        with redirect_stdout(output):
            status = pdm.main(["self-test"])
        self.assertEqual(0, status)
        self.assertEqual(
            '{"checks":19,"logistic_iterations":5,"platt_iterations":5,'
            '"pr_auc_definition":"grouped_non_interpolated_average_precision",'
            '"roc_auc_expected":0.75,"status":"ok"}\n',
            output.getvalue(),
        )


if __name__ == "__main__":
    unittest.main()
