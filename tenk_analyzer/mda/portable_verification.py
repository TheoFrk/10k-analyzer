"""Checkpoint reconciliation and full read-only portable-bundle verification."""

import gzip
import hashlib
import json
from pathlib import Path, PurePosixPath

from . import config
from .portable_conversion import iter_transport_objects, resumed_source_objects
from .portable_core import (
    CHECKPOINT_HASH_FIELD,
    MANIFEST_HASH_NAME,
    MANIFEST_NAME,
    SHARD_DIR_NAME,
    ConversionError,
    SourceSpec,
    checkpoint_integrity_hash,
    file_sha256,
    load_json_file,
    new_source_state,
    reject_json_constant,
    safe_bundle_path,
    source_resume_identity,
)
from .portable_manifest import (
    is_hex_digest,
    is_integer_at_least,
    sum_shard_fields,
    verify_integer_fields,
    verify_manifest_entries,
    verify_manifest_header,
    verify_manifest_provenance,
    verify_shard_entry,
    verify_shard_sequence,
    verify_source_scope,
)


def expected_manifest_hash(root: Path) -> str:
    """Read and validate the detached manifest SHA-256 line."""
    path = root / MANIFEST_HASH_NAME
    if path.is_symlink():
        raise ConversionError(f"Manifest-Hash darf kein symbolischer Link sein: {path}")
    try:
        text = path.read_text(encoding="ascii", errors="strict").strip()
    except (OSError, UnicodeError) as exc:
        raise ConversionError(f"Manifest-Hash fehlt oder ist unlesbar: {path}") from exc
    parts = text.split()
    if len(parts) != 2 or parts[1] != MANIFEST_NAME:
        raise ConversionError(f"Ungültiges Format in {path}")
    if not is_hex_digest(parts[0], 64):
        raise ConversionError(f"Ungültiges Format in {path}")
    return parts[0].lower()


def scan_gzip_shard(path: Path) -> dict:
    """Fully decompress and validate one JSONL shard with bounded memory."""
    digest = hashlib.sha256()
    records = 0
    byte_count = 0
    try:
        with gzip.open(path, "rb") as handle:
            line = handle.readline()
            while line:
                if not line.endswith(b"\n"):
                    raise ConversionError(f"JSONL-Zeile ohne LF in {path}")
                payload = json.loads(line, parse_constant=reject_json_constant)
                if not isinstance(payload, dict):
                    raise ConversionError(f"JSONL-Zeile ist kein Objekt in {path}")
                digest.update(line)
                byte_count += len(line)
                records += 1
                line = handle.readline()
    except (
        OSError,
        EOFError,
        UnicodeError,
        json.JSONDecodeError,
        ValueError,
        RecursionError,
    ) as exc:
        raise ConversionError(f"Shard ist nicht vollständig lesbar: {path}: {exc}") from exc
    return {"records": records, "bytes": byte_count, "sha256": digest.hexdigest()}


def verify_checkpoint_state_schema(
    state: object, index: int, source_id: str
) -> list[str]:
    """Validate one resume state before its counters are reconciled."""
    label = f"source_states[{index}]"
    if not isinstance(state, dict):
        return [f"{label} ist kein JSON-Objekt"]
    minima = {
        "next_offset": 0,
        "next_line_number": 0,
        "next_shard_index": 1,
        "records": 0,
        "uncompressed_bytes": 0,
        "compressed_bytes": 0,
        "shards": 0,
    }
    issues = verify_integer_fields(state, minima, label)
    if state.get("id") != source_id:
        issues.append(f"Falsche Quell-ID in {label}")
    if not isinstance(state.get("complete"), bool):
        issues.append(f"Ungültiges Boolfeld {label}.complete")
    return issues


def reconcile_checkpoint_state(state: dict, shards: list[dict]) -> list[str]:
    """Reconcile one checkpoint state with its committed shard metadata."""
    issues = []
    observed = sum_shard_fields(shards)
    for field, value in observed.items():
        if state[field] != value:
            issues.append(f"Checkpoint-Quellsumme stimmt nicht: {state['id']}.{field}")
    if state["next_shard_index"] != len(shards) + 1:
        issues.append(f"Falscher nächster Shardindex: {state['id']}")
    expected_offset = shards[-1]["input_end_offset"] if shards else 0
    expected_line = shards[-1]["input_end_line"] if shards else 0
    if state["next_offset"] != expected_offset:
        issues.append(f"Falscher Resume-Offset: {state['id']}")
    if state["next_line_number"] != expected_line:
        issues.append(f"Falsche Resume-Zeilennummer: {state['id']}")
    return issues


def verify_checkpoint_progress(
    states: list[dict], specs: tuple[SourceSpec, ...], position: int, options: dict
) -> list[str]:
    """Check completed, active, and future checkpoint states for coherence."""
    issues = []
    limit = options["limit_per_source"]
    for index, (state, spec) in enumerate(zip(states, specs)):
        if limit is not None and state["records"] > limit:
            issues.append(f"Checkpoint überschreitet das Sample-Limit: {state['id']}")
        if limit is not None and state["complete"] and state["records"] >= limit:
            issues.append(f"Vollständige Quelle erreicht das Sample-Limit: {state['id']}")
        if index > position and state != new_source_state(spec):
            issues.append(f"Zukünftige Quelle ist bereits verändert: {state['id']}")
        if index < position and not state["complete"]:
            if limit is None or state["records"] != limit:
                issues.append(f"Verarbeitete Quelle ist unvollständig: {state['id']}")
    return issues


