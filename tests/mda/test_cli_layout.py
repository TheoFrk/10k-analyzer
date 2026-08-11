"""Expected-value tests for canonical paths, migration, and CLI dispatch."""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import analyzer
from tenk_analyzer import cli, layout, paths
from tenk_analyzer.artifacts import chunks
from tenk_analyzer.demo import probability
from tenk_analyzer.mda import analysis, config, portable, reader
from tenk_analyzer.pd import download_data, score, train, training_file
from tenk_analyzer.sec import default_events


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


class CanonicalPathTests(unittest.TestCase):
    """Keep all default asset locations behind the shared path module."""

    def test_project_and_domain_roots_match_the_repository_layout(self) -> None:
        self.assertEqual(REPOSITORY_ROOT, paths.PROJECT_ROOT)
        self.assertEqual(paths.PROJECT_ROOT / "data", paths.DATA_ROOT)
        self.assertEqual(
            paths.DATA_ROOT / "raw" / "10k" / "zenodo-17121948",
            paths.RAW_10K_DIR,
        )
        self.assertEqual(
            paths.DATA_ROOT / "raw" / "pd" / "american-bankruptcy-v1",
            paths.RAW_PD_DIR,
        )
        self.assertEqual(
            paths.DATA_ROOT / "processed" / "sec" / "credit_events" / "2026-08-07",
            paths.SEC_EVENT_DIR,
        )
        self.assertEqual(
            paths.DATA_ROOT
            / "processed"
            / "sec"
            / "credit_event_documents"
            / "2026-08-07",
            paths.SEC_DOCUMENT_DIR,
        )
        self.assertEqual(paths.DATA_ROOT / "training" / "pd", paths.PD_TRAINING_DIR)
        self.assertEqual(paths.PROJECT_ROOT / "models" / "pd", paths.PD_MODELS_DIR)
        self.assertEqual(paths.PROJECT_ROOT / "examples", paths.EXAMPLES_ROOT)

    def test_production_defaults_use_only_the_canonical_roots(self) -> None:
        self.assertEqual(paths.PROJECT_ROOT, config.PROJECT_DIR)
        self.assertEqual(paths.RAW_10K_DIR, config.DEFAULT_RAW_10K_DIR)
        self.assertEqual(paths.AAER_REFERENCE_DIR, config.DEFAULT_AAER_DIR)
        self.assertEqual(paths.LM_REFERENCE_DIR, config.DEFAULT_LM_DIR)
        self.assertEqual(paths.PROCESSED_10K_DIR, config.DEFAULT_PROCESSED_10K_DIR)
        self.assertEqual(
            paths.RAW_PD_DIR / "american_bankruptcy_dataset.csv",
            download_data.DEFAULT_OUTPUT,
        )
        self.assertEqual(
            paths.PD_MODELS_DIR / "american_listed_bankruptcy_pd12m_v1.json",
            score.DEFAULT_MODEL,
        )
        self.assertEqual(
            paths.EXAMPLES_ROOT / "probability_demo" / "fixture_catalog.json",
            probability.DEFAULT_CATALOG,
        )

    def test_home_override_is_resolved_without_changing_global_state(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            requested = Path(directory) / "nested" / ".."
            with mock.patch.dict(os.environ, {"TENK_ANALYZER_HOME": str(requested)}):
                self.assertEqual(requested.resolve(), paths._project_root())
        self.assertEqual(REPOSITORY_ROOT, paths.PROJECT_ROOT)


class DispatcherTests(unittest.TestCase):
    """Pin the zero-install entry point and exact two-level routing contract."""

    def test_routes_are_complete_and_point_to_package_mains(self) -> None:
        routes = cli._routes()
        expected = {
            ("layout", "migrate-data"): layout.main,
            ("files", "split"): chunks.split_main,
            ("files", "verify"): chunks.verify_main,
            ("files", "join"): chunks.join_main,
            ("10k", "config"): config.main,
            ("10k", "inspect"): reader.main,
            ("10k", "analyze"): analysis.main,
            ("10k", "portable"): portable.main,
            ("sec", "events"): default_events.main,
            ("pd", "download"): download_data.main,
            ("pd", "training-file"): training_file.main,
            ("pd", "train"): train.main,
            ("pd", "score"): score.main,
            ("demo", "probability"): probability.main,
        }
        self.assertEqual(set(expected), set(routes))
        for key, command in expected.items():
            with self.subTest(command=" ".join(key)):
                self.assertIs(command, routes[key][0])
                self.assertTrue(routes[key][1])
        self.assertIs(cli.main, analyzer.main)

    def test_help_lists_both_zero_install_entry_points(self) -> None:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            status = cli.main([])
        self.assertEqual(0, status)
        output = stdout.getvalue()
        self.assertIn("python3 analyzer.py <bereich> <befehl>", output)
        self.assertIn("python3 -m tenk_analyzer <bereich> <befehl>", output)
        self.assertIn("layout migrate-data", output)
        self.assertIn("pd score", output)

    def test_dispatch_forwards_only_remaining_arguments_and_status(self) -> None:
        received: list[list[str] | None] = []

        def command(arguments: list[str] | None) -> int:
            received.append(arguments)
            return 17

        routes = {("pd", "score"): (command, "test route")}
        original = ["pd", "score", "request.json", "--human"]
        with mock.patch.object(cli, "_routes", return_value=routes):
            status = cli.main(original)
        self.assertEqual(17, status)
        self.assertEqual([["request.json", "--human"]], received)
        self.assertEqual(["pd", "score", "request.json", "--human"], original)

    def test_incomplete_and_unknown_commands_are_controlled_errors(self) -> None:
        for arguments, message in (
            (["pd"], "unvollständig"),
            (["pd", "missing"], "Unbekannter Befehl: pd missing"),
        ):
            with self.subTest(arguments=arguments):
                stderr = io.StringIO()
                with contextlib.redirect_stderr(stderr):
                    status = cli.main(arguments)
                self.assertEqual(2, status)
                self.assertIn(message, stderr.getvalue())


class LayoutMigrationTests(unittest.TestCase):
    """Require migrations to be explicit, exact, idempotent, and non-overwriting."""

    SOURCE = "data/aaer_mark5.csv"
    DESTINATION = "data/reference/aaer/aaer_mark5.csv"

    @staticmethod
    def item_for(items: list[layout.MigrationItem], source: str) -> layout.MigrationItem:
        return next(item for item in items if item.source == source)

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def write(self, relative: str, payload: bytes) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        return path

    def test_dry_run_reports_move_without_touching_bytes(self) -> None:
        source = self.write(self.SOURCE, b"authoritative-source\n")
        destination = self.root / self.DESTINATION

        item = self.item_for(layout.migrate(self.root), self.SOURCE)

        self.assertEqual("would_move", item.status)
        self.assertEqual(b"authoritative-source\n", source.read_bytes())
        self.assertFalse(destination.exists())

    def test_apply_cli_moves_exactly_once_and_reports_json(self) -> None:
        payload = b"\x00\xffpreserve-exact-bytes\r\n"
        source = self.write(self.SOURCE, payload)
        destination = self.root / self.DESTINATION
        stdout = io.StringIO()

        with contextlib.redirect_stdout(stdout):
            status = layout.main(["--root", str(self.root), "--apply"])

        self.assertEqual(0, status)
        self.assertFalse(source.exists())
        self.assertEqual(payload, destination.read_bytes())
        result = json.loads(stdout.getvalue())
        self.assertTrue(result["applied"])
        self.assertEqual(0, result["conflicts"])
        reported = next(item for item in result["items"] if item["source"] == self.SOURCE)
        self.assertEqual(self.DESTINATION, reported["destination"])
        self.assertEqual("moved", reported["status"])

    def test_conflict_is_reported_and_neither_file_is_changed(self) -> None:
        source = self.write(self.SOURCE, b"legacy")
        destination = self.write(self.DESTINATION, b"canonical")
        stdout = io.StringIO()

        with contextlib.redirect_stdout(stdout):
            status = layout.main(["--root", str(self.root), "--apply"])

        self.assertEqual(2, status)
        self.assertEqual(b"legacy", source.read_bytes())
        self.assertEqual(b"canonical", destination.read_bytes())
        result = json.loads(stdout.getvalue())
        self.assertEqual(1, result["conflicts"])
        reported = next(item for item in result["items"] if item["source"] == self.SOURCE)
        self.assertEqual("conflict", reported["status"])

    def test_one_conflict_blocks_every_other_planned_move(self) -> None:
        self.write(self.SOURCE, b"legacy")
        self.write(self.DESTINATION, b"canonical")
        other_source_name = "data/firm_years.json"
        other_source = self.write(other_source_name, b"large-source-placeholder")

        items = layout.migrate(self.root, apply=True)

        self.assertEqual(b"large-source-placeholder", other_source.read_bytes())
        other = self.item_for(items, other_source_name)
        self.assertEqual("would_move", other.status)
        self.assertFalse(
            (self.root / "data/raw/10k/zenodo-17121948/firm_years.json").exists()
        )

    def test_repeated_migration_is_already_migrated(self) -> None:
        self.write(self.SOURCE, b"once")
        first = self.item_for(layout.migrate(self.root, apply=True), self.SOURCE)
        second = self.item_for(layout.migrate(self.root, apply=True), self.SOURCE)

        self.assertEqual("moved", first.status)
        self.assertEqual("already_migrated", second.status)
        self.assertEqual(b"once", (self.root / self.DESTINATION).read_bytes())


if __name__ == "__main__":
    unittest.main(verbosity=2)
