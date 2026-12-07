"""Who gets the next tap.

Any two taps are tap_interval_ms apart, two taps on one hole hole_interval_ms apart (the game needs that
long to show a hit, so a tap is never spent on a mole that is already down). Among the moles ready for a
tap, the one tapped longest ago goes first, one never tapped before all others, then the one that came
first: with several moles up, the taps go round.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from app.services.whack.config import WhackConfig
from app.services.whack.tracker import Target

_SLACK_MS = 0.001  # clock arithmetic is not exact: an interval met to a microsecond is met


class Scheduler:
    def __init__(self) -> None:
        self.last_any = -math.inf
        self._last_slot: dict[int, float] = {}
        self._last_mole: dict[int, float] = {}

    def reset(self) -> None:
        self.last_any = -math.inf
        self._last_slot.clear()
        self._last_mole.clear()

    def pick(self, targets: Sequence[Target], now: float, config: WhackConfig) -> Target | None:
        if (now - self.last_any) * 1000 + _SLACK_MS < config.tap_interval_ms:
            return None
        ready = [
            target for target in targets
            if (now - self._last_slot.get(target.slot, -math.inf)) * 1000 + _SLACK_MS >= config.hole_interval_ms
        ]
        if not ready:
            return None
        return min(ready, key=lambda target: (self._last_mole.get(target.uid, -math.inf), target.t_confirm, target.slot))

    def record(self, target: Target, now: float) -> None:
        self.last_any = now
        self._last_slot[target.slot] = now
        self._last_mole[target.uid] = now
        if len(self._last_mole) > 256:  # moles long gone
            for uid in sorted(self._last_mole, key=self._last_mole.__getitem__)[:128]:
                del self._last_mole[uid]
