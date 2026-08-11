"""Compatibility facade for the modular SEC credit-event implementation.

Existing imports and the ``python -m tenk_analyzer.sec.default_events`` entry
point remain stable.  New code should import the focused sibling modules when
it only needs one part of the workflow.
"""

import sys

from .document_bundle import *  # noqa: F403 - compatibility re-export
from .document_validation import *  # noqa: F403 - compatibility re-export
from .event_cli import *  # noqa: F403 - compatibility re-export
from .event_extraction import *  # noqa: F403 - compatibility re-export
from .event_schema import *  # noqa: F403 - compatibility re-export
from .event_validation import *  # noqa: F403 - compatibility re-export


__all__ = tuple(name for name in globals() if not name.startswith("_"))


if __name__ == "__main__":
    sys.exit(main())
