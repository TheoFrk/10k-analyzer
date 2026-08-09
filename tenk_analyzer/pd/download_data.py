"""Download the pinned, intact American Bankruptcy Dataset safely.

The authors' current ``main`` CSV was structurally changed in 2024 and must not
be used for this project.  This downloader therefore pins the last intact
authors-repository snapshot by URL, byte count, and SHA-256 digest.  A download
is written to a private temporary file in the destination directory, verified,
and only then installed atomically.

Only the Python standard library is required.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import tempfile
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from typing import BinaryIO, Optional
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .. import paths


SOURCE_URL = (
    "https://raw.githubusercontent.com/sowide/bankruptcy_dataset/"
    "6317c5a9a9acfb9bbd34efb111ca6fb9711c1e96/"
    "american_bankruptcy_dataset.csv"
)
EXPECTED_SHA256 = "1aff805af8d2f4368ffcd876814a4589e09905a9cbac289a7b780ed0f7a2478a"
EXPECTED_BYTES = 13_196_887
DEFAULT_OUTPUT = paths.RAW_PD_DIR / "american_bankruptcy_dataset.csv"
DEFAULT_TIMEOUT_SECONDS = 60.0
CHUNK_SIZE = 1024 * 1024
USER_AGENT = "10k-analyzer-pd-data/1.0 (+academic-research)"


class PDDataDownloadError(RuntimeError):
    """Report a controlled download, verification, or installation failure."""


@dataclass(frozen=True)
class DownloadResult:
    """Describe a verified local dataset without exposing temporary paths."""

    path: Path
    downloaded: bool
    byte_count: int
    sha256: str

    def to_dict(self) -> dict[str, object]:
        """Return a stable JSON-ready command result."""
        return {
            "bytes": self.byte_count,
            "downloaded": self.downloaded,
            "path": str(self.path),
            "sha256": self.sha256,
            "source_url": SOURCE_URL,
            "verified": True,
        }


def _hash_and_size(path: Path) -> tuple[int, str]:
    """Return a file's byte count and streaming SHA-256 digest."""
    digest = hashlib.sha256()
    byte_count = 0
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(CHUNK_SIZE), b""):
                byte_count += len(chunk)
                digest.update(chunk)
    except OSError as exc:
        raise PDDataDownloadError(f"Datei kann nicht geprüft werden: {path}: {exc}") from exc
    return byte_count, digest.hexdigest()


def _is_expected_file(path: Path) -> bool:
    """Return true only for the exact pinned byte sequence."""
    try:
        if path.is_symlink() or not path.is_file():
            return False
        if path.stat().st_size != EXPECTED_BYTES:
            return False
    except OSError:
        return False
    try:
        return _hash_and_size(path) == (EXPECTED_BYTES, EXPECTED_SHA256)
    except PDDataDownloadError:
        return False


def _content_length(response: object) -> Optional[int]:
    """Parse an optional response Content-Length without trusting it for safety."""
    headers = getattr(response, "headers", None)
    raw_value = headers.get("Content-Length") if headers is not None else None
    if raw_value in (None, ""):
        return None
    try:
        value = int(raw_value)
    except (TypeError, ValueError) as exc:
        raise PDDataDownloadError("Ungültiger Content-Length-Header der Datenquelle") from exc
    if value < 0:
        raise PDDataDownloadError("Negativer Content-Length-Header der Datenquelle")
    return value


def _stream_to_temporary_file(handle: BinaryIO, timeout: float) -> tuple[int, str]:
    """Download at most the expected payload plus one byte and verify its digest."""
    request = Request(
        SOURCE_URL,
        headers={
            "Accept": "text/csv,application/octet-stream;q=0.9,*/*;q=0.1",
            "Accept-Encoding": "identity",
            "User-Agent": USER_AGENT,
        },
        method="GET",
    )
    digest = hashlib.sha256()
    byte_count = 0
    try:
        with urlopen(request, timeout=timeout) as response:
            status = getattr(response, "status", None)
            if status is not None and not 200 <= int(status) < 300:
                raise PDDataDownloadError(f"Datenquelle antwortet mit HTTP-Status {status}")
            announced = _content_length(response)
            if announced is not None and announced != EXPECTED_BYTES:
                raise PDDataDownloadError(
                    "Datenquelle meldet eine unerwartete Größe: "
                    f"{announced} statt {EXPECTED_BYTES} Bytes"
                )
            while True:
                # The extra byte detects an oversized or unbounded response before it
                # can consume materially more disk space than the pinned artifact.
                remaining_with_sentinel = EXPECTED_BYTES - byte_count + 1
                chunk = response.read(min(CHUNK_SIZE, remaining_with_sentinel))
                if not chunk:
                    break
                byte_count += len(chunk)
                if byte_count > EXPECTED_BYTES:
                    raise PDDataDownloadError(
                        f"Download ist größer als die erwarteten {EXPECTED_BYTES} Bytes"
                    )
                handle.write(chunk)
                digest.update(chunk)
            handle.flush()
            os.fsync(handle.fileno())
    except PDDataDownloadError:
        raise
    except (HTTPError, URLError, HTTPException, TimeoutError, OSError) as exc:
        raise PDDataDownloadError(f"Download fehlgeschlagen: {exc}") from exc

    actual_sha256 = digest.hexdigest()
    if byte_count != EXPECTED_BYTES:
        raise PDDataDownloadError(
            f"Download hat {byte_count} statt {EXPECTED_BYTES} Bytes"
        )
    if actual_sha256 != EXPECTED_SHA256:
        raise PDDataDownloadError(
            "SHA-256 des Downloads stimmt nicht mit der gepinnten Autorenkopie überein"
        )
    return byte_count, actual_sha256


