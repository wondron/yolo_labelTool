"""页面上可以调节的内容，以及洞在哪里。两者都是数据目录中的 JSON 文件。

时长在这里和通信中都以毫秒计；跟踪器用 time.perf_counter() 的秒。
倍率（倍率：一次点击的花费）是游戏自身的金币。
"""

from __future__ import annotations

import json
import logging
import math
import os
import shutil
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path
from typing import Any, Literal

from app.core.enums import ClassRole
from app.services.whack.flows import Flow, Trigger, flows_from_json, flows_to_json, is_legacy
from app.services.whack.hud import DEFAULT_HUD, STAKES, Hud, hud_from_json

logger = logging.getLogger("whack")

KeyframeMode = Literal["all", "uncertain", "none"]
# 循环如何更改倍率：用数字旁边的箭头（一次点击一档），或用点击
# 数字后打开的面板（两次点击可选任意倍率）
StakeMethod = Literal["arrows", "panel"]
STAKE_METHODS: tuple[StakeMethod, ...] = ("arrows", "panel")

BOSSES = ("白熊", "龙龟", "狮子", "牛魔王", "火焰鸟", "腾蛇")

# 「龙」是「强敌来袭」的横幅，打不到。它一出现，场上每只动物头上挂一个倒计时，最多 dragon_stay_ms
# 之后离场（本来剩得更少的照旧）。跟踪器凭这个名字认出它，不管它的作用是什么
DRAGON = "龙"
# 「龙头」是横幅之后进场的那条龙身上要打的地方：横幅出现 → 场上的动物最多再待 dragon_stay_ms → 动物退场、龙进场
# → 认出龙头。它不站在洞里，也不占大怪位置：跟踪器凭这个名字给它单独一个槽位（tracker.DRAGON_SLOT），出来后
# 和别的大怪一样按 class_wait_ms 先等再点（默认 3 秒），按 stake_dragon 的倍率打、最多点 max_clicks_per_dragon 下。
# 它没有「龙头打掉」「龙头奖励」：我们打掉它，屏幕上直接弹出「奖励结算」，凭这个算我们打掉的，牌子上的数照常读，
# 赢的金币再加上结算页上的三块宝藏（DRAGON_TREASURES）
DRAGON_HEAD = "龙头"
# 龙头的结算页上，中间那块牌子（读的就是它）的上方还有三块宝藏：左爪宝藏、右爪宝藏、龙尾宝藏，分别是倍率的 25、25、
# 50 倍，和牌子上的数一起到账，牌子上没有算进去。所以龙头赢的金币是牌子上的数加上倍率的这么多倍。2026-12-15 用余额
# 核对：第 45–69 场我们打掉的 32 只龙头，到账都比牌子多倍率的 100 倍（别的大怪牌子和到账一分不差）；我们只点龙头，
# 三块宝藏一直是这个数
DRAGON_TREASURES = 100

# 「奖励结算」是奖励页的最后一段：打倒 → 「X奖励」（或「钥匙奖励」的宝库）→ 压暗的棋盘上显示赢了多少的
# 「奖励结算」→ 棋盘回来。它和奖励一样挡住棋盘、不接受点击。跟踪器凭这个名字认出它
SETTLEMENT = "奖励结算"
# 奖励之后没有「奖励结算」的大怪：它们的奖励一消失，棋盘就回来了
NO_SETTLEMENT = ("白熊", "龙龟")
# 「白熊龙龟结算」：白熊、龙龟的奖励演完以后，左下角头像旁边冒出来的一块小牌子，写着这一只赢了多少（同时
# 余额涨这么多），停一会儿。棋盘一直亮着、照常能点，它不挡任何东西。别的大怪和钥匙的宝库结算之后也有同样的
# 牌子，但模型只把白熊、龙龟的标成这一类。跟踪器凭这个名字认出它，引擎读上面的数（app.services.whack.payout）
PLAIN_SETTLEMENT = "白熊龙龟结算"

# 小怪的倍数（赔率）是固定的，游戏规则里写着：打掉一只赢 倍率 × 这个数。它不存进记录，读记录时按类别给出
# （small_payout）；大怪的倍数从结算牌子上读（app.services.whack.payout），白熊、龙龟读头像旁的「白熊龙龟结算」，
# 模型不认识这一类时按 plain_payout 记
SMALL_PAYOUTS: dict[str, int] = {
    "老鼠": 2, "鼹鼠": 3, "小狗": 5, "野猪": 10, "猫头鹰": 15, "狼人": 20, "白头鹰": 25, "牛战士": 50,
}

# 大怪自己的类别以它命名：「狮子打掉」是狮子被打倒，「狮子奖励」是它的奖励，
# 「白熊被抢」是白熊被别人打掉。跟踪器凭这些结尾找到某个类别所属的大怪。
BOSS_SUFFIXES: dict[ClassRole, str] = {
    ClassRole.BOSS_HIT: "打掉",
    ClassRole.BOSS_REWARD: "奖励",
    ClassRole.BOSS_STOLEN: "被抢",
}

