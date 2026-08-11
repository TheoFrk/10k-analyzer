"""Streaming, resumable conversion of raw JSON arrays into gzip JSONL shards."""

import gzip
import hashlib
import json
import logging
import os
from pathlib import Path, PurePosixPath
from typing import Iterator, Optional

from . import reader as data_reader
from .portable_core import (
    CHECKPOINT_NAME,
    LOCK_NAME,
    SHARD_DIR_NAME,
    ConversionError,
    RawObject,
    SourceSpec,
    file_sha256,
    load_json_file,
    new_checkpoint,
    reject_json_constant,
    safe_bundle_path,
    validate_source_unchanged,
    write_checkpoint,
)


LOGGER = logging.getLogger("tenk_analyzer.mda.portable")


class ShardWriter:
    """Write one independent deterministic gzip JSONL shard."""

    def __init__(
        self, output_dir: Path, source_id: str, index: int, compression_level: int
    ) -> None:
        filename = f"{source_id}-{index:06d}.jsonl.gz"
        self.relative_path = Path(SHARD_DIR_NAME) / filename
        self.final_path = output_dir / self.relative_path
        self.part_path = self.final_path.with_suffix(self.final_path.suffix + ".part")
        prepare_shard_target(self.final_path, self.part_path)
        self.raw_handle = self.part_path.open("xb")
        self.gzip_handle = gzip.GzipFile(
            filename="",
            mode="wb",
            compresslevel=compression_level,
            fileobj=self.raw_handle,
            mtime=0,
        )
        self.uncompressed_hash = hashlib.sha256()
        self.records = 0
        self.uncompressed_bytes = 0
        self.start_offset = 0
        self.end_offset = 0
        self.start_line = 0
        self.end_line = 0

    def write(self, item: RawObject) -> None:
        """Append one unchanged JSON object and one LF separator."""
        output_line = item.payload + b"\n"
        if self.records == 0:
            self.start_offset = item.start_offset
            self.start_line = item.line_number
        self.gzip_handle.write(output_line)
        self.uncompressed_hash.update(output_line)
        self.records += 1
        self.uncompressed_bytes += len(output_line)
        self.end_offset = item.end_offset
        self.end_line = item.line_number

    def should_close(self, target_bytes: int, maximum_records: int) -> bool:
        """Return whether the current shard reached a configured boundary."""
        return self.uncompressed_bytes >= target_bytes or self.records >= maximum_records

    def close(self, source_id: str, index: int) -> dict:
        """Publish the completed shard and return deterministic metadata."""
        self.gzip_handle.close()
        self.raw_handle.flush()
        os.fsync(self.raw_handle.fileno())
        self.raw_handle.close()
        os.replace(self.part_path, self.final_path)
        return {
            "path": self.relative_path.as_posix(),
            "source": source_id,
            "index": index,
            "records": self.records,
            "uncompressed_bytes": self.uncompressed_bytes,
            "compressed_bytes": self.final_path.stat().st_size,
            "uncompressed_sha256": self.uncompressed_hash.hexdigest(),
            "compressed_sha256": file_sha256(self.final_path),
            "input_start_offset": self.start_offset,
            "input_end_offset": self.end_offset,
            "input_start_line": self.start_line,
            "input_end_line": self.end_line,
        }

    def abort(self) -> None:
        """Close and remove an unpublished partial shard after a handled failure."""
        try:
            self.gzip_handle.close()
        except OSError:
            pass
        try:
            self.raw_handle.close()
        except OSError:
            pass
        if self.part_path.exists():
            self.part_path.unlink()


def prepare_shard_target(final_path: Path, part_path: Path) -> None:
    """Remove only expected orphan or partial files before rebuilding a shard."""
    for path in (final_path, part_path):
        if path.is_symlink():
            raise ConversionError(f"Unsicherer symbolischer Shard-Pfad: {path}")
        if path.exists():
            LOGGER.warning("Entferne unbestätigten Konverterrest: %s", path)
            path.unlink()