def _install_without_clobber(temp_path: Path, output: Path) -> bool:
    """Install a verified file atomically unless another process won the race.

    A hard link in the same directory is an atomic create-if-absent operation.
    It prevents an unexpected target that appears during the download from being
    overwritten when ``--force`` was not supplied.
    """
    try:
        os.link(temp_path, output)
    except FileExistsError:
        if _is_expected_file(output):
            return False
        raise PDDataDownloadError(
            f"Zieldatei ist während des Downloads entstanden und weicht ab: {output}; "
            "nicht überschrieben (für einen neuen Lauf ausdrücklich --force verwenden)"
        )
    except OSError as exc:
        raise PDDataDownloadError(f"Verifizierte Datei kann nicht installiert werden: {exc}") from exc
    return True


def ensure_dataset(
    output: Path | str = DEFAULT_OUTPUT,
    *,
    force: bool = False,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> DownloadResult:
    """Ensure that ``output`` contains exactly the pinned authors' CSV.

    A correct existing regular file is accepted without network access.  Any
    existing symlink, directory, or byte-different file is preserved and rejected
    unless ``force`` is true.  Even with ``force``, the old target remains in place
    until a replacement has downloaded and passed both integrity checks.
    """
    destination = Path(output)
    try:
        timeout_value = float(timeout)
    except (TypeError, ValueError, OverflowError) as exc:
        raise PDDataDownloadError("Timeout muss eine endliche Zahl größer als null sein") from exc
    if not math.isfinite(timeout_value) or timeout_value <= 0:
        raise PDDataDownloadError("Timeout muss größer als null sein")

    try:
        exists_or_link = destination.exists() or destination.is_symlink()
    except OSError as exc:
        raise PDDataDownloadError(f"Zieldatei kann nicht geprüft werden: {destination}: {exc}") from exc

    if exists_or_link:
        if _is_expected_file(destination):
            return DownloadResult(
                path=destination,
                downloaded=False,
                byte_count=EXPECTED_BYTES,
                sha256=EXPECTED_SHA256,
            )
        if destination.is_dir() and not destination.is_symlink():
            raise PDDataDownloadError(f"Ziel ist ein Verzeichnis und keine Datei: {destination}")
        if not force:
            raise PDDataDownloadError(
                f"Vorhandene Zieldatei weicht von der gepinnten Autorenkopie ab: {destination}; "
                "nicht überschrieben (nach eigener Prüfung ausdrücklich --force verwenden)"
            )

    parent = destination.parent
    try:
        parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise PDDataDownloadError(f"Zielverzeichnis kann nicht angelegt werden: {parent}: {exc}") from exc
    if not parent.is_dir():
        raise PDDataDownloadError(f"Zielverzeichnis ist kein Verzeichnis: {parent}")

    temp_path: Optional[Path] = None
    try:
        try:
            descriptor, raw_temp_path = tempfile.mkstemp(
                prefix=f".{destination.name}.",
                suffix=".part",
                dir=parent,
            )
        except OSError as exc:
            raise PDDataDownloadError(
                f"Temporäre Datei kann nicht im Zielverzeichnis angelegt werden: {exc}"
            ) from exc
        temp_path = Path(raw_temp_path)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                byte_count, digest = _stream_to_temporary_file(handle, timeout_value)
        except Exception:
            # ``fdopen`` owns and closes the descriptor once entered.  If it fails
            # before ownership transfers, close the original descriptor here.
            try:
                os.close(descriptor)
            except OSError:
                pass
            raise

        if force:
            try:
                os.replace(temp_path, destination)
            except OSError as exc:
                raise PDDataDownloadError(
                    f"Verifizierte Datei kann nicht atomar installiert werden: {exc}"
                ) from exc
            temp_path = None
            installed = True
        else:
            installed = _install_without_clobber(temp_path, destination)

        return DownloadResult(
            path=destination,
            downloaded=installed,
            byte_count=byte_count,
            sha256=digest,
        )
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                # The primary error is more actionable; a uniquely named .part file
                # contains only an untrusted or duplicate payload and is never used.
                pass


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line interface without exposing integrity overrides."""
    parser = argparse.ArgumentParser(
        description=(
            "Gepinnte, intakte Autorenkopie des American Bankruptcy Dataset "
            "atomar herunterladen und per Größe sowie SHA-256 prüfen."
        )
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"Zieldatei (Standard: {DEFAULT_OUTPUT})",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Eine vorhandene abweichende Datei erst nach erfolgreicher Prüfung ersetzen.",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    """Run the downloader and emit one machine-readable verification record."""
    args = build_parser().parse_args(argv)
    try:
        result = ensure_dataset(args.output, force=args.force)
    except PDDataDownloadError as exc:
        sys.stderr.write(f"Fehler: {exc}\n")
        return 2
    sys.stdout.write(
        json.dumps(result.to_dict(), ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