def verify_source_shard_slice(spec: SourceSpec, shard: dict) -> list[str]:
    """Bind one committed shard hash and endpoint back to source bytes."""
    digest = hashlib.sha256()
    byte_count = 0
    iterator = iter_transport_objects(
        spec, shard["input_start_offset"], shard["input_start_line"] - 1
    )
    last_item = None
    try:
        for _ in range(shard["records"]):
            last_item = next(iterator)
            output_line = last_item.payload + b"\n"
            digest.update(output_line)
            byte_count += len(output_line)
    except (StopIteration, ConversionError) as exc:
        return [f"Quellbereich ist nicht reproduzierbar: {spec.source_id}: {exc}"]
    finally:
        iterator.close()
    issues = []
    if digest.hexdigest() != shard["uncompressed_sha256"]:
        issues.append(f"Quellbereich-Hash stimmt nicht: {spec.source_id}")
    if byte_count != shard["uncompressed_bytes"]:
        issues.append(f"Quellbereich-Größe stimmt nicht: {spec.source_id}")
    if last_item is None or last_item.end_offset != shard["input_end_offset"]:
        issues.append(f"Quellbereich-Endoffset stimmt nicht: {spec.source_id}")
    if last_item is None or last_item.line_number != shard["input_end_line"]:
        issues.append(f"Quellbereich-Endzeile stimmt nicht: {spec.source_id}")
    return issues


def verify_completed_source_tail(spec: SourceSpec, state: dict) -> list[str]:
    """Ensure a source marked complete has no object after its resume state."""
    if not state["complete"]:
        return []
    iterator = resumed_source_objects(spec, state)
    try:
        next(iterator)
    except StopIteration:
        return []
    except ConversionError as exc:
        return [f"Quellende ist nicht reproduzierbar: {spec.source_id}: {exc}"]
    finally:
        iterator.close()
    return [f"Quelle ist trotz Complete-Flag nicht vollständig: {spec.source_id}"]


def verify_checkpoint_source_slices(
    checkpoint: dict, specs: tuple[SourceSpec, ...]
) -> list[str]:
    """Validate each source's last shard and asserted source completion."""
    issues = []
    for spec, state in zip(specs, checkpoint["source_states"]):
        shards = [
            shard
            for shard in checkpoint["shards"]
            if shard["source"] == spec.source_id
        ]
        if shards:
            issues.extend(verify_source_shard_slice(spec, shards[-1]))
        issues.extend(verify_completed_source_tail(spec, state))
    return issues


def verify_checkpoint_header(
    checkpoint: dict, specs: tuple[SourceSpec, ...], options: dict
) -> list[str]:
    """Validate checkpoint containers and immutable run choices."""
    issues = []
    stored_hash = checkpoint.get(CHECKPOINT_HASH_FIELD)
    if not is_hex_digest(stored_hash, 64):
        issues.append("Checkpoint-Integritätswert fehlt")
    elif stored_hash != checkpoint_integrity_hash(checkpoint):
        issues.append("Checkpoint-Integritätswert stimmt nicht")
    if checkpoint.get("format") != config.PORTABLE_FORMAT_NAME:
        issues.append("Falsches Checkpoint-Format")
    if checkpoint.get("format_version") != config.PORTABLE_FORMAT_VERSION:
        issues.append("Falsche Checkpoint-Formatversion")
    if checkpoint.get("converter_version") != config.CONVERTER_VERSION:
        issues.append("Falsche Checkpoint-Konverterversion")
    if checkpoint.get("options") != options:
        issues.append("Checkpoint-Optionen stimmen nicht")
    identities = [source_resume_identity(spec) for spec in specs]
    if checkpoint.get("source_identities") != identities:
        issues.append("Checkpoint-Quellidentitäten stimmen nicht")
    states = checkpoint.get("source_states")
    shards = checkpoint.get("shards")
    position = checkpoint.get("source_position")
    if not isinstance(states, list) or len(states) != len(specs):
        issues.append("Checkpoint-Quellzustände fehlen")
    if not isinstance(shards, list):
        issues.append("Checkpoint-Shardliste fehlt")
    if not is_integer_at_least(position, 0) or position > len(specs):
        issues.append("Ungültige Checkpoint-Quellposition")
    return issues


