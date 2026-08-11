"""Compatibility facade for the modular 10-K pipeline configuration.

Existing imports and the ``python -m tenk_analyzer.mda.config`` entry point
remain stable. Focused sibling modules contain constants, parameter mappings,
runtime path validation, and audit/CLI behavior.
"""

from .config_cli import *  # noqa: F403 - compatibility re-export
from .config_constants import *  # noqa: F403 - compatibility re-export
from .config_parameters import *  # noqa: F403 - compatibility re-export
from .config_runtime import *  # noqa: F403 - compatibility re-export


__all__ = tuple(name for name in globals() if not name.startswith("_"))


if __name__ == "__main__":
    raise SystemExit(main())
