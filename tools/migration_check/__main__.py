"""CLI entry point for python -m tools.migration_check."""

from __future__ import annotations

if __package__:
    from .checker import main
else:
    from checker import main  # type: ignore[no-redef]

if __name__ == "__main__":
    raise SystemExit(main())
