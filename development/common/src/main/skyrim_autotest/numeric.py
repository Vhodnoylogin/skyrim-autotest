"""Bounds for JSON observations, persisted timestamps and time budgets."""
from sys import float_info


def finite(value):
    """Reject booleans and oversized JSON integers without converting to float."""
    return type(value) in (float, int) and -float_info.max <= value <= float_info.max


def positive_within(value, maximum):
    return finite(value) and 0 < value <= maximum


def bounded_window(start, end, maximum):
    """Check the original duration. Callers still check clock and identity."""
    return finite(start) and finite(end) and 0 < end - start <= maximum
