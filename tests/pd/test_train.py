"""Expected-value and reproducibility tests for :mod:`pd_train`."""

import contextlib
import copy
import hashlib
import io
import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tenk_analyzer import paths
from tenk_analyzer.pd import dataset as pd_dataset
from tenk_analyzer.pd import ml_backend
from tenk_analyzer.pd import score as pd_score
from tenk_analyzer.pd import train as pd_train
from tenk_analyzer.pd import training_file as pd_training_file


SOURCE = paths.RAW_PD_DIR / "american_bankruptcy_dataset.csv"
TRAINING_FILE = paths.PD_TRAINING_DIR / "bankruptcy_pd_training_v1.jsonl.gz"
RELEASED_MODEL = paths.PD_MODELS_DIR / "american_listed_bankruptcy_pd12m_v1.json"
RELEASED_SIDECAR = RELEASED_MODEL.with_name(RELEASED_MODEL.name + ".sha256")
EXPECTED_MODEL_SHA256 = "c2dbe6bd6face44bf326244c1b5f2459433d4efa1d56e4a283d15ef3a94ef895"


def assert_release_parity(
    test_case: unittest.TestCase,
    artifact: dict[str, object],
) -> None:
    """Bound numerical drift while keeping the published v1 bytes untouched."""
    released = json.loads(RELEASED_MODEL.read_text(encoding="utf-8"))
    test_case.assertEqual(
        released["classifier"]["coefficient_feature_order"],
        artifact["classifier"]["coefficient_feature_order"],
    )
    coefficient_delta = max(
        abs(left - right)
        for left, right in zip(
            artifact["classifier"]["coefficients"],
            released["classifier"]["coefficients"],
        )
    )
    test_case.assertLessEqual(coefficient_delta, 1.0e-12)
    for field in ("intercept", "training_objective"):
        test_case.assertLessEqual(
            abs(artifact["classifier"][field] - released["classifier"][field]),
            1.0e-12,
        )
    for field in ("slope", "intercept", "calibration_event_rate"):
        test_case.assertLessEqual(
            abs(artifact["calibrator"][field] - released["calibrator"][field]),
            1.0e-12,
        )

    for split_name in ("train", "calibration", "test"):
        current = artifact["evaluation"]["splits"][split_name]
        baseline = released["evaluation"]["splits"][split_name]
        for field in (
            "roc_auc",
            "average_precision",
            "brier_score",
            "log_loss",
            "mean_predicted_probability",
            "predicted_events",
            "ece_20_equal_width",
        ):
            test_case.assertLessEqual(
                abs(current[field] - baseline[field]),
                1.0e-12,
                f"{split_name}.{field}",
            )

    example_dir = paths.PROJECT_ROOT / "examples" / "pd_model"
    for request_path in sorted(example_dir.glob("*_request.json")):
        request = pd_score.read_json(request_path)
        current_pd = pd_score.score_request(request, artifact)["bankruptcy_pd12m"][
            "probability"
        ]
        released_pd = pd_score.score_request(request, released)["bankruptcy_pd12m"][
            "probability"
        ]
        test_case.assertLessEqual(
            abs(current_pd - released_pd),
            1.0e-12,
            request_path.name,
        )


