"""Read-only pre-merge checker for ERP 2 SQL migration scripts."""

from .checker import (
    DATABASES,
    DEFAULT_MIGRATIONS_RELPATH,
    EXIT_ERROR,
    EXIT_OK,
    EXIT_ORDER_WARNING,
    EXIT_USAGE_ERROR,
    InputError,
    check_directories,
    format_json,
    format_text,
    main,
)

__all__ = [
    "DATABASES",
    "DEFAULT_MIGRATIONS_RELPATH",
    "EXIT_ERROR",
    "EXIT_OK",
    "EXIT_ORDER_WARNING",
    "EXIT_USAGE_ERROR",
    "InputError",
    "check_directories",
    "format_json",
    "format_text",
    "main",
]
