"""Expected-value and hostile-input tests for checksummed file parts."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from tenk_analyzer.artifacts import chunks


class ChunkRoundTripTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.source = self.root / "archive.bin"
        self.payload = bytes(range(251)) * 19
        self.source.write_bytes(self.payload)
        self.parts = self.root / "parts"

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_split_manifest_verify_and_join_are_byte_exact(self) -> None:
        manifest_path = chunks.split_file(
            self.source,
            self.parts,
            chunk_size_bytes=1000,
        )
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(chunks.FORMAT, manifest["format"])
        self.assertEqual(len(self.payload), manifest["source_size_bytes"])
        self.assertEqual(hashlib.sha256(self.payload).hexdigest(), manifest["source_sha256"])
        self.assertEqual(
            [f"archive.bin.part{index:04d}" for index in range(1, 6)],
            [part["filename"] for part in manifest["parts"]],
        )
        report = chunks.verify_manifest(manifest_path)
        self.assertEqual("ok", report["status"])
        self.assertEqual(5, report["parts_verified"])

        reconstructed = self.root / "joined" / "archive.bin"
        joined = chunks.join_file(manifest_path, reconstructed)
        self.assertEqual(self.payload, reconstructed.read_bytes())
        self.assertEqual(manifest["source_sha256"], joined["source_sha256"])

    def test_empty_file_round_trip_has_no_parts(self) -> None:
        self.source.write_bytes(b"")
        manifest_path = chunks.split_file(self.source, self.parts, chunk_size_bytes=3)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual([], manifest["parts"])
        self.assertEqual(hashlib.sha256(b"").hexdigest(), manifest["source_sha256"])
        self.assertEqual(0, chunks.verify_manifest(manifest_path)["parts_verified"])
        output = self.root / "empty.out"
        chunks.join_file(manifest_path, output)
        self.assertEqual(b"", output.read_bytes())

    def test_existing_targets_require_force_and_protected_files_cannot_be_joined_over(self) -> None:
        manifest_path = chunks.split_file(self.source, self.parts, chunk_size_bytes=1000)
        with self.assertRaisesRegex(chunks.ChunkError, "--force"):
            chunks.split_file(self.source, self.parts, chunk_size_bytes=1000)
        chunks.split_file(self.source, self.parts, chunk_size_bytes=1000, force=True)

        output = self.root / "existing.bin"
        output.write_bytes(b"preserve")
        with self.assertRaisesRegex(chunks.ChunkError, "--force"):
            chunks.join_file(manifest_path, output)
        self.assertEqual(b"preserve", output.read_bytes())
        chunks.join_file(manifest_path, output, force=True)
        self.assertEqual(self.payload, output.read_bytes())
        with self.assertRaisesRegex(chunks.ChunkError, "weder Manifest noch Teil"):
            chunks.join_file(manifest_path, self.parts / "archive.bin.part0001", force=True)

    def test_github_windows_safe_names_and_release_part_size_are_enforced(self) -> None:
        unsafe = self.root / "große datei.bin"
        unsafe.write_bytes(b"payload")
        with self.assertRaisesRegex(chunks.ChunkError, "ASCII-Dateiname"):
            chunks.split_file(unsafe, self.parts, chunk_size_bytes=4)
        with self.assertRaisesRegex(chunks.ChunkError, "zwischen"):
            chunks.split_file(
                self.source,
                self.parts,
                chunk_size_bytes=chunks.MAX_CHUNK_SIZE_BYTES + 1,
            )


class ChunkFailureTests(unittest.TestCase):
    def test_corruption_is_rejected_and_join_never_publishes_partial_output(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "large.dat"
            source.write_bytes(b"abcdefghij")
            manifest = chunks.split_file(source, root / "parts", chunk_size_bytes=4)
            corrupt = manifest.parent / "large.dat.part0002"
            corrupt.write_bytes(b"WXYZ")
            with self.assertRaisesRegex(chunks.ChunkError, "Prüfsumme"):
                chunks.verify_manifest(manifest)
            output = root / "joined.dat"
            with self.assertRaisesRegex(chunks.ChunkError, "Prüfsumme"):
                chunks.join_file(manifest, output)
            self.assertFalse(output.exists())

    def test_manifest_path_traversal_and_duplicate_schema_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bad = root / "bad.parts.json"
            value = {
                "schema_version": 1,
                "format": chunks.FORMAT,
                "source_file": "../secret",
                "source_size_bytes": 0,
                "source_sha256": hashlib.sha256(b"").hexdigest(),
                "chunk_size_bytes": 4,
                "parts": [],
            }
            bad.write_text(json.dumps(value), encoding="utf-8")
            with self.assertRaisesRegex(chunks.ChunkError, "keinen Pfad"):
                chunks.verify_manifest(bad)

            bad.write_text('{"schema_version":1,"schema_version":1}', encoding="utf-8")
            with self.assertRaises(chunks.ChunkError):
                chunks.verify_manifest(bad)

    def test_cli_reports_machine_readable_success_and_controlled_failure(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "small.bin"
            source.write_bytes(b"abc")
            stdout = io.StringIO()
            stderr = io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = chunks.split_main([str(source), str(root / "parts"), "--chunk-size-mib", "1"])
            self.assertEqual(0, code)
            self.assertEqual("", stderr.getvalue())
            self.assertEqual("ok", json.loads(stdout.getvalue())["status"])

            stdout = io.StringIO()
            stderr = io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = chunks.verify_main([str(root / "missing.json")])
            self.assertEqual(2, code)
            self.assertEqual("", stdout.getvalue())
            self.assertIn("Prüfung fehlgeschlagen", stderr.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
