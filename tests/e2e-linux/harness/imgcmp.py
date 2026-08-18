from __future__ import annotations

from pathlib import Path
from typing import Sequence

import numpy as np
from PIL import Image

from .payload.pattern import PATTERN_COLORS


def grid_expected(
    colors: Sequence[Sequence[int]] = PATTERN_COLORS,
) -> list[tuple[int, int, int]]:
    if len(colors) != 9:
        raise ValueError("a 3x3 grid requires exactly nine colors")
    return [tuple(int(channel) for channel in color) for color in colors]


def sample_grid(
    png_path: str | Path,
    grid: tuple[int, int] = (3, 3),
    central: float = 0.5,
) -> list[tuple[float, float, float]]:
    if not 0 < central <= 1:
        raise ValueError("central must be in the range (0, 1]")
    with Image.open(png_path) as image:
        pixels = np.asarray(image.convert("RGB"), dtype=np.float32)
    rows, columns = grid
    height, width = pixels.shape[:2]
    samples: list[tuple[float, float, float]] = []
    for row in range(rows):
        for column in range(columns):
            x0, x1 = column * width / columns, (column + 1) * width / columns
            y0, y1 = row * height / rows, (row + 1) * height / rows
            inset_x = (x1 - x0) * (1 - central) / 2
            inset_y = (y1 - y0) * (1 - central) / 2
            cell = pixels[
                int(y0 + inset_y) : int(y1 - inset_y),
                int(x0 + inset_x) : int(x1 - inset_x),
            ]
            samples.append(tuple(float(value) for value in cell.mean(axis=(0, 1))))
    return samples


def assert_grid_matches(
    actual: Sequence[Sequence[float]],
    expected: Sequence[Sequence[float]],
    tol: float = 40,
) -> list[dict[str, object]]:
    if len(actual) != len(expected):
        raise AssertionError(f"grid size differs: {len(actual)} != {len(expected)}")
    failures = []
    for index, (observed, wanted) in enumerate(zip(actual, expected, strict=True)):
        delta = tuple(abs(float(a) - float(e)) for a, e in zip(observed, wanted, strict=True))
        if max(delta) > tol:
            failures.append(
                {
                    "cell": index,
                    "actual": tuple(observed),
                    "expected": tuple(wanted),
                    "delta": delta,
                }
            )
    return failures
