"""Topology checks for incoming CAP rings. No GIS runtime dependency."""
from __future__ import annotations

from itertools import pairwise


def _side(a: tuple[int, int], b: tuple[int, int], c: tuple[int, int]) -> int:
    """Signed orientation. Integer products retain exact collinearity."""
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def simple_ring(points: list[tuple[float, float]]) -> bool:
    """Check a finite, closed ring after adjacent duplicate samples were removed."""
    count = len(points) - 1
    if count < 3 or points[0] != points[-1] or len(set(points)) != count:
        return False

    # Every binary float has a power-of-two denominator. Put the actual parsed
    # coordinates on one exact grid, without rounding or a distance tolerance.
    ratios = [(x.as_integer_ratio(), y.as_integer_ratio()) for x, y in points]
    scale = max(max(x[1], y[1]) for x, y in ratios)
    grid = [(x * (scale // dx), y * (scale // dy)) for (x, dx), (y, dy) in ratios]

    # Neighbouring edges may share their joint, but may not double back along
    # the same line. Include the joint between the last and the first edge.
    edges = []
    for i, (a, b) in enumerate(pairwise(grid)):
        prev = grid[i - 1] if i else grid[-2]
        if _side(prev, a, b) == 0 and (
            (prev[0] - a[0]) * (b[0] - a[0]) + (prev[1] - a[1]) * (b[1] - a[1]) > 0
        ):
            return False
        edges.append((min(a[0], b[0]), max(a[0], b[0]), min(a[1], b[1]), max(a[1], b[1]), i))

    # Only compare non-neighbours whose bounding intervals overlap on both
    # axes. Inclusive comparisons also catch a vertex touching another edge.
    edges.sort()
    for pos, (_, right, bottom, top, i) in enumerate(edges):
        for other in range(pos + 1, count):
            left, _, low, high, j = edges[other]
            if left > right:
                break
            if low > top or high < bottom or abs(i - j) in (1, count - 1):
                continue
            a, b = grid[i], grid[i + 1]
            c, d = grid[j], grid[j + 1]
            if _side(a, b, c) * _side(a, b, d) <= 0 and _side(c, d, a) * _side(c, d, b) <= 0:
                return False
    return True


def rings_intersect(first, second):
    """Report crossings and touches using the exact coordinates of both rings."""
    ratios = [(x.as_integer_ratio(), y.as_integer_ratio()) for x, y in first + second]
    scale = max(max(x[1], y[1]) for x, y in ratios)
    grid = [(x * (scale // dx), y * (scale // dy)) for (x, dx), (y, dy) in ratios]
    boxes = []
    for group, ring in enumerate((grid[:len(first)], grid[len(first):])):
        for a, b in pairwise(ring):
            boxes.append((min(a[0], b[0]), max(a[0], b[0]),
                          min(a[1], b[1]), max(a[1], b[1]), group, a, b))
    boxes.sort()
    for i, (_, right, bottom, top, group, a, b) in enumerate(boxes):
        for j in range(i+1, len(boxes)):
            left, _, low, high, other, c, d = boxes[j]
            if left > right:
                break
            if group == other or low > top or high < bottom:
                continue
            if _side(a,b,c)*_side(a,b,d) <= 0 and _side(c,d,a)*_side(c,d,b) <= 0:
                return True
    return False