def verify_checkpoint_metadata(
    checkpoint: dict, specs: tuple[SourceSpec, ...], options: dict
) -> list[str]:
    """Validate mutable resume metadata against immutable run choices."""
    issues = verify_checkpoint_header(checkpoint, specs, options)
    if issues:
        return issues
    states = checkpoint["source_states"]
    shards = checkpoint["shards"]
    position = checkpoint["source_position"]
    for index, (state, spec) in enumerate(zip(states, specs)):
        issues.extend(verify_checkpoint_state_schema(state, index, spec.source_id))
    for index, shard in enumerate(shards):
        issues.extend(verify_shard_entry(shard, index))
    if issues:
        return issues
    fake_manifest = {
        "sources": [{"id": spec.source_id} for spec in specs],
        "shards": shards,
    }
    issues.extend(verify_shard_sequence(fake_manifest))
    for state in states:
        selected = [shard for shard in shards if shard["source"] == state["id"]]
        issues.extend(reconcile_checkpoint_state(state, selected))
    issues.extend(verify_checkpoint_progress(states, specs, position, options))
    return issues


def verify_manifest_totals(manifest: dict) -> list[str]:
    """Reconcile shard sums with every source and top-level total."""
    issues = []
    observed = sum_shard_fields(manifest["shards"])
    for field, value in observed.items():
        if manifest["totals"][field] != value:
            issues.append(f"Manifest-Gesamtsumme stimmt nicht: {field}")
    for source in manifest["sources"]:
        selected = [
            shard for shard in manifest["shards"] if shard["source"] == source["id"]
        ]
        source_observed = sum_shard_fields(selected)
        for field, value in source_observed.items():
            if source[field] != value:
                issues.append(f"Quellsumme stimmt nicht: {source['id']}.{field}")
    return issues


def verify_one_shard(root: Path, shard: dict) -> list[str]:
    """Compare one shard against every manifest integrity field."""
    logical_path = root / Path(*PurePosixPath(shard["path"]).parts)
    if logical_path.is_symlink():
        return [f"Shard darf kein symbolischer Link sein: {logical_path}"]
    try:
        path = safe_bundle_path(root, shard["path"])
        if not path.is_file():
            return [f"Shard fehlt: {path}"]
        issues = []
        if path.stat().st_size != shard["compressed_bytes"]:
            issues.append(f"Komprimierte Größe stimmt nicht: {path}")
        if file_sha256(path) != shard["compressed_sha256"]:
            issues.append(f"Komprimierter SHA-256 stimmt nicht: {path}")
        observed = scan_gzip_shard(path)
        comparisons = {
            "records": "records",
            "bytes": "uncompressed_bytes",
            "sha256": "uncompressed_sha256",
        }
        for observed_field, manifest_field in comparisons.items():
            if observed[observed_field] != shard[manifest_field]:
                issues.append(f"Shardinhalt stimmt nicht ({manifest_field}): {path}")
        return issues
    except (OSError, ConversionError) as exc:
        return [f"Ungültiger Shard {shard['path']}: {exc}"]


def find_extra_shards(root: Path, manifest: dict) -> list[str]:
    """Find final or partial shard files not authorized by the manifest."""
    shard_dir = root / SHARD_DIR_NAME
    if shard_dir.is_symlink():
        return [f"Shardordner darf kein symbolischer Link sein: {shard_dir}"]
    if not shard_dir.is_dir():
        return [f"Shardordner fehlt: {shard_dir}"]
    listed = {item["path"] for item in manifest["shards"]}
    issues = []
    for path in shard_dir.glob("*"):
        relative = path.relative_to(root).as_posix()
        if relative not in listed:
            issues.append(f"Nicht gelistete Sharddatei: {relative}")
    return issues


def verify_manifest_hash(manifest_path: Path) -> list[str]:
    """Compare a manifest with its detached SHA-256 sidecar."""
    try:
        if file_sha256(manifest_path) != expected_manifest_hash(manifest_path.parent):
            return ["Manifest-SHA-256 stimmt nicht"]
    except (OSError, ConversionError) as exc:
        return [str(exc)]
    return []


def verify_bundle(manifest_path: Path, allow_sample: bool = False) -> list[str]:
    """Verify a portable bundle without changing any file."""
    resolved = config.normalize_path(manifest_path)
    root = resolved.parent
    manifest = load_json_file(resolved)
    issues = verify_manifest_header(manifest, allow_sample)
    issues.extend(verify_manifest_entries(manifest))
    issues.extend(verify_manifest_hash(resolved))
    if issues:
        return issues
    issues.extend(verify_source_scope(manifest))
    issues.extend(verify_manifest_provenance(manifest))
    issues.extend(verify_shard_sequence(manifest))
    if issues:
        return issues
    issues.extend(find_extra_shards(root, manifest))
    for shard in manifest["shards"]:
        issues.extend(verify_one_shard(root, shard))
    issues.extend(verify_manifest_totals(manifest))
    return issues


__all__ = (
    "expected_manifest_hash",
    "find_extra_shards",
    "reconcile_checkpoint_state",
    "scan_gzip_shard",
    "verify_bundle",
    "verify_checkpoint_header",
    "verify_checkpoint_metadata",
    "verify_checkpoint_progress",
    "verify_checkpoint_source_slices",
    "verify_checkpoint_state_schema",
    "verify_completed_source_tail",
    "verify_manifest_hash",
    "verify_manifest_totals",
    "verify_one_shard",
    "verify_source_shard_slice",
)