def validate_checkpoint_shards(
    output_dir: Path,
    checkpoint: dict,
    specs: tuple[SourceSpec, ...],
    options: dict,
) -> None:
    """Verify checkpoint structure and every already committed shard."""
    # Local import breaks the intentional cycle: verification reuses the source
    # iterator below, while resume validation is needed only at run time.
    from .portable_verification import (
        verify_checkpoint_metadata,
        verify_checkpoint_source_slices,
    )

    issues = verify_checkpoint_metadata(checkpoint, specs, options)
    if issues:
        raise ConversionError("Ungültiger Checkpoint: " + "; ".join(issues))
    shard_dir = output_dir / SHARD_DIR_NAME
    if shard_dir.is_symlink():
        raise ConversionError(f"Checkpoint-Shardordner ist ein Symlink: {shard_dir}")
    for shard in checkpoint["shards"]:
        logical_path = output_dir / Path(*PurePosixPath(shard["path"]).parts)
        if logical_path.is_symlink():
            raise ConversionError(f"Checkpoint-Shard ist ein Symlink: {logical_path}")
        path = safe_bundle_path(output_dir, shard["path"])
        if not path.is_file():
            raise ConversionError(f"Checkpoint-Shard fehlt: {path}")
        if path.stat().st_size != shard["compressed_bytes"]:
            raise ConversionError(f"Checkpoint-Shardgröße stimmt nicht: {path}")
        if file_sha256(path) != shard["compressed_sha256"]:
            raise ConversionError(f"Checkpoint-Shardhash stimmt nicht: {path}")
    source_issues = verify_checkpoint_source_slices(checkpoint, specs)
    if source_issues:
        raise ConversionError(
            "Checkpoint passt nicht zu Quelldaten: " + "; ".join(source_issues)
        )


def load_or_create_checkpoint(
    output_dir: Path,
    specs: tuple[SourceSpec, ...],
    options: dict,
    fingerprint: str,
    resume: bool,
) -> dict:
    """Load a matching checkpoint or initialize a fresh conversion."""
    checkpoint_path = output_dir / CHECKPOINT_NAME
    if checkpoint_path.is_symlink():
        raise ConversionError(f"Checkpoint darf kein symbolischer Link sein: {checkpoint_path}")
    if not resume:
        checkpoint = new_checkpoint(specs, options, fingerprint)
        write_checkpoint(checkpoint_path, checkpoint)
        return checkpoint
    if not checkpoint_path.is_file():
        raise ConversionError("--resume verlangt eine vorhandene checkpoint.json")
    checkpoint = load_json_file(checkpoint_path)
    if checkpoint.get("fingerprint") != fingerprint:
        raise ConversionError("Checkpoint passt nicht zu Quellen oder Konverterparametern")
    validate_checkpoint_shards(output_dir, checkpoint, specs, options)
    return checkpoint


def remove_stale_file(path: Path, description: str) -> None:
    """Remove one explicitly authorized regular file or symbolic link."""
    if not path.is_file() and not path.is_symlink():
        raise ConversionError(f"{description} ist keine entfernbare Datei: {path}")
    LOGGER.warning("Entferne ausdrücklich freigegebene %s: %s", description, path)
    path.unlink()


def clean_bootstrap_artifacts(output_dir: Path, resume: bool, clear_stale: bool) -> None:
    """Remove only authorized crash remnants before acquiring the run lock."""
    if not clear_stale:
        return
    lock_path = output_dir / LOCK_NAME
    if lock_path.exists() or lock_path.is_symlink():
        remove_stale_file(lock_path, "alte Sperre")
    temporary = (output_dir / CHECKPOINT_NAME).with_suffix(".json.tmp")
    checkpoint = output_dir / CHECKPOINT_NAME
    if not resume and not checkpoint.exists() and (
        temporary.exists() or temporary.is_symlink()
    ):
        remove_stale_file(temporary, "unvollständige Startmetadatei")