# 每个类别的作用，按名字：名字在重新训练后仍然有效，id 则未必。未列出的类别是地鼠。
DEFAULT_ROLES: dict[str, ClassRole] = {
    "小怪打掉": ClassRole.KILL_SELF,
    "小怪被抢": ClassRole.KILL_OTHER,
    DRAGON: ClassRole.SKIP,  # 「强敌来袭」的横幅：打不到，见 dragon_stay_ms
    DRAGON_HEAD: ClassRole.BOSS,  # 横幅之后进场的龙：要点，在它自己的槽位里（不占大怪位置）
    **{boss: ClassRole.BOSS for boss in BOSSES},
    **{boss + BOSS_SUFFIXES[ClassRole.BOSS_HIT]: ClassRole.BOSS_HIT for boss in BOSSES},
    **{boss + BOSS_SUFFIXES[ClassRole.BOSS_REWARD]: ClassRole.BOSS_REWARD for boss in BOSSES},
    "白熊被抢": ClassRole.BOSS_STOLEN,  # 只有白熊会显示是谁抢走的
    "钥匙奖励": ClassRole.BONUS,  # 随机出现：在它消失之前不点击
    SETTLEMENT: ClassRole.BONUS,  # 奖励页的最后一段：在它消失之前不点击
    PLAIN_SETTLEMENT: ClassRole.IGNORE,  # 不挡也不点：跟踪器凭名字认它，只拿来读白熊、龙龟赢了多少
}

# 没人打掉时，每个类型的动物在场上停留多久，首次出现 → 消失，按名字。根据
# 录制的游戏测量：同一类型的逃脱都持续这么久，上下浮动 0.3 s。0 或未列出：未知。
DEFAULT_LIFETIMES_MS: dict[str, int] = {
    "老鼠": 10600, "鼹鼠": 10600, "小狗": 15600, "野猪": 15600, "猫头鹰": 18600, "狼人": 18600,
    "白头鹰": 20600, "牛战士": 25600,
    "白熊": 51300, "龙龟": 51000, "狮子": 51400, "牛魔王": 51300, "火焰鸟": 51600, "腾蛇": 52500,
    # 龙头没被打掉时在场 102.2 秒：2026-12-15 用记录核对，第 44–69 场没被打掉的 16 只都在出来后 102.2–102.5 秒
    # 离开（12-13 先按用户说的 50 秒设，那时还没有真机记录）
    DRAGON_HEAD: 102200,
}
MAX_LIFETIME_MS = 600_000

# 大怪出来后先等多久才点它，按名字（毫秒；0 或未列出：一出来就点）。2026-12-12 用第 13–32 场的记录看（打掉按
# 真正打中的那一下算）：狮子出场后约 1.25 秒、牛魔王约 1.75 秒、腾蛇约 1.75–2 秒以前几乎打不中，点了照样扣钱；
# 白熊、龙龟、火焰鸟一出来就和规则一致，等它们不赚也不亏。按记录模拟，这样设大怪按钱算的返还约多 0.5%，
# 超过 2.5 秒没有更多好处（都没有实测过）。龙头：认出它 3 秒以后才点（2026-12-13 用户定的）
DEFAULT_BOSS_WAITS_MS: dict[str, int] = {"白熊": 0, "龙龟": 0, "狮子": 1500, "牛魔王": 2000, "火焰鸟": 0, "腾蛇": 2000,
                                         DRAGON_HEAD: 3000}
MAX_BOSS_WAIT_MS = 30_000

# 一只动物记成不确定的原因（app.services.whack.tracker 给出的那些；只有旧记录才有的 reward_block 不在里面），
# 按页面上列出的顺序。「不确定的画面」只放其中选了的那些（uncertain_reasons）
UNCERTAIN_REASONS: tuple[str, ...] = (
    "vanished_early", "type_unclear", "stood_up", "boss_unresolved", "contested_effect", "no_clicks", "hidden",
    "scene_change", "frame_gap", "max_clicks", "tap_failed", "tap_blocked", "started_midway", "stopped", "left",
)
# 默认只选可能是模型漏认、认错造成的：没到出场时长就不见了又没看到特效、类型投票不明确、大怪判为打倒后又站了起来、
# 大怪打倒后没等到奖励。其余的（换场景、开始时已经在场、停止、画面被挡住、点击没到……）和模型认得准不准无关
# （2026-12-13 我定的：当时库里 2077 条不确定里，这四种占 38%）
DEFAULT_UNCERTAIN_REASONS: tuple[str, ...] = ("vanished_early", "type_unclear", "stood_up", "boss_unresolved")

# 低置信度截图里不看的类型（lowconf_skip_classes）：最多这么多个，每个名字最长这么多字（和 class_roles 的类别名一样）
MAX_LOWCONF_SKIP = 100
MAX_SKIP_NAME = 100

