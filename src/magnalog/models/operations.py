"""Cancellation shared by log analysis, export, and storage."""

from collections.abc import Callable


class OperationCancelled(Exception):
    """The caller cancelled the operation."""


def check_cancelled(cancelled: Callable[[], bool] | None) -> None:
    if cancelled is not None and cancelled():
        raise OperationCancelled
