"""Compatibility facade for portable deterministic 10-K bundle operations.

The implementation is split by responsibility across sibling modules.  Imports from
``tenk_analyzer.mda.portable`` remain supported for the established CLI and public
helpers.
"""

# Keep the legacy module-level imports available to callers that introspected them.
import argparse
import gzip
import hashlib
import json
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Iterator, Optional

from . import config
from . import reader as data_reader
from .portable_cli import (
    add_conversion_arguments,
    build_parser,
    compression_level,
    default_output_dir,
    main,
    normalize_sources,
    positive_int,
    run_conversion,
    run_verification,
    validate_conversion_arguments,
)
from .portable_conversion import (
    ShardWriter,
    acquire_lock,
    clean_bootstrap_artifacts,
    commit_shard,
    convert_all_sources,
    convert_source,
    finish_source_state,
    interpret_transport_line,
    is_harmless_bootstrap,
    iter_transport_objects,
    load_or_create_checkpoint,
    new_shard_writer,
    normalize_physical_content,
    parse_transport_object,
    prepare_output_directory,
    prepare_shard_directory,
    prepare_shard_target,
    release_lock,
    remove_stale_file,
    resumed_source_objects,
    update_state_with_shard,
    validate_checkpoint_shards,
)
from .portable_core import (
    CHECKPOINT_HASH_FIELD,
    CHECKPOINT_NAME,
    LOCK_NAME,
    MANIFEST_HASH_NAME,
    MANIFEST_NAME,
    SERIALIZER_RULE,
    SHARD_DIR_NAME,
    SOURCE_KEYS,
    ZENODO_OBJECT_COUNTS,
    ConversionError,
    RawObject,
    SourceSpec,
    atomic_write_bytes,
    atomic_write_json,
    build_source_spec,
    build_source_specs,
    canonical_json_bytes,
    checkpoint_integrity_hash,
    conversion_fingerprint,
    conversion_options,
    expected_source_values,
    file_sha256,
    load_json_file,
    new_checkpoint,
    new_source_state,
    reject_json_constant,
    safe_bundle_path,
    source_public_identity,
    source_resume_identity,
    validate_distinct_sources,
    validate_source_unchanged,
    write_checkpoint,
)
from .portable_manifest import (
    build_manifest,
    expected_zenodo_identity,
    finalize_bundle,
    is_hex_digest,
    is_integer_at_least,
    manifest_provenance,
    manifest_source,
    manifest_totals,
    remove_completed_checkpoint,
    sum_shard_fields,
    verify_integer_fields,
    verify_manifest_entries,
    verify_manifest_header,
    verify_manifest_parameters,
    verify_manifest_provenance,
    verify_shard_entry,
    verify_shard_sequence,
    verify_source_entry,
    verify_source_scope,
)
from .portable_verification import (
    expected_manifest_hash,
    find_extra_shards,
    reconcile_checkpoint_state,
    scan_gzip_shard,
    verify_bundle,
    verify_checkpoint_header,
    verify_checkpoint_metadata,
    verify_checkpoint_progress,
    verify_checkpoint_source_slices,
    verify_checkpoint_state_schema,
    verify_completed_source_tail,
    verify_manifest_hash,
    verify_manifest_totals,
    verify_one_shard,
    verify_source_shard_slice,
)


# Preserve the historical import/pickle identity of the four public classes even
# though their implementations now live in focused sibling modules.
for _legacy_class in (ConversionError, RawObject, ShardWriter, SourceSpec):
    _legacy_class.__module__ = __name__
del _legacy_class

LOGGER = logging.getLogger(__name__)


if __name__ == "__main__":
    raise SystemExit(main())