# 每个数字的 (最低, 最高)；API 和 JSON 文件都对照同一张表检查
LIMITS: dict[str, tuple[float, float]] = {
    "confidence": (0.01, 0.99),
    "effect_confidence": (0.01, 0.99),
    "tap_interval_ms": (30, 5000),
    "hole_interval_ms": (50, 10000),
    "press_ms": (10, 500),
    "max_clicks_per_mole": (1, 1000),
    "max_clicks_per_boss": (1, 2000),
    "max_clicks_per_dragon": (1, 2000),
    "stop_profit": (0, 1_000_000),
    "stop_minutes": (0, 1440),
    "stop_gain_wan": (0, 10_000_000),
    "stop_gain_pct": (0, 10000),
    "stop_loss_wan": (0, 10_000_000),
    "stop_loss_pct": (0, 100),
    "appear_frames": (1, 30),
    "appear_ms": (0, 3000),
    "vanish_frames": (1, 60),
    "vanish_ms": (0, 5000),
    "switch_frames": (2, 120),
    "switch_ms": (100, 10000),
    "cooldown_ms": (0, 10000),
    "effect_wait_ms": (100, 10000),
    "effect_lead_ms": (0, 5000),
    "effect_margin": (0.0, 2.0),
    "reward_wait_ms": (500, 30000),
    "plain_payout": (0, 100_000),
    "life_tolerance_ms": (100, 10000),
    "dragon_stay_ms": (1000, 60000),
    "min_vote_share": (0.0, 1.0),
    "max_frame_gap_ms": (50, 10000),
    "stale_frame_ms": (30, 5000),
    "scene_change_holes": (2, 50),
    "scene_change_ms": (0, 5000),
    "preview_fps": (1, 30),
    "clip_seconds": (1, 60),
    "clip_fps": (1, 30),
    "lowconf_min": (0.01, 0.99),
    "lowconf_max": (0.02, 1.0),
    "lowconf_gap_s": (1, 600),
    "lowconf_max_frames": (1, 5000),
    "uncertain_max_frames": (1, 5000),
    "stake_bankroll": (10, 1_000_000),
    "stake_chase": (0, 100_000),
}


