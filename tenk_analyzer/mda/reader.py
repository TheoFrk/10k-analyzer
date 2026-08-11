"""Compatibility facade for the modular line-oriented 10-K JSON reader.

Existing imports and the ``python -m tenk_analyzer.mda.reader`` entry point
remain stable. New code may import focused sibling modules when it needs only
record parsing, stream parsing, or the inspection CLI.
"""

from .reader_cli import *  # noqa: F403 - compatibility re-export
from .reader_records import *  # noqa: F403 - compatibility re-export
from .reader_stream import *  # noqa: F403 - compatibility re-export


__all__ = tuple(name for name in globals() if not name.startswith("_"))


if __name__ == "__main__":
    raise SystemExit(main())
