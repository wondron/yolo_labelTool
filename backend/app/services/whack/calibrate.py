"""Hole positions from where moles stood: the bottom middles of their boxes, gathered over some seconds.

Greedy clustering: the densest spot (most anchors within the hole radius) is a hole; its anchors are
taken away, and so on while what is left is dense enough. A hole no mole came out of while gathering is
not found: gather longer, or move the holes by hand.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from app.core import errors
from app.services.whack.config import Hole, Holes, default_boss_regions

MAX_ANCHORS = 3000  # pairwise distances of this many: 36 MB of float32
MIN_ANCHORS_PER_HOLE = 4


def cluster_holes(anchors: Sequence[tuple[float, float]], *, width: int, height: int, radius: float,
                  min_share: float = 0.01, max_holes: int = 24, seed: int = 0) -> Holes:
    """Holes in reading order (rows top to bottom, left to right). Raises WHACK_CALIBRATION_EMPTY."""
    if width <= 0 or height <= 0:
        raise errors.whack_calibration_empty("还没有画面，无法标定洞位")
    points = np.asarray(anchors, dtype=np.float32).reshape(-1, 2)
    if len(points) > MAX_ANCHORS:
        points = points[np.random.default_rng(seed).choice(len(points), MAX_ANCHORS, replace=False)]
    aspect = width / height
    space = points * np.array([aspect, 1.0], dtype=np.float32)  # distances in frame heights, like radius
    needed = max(MIN_ANCHORS_PER_HOLE, int(min_share * len(space)))
    centres: list[np.ndarray] = []
    left = space
    while len(left) >= needed and len(centres) < max_holes:
        distances = np.sqrt(((left[:, None, :] - left[None, :, :]) ** 2).sum(axis=2))
        near = distances <= radius
        densest = int(near.sum(axis=1).argmax())
        members = near[densest]
        if int(members.sum()) < needed:
            break
        centre = np.median(left[members], axis=0)
        members = np.sqrt(((left - centre) ** 2).sum(axis=1)) <= radius  # again around the middle found
        if int(members.sum()) < needed:
            break
        centres.append(np.median(left[members], axis=0))
        left = left[~members]
    if not centres:
        raise errors.whack_calibration_empty("这段时间里没看到足够的地鼠，无法标定洞位：请在游戏进行中再试，或延长标定时间")
    found = np.array(centres)
    if len(found) > 1:  # holes closer than two radii would share moles
        gaps = np.sqrt(((found[:, None, :] - found[None, :, :]) ** 2).sum(axis=2))
        gaps[np.diag_indices(len(found))] = np.inf
        radius = float(min(radius, gaps.min() * 0.45))
    ordered = reading_order([(float(x) / aspect, float(y)) for x, y in found], row_gap=radius)
    return Holes(frame_width=width, frame_height=height, radius=round(radius, 4),
                 points=tuple(Hole(round(x, 4), round(y, 4)) for x, y in ordered),
                 boss_regions=default_boss_regions(len(ordered)))


def reading_order(points: list[tuple[float, float]], *, row_gap: float) -> list[tuple[float, float]]:
    """Rows top to bottom (a point lower than the one above it by more than row_gap starts a row), each
    left to right: the order the holes are numbered in."""
    rows: list[list[tuple[float, float]]] = []
    for point in sorted(points, key=lambda p: p[1]):
        if rows and point[1] - rows[-1][-1][1] <= row_gap:
            rows[-1].append(point)
        else:
            rows.append([point])
    return [point for row in rows for point in sorted(row, key=lambda p: p[0])]