@dataclass(frozen=True, slots=True)
class WhackConfig:
    # 低于这些值的检测会被丢弃：地鼠和大怪 / 小的击杀特效文字
    confidence: float = 0.35
    effect_confidence: float = 0.30
    # 任意两次点击之间，以及同一洞上两次点击之间（游戏需要时间来登记一次击中）
    tap_interval_ms: int = 150
    hole_interval_ms: int = 350
    press_ms: int = 40  # 手指按下 → 抬起
    # 安全：永远不死的东西不是动物。小怪最多得到这么多次点击，大怪
    # 有自己的数量。大怪每一下的命中率和已经点了几下无关、每一下都赚（2026-12-10 用 13 场
    # 记录核对），所以这个上限不该卡住真的大怪：它在场约 52 秒，同一洞每秒四下也只有约 210 下；
    # 300 碰不到它，只拦住被认成大怪、一直不倒的别的东西
    max_clicks_per_mole: int = 80
    max_clicks_per_boss: int = 300
    # 龙头（横幅之后进场的龙）单独一个上限。它没被打掉时在场约 102 秒、先等 3 秒，同一处间隔 350 ms 约 280 下，
    # 300 ms 约 330 下：间隔短时会在它走之前点满
    max_clicks_per_dragon: int = 300
    # 自动停止：本次点击里，我们打掉的大怪的倍数加起来，减去点在大怪上实际扣了钱的下数（按余额对出来，见
    # app.services.whack.charge；都按倍率算：一下花一个倍率，倍数 N 赢回 N 个倍率），达到这个数就停止点击，
    # 和按「停止」一样。0：不自动停。只算大怪，龙头、小怪不算；不同倍率下的大怪直接相加，不按金额折算；
    # 结算没读到倍数的不算赢
    stop_profit: int = 0
    # 自动停止，另外几种（0：不用这一种；哪一种先到就按哪一种停，和按「停止」一样）。本金是开始点击后第一次读到的
    # 余额：余额比它多出 stop_gain_wan 万或它的 stop_gain_pct % 就停；点击满 stop_minutes 分钟也停。余额不够点一下
    # 时总是停，不用设。
    # 亏了多少就停（stop_loss_wan 万、本金的 stop_loss_pct %）是不让过的线，每一场各算各的：本场的亏损再点一下
    # 就到设的数时停，而且不发会让亏损到它的点击（按确认的余额减去还没扣在里面的点击算，发之前最近 3 秒发出的都
    # 当成还没扣；余额、倍率、本金说不准时不点；设了它又读不了余额时不让开始）。游戏的规矩是亏到 2 亿，号里的
    # 分数就用不了了（2026-12-22 用户说的；12-23 用户定：不认是哪个号，只按单次的最大亏损）：填得比 2 亿小一点，
    # 留出余量（过 1 亿的余额只精确到 1 万，扣款过了 3 秒才到画面上的点击会算漏）
    stop_minutes: int = 0
    stop_gain_wan: int = 0
    stop_gain_pct: int = 0
    stop_loss_wan: int = 0
    stop_loss_pct: int = 0
    # 去抖：地鼠在这么多连续帧中被看到且跨越这么长时间才算出现；消失同理
    appear_frames: int = 2
    appear_ms: int = 120
    vanish_frames: int = 3
    vanish_ms: int = 250
    # 同一洞中没有间隔地出现另一只动物：持续这么久，并且旧的之前是稳定的
    switch_frames: int = 6
    switch_ms: int = 800
    cooldown_ms: int = 300  # 得出结果之后，洞在这么长时间内忽略它显示的内容
    # 小怪的击杀证据：它的特效在它最后一个框内（框按其大小的 effect_margin 放大），
    # 首次出现在地鼠最后被看到之前 effect_lead_ms 到它消失之后 effect_wait_ms 之间
    effect_wait_ms: int = 1500
    effect_lead_ms: int = 600
    effect_margin: float = 0.25
    # 被打倒的大怪，若在关于它的最后一个迹象（它自己，或它飘走的
    # 「X打掉」）之后这么久奖励还没来，就算被抢；没有被打倒就消失的，过同样久算超时
    reward_wait_ms: int = 3000
    # 我们打掉的大怪的倍数（赔率）：结算牌子上读到的赢得的金币 ÷ 打倒它时的倍率（app.services.whack.payout）。
    # 白熊和龙龟的奖励后面没有「奖励结算」，赢了多少写在头像旁的「白熊龙龟结算」上；模型不认识这一类时读不到，
    # 这两种按这个倍数记（0：不记）
    plain_payout: float = 85.0
    # 每只动物在场上停留的时间与同类型的其他动物相同（class_life_ms，按名字；0：未知）
    # 除非它被打掉。消失时间不早于那之前 life_tolerance_ms 且没有击杀特效：超时。
    # 早得多就消失且没有特效：未被看到就被打掉，不计入
    life_tolerance_ms: int = 1000
    # 「龙」（强敌来袭）出现后，场上的大怪小怪最多再停留这么久（游戏给每只挂上倒计时，到点离场）；
    # 本来剩得更少的照旧。它们的出场时长到这里为止
    dragon_stay_ms: int = 5000
    min_vote_share: float = 0.5  # 投票选出的类型必须至少占这么大比例的帧
    max_frame_gap_ms: int = 500  # 帧间隔大于这个值：中间发生了什么未知
    stale_frame_ms: int = 300  # 不对早于这个时间的帧点击
    # 这么多个洞在彼此 scene_change_ms 之内变空，是场景切换，不是逃脱
    scene_change_holes: int = 4
    scene_change_ms: int = 400
    keyframes: KeyframeMode = "all"
    preview_fps: int = 12
    # 保留数据：设备连接期间，屏幕最近 clip_seconds 秒的画面，每秒 clip_fps 帧，保留在
    # 内存中；「保留数据」把它们变成保存位置中的一个视频，以便标注
    clip_seconds: int = 10
    clip_fps: int = 10
    # 低置信度截图：点击期间，带有模型不确定的框（置信度从 lowconf_min 到低于
    # lowconf_max）的帧进入保存位置，以便标注和训练：每个场次一个视频，最多
    # 每 lowconf_gap_s 秒一帧，一个场次 lowconf_max_frames 帧（app.services.whack.lowconf）
    lowconf: bool = True
    lowconf_min: float = 0.15
    lowconf_max: float = 0.50
    lowconf_gap_s: int = 2
    lowconf_max_frames: int = 500
    # 低置信度截图不看这些类型（按名字）：它们的框落在区间里不算拿不准，只有它们拿不准的画面不存，也不占间隔和张数的
    # 名额；因为别的类型存下的画面里，它们的框照样写成待确认的标注（一帧要标全）。默认都看（2026-12-15 加的：当时
    # 保存位置里待确认的 865 张里，有 352 张只是因为「小怪打掉」拿不准才存的）
    lowconf_skip_classes: tuple[str, ...] = ()
    # 不确定的画面：点击期间，记成不确定、原因在 uncertain_reasons 里的动物，它的原始画面（不带框）进入保存位置，
    # 以便标注和训练：每个场次一个视频，一个场次最多 uncertain_max_frames 张（app.services.keep_uncertain_frames）。
    # 和关键帧截图（keyframes）各管各的。「把记录里的放进来」也只放原因选了的，不看开关和上限
    uncertain_frames: bool = True
    uncertain_max_frames: int = 100
    uncertain_reasons: tuple[str, ...] = DEFAULT_UNCERTAIN_REASONS
    # 自动倍率 (app.services.whack.hud)：循环根据游戏自身
    # 控件显示的内容。独自在桌上且有大怪可打时，以 stake_boss 进行，只要余额
    # 允许：余额必须至少是倍率的 stake_bankroll 倍。否则以 stake_low 进行：只要
    # 桌上有其他玩家，或无法判断时，总是如此。高于 stake_low 时只点击
    # 大怪；倍率无法读取时，什么都不点。stake_method：如何更改倍率
    stake_auto: bool = False
    stake_low: int = STAKES[0]
    stake_boss: int = STAKES[1]
    # 龙头在场时用的倍率（2026-12-13 用户定的：龙头出来就用 100 打，以后可以改），不看桌上有没有别人；它和上面
    # 两个谁高谁低都行。比 stake_low 高时同样要余额够 stake_bankroll 倍，不够就退到够得着的一档。游戏里的倍率
    # 比它高时什么都不点，调下来再点
    stake_dragon: int = STAKES[0]
    # 1700 约是半个凯利（2026-12-11 用 14 场、12 万下的余额读数估，其中 1 万下是 1 万档的）：
    # 大怪每花 1 块约回 1.19，凯利是每下押余额的 0.12%，取一半；返还只有估计区间的下限 1.05 时
    # 余额不赚不亏，押满凯利（约 850）就会缩。170 万起押 1,000，1700 万起押 1 万（stake_boss 允许的话）
    stake_bankroll: int = 1700
    # 追分（hud.chased；0：不用，打大怪一直是 stake_boss）：离最近的一条「赚了就停」（stop_gain_wan、stop_gain_pct）
    # 还差多少金币，够得上「倍率 × stake_chase」的最高一档就是打大怪的倍率，不低于 stake_boss；照样要余额够
    # stake_bankroll 倍、不过亏损线。一条「赚了就停」都没设时没有目标，不升档。800 是
    # 2026-12-23 用动态规划挑的：游戏的总回本在 0.98–1.02 之间说不准，它在哪一种下都最多比最好的打法低 2 个点左右
    stake_chase: int = 0
    stake_method: StakeMethod = "arrows"
    class_roles: dict[str, ClassRole] = field(default_factory=lambda: dict(DEFAULT_ROLES))
    class_life_ms: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_LIFETIMES_MS))
    # 大怪从第一次被看到起，等这么久才点它（class_wait_ms，按名字，见 DEFAULT_BOSS_WAITS_MS；0：一出来就点）。
    # 等的时候照常点小怪，自动倍率照常先把倍率调好
    class_wait_ms: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_BOSS_WAITS_MS))

    def role(self, name: str | None) -> ClassRole:
        return self.class_roles.get(name or "", ClassRole.MOLE)

    def life_ms(self, name: str | None) -> int:
        """这个类型的动物在场上停留多久；0：未知。"""
        return self.class_life_ms.get(name or "", 0)

    def wait_ms(self, name: str | None) -> int:
        """这类大怪出来后先等多久才点它；0：一出来就点。"""
        return self.class_wait_ms.get(name or "", 0)

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        data["class_roles"] = {name: role.value for name, role in self.class_roles.items()}
        return data


