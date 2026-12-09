"""根据地鼠站立的位置确定洞的位置：它们框的底部中央，在若干秒内收集。

贪心聚类：最密的点（孔半径内锚点最多）是一个洞；移除它的锚点，
只要剩下的仍然足够密就继续。收集期间没有地鼠出来过的洞
找不到：收集更久，或手动移动洞。
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from app.core import errors
from app.services.whack.config import Hole, Holes, default_boss_regions

MAX_ANCHORS = 3000  # 这么多个点的两两距离：36 MB 的 float32
MIN_ANCHORS_PER_HOLE = 4


def cluster_holes(anchors: Sequence[tuple[float, float]], *, width: int, height: int, radius: float,
                  min_share: float = 0.01, max_holes: int = 24, seed: int = 0) -> Holes:
    """按阅读顺序排列的洞（行从上到下，行内从左到右）。抛出 WHACK_CALIBRATION_EMPTY。"""
    if width <= 0 or height <= 0:
        raise errors.whack_calibration_empty("还没有画面，无法标定洞位")
    points = np.asarray(anchors, dtype=np.float32).reshape(-1, 2)
    if len(points) > MAX_ANCHORS:
        points = points[np.random.default_rng(seed).choice(len(points), MAX_ANCHORS, replace=False)]
    aspect = width / height
    space = points * np.array([aspect, 1.0], dtype=np.float32)  # 距离以帧高为单位，与 radius 一样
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
        members = np.sqrt(((left - centre) ** 2).sum(axis=1)) <= radius  # 围绕找到的中心再来一次
        if int(members.sum()) < needed:
            break
        centres.append(np.median(left[members], axis=0))
        left = left[~members]
    if not centres:
        raise errors.whack_calibration_empty("这段时间里没看到足够的地鼠，无法标定洞位：请在游戏进行中再试，或延长标定时间")
    found = np.array(centres)
    if len(found) > 1:  # 相距小于两个半径的洞会共享地鼠
        gaps = np.sqrt(((found[:, None, :] - found[None, :, :]) ** 2).sum(axis=2))
        gaps[np.diag_indices(len(found))] = np.inf
        radius = float(min(radius, gaps.min() * 0.45))
    ordered = reading_order([(float(x) / aspect, float(y)) for x, y in found], row_gap=radius)
    return Holes(frame_width=width, frame_height=height, radius=round(radius, 4),
                 points=tuple(Hole(round(x, 4), round(y, 4)) for x, y in ordered),
                 boss_regions=default_boss_regions(len(ordered)))


def reading_order(points: list[tuple[float, float]], *, row_gap: float) -> list[tuple[float, float]]:
    """行从上到下（比上面一点低出超过 row_gap 的点开始新的一行），每行
    从左到右：这就是洞编号的顺序。"""
    rows: list[list[tuple[float, float]]] = []
    for point in sorted(points, key=lambda p: p[1]):
        if rows and point[1] - rows[-1][-1][1] <= row_gap:
            rows[-1].append(point)
        else:
            rows.append([point])
    return [point for row in rows for point in sorted(row, key=lambda p: p[0])]
