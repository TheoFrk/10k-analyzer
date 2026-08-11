"""Offline expected-value tests for :mod:`download_pd_data`."""

from __future__ import annotations

import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock
from urllib.error import URLError

from tenk_analyzer.pd import download_data as downloader


def digest(payload: bytes) -> str:
    """Return a small fixture's SHA-256 digest."""
    return hashlib.sha256(payload).hexdigest()


class PinnedFixtureCase(unittest.TestCase):
    """Patch only integrity constants while keeping production code paths intact."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.payload = (
            b"company_name,status_label,year,X1\r\n"
            b"C_1,alive,1999.0,511.267\r\n"
        )
        self.source = self.root / "source.csv"
        self.source.write_bytes(self.payload)
        self.patches = (
            mock.patch.object(downloader, "SOURCE_URL", self.source.as_uri()),
            mock.patch.object(downloader, "EXPECTED_BYTES", len(self.payload)),
            mock.patch.object(downloader, "EXPECTED_SHA256", digest(self.payload)),
        )
        for patcher in self.patches:
            patcher.start()

    def tearDown(self) -> None:
        for patcher in reversed(self.patches):
            patcher.stop()
        self.temporary.cleanup()

    def part_files(self, directory: Path) -> list[Path]:
        """Return temporary artifacts left in a destination directory."""
        if not directory.exists():
            return []
        return sorted(directory.glob(".*.part"))


class PinConstantTests(unittest.TestCase):
    """Make accidental movement back to the damaged authors' main file visible."""

    def test_production_source_and_integrity_values_are_exact(self) -> None:
        self.assertEqual(
            "https://raw.githubusercontent.com/sowide/bankruptcy_dataset/"
            "6317c5a9a9acfb9bbd34efb111ca6fb9711c1e96/"
            "american_bankruptcy_dataset.csv",
            downloader.SOURCE_URL,
        )
        self.assertEqual(13_196_887, downloader.EXPECTED_BYTES)
        self.assertEqual(
            "1aff805af8d2f4368ffcd876814a4589e09905a9cbac289a7b780ed0f7a2478a",
            downloader.EXPECTED_SHA256,
        )
        self.assertNotIn("/main/", downloader.SOURCE_URL)


class SuccessfulDownloadTests(PinnedFixtureCase):
    """Exercise file:// downloads, idempotence, and explicit replacement."""

    def test_file_url_download_is_verified_and_parent_is_created(self) -> None:
        output = self.root / "nested" / "data" / "bankruptcy.csv"
        result = downloader.ensure_dataset(output)
        self.assertTrue(result.downloaded)
        self.assertEqual(output, result.path)
        self.assertEqual(self.payload, output.read_bytes())
        self.assertEqual(len(self.payload), result.byte_count)
        self.assertEqual(digest(self.payload), result.sha256)
        self.assertEqual([], self.part_files(output.parent))

    def test_correct_existing_file_is_idempotent_without_network(self) -> None:
        output = self.root / "existing.csv"
        output.write_bytes(self.payload)
        with mock.patch.object(
            downloader, "urlopen", side_effect=AssertionError("network must not be used")
        ):
            first = downloader.ensure_dataset(output)
            second = downloader.ensure_dataset(output, force=True)
        self.assertFalse(first.downloaded)
        self.assertFalse(second.downloaded)
        self.assertEqual(self.payload, output.read_bytes())

    def test_incorrect_existing_file_is_preserved_without_force(self) -> None:
        output = self.root / "existing.csv"
        original = b"user-owned unexpected bytes"
        output.write_bytes(original)
        with mock.patch.object(
            downloader, "urlopen", side_effect=AssertionError("network must not be used")
        ):
            with self.assertRaisesRegex(downloader.PDDataDownloadError, "--force"):
                downloader.ensure_dataset(output)
        self.assertEqual(original, output.read_bytes())
        self.assertEqual([], self.part_files(output.parent))

    def test_force_replaces_incorrect_file_only_after_verification(self) -> None:
        output = self.root / "existing.csv"
        output.write_bytes(b"damaged-current-main-export")
        result = downloader.ensure_dataset(output, force=True)
        self.assertTrue(result.downloaded)
        self.assertEqual(self.payload, output.read_bytes())
        self.assertEqual([], self.part_files(output.parent))

    def test_output_directory_is_rejected_even_with_force(self) -> None:
        output = self.root / "directory-target"
        output.mkdir()
        for force in (False, True):
            with self.subTest(force=force), self.assertRaisesRegex(
                downloader.PDDataDownloadError, "Verzeichnis"
            ):
                downloader.ensure_dataset(output, force=force)
        self.assertTrue(output.is_dir())