def _number_ok(name: str, value: Any) -> bool:
    low, high = LIMITS[name]
    return (not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)
            and low <= value <= high)


def lowconf_problem(config: WhackConfig) -> str | None:
    """低置信度截图 的区间为何不是一个区间；是的时候为 None。"""
    if config.lowconf_min >= config.lowconf_max:
        return "低置信度截图：置信度的下限要小于上限"
    return None


def stake_problem(config: WhackConfig) -> str | None:
    """自动倍率 的各个倍率为何不能搭配；可以的时候为 None。"""
    if config.stake_low not in STAKES or config.stake_boss not in STAKES or config.stake_dragon not in STAKES:
        return "自动倍率：倍率只能是 " + "、".join(f"{stake:,}" for stake in STAKES)
    if config.stake_boss < config.stake_low:
        return "自动倍率：打大怪的倍率不能低于平时的倍率"
    return None


def config_problem(config: WhackConfig) -> str | None:
    """这些可调参数为何不能一起保存；可以时为 None。"""
    return lowconf_problem(config) or stake_problem(config)


def uncertain_reasons_of(reasons: Iterable[str]) -> tuple[str, ...]:
    """选了的原因，按 UNCERTAIN_REASONS 的顺序、不重复；不认识的不要。"""
    picked = set(reasons)
    return tuple(reason for reason in UNCERTAIN_REASONS if reason in picked)


def skip_name_ok(name: Any) -> bool:
    return isinstance(name, str) and 0 < len(name) <= MAX_SKIP_NAME


def lowconf_skip_of(names: Iterable[str]) -> tuple[str, ...]:
    """低置信度截图不看的类型：按给的顺序、不重复，最多 MAX_LOWCONF_SKIP 个；空的和太长的名字不要。不管现在的模型
    有没有这一类（换了模型以后可能又有了）。"""
    return tuple(dict.fromkeys(name for name in names if skip_name_ok(name)))[:MAX_LOWCONF_SKIP]