def prepare_output_directory(output_dir: Path, resume: bool, clear_stale: bool) -> None:
    """Create a fresh bundle root or validate a resumable existing one."""
    if output_dir.exists() and not output_dir.is_dir():
        raise ConversionError(f"Ausgabeziel ist kein Ordner: {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)
    clean_bootstrap_artifacts(output_dir, resume, clear_stale)
    existing = list(output_dir.iterdir())
    harmless = is_harmless_bootstrap(existing)
    if existing and not resume and not harmless:
        raise ConversionError(f"Ausgabeordner ist nicht leer: {output_dir}")


def is_harmless_bootstrap(entries: list[Path]) -> bool:
    """Recognize an empty shard directory left before the first checkpoint."""
    if not entries:
        return True
    if len(entries) != 1 or entries[0].name != SHARD_DIR_NAME:
        return False
    shard_dir = entries[0]
    return shard_dir.is_dir() and not shard_dir.is_symlink() and not any(
        shard_dir.iterdir()
    )


def prepare_shard_directory(output_dir: Path) -> None:
    """Create or validate the bundle's confined physical shard directory."""
    shard_dir = output_dir / SHARD_DIR_NAME
    if shard_dir.is_symlink():
        raise ConversionError(f"Shardordner darf kein symbolischer Link sein: {shard_dir}")
    if shard_dir.exists() and not shard_dir.is_dir():
        raise ConversionError(f"Shardpfad ist kein Ordner: {shard_dir}")
    shard_dir.mkdir(parents=True, exist_ok=True)


def acquire_lock(output_dir: Path) -> Path:
    """Acquire an exclusive conversion lock file."""
    lock_path = output_dir / LOCK_NAME
    try:
        descriptor = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise ConversionError(f"Konverter-Sperre existiert bereits: {lock_path}") from exc
    with os.fdopen(descriptor, "w", encoding="ascii") as handle:
        handle.write(str(os.getpid()) + "\n")
    return lock_path


def release_lock(lock_path: Path) -> None:
    """Remove the lock created by the current process."""
    if lock_path.exists():
        lock_path.unlink()


def parse_transport_object(
    content: bytes, source_id: str, line_number: int, start: int, end: int
) -> RawObject:
    """Validate one raw object line without changing its JSON bytes."""
    payload = (
        content[:-1].rstrip(data_reader.BYTE_WHITESPACE)
        if content.endswith(b",")
        else content
    )
    try:
        decoded = json.loads(payload, parse_constant=reject_json_constant)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
        detail = type(exc).__name__
        raise ConversionError(
            f"Ungültiges JSON source={source_id} line={line_number} "
            f"bytes={start}:{end} ({detail})"
        ) from exc
    if not isinstance(decoded, dict):
        raise ConversionError(
            f"JSON ist kein Objekt source={source_id} line={line_number} bytes={start}:{end}"
        )
    return RawObject(payload, line_number, start, end)


def normalize_physical_content(raw_line: bytes, allow_bom: bool) -> bytes:
    """Strip physical whitespace and one optional leading UTF-8 BOM."""
    content = raw_line.strip(data_reader.BYTE_WHITESPACE)
    if allow_bom and content.startswith(data_reader.UTF8_BOM):
        content = content[len(data_reader.UTF8_BOM) :].strip(data_reader.BYTE_WHITESPACE)
    return content


def iter_transport_objects(
    spec: SourceSpec, start_offset: int = 0, start_line_number: int = 0
) -> Iterator[RawObject]:
    """Yield unchanged JSON object bytes from one validated array source."""
    info = data_reader.SourceInfo(spec.path, spec.size, spec.mtime_ns)
    data_reader.validate_resume_offset(info, start_offset)
    inside_array = start_offset > 0
    array_closed = False
    line_number = start_line_number
    with spec.path.open("rb") as handle:
        handle.seek(start_offset)
        raw_line = handle.readline()
        while raw_line:
            start = handle.tell() - len(raw_line)
            end = handle.tell()
            line_number += 1
            content = normalize_physical_content(raw_line, start == 0)
            if content:
                inside_array, array_closed, item = interpret_transport_line(
                    content,
                    spec.source_id,
                    line_number,
                    start,
                    end,
                    inside_array,
                    array_closed,
                )
                if item is not None:
                    yield item
            raw_line = handle.readline()
    if not array_closed:
        raise ConversionError(f"Quelle {spec.source_id} endete ohne abschließendes ']'")


def interpret_transport_line(
    content: bytes,
    source_id: str,
    line_number: int,
    start: int,
    end: int,
    inside_array: bool,
    array_closed: bool,
) -> tuple[bool, bool, Optional[RawObject]]:
    """Apply JSON-array structure rules to one non-empty physical line."""
    if content == b"[":
        if inside_array or array_closed:
            raise ConversionError(f"Unerwartetes '[' in {source_id}, Zeile {line_number}")
        return True, False, None
    if content == b"]":
        if not inside_array or array_closed:
            raise ConversionError(f"Unerwartetes ']' in {source_id}, Zeile {line_number}")
        return False, True, None
    if not inside_array:
        raise ConversionError(
            f"Inhalt außerhalb des Arrays in {source_id}, Zeile {line_number}"
        )
    item = parse_transport_object(content, source_id, line_number, start, end)
    return inside_array, array_closed, item


def update_state_with_shard(source_state: dict, checkpoint: dict, shard: dict) -> None:
    """Apply a committed shard's metadata to in-memory checkpoint state."""
    checkpoint["shards"].append(shard)
    source_state["next_offset"] = shard["input_end_offset"]
    source_state["next_line_number"] = shard["input_end_line"]
    source_state["next_shard_index"] += 1
    source_state["records"] += shard["records"]
    source_state["uncompressed_bytes"] += shard["uncompressed_bytes"]
    source_state["compressed_bytes"] += shard["compressed_bytes"]
    source_state["shards"] += 1


def commit_shard(
    writer: ShardWriter,
    spec: SourceSpec,
    source_state: dict,
    checkpoint: dict,
    checkpoint_path: Path,
) -> None:
    """Publish one shard and durably advance the conversion checkpoint."""
    index = source_state["next_shard_index"]
    shard = writer.close(spec.source_id, index)
    update_state_with_shard(source_state, checkpoint, shard)
    write_checkpoint(checkpoint_path, checkpoint)
    LOGGER.info(
        "Quelle %s: Shard %d, Records gesamt=%d, Input-Offset=%d",
        spec.source_id,
        index,
        source_state["records"],
        source_state["next_offset"],
    )


def new_shard_writer(
    output_dir: Path, spec: SourceSpec, source_state: dict, options: dict
) -> ShardWriter:
    """Open the next deterministic shard for one source."""
    return ShardWriter(
        output_dir,
        spec.source_id,
        source_state["next_shard_index"],
        options["compression_level"],
    )


def resumed_source_objects(spec: SourceSpec, source_state: dict) -> Iterator[RawObject]:
    """Open a source iterator at its durable checkpoint boundary."""
    return iter_transport_objects(
        spec, source_state["next_offset"], source_state["next_line_number"]
    )


def finish_source_state(
    source_state: dict, checkpoint: dict, path: Path, limited: bool
) -> None:
    """Persist whether one source was fully consumed or deliberately limited."""
    source_state["complete"] = not limited
    write_checkpoint(path, checkpoint)


def convert_source(
    spec: SourceSpec,
    source_state: dict,
    checkpoint: dict,
    output_dir: Path,
    options: dict,
) -> None:
    """Convert one source from its last committed shard boundary."""
    checkpoint_path = output_dir / CHECKPOINT_NAME
    limit = options["limit_per_source"]
    writer = None
    hit_limit = limit is not None and source_state["records"] >= limit
    if hit_limit:
        finish_source_state(source_state, checkpoint, checkpoint_path, True)
        return
    try:
        for item in resumed_source_objects(spec, source_state):
            writer = writer or new_shard_writer(output_dir, spec, source_state, options)
            writer.write(item)
            boundary = writer.should_close(
                options["target_bytes"], options["maximum_records"]
            )
            hit_limit = (
                limit is not None and source_state["records"] + writer.records >= limit
            )
            if boundary or hit_limit:
                commit_shard(writer, spec, source_state, checkpoint, checkpoint_path)
                writer = None
            if hit_limit:
                break
        if writer is not None:
            commit_shard(writer, spec, source_state, checkpoint, checkpoint_path)
            writer = None
    except Exception:
        if writer is not None:
            writer.abort()
        raise
    finish_source_state(source_state, checkpoint, checkpoint_path, hit_limit)


def convert_all_sources(
    specs: tuple[SourceSpec, ...], checkpoint: dict, output_dir: Path, options: dict
) -> None:
    """Convert all selected sources in fixed provenance order."""
    checkpoint_path = output_dir / CHECKPOINT_NAME
    position = checkpoint["source_position"]
    while position < len(specs):
        state = checkpoint["source_states"][position]
        convert_source(specs[position], state, checkpoint, output_dir, options)
        validate_source_unchanged(specs[position])
        position += 1
        checkpoint["source_position"] = position
        write_checkpoint(checkpoint_path, checkpoint)


__all__ = (
    "ShardWriter",
    "acquire_lock",
    "clean_bootstrap_artifacts",
    "commit_shard",
    "convert_all_sources",
    "convert_source",
    "finish_source_state",
    "interpret_transport_line",
    "is_harmless_bootstrap",
    "iter_transport_objects",
    "load_or_create_checkpoint",
    "new_shard_writer",
    "normalize_physical_content",
    "parse_transport_object",
    "prepare_output_directory",
    "prepare_shard_directory",
    "prepare_shard_target",
    "release_lock",
    "remove_stale_file",
    "resumed_source_objects",
    "update_state_with_shard",
    "validate_checkpoint_shards",
)
