"""按洞和按大怪位置的状态机：什么在哪里、何时出现和消失，以及如何结束。

纯逻辑，没有线程也没有 I/O：带有检测结果的帧进入，已判定的动物出来。
引擎只从它的循环线程调用它。时间是 time.perf_counter() 的秒。

小怪站在一个洞里：slot 0, 1, 2 … 是按阅读顺序排列的洞（页面上是 1, 2, 3 …）。
大怪覆盖三个洞，站在几个位置之一，即洞的大怪区域
（3-4-3 棋盘上是洞 1·4·5、2·5·6 和 3·6·7）：按该顺序为 slot -2, -3, -4 …。共享一个
洞的位置绝不会同时有两只大怪，因此在那里看到的大怪归到已被占用的位置；大怪
站在某处时，在它的洞里看到的小怪不被跟踪。没有大怪区域的洞把每只
大怪都送到唯一的大怪 slot -1。每个 slot 运行

    EMPTY ──(在 appear_ms 内的 appear_frames 帧中被看到)──▶ CONFIRMED ──(第一次点击)──▶ HITTING
      ▲                                                          │                         │
      │                                        (在 vanish_ms 内的 vanish_frames 帧中未被看到)
      │                                                          ▼                         ▼
    COOLDOWN ◀──────────────(cooldown_ms 内没有新情况)─────── ENDED (等待结果)

被打倒的大怪处于 BEATEN：不再被点击，等待它的奖励，即使它再次短暂
出现也一样。消失的动物在待定列表中等待它的结果，而它的 slot 可能已经
显示下一只；在那之前在它的位置看到的同类型大怪，就是那只大怪回来了。

大怪消失时它的「X打掉」在它所站的位置，就算被打倒：在那里（或从那里飘走）
被看到的时间不早于大怪最后被看到之前 _FALL_WAIT_S，或在那之后不久首次在那里被看到。在
继续站着的大怪身上的「X打掉」不会打倒任何东西：模型时不时会把正在出现或站着的大怪
读成它的「X打掉」（在录制的游戏中，475 只大怪里至少有 30 只因此被放弃，其中 9 只在
它们的前半秒内）。这样的大怪只是暂时不被理会（它可能正在倒下：迹象还在时不点击，
最多 _FALL_WAIT_S）。被当作已打倒、却又在它的位置上站了
_STOOD_UP_S 的大怪并没有被打倒，或者它那个类型的另一只立即出现在那里：它会被再次点击，并且不计入
（stood_up）。而在大怪已经在场上待满它的整个存活时长时才首次出现的「X打掉」，是大怪
回去了：它超时了。

模型也可能在一帧中把站着的大怪读到两次，一次是 X，一次是几乎在同一个框上的它的「X打掉」。
那是站着的 X：在任何东西查看这一帧之前，「X打掉」就被丢弃（dedupe），无论模型对两者中的
哪一个更确定。

同一类型的每只动物在场上停留的时间相同（它的存活时长，class_life_ms），除非它被打掉：从首次
看到它起计时，到点（due）它自己回去。「龙」（「强敌来袭」的横幅）一出现，游戏给场上每只动物挂上
倒计时：它们最多再停留 dragon_stay_ms，本来剩得更少的照旧；横幅出现后、倒计时结束之前出来的
也一样（t_rush）。

龙头。动物退场之后龙进场，模型把它身上要打的地方认成「龙头」。它不站在洞里，也不占大怪位置：有自己的
槽位 DRAGON_SLOT（模型认识这一类才有），其余和大怪一样跟踪：出来后按 class_wait_ms 先等再点，点击数照常
记。它只在横幅之后出来：横幅是 _DRAGON_HEAD_S 以内确认的，或者已经在跟着一只龙头，认出的才算；没看到
横幅时（连上设备时龙已经在场），只有场上没有别的动物才算（_dragon_due）。横幅的倒计时不管它，奖励页
挡住之后再看到的也还是它（一次只有一条龙）。它没有自己的「打掉」「奖励」「被抢」：我们打掉它，屏幕上
直接弹出「奖励结算」。一页奖励页从结算开始（前面没有大怪的奖励，这一页里也没认出过钥匙），而龙头在
那之前 _DRAGON_SETTLE_S 以内还看得到、我们点过它，这个结算就是它的（_slay_dragon）：算我们打掉的，
到这一页结束屏幕上是它的奖励页（paying），牌子上的数记到它头上。没等到结算就不见了的，和没被打倒的
大怪一样按存活时长判：到了算超时，没到的不计入（vanished_early / hidden；奖励页挡着时不见的算被抢）。

结果（我们打掉的和被抢的都是 killed，由 effect_role 区分：kill_self / kill_other）：

    小怪    killed    它的击杀特效首次出现在它最后一个框内，时间在它最后被看到之前的
                      effect_lead 到它消失之后的 effect_wait 之间：「小怪打掉」是我们的，「小怪被抢」
                      是别人的
            stolen    奖励页挡住棋盘时不见了，奖励页结束时它的存活时长还没到，也没有击杀特效：
                      奖励页期间我们点不了，是别人打掉的（kill_other，没有证据类别）
            escaped   超时：它的存活时长到了时（不早于那之前 life_tolerance）消失，或洞里出现了
                      另一只动物，并且到那时没有击杀特效。对于没有存活时长的
                      类型：没有击杀特效就消失
    大怪    killed    它的奖励（「X奖励」）来了：我们的。无论大怪站在哪里，奖励都大大地显示在
                      屏幕中央（白熊的在它站的地方），因此它按类型归给等待它的大怪：被打倒的那只，
                      否则可能正在倒下的那只，否则该类型唯一的那只。只归给奖励出来之前
                      我们点过的大怪：一下都没点过的不是我们打倒的（被读成「X奖励」的是别的画面）。
                      隔了一会儿又认出来的同一类奖励还是刚才那个，只有又一只被打倒的同类能领它
            stolen    被打倒后，在关于它的最后一个迹象（它自己，或它飘走的「X打掉」）之后的
                      reward_wait 内没有奖励，或者另一只动物先出现在它的位置上。有自己的
                      被抢类别的大怪（「白熊被抢」）只凭那个类别算被抢。没被打倒、在奖励页
                      挡住棋盘时不见了的，奖励页结束后 reward_wait 内也没有奖励，而它的存活时长
                      还没到，也算被抢
            escaped   超时：它的存活时长到了时没有被打倒就消失，然后它的位置上出现了
                      另一只动物，或者 reward_wait 过去了

奖励流程。我们打倒一只大怪之后依次是：它的「X打掉」（棋盘还亮着）→ 它的奖励「X奖励」→「奖励结算」
（压暗的棋盘上显示赢了多少；狮子、牛魔王、火焰鸟、腾蛇共用这一个类别，「钥匙奖励」后面也是它）→
棋盘回来。白熊和龙龟的奖励后面没有结算（NO_SETTLEMENT）：奖励一消失棋盘就回来。白熊的奖励（被抢
也一样）就在它站的地方演，跳起来砸三下；模型有时把开头那一跳读成白熊本身，那是它的奖励动画，不是
新来的一只，不跟踪也不点（_encore）。白熊、龙龟的奖励过去约 0.7 s 之后，左下角头像旁边冒出一块小牌子
（「白熊龙龟结算」），写着它赢了多少，停 1 s 左右；它不挡棋盘，照常点。牌子是等着它的那些里最早的那只的：
我们打掉的白熊或龙龟，奖励在牌子冒出来之前 _PLAQUE_WAIT_S 以内最后被认出（plaque_paying），引擎凭这个把
牌子上的数记到它头上。模型不认识这一类时，白熊、龙龟按默认倍数记（reads_plaques）。我们点过的大怪
被打倒（或可能正在倒下）之后、它的结果出来之前，什么都不点（reward_due）：奖励页随时会出来，
尽管棋盘还亮着（「龙龟打掉」和「龙龟奖励」之间有将近 1 s 是这样）。没点过的大怪不算：打倒它的
不是我们，奖励不会来。从一只大怪的奖励出来到这一页结束，屏幕上是它的奖励页（paying）：结算牌子
（settlement）上写着的金币是它赢的，引擎凭这个把读到的数记到它头上（app.services.whack.payout）。
单独出来的结算不属于谁。

随机奖励（「钥匙奖励」：每一下攻击都有一点机会得到）。钥匙先在亮着的棋盘上飞一会儿，接着是宝库开奖
的那一页（三档奖：小奖、大奖、巨奖；模型也把这一页认成「钥匙奖励」），开出来以后是写着开出多少的
「奖励结算」，然后棋盘回来。钥匙被认出 _BONUS_FRAMES 帧算一次（Bonus，场次中的交给引擎记下来：
take_bonuses）；中间认不出的一小会儿（不超过 _BONUS_GAP_S），或者一直还在同一个奖励页里，都还是这一次。
钥匙在这一页里被认出过、又比这一页里大怪的奖励晚，这一页就是它的宝库开奖（bonus_paying）：结算牌子上
的数是宝库开出的，引擎记到这一次头上。

奖励页（遮挡）。屏幕上有奖励（大怪的「X奖励」、像「钥匙奖励」这样的额外奖励，或它们后面的
「奖励结算」）时，屏幕不接受点击，被它遮住的东西与已经消失的东西无法区分：什么都不点，期间没有
被看到的动物也不算消失。后面还有结算的奖励消失之后，最多再等 _SETTLE_WAIT_S 看结算出不出来，
其间仍算奖励页（两者之间屏幕暗着，什么都认不出）；结算出来过，奖励页就到它消失为止。除此之外，
什么都认不出的画面就是棋盘上什么都没有。不认识「奖励结算」的模型（旧模型）认不出这最后一段：
对它，认不出奖励以后、棋盘上又看到动物之前仍算奖励页（最多 _PAGE_S；露出来过的棋盘再空，是上面
的动物走了）。有的奖励页出来之前屏幕先暗一下（腾蛇）：在它出来之前 _DIM_S 以内、和整个棋盘一起
不见的动物是被它挡住了，放回原位（_bring_back）；棋盘还看得到时不见的，是它自己走了。奖励页
结束后，在它的位置上、同一类型的是同一只动物，接着点、接着数（除非此后它的存活时长已到：那时
它是它那个类型的另一只）；不见了的是在中间某个时候离开的：存活时长到了算超时（此后才出现的击杀
特效不是它的，是它的洞里后来那只的），没到算被抢。大怪等奖励的
时间从奖励页结束算起：那之前它的奖励出不来。紧接着首次被看到的那只是在遮挡下的某处出现的，
因此它可能比看起来更老：它的存活时长从遮挡开始时算起（它的 floor）。在屏幕上做别的事的流程
同样遮住棋盘，但不压暗它：其间不见了、存活时长又没到的记为不确定（hidden）。场景切换
（几个洞同时变空）是事后发现的遮挡：它的动物在它们还可能在场的时间内
可能回来，棋盘重新显示时首次看到的内容从切换时算起。

流程（app.services.whack.flows）。在屏幕上做别的事的流程在运行期间遮住棋盘
（hold, release），就像奖励一样。离开棋盘的流程（切换房间）会判定其上的东西和
等待结果的东西（leave）：下一个棋盘首次被看到时显示的内容，从不知何时起就已在场上
（started_midway）。

不确定，附带原因：帧缺失（frame_gap）、几个洞同时变空且没有回来
（scene_change）、证据介于两只动物之间（contested_effect）、没有明确的类型（type_unclear）、没有我们的点击
就被打掉（no_clicks）、点击失败（tap_failed）、小怪的一次点击落在奖励上并且之后还有更多点击
（tap_blocked；大怪要挨几十下，差这一下不要紧，照常记）、只在达到点击上限且点击停止之后才被打掉，因此不知道
需要多少次点击（max_clicks；在上限处超时的那只就是超时）、在场次开始之前就在那里
（started_midway；流程来到的棋盘上也一样。被我们打掉的照常计入，除非它的点击可能不全：上一场点过它，
或者连上设备时、流程来到棋盘时它已经在，之前点没点过不知道）、场次结束时仍在那里（stopped；之前已经消失、
结束后又回来的也一样）、在存活时长到之前没有击杀特效就消失
（vanished_early）、在流程遮住屏幕时这样消失或它的击杀特效可能被遮住了，或者属于没有
存活时长的类型而屏幕被遮住过（hidden）、被打倒的大怪既没有得到它的奖励也没有得到它自己的被抢类别
（boss_unresolved）、被当作已打倒却又在它的位置上站着的大怪（stood_up）、流程离开时在棋盘上或
等待结果的（left）。较旧的记录还有 reward_block：奖励显示时仍在那里。

它的类型是在它的大多数帧中看到的类别。一只动物被另一只无间隔地替换（洞里
换了动物）时，另一只稳定之后它就结束：switch_ms 内 switch_frames 帧。
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np

from app.clients.detector import Detection
from app.core.enums import ClassRole, HoleState, MoleOutcome
from app.services.whack.config import (
    BOSS_SUFFIXES,
    DRAGON,
    DRAGON_HEAD,
    NO_SETTLEMENT,
    PLAIN_SETTLEMENT,
    SETTLEMENT,
    Holes,
    WhackConfig,
)

BOSS_SLOT = -1  # 洞没有大怪区域时，每只大怪
# 「龙头」的槽位：它不站在哪个大怪位置上（大怪位置是 -1，或 -2 … -9），不覆盖洞。小于 0，所以到处都和大怪
# 一样算（点击数、记录、统计里的「大怪」）
DRAGON_SLOT = -100
Box = tuple[float, float, float, float]  # x1, y1, x2, y2，以帧的比例表示

# 动物为何不确定（mole_events.reason）
FRAME_GAP = "frame_gap"
SCENE_CHANGE = "scene_change"
CONTESTED_EFFECT = "contested_effect"
TYPE_UNCLEAR = "type_unclear"
NO_CLICKS = "no_clicks"
TAP_FAILED = "tap_failed"
TAP_BLOCKED = "tap_blocked"
MAX_CLICKS = "max_clicks"
STARTED_MIDWAY = "started_midway"
STOPPED = "stopped"
VANISHED_EARLY = "vanished_early"
HIDDEN = "hidden"
REWARD_BLOCK = "reward_block"  # 仅旧记录：奖励出现时仍在
BOSS_UNRESOLVED = "boss_unresolved"
STOOD_UP = "stood_up"  # 被认为已打倒、却又在原位站着的大怪
LEFT = "left"  # 它在场或等待结果期间，流程离开了棋盘（切换了房间）
REASONS = (FRAME_GAP, SCENE_CHANGE, CONTESTED_EFFECT, TYPE_UNCLEAR, NO_CLICKS, TAP_FAILED, TAP_BLOCKED, MAX_CLICKS,
           STARTED_MIDWAY, STOPPED, VANISHED_EARLY, HIDDEN, REWARD_BLOCK, BOSS_UNRESOLVED, STOOD_UP, LEFT)

KILL_ROLES = (ClassRole.KILL_SELF, ClassRole.KILL_OTHER)  # 小怪的击杀特效
BOSS_EFFECT_ROLES = (ClassRole.BOSS_HIT, ClassRole.BOSS_REWARD, ClassRole.BOSS_STOLEN)
EFFECT_ROLES = KILL_ROLES + BOSS_EFFECT_ROLES + (ClassRole.BONUS,)
TARGET_ROLES = (ClassRole.MOLE, ClassRole.BOSS)
COVER_ROLES = (ClassRole.BOSS_REWARD, ClassRole.BONUS)  # 在屏幕上：它不接受点击，并遮住棋盘

_EFFECT_TRACK_S = 0.5  # 这么长时间没看到的特效算消失；之后再看到时，是另一个
_EFFECT_STEP = (1.5, 3.0)  # 特效每帧最多移动它自身宽度 / 高度的这么多（它向上飘）
_CLEAR_WINNER = 0.7  # 特效离某只地鼠比离下一只近这么多时，属于那只地鼠
_TAP_WAIT_S = 2.0  # 动物在被判定之前，最多等正在进行的点击这么久
_REWARD_GRACE_S = 0.3  # 奖励最后被看到之后这么久，屏幕重新接受点击，并显示棋盘
# 后面还有「奖励结算」的奖励最后被看到之后，最多等这么久看结算出不出来，其间仍算奖励页：两者之间
# 屏幕暗着，什么都认不出（标注的录制里，牛魔王的转盘和它的结算之间有 0.2–0.6 s）
_SETTLE_WAIT_S = 1.0
# 有的奖励页出来之前屏幕先暗一下：在它首次被认出之前这么久以内、和整个棋盘一起不见的动物是被它
# 挡住了，不是走了（标注的录制里，「腾蛇打掉」和「腾蛇奖励」之间有 0.3–0.6 s 什么都认不出）
_DIM_S = 1.0
# 模型不认识「奖励结算」时（旧模型）：认不出奖励以后、棋盘上又看到动物之前，最多这么久还算奖励页。
# 火焰鸟的奖励页最后有 5.7 s 压暗的「奖励结算」，那样的模型认不出它，也看不到下面的动物（第 13 次的录制）
_PAGE_S = 15.0
_DRAGON_FRAMES = 2  # 「龙」在这么多帧中被看到才算来了
_DRAGON_GAP_S = 1.0  # 这么久没看到「龙」之后再看到它，是新的一次
# 「龙」（横幅）确认之后这么久以内认出的「龙头」算数：12-13 标注的录制里，横幅之后约 10 s 龙头第一次被认出，
# 之后龙在场约 50 s（用户给的数；有一段录制里至少 52 s）。已经在跟着的那只不受这个限制
_DRAGON_HEAD_S = 120.0
# 龙头最后被看到之后，它的「奖励结算」最晚这么久出来才是它的；不见了的龙头也至少等这么久才判定。12-13 标注的
# 两段录制里，龙头的最后一帧和结算的第一帧相邻（抽帧间隔 0.33 s）
_DRAGON_SETTLE_S = 3.0
# 我们打掉的龙头的结算页过去之后这么久以内认出的「龙头」，是它退场的样子，不跟踪（结算牌子后面龙还在）
_DRAGON_GONE_S = 2.0
# 奖励首次被看到之前这么久的点击可能已经落在它上面：显示它的帧来晚了
_BLOCK_LEAD_S = 0.15
_UNSEEN_KEEP_S = 180.0  # 遮挡会记住这么久：比任何动物在场并等待的时间都长
# 「X打掉」会打倒它所在位置站着的大怪，它至少要有大怪宽度的这么多：之后飘走的那个小的
# 不是被打倒的那个类型的另一只大怪
_HIT_WIDTH = 0.4
# 同一帧中看到的「X打掉」和 X 重叠至少这么多（交并比）时，是一只
# 大怪被读到两次。大怪可能同时站立的两个大怪位置绝不会重叠这么多
_SAME_BOX = 0.6
# 正在倒下的大怪在一段时间内仍会被读成它自己：在它的「X打掉」首次出现之后最多 1.2 s，在
# 录制的游戏（误判的那些持续站了 5 s 及以上）。因此在它的
# 「X打掉」最后被看到之后不晚于这么久就消失的大怪是倒下了；并且大怪身上有这个迹象时不被点击，最多这么久：
# 在站着的大怪身上停留更久的迹象是误读，点击继续
_FALL_WAIT_S = 1.5
# 被当作已打倒、却在它的位置上又站了这么久、身上没有它的「X打掉」的大怪，
# 没有被打倒：被打倒的只会再出现一会儿
_STOOD_UP_S = 2.0
_REPEAT_S = 5.0  # 间隔之后这么长时间之内再次看到的奖励或被抢类别是同一个：只有又一只被打倒的同类能领它
# 刚领了奖励（或被抢）的大怪站过的位置上，它的奖励最后被看到之后这么久以内看到的它那个类型，是它的奖励
# 动画（_encore）。第 22–27 次里，被读成白熊的那一跳最晚在奖励最后被认出后 0.65 s 结束；而奖励动画结束
# 后约 1 s，那个位置上就可能出来下一只大怪（别的类型，最早在奖励首次出现后 5.0 s）
_ENCORE_S = 2.0
# 白熊、龙龟的奖励最后被认出之后，「白熊龙龟结算」最晚这么久首次被认出，才是它的牌子。12-11 标注的录制里
# 隔 0.7–0.8 s（中间的帧删掉了的片段最多 1.5 s）；牌子刚冒出来的那一两帧很小，模型可能认不出
_PLAQUE_WAIT_S = 3.0
# 「白熊龙龟结算」这么久没被认出，就是没了：再认出来的是下一块。一块牌子停 0.8–1.3 s（标注的录制），中间
# 认不出一两帧还是这一块
_PLAQUE_GAP_S = 0.5
# 随机奖励（钥匙）在这么多帧中被认出才算来了一次：一两帧的误读不算。标注的录制里，钥匙光是飞过就有 2 s 以上
_BONUS_FRAMES = 3
# 随机奖励这么久没被认出之后再被认出，是又一次。同一次里中间会有一小会儿认不出：钥匙飞着时有 0.5 s 左右
# 认不出（标注的录制），宝库开奖那一页出来之前也可能有
_BONUS_GAP_S = 5.0
# 连上设备后这么久以内就认出的动物，当作连上时它已经在：之前（上一次连接里）点没点过它不知道
_ARRIVE_S = 1.0


def region_slot(index: int) -> int:
    """第 index 个大怪区域的槽位：-2, -3, -4 …"""
    return -2 - index


def _center(box: Box) -> tuple[float, float]:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def _inside(x: float, y: float, box: Box, margin: float) -> bool:
    width, height = box[2] - box[0], box[3] - box[1]
    return (box[0] - margin * width <= x <= box[2] + margin * width
            and box[1] - margin * height <= y <= box[3] + margin * height)


def _distance(x: float, y: float, box: Box) -> float:
    """(x, y) 离 box 中心有多远，以 box 的尺寸为单位：0.5 是它的边缘。"""
    cx, cy = _center(box)
    return math.hypot((x - cx) / max(box[2] - box[0], 1e-6), (y - cy) / max(box[3] - box[1], 1e-6))


def _box_of(found: Detection) -> Box:
    return found.x1, found.y1, found.x2, found.y2


def _overlap(a: Box, b: Box) -> float:
    """两个框的交并比：分离时为 0，相同时为 1。"""
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])
    if width <= 0 or height <= 0:
        return 0.0
    both = width * height
    return both / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - both)


@dataclass(frozen=True, slots=True)
class Region:
    """大怪可以站的位置：它的槽位、它覆盖的洞，以及它的中心（帧的比例）。"""

    slot: int
    holes: tuple[int, ...]
    x: float
    y: float


def regions_of(holes: Holes) -> list[Region]:
    """这些洞的大怪槽位：每个大怪区域一个，没有大怪区域时为唯一的大怪槽位。"""
    regions = []
    for index, members in enumerate(holes.boss_regions):
        points = [holes.points[hole] for hole in members if 0 <= hole < len(holes.points)]
        if points:
            regions.append(Region(slot=region_slot(index), holes=tuple(members),
                                  x=sum(p.x for p in points) / len(points), y=sum(p.y for p in points) / len(points)))
    return regions or [Region(slot=BOSS_SLOT, holes=(), x=0.5, y=0.5)]


@dataclass(frozen=True, slots=True)
class Seen:
    """一个检测结果，在它被做出的那一帧中。"""

    class_id: int
    confidence: float
    box: Box


@dataclass(slots=True)
class Click:
    """对一只动物的一次点击；点击完成后填入 t_down、t_up 和 ok。"""

    slot: int
    x: float  # 所瞄准的那一帧的像素
    y: float
    width: int
    height: int
    frame_seq: int
    t_frame: float  # 那一帧到达的时间
    t_sent: float  # 点击被下令的时间
    t_down: float | None = None
    t_up: float | None = None
    ok: bool | None = None  # 进行中时为 None
    error: str | None = None
    stake: int | None = None  # 点击的花费，按下令时游戏显示的；None：未读取
    balance: int | None = None  # 在它之前最后读到的我们的金币；None：未读取


@dataclass(slots=True)
class Effect:
    """一条证据（击杀特效、大怪的「打掉」 / 「奖励」 / 「被抢」，或一个额外奖励），在
    看到它的各帧中被跟踪。"""

    uid: int
    class_id: int
    role: ClassRole
    t_first: float
    t_last: float
    first_box: Box  # 它出现的位置；之后它会飘走
    box: Box
    image: np.ndarray | None
    frames: int = 1
    owner: int | None = None  # 它被分给的动物的 uid；-1：不确定属于谁


@dataclass(slots=True)
class _PlaqueDue:
    """我们打掉的一只白熊或龙龟，奖励出来了，等它的「白熊龙龟结算」（左下角写着它赢了多少的牌子）。"""

    uid: int
    reward_class: int  # 它的奖励的类别
    t_first: float  # 它的奖励首次被认出的时间：之前就在的牌子不是它的
    t_last: float  # 它的奖励最后被认出的时间：它的牌子在那之后不久冒出来


@dataclass(slots=True)
class _Unseen:
    """棋盘无法被看到的一段时间：上面有奖励（blocking：屏幕也不接受
    点击）、流程在屏幕上做别的事，或场景切换（事后发现）。"""

    start: float
    end: float
    blocking: bool
    scene: bool = False


@dataclass(slots=True)
class _Candidate:
    """在空槽位中看到的东西，还不够久，不算动物。"""

    t_first: float
    t_floor: float  # 它最早可能出现的时间
    frames: int = 0
    votes: dict[int, int] = field(default_factory=dict)


@dataclass(slots=True)
class _Switch:
    """在已有动物的地方看到另一只动物：那只可能已被替换。"""

    class_id: int
    t_first: float
    t_floor: float  # 另一只动物最早可能出现的时间
    old_box: Box  # 之前最后看到的那只动物；确实被替换时恢复
    old_t: float
    old_image: np.ndarray | None
    image_first: np.ndarray | None = None  # 第一次看到另一类的那一帧：确实换了时，是旧的那只「不见」的那一帧
    frames: int = 0


@dataclass(slots=True)
class Mole:
    """在一个槽位中被跟踪的动物：洞里的小怪，或大怪位置上的大怪。"""

    uid: int
    slot: int
    session_id: int | None  # None：在场次之外看到，从不记录
    t_appear: float  # 第一次看到它的那一帧
    t_confirm: float
    votes: dict[int, int]  # 类别 id -> 帧数
    frames: int
    box: Box  # 最后看到的样子
    t_last_seen: float
    image_appear: np.ndarray | None
    image_last: np.ndarray | None
    t_floor: float  # 它最早可能出现的时间：t_appear，或棋盘之前被遮住时更早
    boss: bool = False
    clicks: list[Click] = field(default_factory=list)
    misses: int = 0  # 连续没看到它的帧数
    t_first_miss: float | None = None
    image_first_miss: np.ndarray | None = None  # t_first_miss 那一帧的画面
    t_vanish: float | None = None  # 第一帧不再看到它的帧
    # t_vanish 那一帧的画面：模型第一次没认出它（或认成了别的）的那一帧，拿去标注最有用。只有消失时刻
    # 就是那一帧时才有（连续漏看、换了一类）；被遮住、龙来了、大怪倒下等为 None
    image_vanish: np.ndarray | None = None
    t_ended: float | None = None  # 判定消失的时间
    settle_at: float = math.inf  # 这个时间之前没有结果（场景切换可能还会出现）
    deadline: float = math.inf  # 到那时没有击杀特效出现，小怪就算逃脱
    held_until: float = -math.inf  # 在场景切换中消失：在那之前它可能回来
    effect: Effect | None = None  # 小怪的击杀特效；大怪的奖励或被抢类别
    taint: str | None = None  # 它无法被计入的第一个原因
    # 第一个原因是 started_midway 时，之后的第一个原因：被我们打掉的不看前者、看它（_finish）
    taint_after: str | None = None
    # 我们之前可能点过它、那几下不在 clicks 里：上一场点过（记在上一场），或者连上设备时、流程来到棋盘时
    # 它已经在。这样的打掉了也不计入：要几下不知道
    taps_unknown: bool = False
    switch: _Switch | None = None
    # 大怪：至少等到这时（见 _ready_at）。确认换了一只时，是原来那只该等到的时候；新认出来时，是同一处刚不见
    # 的那只、刚丢掉的候选该等到的时候（_held_at）。可能还是那一只，只是读错了、漏检了一阵。按那一刻的等待算，
    # 之后改了等待也不跟着变
    t_hold: float = -math.inf
    unseen_end: bool = False  # 它在棋盘无法被看到时消失了（在 t_last_seen 和 t_vanish 之间）
    under_reward: bool = False  # 其中是奖励页挡住了棋盘：不见了又没到存活时长的算被抢
    scene: bool = False  # 它在场景切换中消失了
    t_rush: float = math.inf  # 「龙」来了之后它最晚在这个时间离场；inf：没遇到龙
    fall: Effect | None = None  # 大怪：在它所站位置最后看到的「X打掉」；它可能正在倒下
    t_fall: float = -math.inf  # 大怪：它的「X打掉」从何时起不间断地在它身上
    beaten: Effect | None = None  # 大怪：打倒它的那个「X打掉」（它消失时那个在那里）
    verdict: ClassRole | None = None  # 大怪：凭它的奖励为 KILL_SELF，凭它的被抢类别为 KILL_OTHER
    t_sign: float = -math.inf  # 大怪：它的「X打掉」最后被看到的时间，无论它飘到哪里
    t_held: float = -math.inf  # 大怪：它的「X打掉」最后在它所站位置被看到的时间
    t_up: float | None = None  # 被打倒的大怪：它从何时起又站在那里，身上没有「X打掉」

    def leading(self) -> tuple[int | None, float]:
        """在它大多数帧中看到的类别，以及它占这些帧的比例。"""
        total = sum(self.votes.values())
        if total == 0:
            return None, 0.0
        class_id, count = max(self.votes.items(), key=lambda item: (item[1], -item[0]))
        return class_id, count / total

    def mark(self, reason: str) -> None:
        if self.taint is None:
            self.taint = reason
        elif self.taint == STARTED_MIDWAY and self.taint_after is None and reason != STARTED_MIDWAY:
            self.taint_after = reason


@dataclass(frozen=True, slots=True)
class Settled:
    """带有结果的动物：store 写入的内容。"""

    uid: int
    session_id: int
    slot: int
    class_id: int | None
    class_name: str | None
    vote_share: float
    votes: dict[str, int]  # 类别名 -> 帧数
    frames: int
    outcome: MoleOutcome
    reason: str | None
    effect_class: str | None  # 证据：击杀特效、奖励、被抢类别，或被抢大怪的「X打掉」
    effect_role: ClassRole | None  # KILL_SELF：我们的，KILL_OTHER：别人的（主要是被打掉的）
    clicks: tuple[Click, ...]
    box: Box
    effect_box: Box | None
    t_appear: float
    t_confirm: float
    t_last_seen: float
    t_vanish: float | None
    t_effect: float | None
    t_decided: float
    image_appear: np.ndarray | None
    image_last: np.ndarray | None
    image_effect: np.ndarray | None
    image_vanish: np.ndarray | None = None  # 第一帧没看到它（或看成了别的）的画面，在 t_vanish；没有时为 None


@dataclass(slots=True)
class Bonus:
    """一次随机奖励（「钥匙奖励」）：钥匙飞过，接着是宝库开奖的那一页。"""

    uid: int  # 和动物的 uid 取自同一个计数，不会撞上
    class_id: int
    t_first: float  # 第一次被认出的那一帧
    t_last: float  # 最后一次被认出的那一帧
    frames: int = 1
    counted: bool = False  # 已被认出 _BONUS_FRAMES 帧：算来了一次
    session_id: int | None = None  # 算来了一次时在点击的场次；None：在场次之外，不记录


@dataclass(frozen=True, slots=True)
class SlotView:
    """页面显示的一个槽位。"""

    slot: int
    holes: tuple[int, ...]  # 洞：它自己；大怪位置：它覆盖的洞；龙头的槽位：空
    state: HoleState
    class_id: int | None  # 当前动物到目前为止的类型；ended：等待结果的那只的类型
    clicks: int
    seen: Seen | None  # 这一帧在那里显示的内容
    mole_uid: int | None
    last_outcome: MoleOutcome | None  # 这个槽位中最后被判定的动物的
    last_effect_role: ClassRole | None
    last_class_id: int | None
    last_clicks: int | None


@dataclass(frozen=True, slots=True)
class Target:
    """现在可以被点击的动物：在这一帧中被看到、在场次中、低于点击上限。"""

    slot: int
    uid: int
    box: Box  # 它在这一帧中的位置
    clicks: int
    t_confirm: float
    # 第一次看到它的那一帧。位置上可能换了一只、还没确认时，是看到另一只的那一帧
    t_appear: float
    # 从这时起才点它：大怪按 class_wait_ms 先等（见 Tracker._ready_at），小怪就是 t_appear
    t_ready: float


@dataclass(slots=True)
class _Slot:
    index: int
    mole: Mole | None = None
    candidate: _Candidate | None = None
    seen: Seen | None = None
    quiet_until: float = -math.inf  # 这个时间之前不接收新的（冷却）
    # 大怪位置：还没确认就漏了一帧、被丢掉的候选该等到的时候（见 Tracker._held_at）
    held: float = -math.inf
    # 最后被判定的那只的结果、特效角色、类别、点击数
    last: tuple[MoleOutcome, ClassRole | None, int | None, int] | None = None


class Tracker:
    """一台设备的各个槽位。configure() 和 set_holes() 可以在帧之间调用。"""

    def __init__(self, config: WhackConfig, holes: Holes, names: Mapping[int, str]) -> None:
        self._names = dict(names)
        self.session_id: int | None = None
        self._uid = 0
        self._effect_uid = 0
        self._effects: list[Effect] = []
        self._pending: list[Mole] = []
        self._ends: list[Mole] = []  # 最近的消失，用于场景切换
        self._last_t: float | None = None
        self._t_first: float | None = None  # 第一帧（跟踪器随每次连接新建：连上设备后的第一帧）
        self._reward_until = -math.inf
        self._settle_by = -math.inf  # 后面还有「奖励结算」的奖励刚才还在：结算最晚在这个时间出来
        self._reward_seen = -math.inf  # 奖励最后一次被认出的时间
        self._board_seen = -math.inf  # 棋盘上最后一次看到动物的时间
        self._given: dict[int, float] = {}  # 奖励或被抢类别的类别 -> 上次看到一个已分配出去的时间
        # 大怪位置 -> 刚在那里被判定的大怪领到的奖励或被抢类别。白熊的奖励就在它站的地方演，模型有时把
        # 这段动画读成白熊本身（_encore）
        self._decided_at: dict[int, int] = {}
        # 屏幕上的奖励页是我们打掉的哪只大怪的：(它的 uid, 它的奖励的类别, 这个奖励最后被看到的时间)
        self._paying: tuple[int, int, float] | None = None
        self._bonus_seen = -math.inf  # 额外奖励（钥匙）最后被看到的时间：它后面的结算是宝库的，不是大怪的
        self._bonus: Bonus | None = None  # 最近的一次随机奖励（钥匙）
        self._bonuses: list[Bonus] = []  # 场次中算来了一次、还没交给引擎的随机奖励（take_bonuses）
        self._settlement: Box | None = None  # 最新一帧里「奖励结算」的框
        # 「白熊龙龟结算」（_follow_plaque）：等着它的白熊和龙龟（最早的在前）；最新一帧里它的框；现在这一块
        # 首次、最后被认出的时间，和它是哪只大怪的（uid）
        self._plaque_due: list[_PlaqueDue] = []
        self._plaque: Box | None = None
        self._plaque_first = self._plaque_seen = -math.inf
        self._plaque_owner: int | None = None
        # 「龙」：这一次第一次、最后一次被看到的时间和帧数；它的倒计时从 _rush_from 到 _rush_until，
        # 其间场上的动物（和新出来的）最晚在 _rush_until 离场
        self._dragon_first = self._dragon_last = -math.inf
        self._dragon_frames = 0
        self._rush_from = self._rush_until = -math.inf
        # 「龙头」：模型认识这一类才有它的槽位（set_holes）；刚凭结算判了我们打掉的那只（uid），它的结算页
        # 过去后到 _slain_until 之前认出的龙头不跟踪
        self._dragon_known = any(name == DRAGON_HEAD for name in self._names.values())
        self._slain: int | None = None
        self._slain_until = -math.inf
        self._unseen: list[_Unseen] = []  # 遮挡和场景切换，最旧的在前
        self._cover: _Unseen | None = None  # 现在屏幕上的奖励
        self._hold: _Unseen | None = None  # 现在在屏幕上做别的事的流程
        self._hold_until = -math.inf  # 流程运行期间为 inf，之后是它结束后的一小段时间
        # 现在出现的东西最早可能在 _floor（遮挡或场景切换的开始）时就出现了；这
        # 对直到 _floor_until 之前首次看到的东西都成立（inf：直到棋盘上再次出现东西）
        self._floor: float | None = None
        self._floor_until = -math.inf
        self.frames = 0
        self.orphan_effects = 0  # 无法分给任何人的特效（诊断用）
        self._slots: dict[int, _Slot] = {}
        self._regions: dict[int, Region] = {}
        self._sharing: dict[int, frozenset[int]] = {}  # 大怪槽位 -> 与它共享一个洞的大怪槽位（也包括它自己）
        self.holes = holes
        self.configure(config)
        self.set_holes(holes)

    # -- 设置 -----------------------------------------------------------------------------

    def configure(self, config: WhackConfig) -> None:
        self.config = config
        self._roles = {class_id: config.role(name) for class_id, name in self._names.items()}
        # 「X打掉」 / 「X奖励」 / 「X被抢」的每个大怪类别都属于大怪类别 X
        bosses = {name: class_id for class_id, name in self._names.items() if self._roles[class_id] is ClassRole.BOSS}
        self._boss_of: dict[int, int] = {}
        self._stolen_shown: set[int] = set()  # 有自己的被抢类别的大怪
        for class_id, name in self._names.items():
            suffix = BOSS_SUFFIXES.get(self._roles[class_id])
            boss = bosses.get(name[:-len(suffix)]) if suffix and name.endswith(suffix) else None
            if boss is not None:
                self._boss_of[class_id] = boss
                if self._roles[class_id] is ClassRole.BOSS_STOLEN:
                    self._stolen_shown.add(boss)
        # 「奖励结算」的类别，以及后面跟着它的奖励：大怪的奖励（NO_SETTLEMENT 的大怪除外）和额外奖励
        self._settlements = {class_id for class_id, name in self._names.items() if name == SETTLEMENT}
        self._plain = {class_id for class_id, name in self._names.items() if name in NO_SETTLEMENT}
        self._settled = {
            class_id for class_id in self._names
            if self._roles[class_id] in COVER_ROLES and class_id not in self._settlements
            and self._boss_of.get(class_id) not in self._plain
        }
        # 白熊、龙龟赢了多少写在「白熊龙龟结算」上；模型不认识这一类时为空，它们按默认倍数记
        self._plaques = {class_id for class_id, name in self._names.items() if name == PLAIN_SETTLEMENT}
        # 类别 id -> 它在场上停留的秒数；没有的类型不列出
        self._life = {class_id: config.life_ms(name) / 1000 for class_id, name in self._names.items()
                      if config.life_ms(name) > 0}
        self._life_tol_s = config.life_tolerance_ms / 1000
        # 类别 id -> 这类大怪出来后先等的秒数；不用等的不列出
        self._wait = {class_id: config.wait_ms(name) / 1000 for class_id, name in self._names.items()
                      if config.wait_ms(name) > 0}
        self._dragons = {class_id for class_id, name in self._names.items() if name == DRAGON}
        # 「龙头」的类别：作用是要点的（大怪或小怪）时都进它自己的槽位；设成别的作用的本来就不跟踪（_assign）
        self._dragon_heads = {class_id for class_id, name in self._names.items() if name == DRAGON_HEAD}
        self._dragon_stay_s = config.dragon_stay_ms / 1000
        self._appear_s = config.appear_ms / 1000
        self._vanish_s = config.vanish_ms / 1000
        self._switch_s = config.switch_ms / 1000
        self._cooldown_s = config.cooldown_ms / 1000
        self._effect_wait_s = config.effect_wait_ms / 1000
        self._effect_lead_s = config.effect_lead_ms / 1000
        self._reward_wait_s = config.reward_wait_ms / 1000
        self._gap_s = config.max_frame_gap_ms / 1000
        self._scene_s = config.scene_change_ms / 1000

    def set_holes(self, holes: Holes) -> None:
        """洞里的地鼠被遗忘（引擎只允许在场次之外这样做）；大怪在
        它的位置仍在时保留，龙头也保留。"""
        self.holes = holes
        regions = regions_of(holes)
        old = self._slots
        self._slots = {index: _Slot(index) for index in range(len(holes.points))}
        for region in regions:
            self._slots[region.slot] = old.get(region.slot) or _Slot(region.slot)
        if self._dragon_known:
            self._slots[DRAGON_SLOT] = old.get(DRAGON_SLOT) or _Slot(DRAGON_SLOT)
        self._regions = {region.slot: region for region in regions}
        self._sharing = {
            region.slot: frozenset(other.slot for other in regions
                                   if other.slot == region.slot or set(other.holes) & set(region.holes))
            for region in regions
        }

    def role(self, class_id: int) -> ClassRole:
        return self._roles.get(class_id, ClassRole.IGNORE)

    def name(self, class_id: int | None) -> str | None:
        return None if class_id is None else self._names.get(class_id, str(class_id))

    @property
    def regions(self) -> list[Region]:
        return list(self._regions.values())

    # -- 场次 -----------------------------------------------------------------------------

    def begin_session(self, session_id: int) -> None:
        """从此刻起记录动物；已经在场的也记录，但不计入（started_midway）：被我们打掉、点它的每一下都记着的照常
        计入（_finish）。上一场打倒、还在等奖励的大怪不接管：奖励来了记回上一场；其实没倒、站起来了，_release
        先把它记回上一场，再交给这一场。"""
        self.session_id = session_id
        for slot in self._slots.values():
            if slot.mole is not None and slot.mole.session_id is None:
                slot.mole.session_id = session_id
                slot.mole.mark(STARTED_MIDWAY)

    def end_session(self, t: float) -> list[Settled]:
        """仍在场的动物被判定为不确定（stopped）；已消失的仍会得到它们的
        结果，被打倒或正在倒下的大怪也一样（它的奖励可能还会来）。我们点过的龙头也先等结果：它被打掉没有
        迹象，结算紧跟着最后一下就出来；其实还在场的，下一帧回到槽位，照样记成 stopped（_release）。"""
        out: list[Settled] = []
        for slot in self._slots.values():
            mole = slot.mole
            if mole is None or mole.session_id is None:
                continue
            if mole.beaten is not None or mole.verdict is not None or self._falling(mole) or (
                    slot.index == DRAGON_SLOT and mole.clicks):
                self._end(slot, mole, t, vanished_at=None)
                continue
            self._let_go(mole, t, out)
        self.session_id = None
        return out

    def _let_go(self, mole: Mole, t: float, out: list[Settled]) -> None:
        """场次结束时仍在场：不确定（stopped）。它会继续被跟踪，那个场次
        不会再记录它，对下一个场次而言，它就像任何在场次开始前就在场的动物。"""
        mole.mark(STOPPED)
        self._finish(mole, MoleOutcome.UNCERTAIN, t, out)
        if mole.clicks:  # 这几下记在那一场：下一场再打掉它，要几下不知道
            mole.taps_unknown = True
        mole.session_id, mole.clicks, mole.taint, mole.taint_after = None, [], None, None

    def _release(self, t: float, out: list[Settled]) -> None:
        """场次结束后站在其槽位中的动物：它在场次结束时已经消失并在等待结果，
        现在回来了（被屏幕遮住的小怪，或只是看起来被打倒的大怪）。场次结束时它
        仍在场。不是被打倒的大怪：那只继续等待。"""
        for slot in self._slots.values():
            mole = slot.mole
            if mole is None or mole.session_id is None or mole.session_id == self.session_id:
                continue
            if mole.beaten is not None or mole.verdict is not None:
                continue
            self._let_go(mole, t, out)
            if self.session_id is not None:  # 期间开始了另一个场次：在它开始之前就在场
                mole.session_id = self.session_id
                mole.mark(STARTED_MIDWAY)

    def flush(self, t: float) -> list[Settled]:
        """所有仍未结束的，现在判定：设备即将离开。"""
        out = self.end_session(t) if self.session_id is not None else []
        for mole in self._pending:
            role = mole.verdict if mole.boss else (mole.effect.role if mole.effect is not None else None)
            if role is None:
                mole.mark(STOPPED)
            self._finish(mole, MoleOutcome.KILLED if role is not None else MoleOutcome.UNCERTAIN, t, out, role=role)
        self._pending = []
        return out

    # -- 流程（app.services.whack.flows） -------------------------------------------------------

    def hold(self, t: float) -> None:
        """从 t 起，流程在屏幕上做别的事（比如关闭一个窗口）：期间没看到的
        并不算消失，之后首次看到的可能是在它下面出现的。"""
        if self._hold is None:
            self._hold = _Unseen(start=t, end=t, blocking=False)
            self._unseen.append(self._hold)
        self._hold_until = math.inf

    def release(self, t: float) -> None:
        """流程结束了：稍后棋盘会再次显示。"""
        if self._hold is not None:
            self._hold_until = t + _REWARD_GRACE_S

    def leave(self, t: float) -> list[Settled]:
        """棋盘被离开（比如流程切换房间），上面的东西不会再被看到。上面的动物和
        仍在等待结果的那些现在被判定：有被打掉迹象的按其迹象判定，
        其他的为不确定（left），被打倒的大怪也一样（它的奖励不会在这里显示）。下一个
        棋盘首次显示的内容在之前就在那里（started_midway）；之后出现的是新的。"""
        out: list[Settled] = []
        for slot in self._slots.values():
            if slot.mole is not None:
                self._pending.append(slot.mole)
            slot.mole, slot.candidate, slot.seen, slot.quiet_until = None, None, None, -math.inf
            slot.held = -math.inf
        for mole in self._pending:
            role = mole.verdict if mole.boss else (mole.effect.role if mole.effect is not None else None)
            if role is None:
                mole.mark(LEFT)
            self._finish(mole, MoleOutcome.KILLED if role is not None else MoleOutcome.UNCERTAIN, t, out, role=role)
        self._pending, self._effects, self._ends = [], [], []
        self._given.clear()
        self._decided_at.clear()
        self._cover = self._hold = None
        self._paying, self._settlement, self._bonus_seen, self._bonus = None, None, -math.inf, None
        self._plaque_due, self._plaque, self._plaque_owner = [], None, None
        self._plaque_first = self._plaque_seen = -math.inf
        self._reward_until = self._settle_by = self._reward_seen = self._board_seen = self._hold_until = -math.inf
        self._dragon_first = self._dragon_last = self._rush_from = self._rush_until = -math.inf
        self._dragon_frames = 0
        self._slain, self._slain_until = None, -math.inf
        self._floor, self._floor_until = -math.inf, math.inf  # 未知，直到下一个棋盘显示
        return out

    # -- 帧 -------------------------------------------------------------------------------

    def dedupe(self, detections: Sequence[Detection]) -> list[Detection]:
        """一帧的检测结果，其中每个被读到两次的大怪都合为一个：与同一帧中看到的 X 的框几乎重合、
        并且足够确定可以跟踪的「X打掉」，就是那个站着的 X，会被丢弃，无论模型对两者中的
        哪一个更确定。update() 自己会这样做；引擎会先做，这样页面和
        流程看到的帧就与被跟踪的帧一致。"""
        sure = [(found.class_id, _box_of(found)) for found in detections
                if self.role(found.class_id) is ClassRole.BOSS and found.confidence >= self.config.confidence]

        def doubled(found: Detection) -> bool:
            kind = self._boss_of.get(found.class_id)
            return (kind is not None and self.role(found.class_id) is ClassRole.BOSS_HIT
                    and any(class_id == kind and _overlap(box, _box_of(found)) >= _SAME_BOX for class_id, box in sure))

        return [found for found in detections if not doubled(found)] if sure else list(detections)

    def update(self, *, t: float, width: int, height: int, detections: Sequence[Detection],
               image: np.ndarray | None = None) -> list[Settled]:
        """一帧：t 是它到达的时间。返回现在已知结果的、属于某个场次的动物。"""
        if self._last_t is not None and t - self._last_t > self._gap_s:
            self._mark_all(FRAME_GAP)
        if self._t_first is None:
            self._t_first = t
        self._last_t = t
        self.frames += 1
        found = self.dedupe(detections)
        seen_in, effects, board = self._assign(found, width, height, t)
        self._follow_effects(effects, t, image)
        covered = self._follow_cover(t, board)
        self._follow_dragon(t, found)
        for slot in self._slots.values():
            self._step(slot, seen_in.get(slot.index), t, image, covered)
        self._rush(t)
        self._claim()
        self._claim_boss(t)
        self._slay_dragon(t)
        self._follow_plaque(t, found)
        self._stand_up(t)
        out: list[Settled] = []
        self._release(t, out)
        return out + self._settle(t)

    @property
    def reward_showing(self) -> bool:
        """奖励页（大怪的奖励、奖励道具，或它们后面的「奖励结算」）在屏幕上，或刚才还在：屏幕不接受
        点击。奖励和它的结算之间什么都认不出的那一小段也算。"""
        return self._last_t is not None and self._last_t <= max(self._reward_until, self._settle_by)

    @property
    def paying(self) -> int | None:
        """屏幕上的奖励页（「X奖励」到它后面的「奖励结算」；龙头的只有结算）是我们打掉的哪只大怪的：它的 uid。
        None：现在没有奖励页，或者它不是哪只大怪的（钥匙的宝库：钥匙比大怪的奖励出现得晚）。"""
        if self._paying is None or self._cover is None:
            return None
        return self._paying[0] if self._paying[2] >= self._bonus_seen else None

    @property
    def bonus_paying(self) -> int | None:
        """屏幕上的奖励页是哪一次随机奖励（钥匙）的宝库开奖：它的 uid。钥匙在这一页里被认出过，又比这一页里
        大怪的奖励晚。None：现在没有奖励页，这一页是大怪的，或者是单独出来的结算。"""
        bonus = self._bonus
        if bonus is None or not bonus.counted or self._cover is None or bonus.t_last < self._cover.start:
            return None
        return bonus.uid if self.paying is None else None

    def take_bonuses(self) -> list[Bonus]:
        """场次中新算来了一次的随机奖励（钥匙），各交出一次：引擎把它们记下来。"""
        bonuses, self._bonuses = self._bonuses, []
        return bonuses

    @property
    def settlement(self) -> Box | None:
        """最新一帧里「奖励结算」的框（牌子上写着赢了多少）；那一帧没认出它时为 None。"""
        return self._settlement

    @property
    def reads_plaques(self) -> bool:
        """模型认识「白熊龙龟结算」：白熊、龙龟赢了多少读那块牌子，不按默认倍数记。"""
        return bool(self._plaques)

    @property
    def plaque(self) -> Box | None:
        """最新一帧里「白熊龙龟结算」的框（左下角的牌子上写着白熊或龙龟赢了多少）；那一帧没认出它时为 None。"""
        return self._plaque

    @property
    def plaque_paying(self) -> int | None:
        """左下角现在这块「白熊龙龟结算」是我们打掉的哪只白熊或龙龟的：它的 uid。None：现在没有牌子（它这么久
        没被认出：_PLAQUE_GAP_S），或者不知道是谁的。"""
        return self._plaque_owner

    @property
    def reward_due(self) -> bool:
        """我们点过的大怪被打倒了（或可能正在倒下），它的奖励还没来，也还没判定被抢：这是奖励流程的
        开头，奖励页随时会出来。这期间什么都不点，尽管棋盘还亮着（「龙龟打掉」和「龙龟奖励」之间
        有将近 1 s 是这样）。"""
        if self.session_id is None:
            return False
        # 没点过的大怪不算：打倒它的不是我们，奖励不会来。被打倒的那只最晚在 reward_wait 之后有结果
        return any(boss.clicks and (boss.beaten is not None or (boss.t_vanish is None and self._going_down(boss)))
                   for boss in self._bosses())

    def _mark_all(self, reason: str) -> None:
        for slot in self._slots.values():
            slot.candidate = None
            if slot.mole is not None:
                slot.mole.mark(reason)
        for mole in self._pending:
            mole.mark(reason)

    def _assign(self, detections: Sequence[Detection], width: int, height: int, t: float
                ) -> tuple[dict[int, Seen], list[tuple[Seen, ClassRole]], bool]:
        """每只小怪归到它底部中央附近最近的洞（除非有大怪站在那个
        洞上），每只大怪归到它的位置，龙头归到它自己的槽位，每个槽位取最确定的一个；证据另算。其他一切不
        跟踪，刚领了奖励的大怪在原地演的奖励动画（_encore）也不跟踪。最后一项：棋盘上看到了动物，
        站着的大怪的洞里那些不跟踪的小怪也算（棋盘露出来了）。"""
        config = self.config
        aspect = width / height if height else 1.0
        points, radius = self.holes.points, self.holes.radius
        covered = {hole for slot, region in self._regions.items() if self._slots[slot].mole is not None
                   for hole in region.holes}
        slots: dict[int, Seen] = {}
        effects: list[tuple[Seen, ClassRole]] = []
        board = False
        for found in detections:
            role = self.role(found.class_id)
            seen = Seen(found.class_id, float(found.confidence), (found.x1, found.y1, found.x2, found.y2))
            if role in EFFECT_ROLES:
                if found.confidence >= config.effect_confidence:
                    effects.append((seen, role))
                continue
            if role not in TARGET_ROLES or found.confidence < config.confidence:
                continue
            index: int | None
            if found.class_id in self._dragon_heads:
                # 龙头进它自己的槽位，不看它在屏幕上哪里；不算数的（_dragon_due）和刚打掉的那只退场的样子不跟踪
                if not self._dragon_known or t <= self._slain_until or not self._dragon_due(t):
                    continue
                index = DRAGON_SLOT
            elif role is ClassRole.BOSS:
                if self._encore(seen, aspect, t):
                    continue
                index = self._place(seen, aspect)
            else:
                anchor_x, anchor_y = (found.x1 + found.x2) / 2, found.y2
                index, nearest = None, radius
                for number, hole in enumerate(points):
                    distance = math.hypot((anchor_x - hole.x) * aspect, anchor_y - hole.y)
                    if distance <= nearest:
                        index, nearest = number, distance
                if index is None:
                    continue
                board = True
                if index in covered:
                    continue
            board = True
            held = slots.get(index)
            if held is None or seen.confidence > held.confidence:
                slots[index] = seen
        return slots, effects, board

    def _distance_to(self, seen: Seen, aspect: float) -> Callable[[int], float]:
        """看到的大怪离每个大怪位置多远：槽位 -> 距离（以帧高为单位）。"""
        x, y = _center(seen.box)

        def distance(slot: int) -> float:
            region = self._regions[slot]
            return math.hypot((x - region.x) * aspect, y - region.y)

        return distance

    def _encore(self, seen: Seen, aspect: float, t: float) -> bool:
        """这是刚被判定的大怪在原地演的奖励动画，不是新来的一只：最靠近的位置上刚有一只它这个类型的
        大怪领了奖励（或被抢），那个奖励最后被看到还不到 _ENCORE_S。白熊的奖励（被抢也一样）就在它站
        的地方演：跳起来砸三下。模型时不时把开头那一跳读成白熊本身：第 22–27 次我们打掉的 108 只白熊
        里有 16 只这样，奖励首次出现后 0.04–0.13 s 开始、读了 0.2–0.5 s，之后又读成奖励。以前它被当成
        新来的一只，被点一两下，再次出现的奖励就记到了它头上（第 27 次 #23610）。别的类型不受影响：
        奖励动画一结束，那个位置上就可能出来下一只别的大怪。"""
        distance = self._distance_to(seen, aspect)
        shown = self._decided_at.get(min(self._regions, key=distance))
        return (shown is not None and self._boss_of.get(shown) == seen.class_id
                and t - self._given.get(shown, -math.inf) <= _ENCORE_S)

    def _place(self, seen: Seen, aspect: float) -> int:
        """在这里看到的大怪归到哪个大怪槽位：最近的位置；但与它共享一个洞、
        且那里已有大怪站着的位置（不能有两只），或这个类型的大怪刚离开的位置（它可能回来），优先。"""
        distance = self._distance_to(seen, aspect)
        nearest = min(self._regions, key=distance)
        sharing = self._sharing[nearest]
        standing = [slot for slot in sharing if self._slots[slot].mole is not None]
        if standing:
            return min(standing, key=distance)
        left = [mole.slot for mole in self._pending
                if mole.boss and mole.verdict is None and mole.slot in sharing and mole.leading()[0] == seen.class_id]
        if left:
            return min(left, key=distance)
        return nearest

    # -- 遮挡 -------------------------------------------------------------------------------

    def _follow_cover(self, t: float, anything: bool) -> bool:
        """这一帧中是否有东西遮住棋盘：奖励页，或在屏幕上做别的事的流程（也包括它结束后的一小段）。
        奖励页是奖励（「X奖励」、奖励道具）和它后面的「奖励结算」，也包括它们最后被认出之后的一小段，
        以及后面还有结算的奖励消失后、结算出来之前暗着的那一段（最多 _SETTLE_WAIT_S）。记录棋盘
        无法被看到的时间段，以及现在出现的东西的下限。anything：这一帧棋盘上看到了动物。"""
        if anything:
            self._board_seen = t
        rewards = [effect for effect in self._effects if effect.role in COVER_ROLES and effect.t_last == t]
        self._settlement = None
        bonus: int | None = None  # 这一帧认出的随机奖励（钥匙）的类别
        for effect in rewards:  # 这一页是谁的（paying、bonus_paying）
            if effect.class_id in self._settlements:
                self._settlement = effect.box
                if self._paying is not None and effect.class_id == self._paying[1]:
                    # 龙头的奖励页只有结算：它还在，就还是龙头的（一两帧被读成钥匙也不改）
                    self._paying = (self._paying[0], effect.class_id, t)
            elif effect.role is ClassRole.BONUS:
                self._bonus_seen = t
                bonus = effect.class_id if bonus is None else min(bonus, effect.class_id)
            elif self._paying is not None and effect.class_id == self._paying[1]:
                self._paying = (self._paying[0], effect.class_id, t)
        if bonus is not None:
            self._see_bonus(bonus, t)
        if rewards:
            self._reward_until = t + _REWARD_GRACE_S
            self._reward_seen = t
            shown = {effect.class_id for effect in rewards}
            if shown & self._settlements:
                self._settle_by = -math.inf  # 结算出来了：它一消失，棋盘就回来
            elif self._settlements and shown & self._settled:
                self._settle_by = t + _SETTLE_WAIT_S  # 结算还没出来：中间暗着的那一小段接着算挡住
        elif (not self._settlements and self._cover is not None and self._board_seen <= self._reward_seen
              and t - self._reward_seen <= _PAGE_S):
            # 模型不认识「奖励结算」：认不出奖励了，此后棋盘上也还什么都没看到过，多半还是奖励页（压暗的
            # 结算），接着算挡住。棋盘露出来过以后再空，是上面的动物走了
            self._reward_until = t + _REWARD_GRACE_S
        rewarded = t <= max(self._reward_until, self._settle_by)
        if rewarded:
            if self._cover is None:
                self._cover = _Unseen(start=min((e.t_first for e in rewards), default=t), end=t, blocking=True)
                self._unseen.append(self._cover)
                self._bring_back()
            self._cover.end = t
            self._lower_floor(self._cover.start, t + self._appear_s)
        else:
            self._cover = self._paying = None
        held = self._hold is not None and t <= self._hold_until
        if held:
            assert self._hold is not None
            self._hold.end = max(self._hold.end, t)
            self._lower_floor(self._hold.start, t + self._appear_s)
        else:
            self._hold = None
        if not rewarded and not held and self._floor is not None:
            if self._floor_until == math.inf:  # 场景切换或棋盘被离开之后：直到棋盘显示东西
                if anything:
                    self._floor_until = t + self._appear_s
            elif t > self._floor_until:
                self._floor = None
        self._unseen = [span for span in self._unseen if t - span.end <= _UNSEEN_KEEP_S]
        return rewarded or held

    def _see_bonus(self, class_id: int, t: float) -> None:
        """这一帧认出了随机奖励（钥匙）。离上次认出不超过 _BONUS_GAP_S，或者屏幕一直还是上次认出它时的那个
        奖励页，就是同一次；否则是又一次。认出够 _BONUS_FRAMES 帧时算来了一次，场次中的交给引擎。"""
        bonus = self._bonus
        if bonus is not None and bonus.class_id == class_id and (
                t - bonus.t_last <= _BONUS_GAP_S or (self._cover is not None and self._cover.start <= bonus.t_last)):
            bonus.t_last = t
            bonus.frames += 1
        else:
            self._uid += 1
            bonus = self._bonus = Bonus(uid=self._uid, class_id=class_id, t_first=t, t_last=t)
        if not bonus.counted and bonus.frames >= _BONUS_FRAMES:
            bonus.counted = True
            if self.session_id is not None:
                bonus.session_id = self.session_id
                self._bonuses.append(bonus)

    def _lower_floor(self, start: float, until: float) -> None:
        if self._floor is None:
            self._floor, self._floor_until = start, until
        else:
            self._floor, self._floor_until = min(self._floor, start), max(self._floor_until, until)

    def _floor_at(self, t: float) -> float:
        """现在首次看到的东西最早可能出现的时间。"""
        return t if self._floor is None else self._floor

    def _unseen_between(self, t0: float, t1: float, *, covers_only: bool = False, rewards_only: bool = False) -> bool:
        """从 t0 到 t1 的某个时间棋盘无法被看到（covers_only：因为有东西遮住了它，
        奖励或流程，而不是因为场景切换；rewards_only：因为奖励页挡住了它）。"""
        return any(span.start <= t1 and span.end >= t0 and not (covers_only and span.scene)
                   and not (rewards_only and not span.blocking) for span in self._unseen)

    def _after_rewards(self, t0: float) -> float:
        """t0 之后最后一个奖励页结束的时间（之后没有奖励页：t0）；奖励页还在屏幕上：inf。"""
        if self._cover is not None:
            return math.inf
        return max((span.end for span in self._unseen if span.blocking and span.end >= t0), default=t0)

    def _life_of(self, mole: Mole) -> float | None:
        """它这个类型的动物在场上停留多久（秒）；None：未知。"""
        class_id = mole.leading()[0]
        return None if class_id is None else self._life.get(class_id)

    def _due(self, mole: Mole, start: float) -> float | None:
        """从 start 起在场的它什么时候自己回去：它这个类型的存活时长到的时候；「龙」来了则最晚在
        倒计时结束时（t_rush）。None：不知道。"""
        life = self._life_of(mole)
        due = mole.t_rush if life is None else min(start + life, mole.t_rush)
        return None if due == math.inf else due

    def _overdue(self, mole: Mole, t: float) -> bool:
        """棋盘被遮住时没看到它，而它的存活时长从那时起已经用完：现在它的槽位中显示的是
        另一只动物。龙头不算：一次只有一条龙，下一条要先有横幅、等动物退场，遮挡之后再看到的还是它。"""
        if mole.slot == DRAGON_SLOT:
            return False
        due = self._due(mole, mole.t_appear)
        return due is not None and t > due + self._life_tol_s and self._unseen_between(mole.t_last_seen, t)

    def _went_early(self, mole: Mole) -> bool | None:
        """在它的存活时长可能用完之前就消失了，因此它没有超时；None：不知道它的存活时长。"""
        due = self._due(mole, mole.t_floor)
        if due is None or mole.t_vanish is None:
            return None
        return mole.t_vanish < due - self._life_tol_s

    def _time_up(self, mole: Mole, t: float) -> bool:
        """在 t 它已经在场了整个存活时长（不早于 life_tolerance 之前）：那时消失，它
        就算超时，无论它消失时看起来怎样。"""
        due = self._due(mole, mole.t_appear)
        return due is not None and t >= due - self._life_tol_s

    def _gone(self, mole: Mole, t0: float, t1: float) -> tuple[MoleOutcome, ClassRole | None]:
        """没有被打掉的迹象就不见了，按它的存活时长判断：到了（不早于 life_tolerance 之前）算超时。
        没到：在奖励页挡住棋盘时不见的算被抢（奖励页期间我们点不了，是别人打掉的）；其他的不计入，
        看得见时不见的是 vanished_early，流程遮住屏幕时不见的、或者它的击杀特效可能被遮住的
        是 hidden。不知道存活时长的类型：屏幕被遮住过是 hidden，否则算超时。[t0, t1]：它的击杀特效
        可能出现的范围。"""
        early = self._went_early(mole)
        if early and mole.under_reward:
            return MoleOutcome.KILLED, ClassRole.KILL_OTHER
        covered = mole.unseen_end or self._unseen_between(t0, t1)
        if early or (early is None and covered):
            mole.mark(HIDDEN if covered else VANISHED_EARLY)
        return MoleOutcome.ESCAPED, None

    # -- 龙 -------------------------------------------------------------------------------

    def _follow_dragon(self, t: float, found: Sequence[Detection]) -> None:
        """「龙」（强敌来袭的横幅）在 _DRAGON_FRAMES 帧中被看到就算来了：从第一次看到它起的
        dragon_stay_ms 是它的倒计时（_rush）。隔了 _DRAGON_GAP_S 再看到它，是新的一次。"""
        if not any(d.class_id in self._dragons and d.confidence >= self.config.effect_confidence for d in found):
            return
        if t - self._dragon_last > _DRAGON_GAP_S:
            self._dragon_first, self._dragon_frames = t, 0
        self._dragon_last = t
        self._dragon_frames += 1
        if self._dragon_frames >= _DRAGON_FRAMES:
            self._rush_from = self._dragon_first
            self._rush_until = self._dragon_first + self._dragon_stay_s

    def _rush(self, t: float) -> None:
        """龙的倒计时期间：场上的动物、这期间出来的、这期间不见了还在等结果的，最晚在倒计时
        结束时离场；本来剩得更少的照旧（_due 取较早的那个）。龙头不算：倒计时是给它腾地方的。"""
        if t > self._rush_until:
            return
        for slot in self._slots.values():
            if slot.mole is not None and slot.index != DRAGON_SLOT:
                slot.mole.t_rush = min(slot.mole.t_rush, self._rush_until)
        for mole in self._pending:
            if mole.slot != DRAGON_SLOT and mole.t_vanish is not None and mole.t_vanish >= self._rush_from:
                mole.t_rush = min(mole.t_rush, self._rush_until)

    def _dragon_due(self, t: float) -> bool:
        """这一帧认出的「龙头」算不算数。龙头只在「龙」（横幅）之后进场：横幅是 _DRAGON_HEAD_S 以内确认的，
        或者已经在跟着一只龙头（在它的槽位里、还是候选，或者不见了还在等结果），就算。没看到横幅时（比如
        连上设备时龙已经在场），只有洞里和大怪位置上都没有动物才算：龙进场之前动物都退场了，场上还有动物时
        认出的是误读。"""
        slot = self._slots[DRAGON_SLOT]
        if slot.mole is not None or slot.candidate is not None:
            return True
        if any(mole.slot == DRAGON_SLOT and mole.verdict is None for mole in self._pending):
            return True
        if t - self._rush_from <= _DRAGON_HEAD_S:
            return True
        return all(other.mole is None for other in self._slots.values())

    def _dragon_heads_left(self) -> list[Mole]:
        """还没判定的龙头：在它的槽位里的，然后是不见了还在等结果的（最后被看到的在前）。"""
        slot = self._slots.get(DRAGON_SLOT)
        heads = [slot.mole] if slot is not None and slot.mole is not None else []
        heads += sorted((mole for mole in self._pending if mole.slot == DRAGON_SLOT),
                        key=lambda mole: -mole.t_last_seen)
        return [head for head in heads if head.verdict is None]

    def _slay_dragon(self, t: float) -> None:
        """龙头没有自己的「打掉」「奖励」：我们打掉它，屏幕上直接弹出「奖励结算」。一页奖励页是从结算开始的
        （前面没有大怪的奖励：_paying 为空；这一页里也没认出过钥匙：那是宝库开奖的结算），而龙头在结算出来
        之前 _DRAGON_SETTLE_S 以内还看得到、那之前我们点过它，这个结算就是它的：算我们打掉的（KILL_SELF），
        从现在到这一页结束屏幕上是它的奖励页（paying），引擎把结算牌子上的数记到它头上。没点过的不认：打掉
        它的不是我们，那是单独出来的结算。"""
        if self._slain is not None:  # 刚打掉的那只：它的结算页还在时，牌子后面露出来的龙头不跟踪（_assign）
            if self._cover is not None and self._paying is not None and self._paying[0] == self._slain:
                self._slain_until = t + _DRAGON_GONE_S
            else:
                self._slain = None
        cover = self._cover
        if cover is None or self._paying is not None or self._bonus_seen >= cover.start:
            return
        effect = min((e for e in self._effects if e.class_id in self._settlements and e.t_last == t
                      and e.owner in (None, -1) and e.t_first - cover.start <= _EFFECT_TRACK_S),
                     key=lambda e: e.t_first, default=None)
        if effect is None:
            return
        head = next((m for m in self._dragon_heads_left() if m.t_appear <= effect.t_first
                     and self._ours(m, effect.t_first) and effect.t_first - m.t_last_seen <= _DRAGON_SETTLE_S), None)
        if head is None:
            return
        effect.owner = head.uid
        head.effect = effect
        head.verdict = ClassRole.KILL_SELF
        self._paying = (head.uid, effect.class_id, t)
        self._slain, self._slain_until = head.uid, t + _DRAGON_GONE_S
        slot = self._slots.get(head.slot)
        if slot is not None and slot.mole is head:
            self._end(slot, head, t, vanished_at=None)
            slot.quiet_until = t + self._cooldown_s

    # -- 一个槽位 -----------------------------------------------------------------------------

    def _step(self, slot: _Slot, seen: Seen | None, t: float, image: np.ndarray | None, covered: bool) -> None:
        slot.seen = seen
        mole = slot.mole
        floor: float | None = None
        if mole is not None:
            if seen is None:
                if covered:  # 在奖励下面，没有消失
                    mole.misses, mole.t_first_miss, mole.image_first_miss = 0, None, None
                else:
                    self._miss(slot, mole, t, image)
                return
            if not self._overdue(mole, t):
                self._observe(slot, mole, seen, t, image)
                return
            # 它在遮挡下消失了；这一只是在它最后被看到之后出现的
            self._end(slot, mole, t, vanished_at=t)
            floor = max(self._floor_at(t), mole.t_last_seen)
        elif seen is not None:
            back = self._back(slot.index, seen.class_id, t)
            if back is not None:
                self._resume(slot, back, seen, t, image)
                return
        if seen is None or t < slot.quiet_until:
            if slot.candidate is not None and slot.index < 0:
                # 大怪还没确认就漏了一帧：候选丢掉，它该等到的时候留在这个位置上，回来读成别的类也照样等
                dropped = slot.candidate
                slot.held = max(slot.held, dropped.t_first + self._longest_wait(dropped.votes))
            slot.candidate = None
            return
        candidate = slot.candidate
        if candidate is None:
            candidate = slot.candidate = _Candidate(t_first=t, t_floor=self._floor_at(t) if floor is None else floor)
        candidate.frames += 1
        candidate.votes[seen.class_id] = candidate.votes.get(seen.class_id, 0) + 1
        if candidate.frames >= self.config.appear_frames and t - candidate.t_first >= self._appear_s:
            self._uid += 1
            slot.mole = Mole(
                uid=self._uid, slot=slot.index, session_id=self.session_id, t_appear=candidate.t_first,
                t_confirm=t, votes=dict(candidate.votes), frames=candidate.frames, box=seen.box,
                t_last_seen=t, image_appear=image, image_last=image, t_floor=candidate.t_floor,
                boss=slot.index < 0,
            )
            if candidate.t_floor == -math.inf:  # 我们来到棋盘时它就在：从不知何时起就在场
                slot.mole.mark(STARTED_MIDWAY)
                slot.mole.taps_unknown = True  # 可能就是离开之前点过的那只
            elif self._t_first is not None and candidate.t_floor <= self._t_first + _ARRIVE_S:
                slot.mole.taps_unknown = True  # 连上设备时它已经在
            if slot.mole.boss:
                slot.mole.t_hold = self._held_at(slot.index)
            slot.candidate = None

    def _back(self, slot: int, class_id: int, t: float) -> Mole | None:
        """离开这个槽位、可能回来的这个类型的动物：仍在等待结果的大怪，
        或在棋盘无法被看到时消失的小怪。不包括存活时长已用完的；龙头不看存活时长（一次只有一条龙，
        还在等结果的那只回来了就是它）。"""
        found = []
        for mole in self._pending:
            if mole.slot != slot or mole.leading()[0] != class_id:
                continue
            if mole.boss:
                if mole.verdict is not None:
                    continue
            elif mole.effect is not None or not (mole.unseen_end or mole.scene):
                continue
            due = self._due(mole, mole.t_appear)
            if due is not None and t > due + self._life_tol_s and slot != DRAGON_SLOT:
                continue
            found.append(mole)
        return max(found, key=lambda mole: mole.t_last_seen, default=None)

    def _resume(self, slot: _Slot, mole: Mole, seen: Seen, t: float, image: np.ndarray | None) -> None:
        """回到它的槽位：从未离开的大怪（检测中的间隔）或被打倒后
        再出现一会儿的大怪；棋盘无法被看到时一直在那里的小怪。同一只
        动物，同样的点击。"""
        self._restore(slot, mole)
        self._observe(slot, mole, seen, t, image)

    def _restore(self, slot: _Slot, mole: Mole) -> None:
        """等结果的动物放回它的槽位：它没有走。"""
        self._pending.remove(mole)
        if mole.scene and mole.taint == SCENE_CHANGE:
            mole.taint = None  # 它没有消失：是屏幕变了
        if mole.scene and mole.taint_after == SCENE_CHANGE:
            mole.taint_after = None
        mole.scene, mole.unseen_end, mole.under_reward, mole.held_until = False, False, False, -math.inf
        mole.t_vanish = mole.t_ended = None
        mole.image_vanish = None
        mole.settle_at = mole.deadline = math.inf
        slot.mole, slot.candidate, slot.quiet_until = mole, None, -math.inf
        if mole.session_id is None and self.session_id is not None:
            # 开始点击之前就不见了、在等结果，开始以后回来：和开始时就在场的一样（started_midway）
            mole.session_id = self.session_id
            mole.mark(STARTED_MIDWAY)

    def _bring_back(self) -> None:
        """奖励页刚出来（self._cover）。有的奖励页出来之前屏幕先暗一下，那一小段什么都认不出，上面的
        动物已经被当作不见了。在它首次被认出之前 _DIM_S 以内不见、是和整个棋盘一起不见的（判定它
        不见之后棋盘上再没看到过动物）、没有被打掉的迹象、还在等结果的，其实是被它挡住了：放回各自
        的槽位，和奖励页下面的其他动物一样，等棋盘回来再看还在不在。棋盘还看得到时不见的（钥匙飞过
        时棋盘一直亮着），是它自己走了。"""
        assert self._cover is not None
        since = self._cover.start - _DIM_S
        for mole in list(self._pending):
            slot = self._slots.get(mole.slot)
            if slot is None or mole.t_vanish is None or mole.t_ended is None or mole.t_vanish < since:
                continue
            if mole.t_ended <= self._board_seen:
                continue  # 判定它不见的时候（或那之后）棋盘上还看到过动物：是它自己走了
            if mole.effect is not None or mole.beaten is not None:
                continue  # 有被打掉的迹象：它确实走了
            if any(self._slots[other].mole is not None for other in self._sharing.get(mole.slot, (mole.slot,))):
                continue  # 以防万一，绝不顶掉在场的（位置上有了另一只，棋盘就被看到过，到不了这里）
            self._restore(slot, mole)

    def _miss(self, slot: _Slot, mole: Mole, t: float, image: np.ndarray | None) -> None:
        mole.misses += 1
        if mole.t_first_miss is None:
            mole.t_first_miss, mole.image_first_miss = t, image
        if mole.misses >= self.config.vanish_frames and t - mole.t_last_seen >= self._vanish_s:
            if mole.switch is not None:  # 另一只动物也消失了：那全是同一次出现
                self._merge_switch(mole)
            self._end(slot, mole, t, vanished_at=mole.t_first_miss, image=mole.image_first_miss)
            slot.quiet_until = t + self._cooldown_s

    def _observe(self, slot: _Slot, mole: Mole, seen: Seen, t: float, image: np.ndarray | None) -> None:
        leading, _ = mole.leading()
        if seen.class_id == leading:
            if mole.switch is not None:  # 另一只动物是一次闪现
                self._merge_switch(mole)
            mole.votes[seen.class_id] = mole.votes.get(seen.class_id, 0) + 1
        else:
            switch = mole.switch
            if switch is not None and switch.class_id != seen.class_id:
                self._merge_switch(mole)
                switch = None
            if switch is None:
                switch = mole.switch = _Switch(class_id=seen.class_id, t_first=t,
                                               t_floor=max(self._floor_at(t), mole.t_last_seen),
                                               old_box=mole.box, old_t=mole.t_last_seen, old_image=mole.image_last,
                                               image_first=image)
            switch.frames += 1
        mole.frames += 1
        mole.box, mole.t_last_seen, mole.image_last = seen.box, t, image
        mole.misses, mole.t_first_miss, mole.image_first_miss = 0, None, None
        if mole.beaten is not None and mole.t_up is None:
            mole.t_up = t  # 又站着了：一会儿，或它没有被打倒（_stand_up）
        switch = mole.switch
        if switch is not None and switch.frames >= self.config.switch_frames and t - switch.t_first >= self._switch_s:
            if leading is not None and mole.votes.get(leading, 0) >= self.config.switch_frames:
                self._replace(slot, mole, seen, t, image)
            else:  # 它之前从未稳定：一只动物，由投票决定它是什么
                self._merge_switch(mole)

    @staticmethod
    def _merge_switch(mole: Mole) -> None:
        switch = mole.switch
        if switch is not None:
            mole.votes[switch.class_id] = mole.votes.get(switch.class_id, 0) + switch.frames
            mole.switch = None

    def _replace(self, slot: _Slot, old: Mole, seen: Seen, t: float, image: np.ndarray | None) -> None:
        """槽位换了动物：旧的在新的出现时结束，之后的点击属于新的。"""
        switch = old.switch
        assert switch is not None
        old.switch = None
        old.frames -= switch.frames
        old.box, old.t_last_seen, old.image_last = switch.old_box, switch.old_t, switch.old_image
        self._uid += 1
        new = Mole(
            uid=self._uid, slot=slot.index, session_id=self.session_id, t_appear=switch.t_first, t_confirm=t,
            votes={switch.class_id: switch.frames}, frames=switch.frames, box=seen.box, t_last_seen=t,
            image_appear=image, image_last=image, t_floor=switch.t_floor, boss=slot.index < 0,
        )
        new.t_hold = self._ready_at(old, old.t_appear)
        new.clicks = [click for click in old.clicks if click.t_frame >= switch.t_first]
        old.clicks = [click for click in old.clicks if click.t_frame < switch.t_first]
        self._end(slot, old, t, vanished_at=switch.t_first, image=switch.image_first)
        slot.mole = new

    def _end(self, slot: _Slot, mole: Mole, t: float, *, vanished_at: float | None,
             image: np.ndarray | None = None) -> None:
        """image：vanished_at 那一帧的画面（第一帧没看到它，或看成了别的）；消失时刻不是这样一帧时不给。"""
        if slot.mole is mole:
            slot.mole = None
        slot.candidate = None
        mole.t_vanish = vanished_at if vanished_at is not None else t
        mole.image_vanish = image
        mole.t_ended = t
        mole.unseen_end = self._unseen_between(mole.t_last_seen, mole.t_vanish)
        mole.under_reward = self._unseen_between(mole.t_last_seen, mole.t_vanish, rewards_only=True)
        self._pending.append(mole)
        if mole.boss:  # 大怪的结束会自行清空屏幕：不是场景切换
            mole.settle_at = t
            mole.t_up = None
            if mole.beaten is None and mole.fall is not None and self._falling(mole) and not self._time_up(
                    mole, mole.fall.t_first):
                mole.beaten = mole.fall  # 消失时它的「X打掉」在它所站的位置：被打倒
            return
        mole.settle_at = t + self._scene_s
        mole.deadline = mole.t_vanish + self._effect_wait_s
        # 奖励离开棋盘后发现几个一起消失：不是场景切换
        if not self._unseen_between(mole.t_last_seen, mole.t_vanish, covers_only=True):
            self._check_scene(mole, t)

    def _check_scene(self, mole: Mole, t: float) -> None:
        """scene_change_holes 个槽位在 scene_change_ms 内变空：屏幕变了，没人知道为什么。
        当它再次显示棋盘时它们可能回来，只要它们还能在场。"""
        window = self._scene_s
        assert mole.t_vanish is not None
        self._ends = [m for m in self._ends if m.t_vanish is not None and mole.t_vanish - m.t_vanish <= 2 * window]
        self._ends.append(mole)
        together = [m for m in self._ends if m.t_vanish is not None and abs(m.t_vanish - mole.t_vanish) <= window]
        if len(together) < self.config.scene_change_holes:
            return
        for other in together:
            other.mark(SCENE_CHANGE)
            other.scene = True
            due = self._due(other, other.t_appear)
            if due is not None:
                other.held_until = due + self._life_tol_s
        start = min(other.t_last_seen for other in together)
        self._unseen.append(_Unseen(start=start, end=t, blocking=False, scene=True))
        self._lower_floor(start, math.inf)

    # -- 证据 -----------------------------------------------------------------------------

    def _follow_effects(self, found: list[tuple[Seen, ClassRole]], t: float, image: np.ndarray | None) -> None:
        live = [effect for effect in self._effects if t - effect.t_last <= _EFFECT_TRACK_S]
        taken: set[int] = set()
        for seen, role in sorted(found, key=lambda item: -item[0].confidence):
            x, y = _center(seen.box)
            width, height = seen.box[2] - seen.box[0], seen.box[3] - seen.box[1]
            best, best_step = None, math.inf
            for effect in live:
                if effect.class_id != seen.class_id or effect.uid in taken:
                    continue
                ex, ey = _center(effect.box)
                step_x = abs(x - ex) / max(width, effect.box[2] - effect.box[0], 1e-6)
                step_y = abs(y - ey) / max(height, effect.box[3] - effect.box[1], 1e-6)
                if step_x <= _EFFECT_STEP[0] and step_y <= _EFFECT_STEP[1] and step_x + step_y < best_step:
                    best, best_step = effect, step_x + step_y
            if best is None:
                self._effect_uid += 1
                best = Effect(uid=self._effect_uid, class_id=seen.class_id, role=role, t_first=t, t_last=t,
                              first_box=seen.box, box=seen.box, image=image,
                              owner=-1 if role is ClassRole.BONUS else None)  # 奖励道具不属于任何人
                self._effects.append(best)
            else:
                best.t_last, best.box = t, seen.box
                best.frames += 1
            taken.add(best.uid)
        # 无人认领的特效会保留到某只动物仍可能结束并认领它为止；被
        # 奖励遮住的那个只有在棋盘再次显示后才结束
        horizon = self._effect_lead_s + self._vanish_s + self._effect_wait_s + self._scene_s + 0.5
        last_unseen = max((span.end for span in self._unseen), default=-math.inf)
        kept: list[Effect] = []
        for effect in self._effects:
            if t - effect.t_last <= _EFFECT_TRACK_S or (
                    effect.owner is None and (t - effect.t_first <= horizon or t - last_unseen <= horizon)):
                kept.append(effect)
            elif effect.owner is None:
                self.orphan_effects += 1
        self._effects = kept

    def _could_claim(self, mole: Mole, effect: Effect) -> bool:
        """击杀特效出现在这只小怪可能正在死亡的时候，在它最后一个框内。棋盘被挡着时不见的那只，真正
        离开的时间不知道（它的 t_vanish 是棋盘回来的时候）：特效出现时它的存活时长早已用完的话，
        那个特效是它的洞里后来那只的。"""
        x, y = _center(effect.first_box)
        if not mole.t_appear <= effect.t_first:
            return False
        if mole.t_last_seen - self._effect_lead_s > effect.t_first:
            return False
        if mole.t_vanish is not None and effect.t_first > mole.t_vanish + self._effect_wait_s:
            return False
        if mole.unseen_end:
            due = self._due(mole, mole.t_appear)
            if due is not None and effect.t_first > due + self._life_tol_s:
                return False
        return _inside(x, y, mole.box, self.config.effect_margin)

    def _claim(self) -> None:
        """把每个新的击杀特效分给它所属的已消失小怪。仍在场、可能
        随后带着它消失的地鼠会让它等待；两只地鼠一样近时它不属于任何人，两只都不确定。"""
        for effect in self._effects:
            if effect.owner is not None or effect.role not in KILL_ROLES:
                continue
            pending = [m for m in self._pending if not m.boss and m.effect is None and self._could_claim(m, effect)]
            if not pending:
                continue
            present = [s.mole for s in self._slots.values()
                       if s.mole is not None and not s.mole.boss and self._could_claim(s.mole, effect)]
            x, y = _center(effect.first_box)
            ranked = sorted(pending + present, key=lambda m: _distance(x, y, m.box))
            best = ranked[0]
            if best.t_vanish is None:
                continue  # 宁可是仍在场的那只：等到它消失或留下
            if len(ranked) > 1:
                nearest, second = _distance(x, y, best.box), _distance(x, y, ranked[1].box)
                if nearest > _CLEAR_WINNER * second:
                    if ranked[1].t_vanish is None:
                        continue
                    effect.owner = -1
                    for mole in ranked:
                        if mole.t_vanish is not None and _distance(x, y, mole.box) * _CLEAR_WINNER <= nearest:
                            mole.mark(CONTESTED_EFFECT)
                    continue
            effect.owner = best.uid
            best.effect = effect

    def _bosses(self) -> list[Mole]:
        """尚未判定的大怪：站在它们的位置上，或已消失并在等待结果。不包括龙头：它没有自己的「打掉」「奖励」
        「被抢」，别的大怪的这些证据也不能落到它头上（它凭结算判：_slay_dragon）。"""
        bosses = [slot.mole for slot in self._slots.values() if slot.mole is not None and slot.mole.boss]
        bosses += [mole for mole in self._pending if mole.boss]
        return [mole for mole in bosses if mole.verdict is None and mole.slot != DRAGON_SLOT]

    def _claim_boss(self, t: float) -> None:
        """大怪证据。在大怪所站位置的「X打掉」说明它可能正在倒下，在大怪刚刚站过的位置的
        说明它被打倒了；之后继续被看到（包括飘走）时，它在那段时间内都是那只大怪的迹象。奖励
        或被抢类别决定等待它的那只大怪。"""
        for effect in self._effects:
            if effect.role not in BOSS_EFFECT_ROLES:
                continue
            if effect.owner is None:
                if effect.role is ClassRole.BOSS_HIT:
                    self._knock_down(effect)
                else:
                    self._decide(effect, t)
            if effect.owner is None or effect.t_last != t:
                continue
            if effect.role is not ClassRole.BOSS_HIT:
                self._given[effect.class_id] = t
                self._reward_still(effect, t)
                continue
            boss = next((m for m in self._bosses() if m.uid == effect.owner), None)
            if boss is None:
                continue
            boss.t_sign = t
            x, y = _center(effect.box)
            if _inside(x, y, boss.box, self.config.effect_margin):
                boss.t_held = t
                boss.t_up = None  # 它的「X打掉」在它身上：不是又站起来了

    def _knock_down(self, effect: Effect) -> None:
        """一个新的「X打掉」，交给它所显示的位置上的大怪，至少有那只大怪宽度的 _HIT_WIDTH。
        仍站着的大怪可能正在倒下（fall）：它消失时那个迹象在那里，才算被打倒
        （_end）。刚刚消失的大怪是被打倒了。不在任何大怪位置的「X打掉」是从
        被打倒的大怪那里飘走的那个小的。"""
        x, y = _center(effect.first_box)
        width = effect.first_box[2] - effect.first_box[0]
        kind = self._boss_of.get(effect.class_id)
        bosses = [m for m in self._bosses() if m.t_appear <= effect.t_first]
        there = [m for m in bosses if m.beaten is None and _inside(x, y, m.box, self.config.effect_margin)
                 and width >= _HIT_WIDTH * (m.box[2] - m.box[0])]
        # 一段时间前消失的那只不会被现在显示的东西打倒。而另一类型的那只（它的类型或
        # 迹象被误读：由它站的位置决定）只有在它就是这一刻消失时才算：之后的话，迹象是
        # 在它的位置上出现的下一只大怪
        own = [m for m in there if m.leading()[0] == kind
               and (m.t_vanish is None or effect.t_first <= m.t_vanish + self._effect_wait_s)]
        there = own or [m for m in there if m.t_vanish is None or effect.t_first <= m.t_vanish + self._vanish_s]
        if there:
            boss = min(there, key=lambda m: _distance(x, y, m.box))
            effect.owner = boss.uid
            if boss.t_vanish is None:  # 仍然站着
                if effect.t_first - boss.t_held > _EFFECT_TRACK_S:
                    boss.t_fall = effect.t_first
                boss.fall = effect
            elif not self._time_up(boss, effect.t_first):
                boss.beaten = effect
            return
        beaten = [m for m in bosses if m.beaten is not None and (kind is None or m.leading()[0] == kind)]
        if beaten:  # 从被打倒的大怪那里飘走的小的那个
            effect.owner = min(beaten, key=lambda m: _distance(x, y, m.box)).uid

    def _falling(self, boss: Mole) -> bool:
        """它的「X打掉」出现在大怪所站的位置，并且大约在大怪自己最后被看到时或之后被看到：
        它可能正在倒下。（在迹象消失很久之后仍站着被看到的不算。）"""
        return boss.fall is not None and boss.t_sign >= boss.t_last_seen - _FALL_WAIT_S

    def _going_down(self, boss: Mole) -> bool:
        """片刻之前它的「X打掉」在它身上：它可能正在倒下。在站着的大怪身上停留超过 _FALL_WAIT_S 的
        迹象是误读。"""
        return (boss.fall is not None and boss.t_last_seen - boss.t_held <= self._effect_lead_s
                and boss.t_last_seen - boss.t_fall <= _FALL_WAIT_S)

    def _down(self, bosses: list[Mole]) -> list[Mole]:
        """这些大怪中被打倒的那些；一只都没有时，可能正在倒下的那些。"""
        return [m for m in bosses if m.beaten is not None] or [m for m in bosses if self._falling(m)]

    @staticmethod
    def _ours(boss: Mole, t: float) -> bool:
        """t 之前我们点过它：t 时出来的奖励可能是它的（奖励是打倒它的那一下赢的）。"""
        return any(click.t_sent < t for click in boss.clicks)

    def _stand_up(self, t: float) -> None:
        """被当作已打倒、却又在它的位置上站着、持续足够久且身上没有它的「X打掉」的大怪，
        并没有被打倒（模型误读了），或者它被打倒了而它那个类型的下一只大怪立即
        出现在它的位置上。两者无法区分：它会被再次点击，并且不计入。"""
        for slot in self._slots.values():
            boss = slot.mole
            if (boss is not None and boss.beaten is not None and boss.verdict is None
                    and boss.t_up is not None and t - boss.t_up >= _STOOD_UP_S):
                boss.beaten = boss.fall = boss.t_up = None
                boss.t_sign = boss.t_held = boss.t_fall = -math.inf
                if boss.session_id == self.session_id:  # 否则：它的场次结束时仍在场（_release）
                    boss.mark(STOOD_UP)

    def _decide(self, effect: Effect, t: float) -> None:
        """给它那个类型的大怪的奖励（我们的）或被抢类别（别人的）：被打倒的那只，
        否则可能正在倒下的那只，否则（它的「X打掉」被漏掉）该类型唯一的那只。它
        无论大怪站在哪里都显示在同一处，因此它在哪里说明不了什么。它可能属于两只大怪时：两只都不
        计入。奖励只给它出来之前我们点过的大怪：打倒它的那一下得是我们的。模型偶尔把别的画面读成
        「X奖励」（宝库开出的奖，钥匙之后的那一页），场上那只 X 我们却一下都没点过：那不是它的奖励，
        它接着在场上，奖励页过后接着点、接着数；之后才点的也不算（_ours）。

        刚分出去的那个隔了一会儿又被看到（_REPEAT_S 以内），还是那一个：只有又一只被打倒的同类能领它，
        站着的同类不能（场上两只白熊，左边那只的奖励中间有大半秒没认出来，再认出来时不是右边那只的）。"""
        kind = self._boss_of.get(effect.class_id)
        bosses = [m for m in self._bosses() if m.t_appear <= effect.t_first]
        if effect.role is ClassRole.BOSS_REWARD:
            bosses = [m for m in bosses if self._ours(m, effect.t_first)]
        same = [m for m in bosses if kind is not None and m.leading()[0] == kind]
        again = t - self._given.get(effect.class_id, -math.inf) <= _REPEAT_S
        chosen = self._down(same) or ([] if again else same)
        if not chosen:
            if again:
                effect.owner = -1  # 已经分出去的那个，间隔之后再次看到
                return
            chosen = self._down(bosses)  # 大怪的类型被误读
        if not chosen:
            return  # 暂时不属于任何人
        if len(chosen) > 1:
            effect.owner = -1
            for mole in chosen:
                mole.mark(CONTESTED_EFFECT)
            return
        boss = chosen[0]
        effect.owner = boss.uid
        boss.effect = effect
        boss.verdict = ClassRole.KILL_SELF if effect.role is ClassRole.BOSS_REWARD else ClassRole.KILL_OTHER
        self._decided_at[boss.slot] = effect.class_id  # 它的奖励动画可能就在这里演（_encore）
        if effect.role is ClassRole.BOSS_REWARD:
            self._paying = (boss.uid, effect.class_id, t)  # 从现在到奖励页结束，屏幕上是它的奖励
            if self._plaques and boss.leading()[0] in self._plain:  # 白熊、龙龟：赢了多少写在之后的牌子上
                self._plaque_due.append(_PlaqueDue(boss.uid, effect.class_id, effect.t_first, t))
        slot = self._slots.get(boss.slot)
        if slot is not None and slot.mole is boss:
            self._end(slot, boss, t, vanished_at=None)
            slot.quiet_until = t + self._cooldown_s

    def _reward_still(self, effect: Effect, t: float) -> None:
        """这一帧又认出了一只白熊或龙龟的奖励：它的牌子在奖励过去之后才冒出来。隔了一会儿又认出来的（owner
        -1：已经分出去的那个）算最近领了这一类奖励的那只的。"""
        due = next((due for due in self._plaque_due if due.uid == effect.owner), None)
        if due is None and effect.owner == -1:
            due = next((due for due in reversed(self._plaque_due) if due.reward_class == effect.class_id), None)
        if due is not None:
            due.t_last = max(due.t_last, t)

    def _follow_plaque(self, t: float, detections: Sequence[Detection]) -> None:
        """「白熊龙龟结算」：白熊、龙龟的奖励过去之后，左下角头像旁边冒出来、写着它赢了多少的牌子（同时余额
        涨这么多）。_PLAQUE_GAP_S 没认出它就是没了，再认出来的是下一块。一块新的牌子是等着它的那些里最早
        的那只的（_plaque_for）；没有谁等着的不属于谁（比如别的大怪的牌子被认成了这一类）。等着的那只的
        奖励最后被认出之后 _PLAQUE_WAIT_S 还没等到，就不等了：它赢了多少没读到。"""
        if not self._plaques:
            return
        sure = [found for found in detections
                if found.class_id in self._plaques and found.confidence >= self.config.effect_confidence]
        best = max(sure, key=lambda found: found.confidence, default=None)
        self._plaque = None if best is None else _box_of(best)
        if best is not None:
            if t - self._plaque_seen > _PLAQUE_GAP_S:  # 新的一块
                self._plaque_first, self._plaque_owner = t, None
            self._plaque_seen = t
            if self._plaque_owner is None:
                self._plaque_owner = self._plaque_for()
        elif t - self._plaque_seen > _PLAQUE_GAP_S:
            self._plaque_owner = None
        self._plaque_due = [due for due in self._plaque_due if t - due.t_last <= _PLAQUE_WAIT_S]

    def _plaque_for(self) -> int | None:
        """现在这块牌子是谁的：等着的那些里最早的、奖励在它冒出来之前出来，最后被认出不早于它冒出来之前
        _PLAQUE_WAIT_S 的那只（它的 uid；它不再等着）。None：没有这样的。"""
        for index, due in enumerate(self._plaque_due):
            if due.t_first <= self._plaque_first and self._plaque_first - due.t_last <= _PLAQUE_WAIT_S:
                del self._plaque_due[index]
                return due.uid
        return None

    # -- 结果 -----------------------------------------------------------------------------

    def _settle(self, t: float) -> list[Settled]:
        out: list[Settled] = []
        waiting: list[Mole] = []
        for mole in self._pending:
            under_way = [click for click in mole.clicks if click.ok is None]
            if (under_way and t - max(click.t_sent for click in under_way) < _TAP_WAIT_S) or t < mole.settle_at:
                waiting.append(mole)
            elif mole.boss:
                decided = self._boss_outcome(mole, t)
                if decided is None:
                    waiting.append(mole)
                else:
                    self._finish(mole, decided[0], t, out, role=decided[1])
            elif mole.effect is None and (t < mole.deadline or t < mole.held_until):
                waiting.append(mole)
            elif mole.effect is not None:
                self._finish(mole, MoleOutcome.KILLED, t, out, role=mole.effect.role)
            else:
                if any(e.owner is None and e.role in KILL_ROLES and self._could_claim(mole, e) for e in self._effects):
                    mole.mark(CONTESTED_EFFECT)  # 可能属于它自己的特效仍在等另一只
                outcome, role = self._gone(mole, mole.t_last_seen - self._effect_lead_s, mole.deadline)
                self._finish(mole, outcome, t, out, role=role)
        self._pending = waiting
        return out

    def _boss_outcome(self, boss: Mole, t: float) -> tuple[MoleOutcome, ClassRole | None] | None:
        """被打掉（KILL_SELF：它的奖励；KILL_OTHER：被抢）、逃脱（超时），或 None：还没有。等奖励的
        reward_wait 从关于它的最后一个迹象算起；其间有奖励页挡着的，从奖励页结束算起：奖励页还在时
        它的奖励出不来。龙头等它的结算，至少等 _DRAGON_SETTLE_S。"""
        if boss.verdict is not None:
            return MoleOutcome.KILLED, boss.verdict
        wait = max(self._reward_wait_s, _DRAGON_SETTLE_S) if boss.slot == DRAGON_SLOT else self._reward_wait_s
        waited = t - self._after_rewards(max(boss.t_last_seen, boss.t_sign)) >= wait
        if boss.beaten is None:
            if not (waited or self._displaced(boss, t)):
                return None
            return self._gone(boss, boss.t_last_seen, boss.t_vanish if boss.t_vanish is not None else t)
        if boss.leading()[0] in self._stolen_shown:  # 只有它自己的被抢类别才能说明它被抢了
            if not waited:
                return None
            boss.mark(BOSS_UNRESOLVED)
            return MoleOutcome.UNCERTAIN, None
        return (MoleOutcome.KILLED, ClassRole.KILL_OTHER) if waited or self._displaced(boss, t) else None

    def _displaced(self, boss: Mole, t: float) -> bool:
        """大怪最后在那里之后，另一只动物出现在了大怪的位置上。其间有奖励页挡住过棋盘时不算：
        奖励页之后它的位置上总会有新的动物，它自己的奖励却可能排在奖励页后面，要等满 reward_wait。"""
        region = self._regions.get(boss.slot)
        if region is None:
            return False
        since = max(boss.t_last_seen, boss.t_held)
        if self._unseen_between(since, t, rewards_only=True):
            return False
        others = [self._slots[hole].mole for hole in region.holes if hole in self._slots]
        others += [self._slots[slot].mole for slot in self._sharing[boss.slot]]
        return any(other is not None and other is not boss and other.t_appear > since for other in others)

    def _tap_lost(self, mole: Mole) -> bool:
        """它的一次点击落在了奖励上（那时屏幕不接受点击），之后又有更多点击：它用了
        多少次因此偏差了那一次。它的最后一次点击可能在奖励出现之前就打掉了它。只对小怪用。"""
        for click in mole.clicks[:-1]:
            at = click.t_down if click.t_down is not None else click.t_sent
            if any(span.blocking and span.start - _BLOCK_LEAD_S <= at <= span.end for span in self._unseen):
                return True
        return False

    def _finish(self, mole: Mole, outcome: MoleOutcome, t: float, out: list[Settled], *,
                role: ClassRole | None = None) -> None:
        class_id, share = mole.leading()
        reason = mole.taint
        if (reason == STARTED_MIDWAY and outcome is MoleOutcome.KILLED and role is ClassRole.KILL_SELF
                and not mole.taps_unknown):
            # 开始时已经在场、被我们打掉了：打掉是确定的，我们点它的每一下也都在（开始之前没点过），照常计入，
            # 之后有别的原因的照样不计入。被抢的、超时的仍不计入：开始前它就在场，我们点它的机会比别的少
            reason = mole.taint_after
        if reason is None:
            if class_id is None or share < self.config.min_vote_share:
                reason = TYPE_UNCLEAR
            elif any(click.ok is False for click in mole.clicks):
                reason = TAP_FAILED
            elif outcome is MoleOutcome.KILLED and len(mole.clicks) >= self._tap_limit(mole):
                reason = MAX_CLICKS  # 点击停止之后才被打掉：它需要多少次未知
            elif outcome is MoleOutcome.KILLED and not mole.clicks:
                reason = NO_CLICKS
            elif outcome is MoleOutcome.KILLED and not mole.boss and self._tap_lost(mole):
                reason = TAP_BLOCKED  # 大怪要挨几十下，差这一下不要紧：照常记打掉，下数照常算
        final = MoleOutcome.UNCERTAIN if reason is not None else outcome
        slot = self._slots.get(mole.slot)
        if slot is not None:
            slot.last = (final, role, class_id, len(mole.clicks))
        if mole.session_id is None:
            return
        effect = mole.effect if mole.effect is not None else mole.beaten
        out.append(Settled(
            uid=mole.uid, session_id=mole.session_id, slot=mole.slot, class_id=class_id,
            class_name=self.name(class_id), vote_share=share,
            votes={self.name(key) or str(key): count for key, count in sorted(mole.votes.items())},
            frames=mole.frames, outcome=final, reason=reason,
            effect_class=self.name(effect.class_id) if effect else None, effect_role=role,
            clicks=tuple(mole.clicks), box=mole.box, effect_box=effect.first_box if effect else None,
            t_appear=mole.t_appear, t_confirm=mole.t_confirm, t_last_seen=mole.t_last_seen,
            t_vanish=mole.t_vanish, t_effect=effect.t_first if effect else None, t_decided=t,
            image_appear=mole.image_appear, image_last=mole.image_last,
            image_effect=effect.image if effect else None, image_vanish=mole.image_vanish,
        ))

    # -- 循环和页面需要的内容 ------------------------------------------------------

    def _tap_limit(self, mole: Mole) -> int:
        if mole.slot == DRAGON_SLOT:
            return self.config.max_clicks_per_dragon
        return self.config.max_clicks_per_boss if mole.boss else self.config.max_clicks_per_mole

    def _ready_at(self, mole: Mole, t_appear: float) -> float:
        """从这时起才点它（Target.t_ready）；小怪不等，就是 t_appear。

        大怪按 class_wait_ms 先等：从第一次看到它起，按它被读成过的各类里等得最久的那类等。狮子混读成不用等的
        白熊、白熊领先的那几帧也照样等；在场早就等够了的，读成别的也不影响。位置上可能换了一只、还没确认时，
        还要等到看到另一只以后、另一只那一类该等的时候：原来那只还在、真换了一只，两种都等够。确认换了一只，
        或漏检一阵后回来读成了别的类、被当成新的一只，也等到原来那只该等的时候（t_hold）。"""
        if not mole.boss:
            return t_appear
        ready = max(mole.t_hold, mole.t_appear + self._longest_wait(mole.votes))
        if mole.switch is not None:
            ready = max(ready, mole.switch.t_first + self._wait.get(mole.switch.class_id, 0.0))
        return ready

    def _longest_wait(self, classes: Iterable[int]) -> float:
        """这些类里等得最久的那类要等几秒（class_wait_ms）；都不用等是 0。"""
        return max((self._wait.get(class_id, 0.0) for class_id in classes), default=0.0)

    def _held_at(self, index: int) -> float:
        """在大怪位置 index 新认出一只大怪时，它至少要等到的时候（Mole.t_hold）。同一处（和它共用洞的位置也算）
        不见了、还在等结果、没被打倒的那只，和还没确认就漏了一帧、被丢掉的候选，可能就是它：漏检了一阵，回来
        读成了别的类。它们该等到的时候都要等够。真来了新的一只时，前一只早就等够了，不受影响。"""
        sharing = self._sharing.get(index, frozenset((index,)))
        held = max((self._slots[other].held for other in sharing if other in self._slots), default=-math.inf)
        for mole in self._pending:
            if mole.boss and mole.slot in sharing and mole.verdict is None and mole.beaten is None:
                held = max(held, self._ready_at(mole, mole.t_appear))
        return held

    def targets(self) -> list[Target]:
        """奖励在屏幕上时什么都没有，我们点过的大怪被打倒后在等奖励时也一样（reward_due）；绝不包括
        被打倒的大怪，也不包括可能正在倒下的大怪。"""
        if self.session_id is None or self.reward_showing or self.reward_due:
            return []
        out: list[Target] = []
        for slot in self._slots.values():
            mole, seen = slot.mole, slot.seen
            if mole is None or seen is None or mole.session_id is None:
                continue
            if mole.beaten is not None or mole.verdict is not None:
                continue
            if self._going_down(mole):
                continue  # 片刻之前它的「X打掉」在它身上：它可能正在倒下
            if len(mole.clicks) >= self._tap_limit(mole):
                continue
            # 换没换还没确认时点的，换了的话算新的那只（_replace）：新出来的大怪不借上一只的时间
            t_appear = mole.t_appear if mole.switch is None else mole.switch.t_first
            out.append(Target(slot=slot.index, uid=mole.uid, box=seen.box, clicks=len(mole.clicks),
                              t_confirm=mole.t_confirm, t_appear=t_appear, t_ready=self._ready_at(mole, t_appear)))
        return out

    def boss_up(self) -> bool:
        """大怪站在它的位置上且仍需被击打：属于这个场次、没有被打倒、低于
        它的点击上限。这一帧是否显示它并不重要（targets() 会问这个）：模型漏掉
        一帧的大怪，或在奖励后面的大怪，仍然在场。龙头不算：它有自己的倍率（dragon_up）。"""
        if self.session_id is None:
            return False
        return any(
            mole is not None and mole.boss and mole.session_id is not None and mole.beaten is None
            and mole.verdict is None and len(mole.clicks) < self._tap_limit(mole)
            for mole in (slot.mole for slot in self._slots.values() if slot.index != DRAGON_SLOT))

    def dragon_up(self) -> bool:
        """龙头在场且仍需被击打：属于这个场次、还没判定、低于它的点击上限（和 boss_up 一样，这一帧是否
        显示它并不重要）。它出来后先等的那几秒里也算：倍率先调好。"""
        slot = self._slots.get(DRAGON_SLOT)
        head = slot.mole if slot is not None else None
        return (self.session_id is not None and head is not None and head.session_id is not None
                and head.verdict is None and len(head.clicks) < self._tap_limit(head))

    def add_click(self, uid: int, click: Click) -> bool:
        """记录对在场动物下令的一次点击；它已经不在时为 False。"""
        for slot in self._slots.values():
            if slot.mole is not None and slot.mole.uid == uid:
                slot.mole.clicks.append(click)
                return True
        return False

    def view(self, t: float) -> list[SlotView]:
        """洞按顺序，然后大怪槽位按顺序。"""
        # 动物已消失的槽位会显示它（如果有多个在等待，显示最新的），直到它的结果被判定
        ended = {mole.slot: mole for mole in self._pending}
        out: list[SlotView] = []
        for slot in sorted(self._slots.values(), key=lambda s: (s.index < 0, abs(s.index))):
            mole = slot.mole
            shown = mole
            if mole is not None:
                if mole.beaten is not None or mole.verdict is not None:
                    state = HoleState.BEATEN
                else:
                    state = HoleState.HITTING if mole.clicks else HoleState.CONFIRMED
            elif slot.index in ended:
                shown = ended[slot.index]
                state = HoleState.BEATEN if shown.beaten is not None else HoleState.ENDED
            elif t < slot.quiet_until:
                state = HoleState.COOLDOWN
            else:
                state = HoleState.EMPTY
            region = self._regions.get(slot.index)
            last = slot.last
            if region is not None:
                holes = region.holes
            else:  # 洞是它自己；龙头的槽位不覆盖洞
                holes = (slot.index,) if slot.index >= 0 else ()
            out.append(SlotView(
                slot=slot.index, holes=holes, state=state,
                class_id=shown.leading()[0] if shown else None, clicks=len(shown.clicks) if shown else 0,
                seen=slot.seen, mole_uid=mole.uid if mole else None,
                last_outcome=last[0] if last else None, last_effect_role=last[1] if last else None,
                last_class_id=last[2] if last else None, last_clicks=last[3] if last else None,
            ))
        return out

    @property
    def pending(self) -> int:
        return len(self._pending)

    def anchors(self, detections: Sequence[Detection]) -> list[tuple[float, float]]:
        """一帧中确定的地鼠（不是大怪）的底部中央：洞校准所聚类的内容。"""
        return [
            ((found.x1 + found.x2) / 2, found.y2) for found in detections
            if self.role(found.class_id) is ClassRole.MOLE and found.confidence >= self.config.confidence
        ]