def with_default_roles(roles: dict[str, ClassRole]) -> dict[str, ClassRole]:
    """给出的作用，以及它们没有列出的每个类别的默认作用（在作用保存之后模型
    新增的类别）。"""
    return {**DEFAULT_ROLES, **roles}


def with_default_lifetimes(lifetimes: dict[str, int]) -> dict[str, int]:
    """给出的存活时长（其中 0：未知），以及它们没有列出的每个类型的默认存活时长。"""
    return {**DEFAULT_LIFETIMES_MS, **lifetimes}


def lifetime_ok(value: Any) -> bool:
    return (not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)
            and 0 <= value <= MAX_LIFETIME_MS)


def with_default_waits(waits: dict[str, int]) -> dict[str, int]:
    """给出的等待时间，以及它们没有列出的每类大怪的默认等待时间。"""
    return {**DEFAULT_BOSS_WAITS_MS, **waits}


def wait_ok(value: Any) -> bool:
    return (not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)
            and 0 <= value <= MAX_BOSS_WAIT_MS)


def small_payout(slot: int, class_name: str | None, effect_role: str | None) -> float | None:
    """洞里的一只小怪带着我们的击杀特效时，它的倍数（SMALL_PAYOUTS）；别的，以及表里没有的类别，为 None。
    记成不确定的也算（和大怪一样）：特效是我们的，这一只就是我们打掉的，说不准的只是用了几下。"""
    if slot < 0 or effect_role != ClassRole.KILL_SELF.value:
        return None
    odds = SMALL_PAYOUTS.get(class_name or "")
    return None if odds is None else float(odds)


def config_from_json(data: Any, base: WhackConfig | None = None) -> WhackConfig:
    """从解析后的 JSON 对象得到的配置；缺失或超出范围的值保留 base 的。"""
    base = base or WhackConfig()
    if not isinstance(data, dict):
        return base
    changes: dict[str, Any] = {}
    for item in fields(WhackConfig):
        if item.name not in data:
            continue
        value = data[item.name]
        if item.name == "class_roles":
            if isinstance(value, dict):
                roles = {}
                for name, role in value.items():
                    try:
                        roles[str(name)] = ClassRole(role)
                    except ValueError:
                        logger.warning("忽略类别 %r 的作用 %r：没有这一种", name, role)
                changes["class_roles"] = with_default_roles(roles)
        elif item.name == "class_life_ms":
            if isinstance(value, dict):
                lifetimes = {}
                for name, life in value.items():
                    if lifetime_ok(life):
                        lifetimes[str(name)] = int(life)
                    else:
                        logger.warning("忽略类别 %r 的出场时长 %r：不对或超出范围", name, life)
                changes["class_life_ms"] = with_default_lifetimes(lifetimes)
        elif item.name == "class_wait_ms":
            if isinstance(value, dict):
                waits = {}
                for name, wait in value.items():
                    if wait_ok(wait):
                        waits[str(name)] = int(wait)
                    else:
                        logger.warning("忽略类别 %r 的等待时间 %r：不对或超出范围", name, wait)
                changes["class_wait_ms"] = with_default_waits(waits)
        elif item.name == "keyframes":
            if value in ("all", "uncertain", "none"):
                changes["keyframes"] = value
        elif item.name == "uncertain_reasons":
            if isinstance(value, list) and all(isinstance(reason, str) for reason in value):
                unknown = sorted(set(value) - set(UNCERTAIN_REASONS))
                if unknown:
                    logger.warning("忽略参数 uncertain_reasons 里不认识的原因 %s", unknown)
                changes["uncertain_reasons"] = uncertain_reasons_of(value)
            else:
                logger.warning("忽略无效的参数 uncertain_reasons=%r", value)
        elif item.name == "lowconf_skip_classes":
            if isinstance(value, list) and all(isinstance(name, str) for name in value):
                names = lowconf_skip_of(value)
                if len(names) != len(set(value)):
                    logger.warning("参数 lowconf_skip_classes=%r 里有几个没用上：名字不对，或者太多了", value)
                changes["lowconf_skip_classes"] = names
            else:
                logger.warning("忽略无效的参数 lowconf_skip_classes=%r", value)
        elif item.name in ("lowconf", "stake_auto", "uncertain_frames"):
            if isinstance(value, bool):
                changes[item.name] = value
            else:
                logger.warning("忽略无效的参数 %s=%r", item.name, value)
        elif item.name in ("stake_low", "stake_boss", "stake_dragon"):
            if not isinstance(value, bool) and value in STAKES:
                changes[item.name] = int(value)
            else:
                logger.warning("忽略无效的参数 %s=%r：不是游戏里有的倍率", item.name, value)
        elif item.name == "stake_method":
            if value in STAKE_METHODS:
                changes["stake_method"] = value
            else:
                logger.warning("忽略无效的参数 stake_method=%r", value)
        elif item.name in LIMITS and _number_ok(item.name, value):
            changes[item.name] = float(value) if isinstance(base.__getattribute__(item.name), float) else int(value)
        else:
            logger.warning("忽略无效的参数 %s=%r", item.name, value)
    if data.get("boss_wait_ms"):  # 12-12 改成按类的 class_wait_ms 之前，等待是所有大怪一个值
        logger.warning("忽略参数 boss_wait_ms=%r：大怪的等待时间现在按类别设（class_wait_ms）", data["boss_wait_ms"])
    config = replace(base, **changes)
    if lowconf_problem(config) is not None:  # 各自在范围内，但合起来不是一个区间
        logger.warning("忽略低置信度截图的区间 %s–%s：下限要小于上限", config.lowconf_min, config.lowconf_max)
        config = replace(config, lowconf_min=base.lowconf_min, lowconf_max=base.lowconf_max)
    if stake_problem(config) is not None:  # 各自是一个倍率，但大怪的那个低于通常的那个
        logger.warning("忽略自动倍率的两档 %s 和 %s：打大怪的不能低于平时的", config.stake_low, config.stake_boss)
        config = replace(config, stake_low=base.stake_low, stake_boss=base.stake_boss)
    return config


