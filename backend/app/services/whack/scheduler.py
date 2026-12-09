"""下一次点击给谁。

任意两次点击间隔 tap_interval_ms，同一洞上的两次点击间隔 hole_interval_ms（游戏需要那么
长时间才显示击中，因此点击绝不会浪费在已经倒下的地鼠上）。在准备好接受
点击的地鼠中，最久没被点击的先来，从未被点击过的排在所有之前，然后是先出现的那只：
有多只地鼠在场时，点击会轮流进行。
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from app.services.whack.config import WhackConfig
from app.services.whack.tracker import Target

_SLACK_MS = 0.001  # 时钟运算不精确：精确到微秒满足的间隔就算满足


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
        if len(self._last_mole) > 256:  # 早已消失的地鼠
            for uid in sorted(self._last_mole, key=self._last_mole.__getitem__)[:128]:
                del self._last_mole[uid]
