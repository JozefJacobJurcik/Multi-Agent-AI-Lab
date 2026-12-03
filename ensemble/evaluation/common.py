"""What the measurements of every part share (improviser/measure.py, musicologist/measure.py,
evaluation/measure_overture.py)."""

from __future__ import annotations

import statistics


def spread(values: list[int]) -> str:
    """The mean and standard deviation over seeds (M1 §2.1), or the one value if there is only one."""
    if len(values) < 2:
        return str(values[0])
    return f"{statistics.mean(values):.1f} ± {statistics.stdev(values):.1f}"