@dataclass(frozen=True, slots=True)
class Hole:
    """站在这个洞里的地鼠的底部中央在哪里，以帧的比例表示。"""

    x: float
    y: float


BossRegions = tuple[tuple[int, ...], ...]

# 大怪在 3-4-3 棋盘上可以站的位置，以它覆盖的洞表示（从 0 开始；页面上的洞 1·4·5、2·5·6 和 3·6·7
# ）：左、中、右。中间的与两侧各共享一个洞，因此那里的大怪
# 只能单独站；左边一个和右边一个可以同时站。
DEFAULT_BOSS_REGIONS: BossRegions = ((0, 3, 4), (1, 4, 5), (2, 5, 6))
MAX_BOSS_REGIONS = 8


def default_boss_regions(holes: int) -> BossRegions:
    """有这么多个洞的棋盘的大怪区域：十个洞时为 3-4-3 的那些，否则没有（那时每只大怪
    都归到一个大怪槽位）。"""
    return DEFAULT_BOSS_REGIONS if holes == len(DEFAULT_HOLE_POINTS) else ()


def boss_regions_problem(regions: Any, holes: int) -> str | None:
    """这些大怪区域为何不适合有这么多个洞的棋盘；适合时为 None。"""
    if not isinstance(regions, (list, tuple)) or len(regions) > MAX_BOSS_REGIONS:
        return f"大怪位置最多 {MAX_BOSS_REGIONS} 个"
    for region in regions:
        if not isinstance(region, (list, tuple)) or not region:
            return "每个大怪位置要列出它占的洞"
        if not all(isinstance(hole, int) and not isinstance(hole, bool) and 0 <= hole < holes for hole in region):
            return f"大怪位置里的洞号要在 0–{holes - 1} 之间"
        if len(set(region)) != len(region):
            return "一个大怪位置里的洞号重复了"
    return None


@dataclass(frozen=True, slots=True)
class Holes:
    frame_width: int  # 校准时所用的帧；另一种形状的屏幕需要重新校准
    frame_height: int
    radius: float  # 以帧高为单位：地鼠属于这个距离内最近的洞
    points: tuple[Hole, ...]
    boss_regions: BossRegions = ()  # 大怪可以站的每个位置所覆盖的洞

    def aspect_matches(self, width: int, height: int, tolerance: float = 0.03) -> bool:
        if width <= 0 or height <= 0:
            return False
        ours = self.frame_width / self.frame_height
        return abs(width / height - ours) <= tolerance * ours

    def to_json(self) -> dict[str, Any]:
        return {
            "frame_width": self.frame_width, "frame_height": self.frame_height, "radius": self.radius,
            "points": [{"x": p.x, "y": p.y} for p in self.points],
            "boss_regions": [list(region) for region in self.boss_regions],
        }


def holes_from_json(data: Any) -> Holes | None:
    try:
        points = tuple(Hole(float(p["x"]), float(p["y"])) for p in data["points"])
        holes = Holes(int(data["frame_width"]), int(data["frame_height"]), float(data["radius"]), points)
    except (KeyError, TypeError, ValueError):
        return None
    if holes.frame_width <= 0 or holes.frame_height <= 0 or not 0 < holes.radius <= 1:
        return None
    if not all(0 <= p.x <= 1 and 0 <= p.y <= 1 for p in points):
        return None
    regions = data.get("boss_regions") if isinstance(data, dict) else None
    if regions is None:  # 在有大怪区域之前写出的
        return replace(holes, boss_regions=default_boss_regions(len(points)))
    problem = boss_regions_problem(regions, len(points))
    if problem is not None:
        logger.warning("忽略洞位里的大怪位置：%s", problem)
        return replace(holes, boss_regions=default_boss_regions(len(points)))
    return replace(holes, boss_regions=tuple(tuple(region) for region in regions))


