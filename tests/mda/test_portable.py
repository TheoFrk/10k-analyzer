"""Compatibility and small end-to-end tests for the split portable converter."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tenk_analyzer.mda import portable
from tenk_analyzer.mda import portable_cli
from tenk_analyzer.mda import portable_conversion
from tenk_analyzer.mda import portable_core
from tenk_analyzer.mda import portable_manifest
from tenk_analyzer.mda import portable_verification


LEGACY_PUBLIC_NAMES = {
    "CHECKPOINT_HASH_FIELD",
    "CHECKPOINT_NAME",
    "ConversionError",
    "LOCK_NAME",
    "LOGGER",
    "MANIFEST_HASH_NAME",
    "MANIFEST_NAME",
    "RawObject",
    "SERIALIZER_RULE",
    "SHARD_DIR_NAME",
    "SOURCE_KEYS",
    "ShardWriter",
    "SourceSpec",
    "ZENODO_OBJECT_COUNTS",
    "acquire_lock",
    "add_conversion_arguments",
    "atomic_write_bytes",
    "atomic_write_json",
    "build_manifest",
    "build_parser",
    "build_source_spec",
    "build_source_specs",
    "canonical_json_bytes",
    "checkpoint_integrity_hash",
    "clean_bootstrap_artifacts",
    "commit_shard",
    "compression_level",
    "conversion_fingerprint",
    "conversion_options",
    "convert_all_sources",
    "convert_source",
    "default_output_dir",
    "expected_manifest_hash",
    "expected_source_values",
    "expected_zenodo_identity",
    "file_sha256",
    "finalize_bundle",
    "find_extra_shards",
    "finish_source_state",
    "interpret_transport_line",
    "is_harmless_bootstrap",
    "is_hex_digest",
    "is_integer_at_least",
    "iter_transport_objects",
    "load_json_file",
    "load_or_create_checkpoint",
    "main",
    "manifest_provenance",
    "manifest_source",
    "manifest_totals",
    "new_checkpoint",
    "new_shard_writer",
    "new_source_state",
    "normalize_physical_content",
    "normalize_sources",
    "parse_transport_object",
    "positive_int",
    "prepare_output_directory",
    "prepare_shard_directory",
    "prepare_shard_target",
    "reconcile_checkpoint_state",
    "reject_json_constant",
    "release_lock",
    "remove_completed_checkpoint",
    "remove_stale_file",
    "resumed_source_objects",
    "run_conversion",
    "run_verification",
    "safe_bundle_path",
    "scan_gzip_shard",
    "source_public_identity",
    "source_resume_identity",
    "sum_shard_fields",
    "update_state_with_shard",
    "validate_checkpoint_shards",
    "validate_conversion_arguments",
    "validate_distinct_sources",
    "validate_source_unchanged",
    "verify_bundle",
    "verify_checkpoint_header",
    "verify_checkpoint_metadata",
    "verify_checkpoint_progress",
    "verify_checkpoint_source_slices",
    "verify_checkpoint_state_schema",
    "verify_completed_source_tail",
    "verify_integer_fields",
    "verify_manifest_entries",
    "verify_manifest_hash",
    "verify_manifest_header",
    "verify_manifest_parameters",
    "verify_manifest_provenance",
    "verify_manifest_totals",
    "verify_one_shard",
    "verify_shard_entry",
    "verify_shard_sequence",
    "verify_source_entry",
    "verify_source_scope",
    "verify_source_shard_slice",
    "write_checkpoint",
}


class PortableFacadeTests(unittest.TestCase):
    """Keep the old import surface while implementations live in sibling modules."""

    def test_facade_reexports_every_established_public_name(self) -> None:
        missing = sorted(LEGACY_PUBLIC_NAMES - set(vars(portable)))
        self.assertEqual([], missing)
        self.assertIs(portable.main, portable_cli.main)
        self.assertIs(portable.ShardWriter, portable_conversion.ShardWriter)
        self.assertIs(portable.SourceSpec, portable_core.SourceSpec)
        self.assertIs(portable.build_manifest, portable_manifest.build_manifest)
        self.assertIs(portable.verify_bundle, portable_verification.verify_bundle)
        for public_class in (
            portable.ConversionError,
            portable.RawObject,
            portable.ShardWriter,
            portable.SourceSpec,
        ):
            self.assertEqual("tenk_analyzer.mda.portable", public_class.__module__)

    def test_each_implementation_module_stays_below_size_boundary(self) -> None:
        modules = (
            portable_cli,
            portable_conversion,
            portable_core,
            portable_manifest,
            portable_verification,
        )
        for module in modules:
            with self.subTest(module=module.__name__):
                path = Path(module.__file__)
                self.assertLessEqual(len(path.read_text(encoding="utf-8").splitlines()), 800)

    def test_facade_cli_converts_and_verifies_deterministic_sample(self) -> None:
        source_bytes = b'[\n{"id":1,"text":"alpha"},\n{"id":2,"text":"beta"}\n]\n'
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "firm_years.json"
            source.write_bytes(source_bytes)
            manifests = []
            shard_payloads = []
            for name in ("first", "second"):
                bundle = root / name
                arguments = [
                    "convert",
                    "--json-only",
                    "--firm-years",
                    str(source),
                    "--output-dir",
                    str(bundle),
                    "--max-records",
                    "1",
                    "--limit",
                    "2",
                    "--skip-source-md5",
                    "--allow-custom-sources",
                    "--verify-after",
                ]
                with self.assertLogs(portable.LOGGER, level="INFO"):
                    self.assertEqual(0, portable.main(arguments))
                manifest_path = bundle / portable.MANIFEST_NAME
                with self.assertLogs(portable.LOGGER, level="INFO"):
                    self.assertEqual(
                        0,
                        portable.main(
                            ["verify", str(manifest_path), "--allow-sample"]
                        ),
                    )
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                self.assertEqual("sample", manifest["status"])
                self.assertEqual(2, manifest["totals"]["records"])
                self.assertEqual(2, manifest["totals"]["shards"])
                self.assertFalse((bundle / portable.CHECKPOINT_NAME).exists())
                manifests.append(manifest_path.read_bytes())
                shard_payloads.append(
                    [path.read_bytes() for path in sorted((bundle / "shards").iterdir())]
                )
            self.assertEqual(manifests[0], manifests[1])
            self.assertEqual(shard_payloads[0], shard_payloads[1])


if __name__ == "__main__":
    unittest.main()