class TrainingSourceCLITests(unittest.TestCase):
    """Require exactly one input form and dispatch it without changing training."""

    def test_parser_requires_exactly_one_training_source(self) -> None:
        parser = pd_train.build_parser()
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                parser.parse_args(("--output", "model.json"))
            with self.assertRaises(SystemExit):
                parser.parse_args(
                    (
                        "--data",
                        "source.csv",
                        "--training-file",
                        "training.jsonl.gz",
                        "--output",
                        "model.json",
                    )
                )

        csv_args = parser.parse_args(
            ("--data", "source.csv", "--output", "model.json")
        )
        self.assertEqual(Path("source.csv"), csv_args.data)
        self.assertIsNone(csv_args.training_file)

        file_args = parser.parse_args(
            ("--training-file", "training.jsonl.gz", "--output", "model.json")
        )
        self.assertIsNone(file_args.data)
        self.assertEqual(Path("training.jsonl.gz"), file_args.training_file)

    @staticmethod
    def _minimal_artifact() -> dict[str, object]:
        return {
            "evaluation": {
                "splits": {
                    "test": {
                        "rows": 12_282,
                        "events": 119,
                        "roc_auc": 0.75,
                        "average_precision": 0.02,
                        "mean_predicted_probability": 0.008,
                        "observed_event_rate": 0.009,
                    }
                }
            }
        }

    def test_main_dispatches_legacy_csv_path(self) -> None:
        artifact = self._minimal_artifact()
        with (
            mock.patch.object(pd_train, "train_model", return_value=artifact) as train_csv,
            mock.patch.object(pd_train, "train_model_from_training_file") as train_file,
            mock.patch.object(
                pd_train,
                "write_artifact",
                return_value=(Path("model.json"), Path("model.json.sha256"), "abc"),
            ),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            result = pd_train.main(
                ("--data", "source.csv", "--output", "model.json")
            )
        self.assertEqual(0, result)
        train_csv.assert_called_once_with(
            Path("source.csv"),
            require_canonical_hash=True,
            require_canonical_counts=True,
        )
        train_file.assert_not_called()

    def test_main_dispatches_single_training_file_and_test_override(self) -> None:
        artifact = self._minimal_artifact()
        with (
            mock.patch.object(pd_train, "train_model") as train_csv,
            mock.patch.object(
                pd_train,
                "train_model_from_training_file",
                return_value=artifact,
            ) as train_file,
            mock.patch.object(
                pd_train,
                "write_artifact",
                return_value=(Path("model.json"), Path("model.json.sha256"), "abc"),
            ),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            result = pd_train.main(
                (
                    "--training-file",
                    "training.jsonl.gz",
                    "--output",
                    "model.json",
                    "--allow-noncanonical-data",
                )
            )
        self.assertEqual(0, result)
        train_csv.assert_not_called()
        train_file.assert_called_once_with(
            Path("training.jsonl.gz"),
            require_canonical=False,
        )

    def test_main_reports_controlled_training_file_error(self) -> None:
        stderr = io.StringIO()
        with (
            mock.patch.object(
                pd_train,
                "train_model_from_training_file",
                side_effect=pd_training_file.PDTrainingFileError("Prüfsumme falsch"),
            ),
            contextlib.redirect_stderr(stderr),
        ):
            result = pd_train.main(
                (
                    "--training-file",
                    "training.jsonl.gz",
                    "--output",
                    "model.json",
                )
            )
        self.assertEqual(2, result)
        self.assertEqual(
            "Training fehlgeschlagen: Prüfsumme falsch\n",
            stderr.getvalue(),
        )

    def test_missing_ml_extra_has_one_controlled_installation_message(self) -> None:
        missing_numpy = ModuleNotFoundError("numpy missing", name="numpy")
        with mock.patch.object(
            pd_train.importlib,
            "import_module",
            side_effect=missing_numpy,
        ):
            with self.assertRaisesRegex(
                pd_train.PDTrainingError,
                r"python -m pip install -e '\.\[ml\]'",
            ):
                pd_train._load_ml_backend()

    def test_internal_ml_import_error_is_not_reported_as_missing_extra(self) -> None:
        internal_error = ImportError(
            "broken project import",
            name="tenk_analyzer.pd.internal_module",
        )
        with mock.patch.object(
            pd_train.importlib,
            "import_module",
            side_effect=internal_error,
        ):
            with self.assertRaisesRegex(
                pd_train.PDTrainingError,
                "internen Importfehlers",
            ) as raised:
                pd_train._load_ml_backend()
        self.assertNotIn("pip install", str(raised.exception))

    def test_scoring_and_route_discovery_work_without_site_packages(self) -> None:
        script = """
from pathlib import Path
from tenk_analyzer.cli import _routes
from tenk_analyzer.pd import score
routes = _routes()
assert ('pd', 'score') in routes and ('pd', 'train') in routes
model = score.load_model(score.DEFAULT_MODEL)
request = score.read_json(Path('examples/pd_model/apple_2024_request.json'))
result = score.score_request(request, model)
assert result['bankruptcy_pd12m']['status'] == 'available_research_estimate'
"""
        completed = subprocess.run(
            [sys.executable, "-S", "-c", script],
            cwd=paths.PROJECT_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(0, completed.returncode, completed.stderr)


class CanonicalInputIdentityTests(unittest.TestCase):
    """Never let an unchecked research run impersonate the pinned release."""

    def test_canonical_input_does_not_change_release_artifact(self) -> None:
        artifact = {
            "model_id": pd_train.MODEL_ID,
            "training_design": {"classifier": "unchanged"},
        }
        before = copy.deepcopy(artifact)
        pd_train._mark_noncanonical_research_artifact(
            artifact,
            canonical_input_verified=True,
        )
        self.assertEqual(before, artifact)

    def test_noncanonical_input_gets_unambiguous_research_markers(self) -> None:
        artifact = {
            "model_id": pd_train.MODEL_ID,
            "training_design": {"classifier": "unchanged"},
        }
        pd_train._mark_noncanonical_research_artifact(
            artifact,
            canonical_input_verified=False,
        )
        self.assertEqual(
            f"{pd_train.MODEL_ID}-NONCANONICAL-RESEARCH-ONLY",
            artifact["model_id"],
        )
        self.assertFalse(artifact["canonical_release_input_verified"])


class WilsonIntervalTests(unittest.TestCase):
    """Pin common Wilson intervals and reject malformed binomial counts."""

    def test_fixed_intervals_match_expected_values(self) -> None:
        expected = {
            (0, 10): (0.0, 0.2775327998628892),
            (1, 10): (0.017876213095072896, 0.4041500267952385),
            (5, 10): (0.236593090512564, 0.7634069094874361),
            (10, 10): (0.7224672001371107, 0.9999999999999999),
            (119, 12_282): (0.00810342198989936, 0.011581144153273729),
        }
        for arguments, target in expected.items():
            with self.subTest(events=arguments[0], count=arguments[1]):
                actual = pd_train.wilson_interval(*arguments)
                self.assertAlmostEqual(target[0], actual[0], places=15)
                self.assertAlmostEqual(target[1], actual[1], places=15)

    def test_invalid_counts_raise_controlled_errors(self) -> None:
        invalid = (
            (-1, 10),
            (11, 10),
            (0, 0),
            (0, -1),
            (1.0, 10),
            (1, 10.0),
            (True, 10),
            (1, False),
        )
        for events, count in invalid:
            with self.subTest(events=events, count=count):
                with self.assertRaises(pd_train.PDTrainingError):
                    pd_train.wilson_interval(events, count)


class CalibrationTableTests(unittest.TestCase):
    """Pin low-default bin boundaries, empty bins, endpoints, and guards."""

    def test_fixed_table_matches_expected_values(self) -> None:
        interval = [0.09453120573423074, 0.9054687942657693]
        expected = [
            {
                "lower_inclusive": 0.0,
                "upper": 0.2,
                "upper_inclusive": False,
                "count": 2,
                "events": 1,
                "mean_probability": 0.05,
                "observed_event_rate": 0.5,
                "observed_rate_wilson95": interval,
            },
            {
                "lower_inclusive": 0.2,
                "upper": 0.5,
                "upper_inclusive": False,
                "count": 0,
                "events": 0,
                "mean_probability": None,
                "observed_event_rate": None,
                "observed_rate_wilson95": [None, None],
            },
            {
                "lower_inclusive": 0.5,
                "upper": 1.0,
                "upper_inclusive": True,
                "count": 2,
                "events": 1,
                "mean_probability": 0.75,
                "observed_event_rate": 0.5,
                "observed_rate_wilson95": interval,
            },
        ]
        actual = pd_train.calibration_table(
            (0, 1, 1, 0),
            (0.0, 0.1, 0.5, 1.0),
            edges=(0.0, 0.2, 0.5, 1.0),
        )
        self.assertEqual(expected, actual)
        self.assertEqual(4, sum(item["count"] for item in actual))

    def test_default_edges_are_pinned_for_low_default_rates(self) -> None:
        self.assertEqual(
            (0.0, 0.0025, 0.005, 0.01, 0.02, 0.05, 0.10, 1.0),
            pd_train.CALIBRATION_EDGES,
        )
        table = pd_train.calibration_table((0, 1), (0.0, 1.0))
        self.assertEqual(1, table[0]["count"])
        self.assertEqual(1, table[-1]["count"])
        self.assertTrue(table[-1]["upper_inclusive"])
        self.assertEqual(2, sum(item["count"] for item in table))

    def test_invalid_vectors_and_edges_raise_controlled_errors(self) -> None:
        invalid_calls = (
            lambda: pd_train.calibration_table((), ()),
            lambda: pd_train.calibration_table((0, 1), (0.1,)),
            lambda: pd_train.calibration_table((0,), (0.1,), edges=(0.0,)),
            lambda: pd_train.calibration_table((0,), (0.1,), edges=(0.1, 1.0)),
            lambda: pd_train.calibration_table((0,), (0.1,), edges=(0.0, 0.9)),
            lambda: pd_train.calibration_table(
                (0,),
                (0.1,),
                edges=(0.0, 0.5, 0.5, 1.0),
            ),
            lambda: pd_train.calibration_table(
                (0,),
                (0.1,),
                edges=(0.0, 0.7, 0.6, 1.0),
            ),
        )
        for index, call in enumerate(invalid_calls):
            with self.subTest(case=index), self.assertRaises(pd_train.PDTrainingError):
                call()


class ArtifactSerializationTests(unittest.TestCase):
    """Check canonical UTF-8 serialization and adjacent checksum sidecars."""

    def setUp(self) -> None:
        self.artifact = {
            "z": "Größe",
            "a": [1, {"x": 0.125}],
            "truth": False,
        }
        self.expected = (
            "{\n"
            '  "a": [\n'
            "    1,\n"
            "    {\n"
            '      "x": 0.125\n'
            "    }\n"
            "  ],\n"
            '  "truth": false,\n'
            '  "z": "Größe"\n'
            "}\n"
        ).encode("utf-8")

    def test_serialization_is_sorted_utf8_and_deterministic(self) -> None:
        before = copy.deepcopy(self.artifact)
        first = pd_train.serialize_artifact(self.artifact)
        second = pd_train.serialize_artifact(self.artifact)
        self.assertEqual(self.expected, first)
        self.assertEqual(first, second)
        self.assertEqual(before, self.artifact)
        self.assertTrue(first.endswith(b"\n"))
        self.assertIn("Größe".encode("utf-8"), first)

    def test_write_artifact_creates_matching_deterministic_sidecar(self) -> None:
        digest = hashlib.sha256(self.expected).hexdigest()
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "nested" / "model.json"
            target, sidecar, actual_digest = pd_train.write_artifact(
                self.artifact,
                output,
            )
            self.assertEqual(output, target)
            self.assertEqual(output.with_name("model.json.sha256"), sidecar)
            self.assertEqual(digest, actual_digest)
            self.assertEqual(self.expected, target.read_bytes())
            expected_sidecar = f"{digest}  model.json\n"
            self.assertEqual(expected_sidecar, sidecar.read_text(encoding="utf-8"))
            repeated = pd_train.write_artifact(self.artifact, output)
            self.assertEqual((target, sidecar, digest), repeated)
            self.assertEqual(self.expected, target.read_bytes())
            self.assertEqual(expected_sidecar, sidecar.read_text(encoding="utf-8"))

    def test_nonfinite_json_values_are_rejected(self) -> None:
        for value in (math.nan, math.inf, -math.inf):
            with self.subTest(value=value), self.assertRaises(ValueError):
                pd_train.serialize_artifact({"value": value})


@unittest.skipUnless(TRAINING_FILE.is_file(), "einzelne Trainingsdatei ist nicht lokal vorhanden")
class ConsolidatedTrainingFileReproductionTests(unittest.TestCase):
    """Pin deterministic training-file output and numerical release parity."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.artifact = pd_train.train_model_from_training_file(TRAINING_FILE)
        cls.payload = pd_train.serialize_artifact(cls.artifact)
        cls.digest = hashlib.sha256(cls.payload).hexdigest()

    def test_training_file_preserves_release_compatibility_with_bounded_drift(self) -> None:
        self.assertEqual(self.payload, pd_train.serialize_artifact(self.artifact))
        self.assertNotEqual(RELEASED_MODEL.read_bytes(), self.payload)
        self.assertEqual(
            EXPECTED_MODEL_SHA256,
            hashlib.sha256(RELEASED_MODEL.read_bytes()).hexdigest(),
        )
        self.assertEqual(
            f"{EXPECTED_MODEL_SHA256}  {RELEASED_MODEL.name}\n",
            RELEASED_SIDECAR.read_text(encoding="utf-8"),
        )
        self.assertEqual(
            ml_backend.implementation_metadata(),
            self.artifact["training_design"]["implementation"],
        )
        assert_release_parity(self, self.artifact)

    def test_training_file_keeps_original_source_provenance(self) -> None:
        provenance = self.artifact["data_provenance"]
        self.assertEqual(pd_dataset.CANONICAL_SOURCE_URL, provenance["source_url"])
        self.assertEqual(pd_dataset.CANONICAL_SHA256, provenance["source_sha256"])
        self.assertEqual(pd_dataset.CANONICAL_ROW_COUNT, provenance["rows"])


@unittest.skipUnless(
    SOURCE.is_file() and TRAINING_FILE.is_file(),
    "CSV und einzelne Trainingsdatei sind nicht beide lokal vorhanden",
)
class TrainingSourceEquivalenceTests(unittest.TestCase):
    """Compare every observation before relying on model-byte equivalence."""

    def test_sources_have_identical_ordered_observations_and_audit(self) -> None:
        csv_observations = pd_dataset.load_observations(
            SOURCE,
            require_canonical_hash=True,
            require_canonical_counts=True,
        )
        manifest, file_observations = pd_training_file.load_training_file(
            TRAINING_FILE,
            require_canonical=True,
        )
        self.assertEqual(len(csv_observations), len(file_observations))
        for index, (csv_row, file_row) in enumerate(
            zip(csv_observations, file_observations)
        ):
            if csv_row != file_row:
                self.fail(
                    f"Beobachtung {index} unterscheidet sich: "
                    f"CSV={csv_row!r}, Trainingsdatei={file_row!r}"
                )
        self.assertEqual(
            pd_dataset.build_audit(
                SOURCE,
                verify_hash=True,
                require_canonical_counts=True,
            ),
            manifest["data_audit"],
        )


@unittest.skipUnless(SOURCE.is_file(), "kanonische Realdaten sind nicht lokal vorhanden")
class CanonicalTrainingReproductionTests(unittest.TestCase):
    """Retrain once from canonical CSV and bound drift from the v1 release."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.artifact = pd_train.train_model(SOURCE)
        cls.payload = pd_train.serialize_artifact(cls.artifact)
        cls.digest = hashlib.sha256(cls.payload).hexdigest()

    def test_real_training_is_deterministic_and_keeps_release_bytes_untouched(self) -> None:
        self.assertEqual(pd_dataset.CANONICAL_SHA256, pd_dataset.sha256_file(SOURCE))
        self.assertNotEqual(EXPECTED_MODEL_SHA256, self.digest)
        self.assertNotEqual(self.payload, RELEASED_MODEL.read_bytes())
        self.assertEqual(
            EXPECTED_MODEL_SHA256,
            hashlib.sha256(RELEASED_MODEL.read_bytes()).hexdigest(),
        )
        self.assertEqual(
            f"{EXPECTED_MODEL_SHA256}  {RELEASED_MODEL.name}\n",
            RELEASED_SIDECAR.read_text(encoding="utf-8"),
        )
        self.assertEqual(self.payload, pd_train.serialize_artifact(self.artifact))
        assert_release_parity(self, self.artifact)

    def test_primary_test_metrics_match_pinned_expected_values(self) -> None:
        test = self.artifact["evaluation"]["splits"]["test"]
        self.assertEqual(12_282, test["rows"])
        self.assertEqual(119, test["events"])
        expected = {
            "observed_event_rate": 0.009688975736850675,
            "mean_predicted_probability": 0.008173012399602594,
            "predicted_events": 100.38093829191907,
            "observed_to_expected_ratio": 1.1854840373571187,
            "roc_auc": 0.7583385898962067,
            "average_precision": 0.02525254639432346,
            "brier_score": 0.009577575313613348,
            "brier_skill_vs_constant_observed_rate": 0.001826366931742207,
            "log_loss": 0.052969097167305385,
            "ece_20_equal_width": 0.001661173356555012,
        }
        for name, target in expected.items():
            with self.subTest(metric=name):
                self.assertAlmostEqual(target, test[name], places=12)
        self.assertEqual(
            [0.00810342198989936, 0.011581144153273729],
            test["observed_event_rate_wilson95"],
        )
        self.assertTrue(test["mean_prediction_inside_observed_wilson95"])
        self.assertEqual(123, test["precision_top_1_percent"]["selected_count"])
        self.assertEqual(2, test["precision_top_1_percent"]["positive_count"])
        self.assertEqual(615, test["precision_top_5_percent"]["selected_count"])
        self.assertEqual(18, test["precision_top_5_percent"]["positive_count"])

    def test_metadata_proves_train_only_fit_and_untouched_test(self) -> None:
        artifact = self.artifact
        design = artifact["training_design"]
        provenance = artifact["data_provenance"]["splits"]
        transformer = artifact["features"]["transformer"]
        calibrator = artifact["calibrator"]
        evaluation = artifact["evaluation"]
        risk_reference = artifact["relative_risk_reference"]

        self.assertEqual([1999, 2011], design["train_years"])
        self.assertEqual([2012, 2014], design["calibration_years"])
        self.assertEqual([2015, 2018], design["untouched_test_years"])
        self.assertFalse(design["test_used_for_fitting_or_selection"])
        self.assertEqual(ml_backend.implementation_metadata(), design["implementation"])
        self.assertEqual(pd_train.MODEL_L2_PENALTY, design["l2_penalty_fixed_before_test"])
        self.assertEqual(
            pd_train.CALIBRATION_L2_PENALTY,
            design["calibration_l2_penalty"],
        )

        self.assertEqual(55_927, transformer["training_rows"])
        self.assertEqual(provenance["train"]["rows"], transformer["training_rows"])
        self.assertEqual(10_473, calibrator["calibration_count"])
        self.assertEqual(provenance["calibration"]["rows"], calibrator["calibration_count"])
        self.assertEqual(
            provenance["calibration"]["event_rate"],
            calibrator["calibration_event_rate"],
        )
        self.assertEqual(12_282, provenance["test"]["rows"])
        self.assertEqual(119, provenance["test"]["events"])

        self.assertEqual("test", evaluation["primary_split"])
        self.assertTrue(evaluation["primary_split_untouched"])
        self.assertEqual(
            "relative_to_2012_2014_calibration_population",
            risk_reference["type"],
        )
        self.assertFalse(risk_reference["decision_threshold"])
        self.assertEqual(
            len(artifact["classifier"]["coefficients"]),
            len(artifact["classifier"]["coefficient_feature_order"]),
        )


if __name__ == "__main__":
    unittest.main()