# 训练视频中录制的游戏（2340 × 1080 手机，3-4-3 洞）；其他屏幕需要校准
DEFAULT_HOLE_POINTS = (
    Hole(0.3203, 0.3699), Hole(0.5023, 0.3666), Hole(0.6859, 0.3666),
    Hole(0.2445, 0.5574), Hole(0.4141, 0.5557), Hole(0.5914, 0.5557), Hole(0.7617, 0.5557),
    Hole(0.2891, 0.7466), Hole(0.5023, 0.7416), Hole(0.7133, 0.7449),
)
DEFAULT_HOLES = Holes(frame_width=1280, frame_height=592, radius=0.09, points=DEFAULT_HOLE_POINTS,
                      boss_regions=DEFAULT_BOSS_REGIONS)


class ConfigFiles:
    """数据目录中的 config.json、holes.json 和 flows.json（动作和触发条件）；整体写入，然后重命名
    （绝不会写一半）。hud.json，如果有人放了一个在那里，说明在另一种形状的屏幕上游戏的控件在哪里
    （见 app.services.whack.hud）；它只被读取。notify.json 是通知的设置（发到飞书的哪个会话、哪几种要发，见
    app.services.whack.notify）：和 config.json 分开，恢复默认参数不动它。remote.json 是飞书机器人的设置
    （凭据、允许的人，app.services.whack.remote），也一样分开存。replay_plans.json 是「来财复盘」里存的倍率方案
    （app.services.whack.stake_rules）：只用于重放，引擎不读它。"""

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def _read(self, name: str) -> Any:
        """文件里的 JSON；没有这个文件、读不了、内容坏了（后两样记入日志）：None。"""
        try:
            return self._load(name)
        except OSError as exc:
            logger.warning("读不了 %s：%s", self.directory / name, exc)
            return None

    def _load(self, name: str) -> Any:
        """同 _read，只是文件在、但读不了的时候（被别的程序占着、没有权限）抛出 OSError。"""
        path = self.directory / name
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except ValueError as exc:
            logger.warning("读不了 %s：%s", path, exc)
            return None

    def _write(self, name: str, data: Any) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / name
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, path)

    def load_config(self) -> WhackConfig:
        return config_from_json(self._read("config.json"))

    def save_config(self, config: WhackConfig) -> None:
        self._write("config.json", config.to_json())

    def load_holes(self) -> Holes:
        data = self._read("holes.json")
        return DEFAULT_HOLES if data is None else (holes_from_json(data) or DEFAULT_HOLES)

    def save_holes(self, holes: Holes) -> None:
        self._write("holes.json", holes.to_json())

    def load_hud(self) -> Hud:
        data = self._read("hud.json")
        return DEFAULT_HUD if data is None else (hud_from_json(data) or DEFAULT_HUD)

    def load_notify(self) -> Any:
        """通知的设置，照文件里写的原样给出（没有这个文件为 None）；怎么解释见 app.services.whack.notify。"""
        return self._read("notify.json")

    def save_notify(self, data: dict[str, Any]) -> None:
        """第一版的 notify.json（往飞书群自定义机器人的 Webhook 发，里面填着地址和签名密钥）第一次被盖掉之前，
        原样另存为 notify.v1.json：新的格式里没有那两项，要回到旧版本的程序时地址还找得到。"""
        backup = self.directory / "notify.v1.json"
        if not backup.exists():
            old = self._read("notify.json")
            if isinstance(old, dict) and old.get("feishu_webhook"):
                shutil.copyfile(self.directory / "notify.json", backup)
        self._write("notify.json", data)

    def load_remote(self) -> Any:
        """飞书机器人的设置，照文件里写的原样给出（没有这个文件为 None）；怎么解释见 app.services.whack.remote。"""
        return self._read("remote.json")

    def save_remote(self, data: dict[str, Any]) -> None:
        self._write("remote.json", data)

    def load_replay_plans(self) -> Any:
        """「来财复盘」里存的倍率方案，照文件里写的原样给出（没有这个文件为 None）；怎么解释见
        app.services.whack.stake_rules.plans_from_json。文件在但这一刻读不了：抛出 OSError，不当成一个方案都没有。
        页面存方案是读出来、改一个、整份存回去，当成没有就把原来的都冲掉了。"""
        return self._load("replay_plans.json")

    def save_replay_plans(self, data: dict[str, Any]) -> None:
        self._write("replay_plans.json", data)

    def load_flows(self) -> tuple[list[Flow], list[Trigger]]:
        """动作和绑定它们的触发条件。"""
        return flows_from_json(self._read("flows.json"))

    def save_flows(self, flows: Sequence[Flow], triggers: Sequence[Trigger]) -> None:
        """第一版的 flows.json（触发条件写在流程里）第一次被盖掉之前，原样另存为
        flows.v1.json：旧版本的程序读不了新的格式。"""
        backup = self.directory / "flows.v1.json"
        if not backup.exists() and is_legacy(self._read("flows.json")):
            shutil.copyfile(self.directory / "flows.json", backup)
        self._write("flows.json", flows_to_json(flows, triggers))