class FailureCleanupTests(PinnedFixtureCase):
    """Prove failed transfers never replace targets or retain partial files."""

    def test_wrong_hash_leaves_new_destination_absent_and_cleans_part(self) -> None:
        output = self.root / "out" / "dataset.csv"
        with mock.patch.object(downloader, "EXPECTED_SHA256", "0" * 64):
            with self.assertRaisesRegex(downloader.PDDataDownloadError, "SHA-256"):
                downloader.ensure_dataset(output)
        self.assertFalse(output.exists())
        self.assertEqual([], self.part_files(output.parent))

    def test_wrong_hash_with_force_preserves_old_target(self) -> None:
        output = self.root / "dataset.csv"
        original = b"important existing file"
        output.write_bytes(original)
        with mock.patch.object(downloader, "EXPECTED_SHA256", "f" * 64):
            with self.assertRaisesRegex(downloader.PDDataDownloadError, "SHA-256"):
                downloader.ensure_dataset(output, force=True)
        self.assertEqual(original, output.read_bytes())
        self.assertEqual([], self.part_files(output.parent))

    def test_short_response_fails_byte_check_and_cleans_part(self) -> None:
        output = self.root / "dataset.csv"
        with mock.patch.object(downloader, "EXPECTED_BYTES", len(self.payload) + 1):
            with self.assertRaisesRegex(downloader.PDDataDownloadError, "statt"):
                downloader.ensure_dataset(output)
        self.assertFalse(output.exists())
        self.assertEqual([], self.part_files(output.parent))

    def test_oversized_response_is_bounded_and_cleans_part(self) -> None:
        class Response:
            status = 200
            headers: dict[str, str] = {}

            def __init__(self, payload: bytes) -> None:
                self.payload = io.BytesIO(payload)

            def __enter__(self) -> "Response":
                return self

            def __exit__(self, *unused: object) -> None:
                return None

            def read(self, size: int) -> bytes:
                return self.payload.read(size)

        output = self.root / "dataset.csv"
        oversized = self.payload + b"X"
        with mock.patch.object(downloader, "urlopen", return_value=Response(oversized)):
            with self.assertRaisesRegex(downloader.PDDataDownloadError, "größer"):
                downloader.ensure_dataset(output)
        self.assertFalse(output.exists())
        self.assertEqual([], self.part_files(output.parent))

    def test_transport_failure_cleans_part_and_preserves_old_target(self) -> None:
        output = self.root / "dataset.csv"
        original = b"old target"
        output.write_bytes(original)
        with mock.patch.object(downloader, "urlopen", side_effect=URLError("offline")):
            with self.assertRaisesRegex(downloader.PDDataDownloadError, "Download fehlgeschlagen"):
                downloader.ensure_dataset(output, force=True)
        self.assertEqual(original, output.read_bytes())
        self.assertEqual([], self.part_files(output.parent))

    def test_malformed_content_length_is_rejected_and_cleaned(self) -> None:
        class Response:
            status = 200
            headers = {"Content-Length": "not-an-integer"}

            def __enter__(self) -> "Response":
                return self

            def __exit__(self, *unused: object) -> None:
                return None

            def read(self, unused_size: int) -> bytes:
                return b""

        output = self.root / "dataset.csv"
        with mock.patch.object(downloader, "urlopen", return_value=Response()):
            with self.assertRaisesRegex(downloader.PDDataDownloadError, "Content-Length"):
                downloader.ensure_dataset(output)
        self.assertFalse(output.exists())
        self.assertEqual([], self.part_files(output.parent))

    def test_nonfinite_or_nonpositive_timeout_is_rejected_before_network(self) -> None:
        output = self.root / "dataset.csv"
        for value in (0, -1, float("nan"), float("inf"), "not-a-number"):
            with self.subTest(timeout=value), mock.patch.object(
                downloader, "urlopen", side_effect=AssertionError("network must not be used")
            ):
                with self.assertRaisesRegex(downloader.PDDataDownloadError, "Timeout"):
                    downloader.ensure_dataset(output, timeout=value)  # type: ignore[arg-type]
        self.assertFalse(output.exists())


class CommandLineTests(PinnedFixtureCase):
    """Pin safe CLI defaults, JSON output, and controlled failure codes."""

    def test_output_option_downloads_and_reports_verification_json(self) -> None:
        output = self.root / "cli" / "dataset.csv"
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            return_code = downloader.main(["--output", str(output)])
        self.assertEqual(0, return_code)
        report = json.loads(stdout.getvalue())
        self.assertEqual(str(output), report["path"])
        self.assertTrue(report["downloaded"])
        self.assertTrue(report["verified"])
        self.assertEqual(digest(self.payload), report["sha256"])

    def test_cli_requires_force_for_an_existing_unexpected_file(self) -> None:
        output = self.root / "cli.csv"
        original = b"do not overwrite"
        output.write_bytes(original)
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            return_code = downloader.main(["--output", str(output)])
        self.assertEqual(2, return_code)
        self.assertIn("--force", stderr.getvalue())
        self.assertEqual(original, output.read_bytes())

    def test_force_flag_replaces_only_after_a_valid_download(self) -> None:
        output = self.root / "cli.csv"
        output.write_bytes(b"wrong")
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            return_code = downloader.main(["--output", str(output), "--force"])
        self.assertEqual(0, return_code)
        self.assertEqual(self.payload, output.read_bytes())
        self.assertTrue(json.loads(stdout.getvalue())["downloaded"])


if __name__ == "__main__":
    unittest.main()
