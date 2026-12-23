import {
  FRACTION_KEYS, clampTunable, lifetimeText, lowconfSkipOf, parseLifetime, parseWait, uncertainReasonsOf, waitText,
  type WhackClass,
  type WhackClassRole, type WhackConfig, type WhackConfigState, type WhackKeyframeMode, type WhackNumberKey,
  type WhackStakeMethod, type WhackUncertainReason,
} from '../../entities/whack'

/** The pages of the parameters panel: four of numbers and choices, one of the model's classes. */
export type SettingsTab = 'tap' | 'stake' | 'judge' | 'picture' | 'classes'
export type ParamTab = Exclude<SettingsTab, 'classes'>

export const SETTINGS_TABS: readonly { key: SettingsTab; label: string }[] = [
  { key: 'tap', label: '点击' },
  { key: 'stake', label: '倍率' },
  { key: 'judge', label: '判定' },
  { key: 'picture', label: '画面' },
  { key: 'classes', label: '类别' },
]

export interface ParamField {
  key: WhackNumberKey
  label: string
  unit?: string
  hint?: string
}

export interface ParamSection {
  title: string
  fields: readonly ParamField[]
  /** 关键帧截图 comes after the numbers here: the one setting that is a choice, not a number. */
  keyframes?: true
  /** 低置信度截图 on or off comes before the numbers here: they are what it keeps. */
  lowconf?: true
  /** 不确定的画面：开关在这里的数字前面，只放哪些原因的那一组勾选在数字后面。 */
  uncertain?: true
  /**
   * 自动倍率. rule: on or off and its two stakes come before the number here; method: how the stake is changed
   * is the one setting here.
   */
  stake?: 'rule' | 'method'
  /** The rules the numbers belong to, opened from the heading. */
  note?: string
}

/** Every number that can be tuned, by page and under the heading it belongs to. */
export const PARAM_SECTIONS: Readonly<Record<ParamTab, readonly ParamSection[]>> = {
  tap: [
    {
      title: '节奏', fields: [
        { key: 'tapIntervalMs', label: '两次点击的最短间隔', unit: 'ms', hint: '所有洞合起来算；多只同时在场时轮流点' },
        { key: 'holeIntervalMs', label: '同一个洞两次点击的最短间隔', unit: 'ms', hint: '游戏要一点时间才认这一下' },
        { key: 'pressMs', label: '按下多久再抬起', unit: 'ms' },
      ],
      note: '大怪出来后先等多久，在「类别」页大怪那几行里按类设。',
    },
    {
      title: '上限', fields: [
        { key: 'maxClicksPerMole', label: '每只小怪最多点', unit: '下',
          hint: '点满就停手；之后到时间回去的照常算超时，停手后才被打掉的记为不确定（要几下说不准）' },
        { key: 'maxClicksPerBoss', label: '每只大怪最多点', unit: '下',
          hint: '大怪每一下都赚，打中的机会和已经点了几下无关，别设得比它在场时能点的少'
            + '（在场约 52 秒，同一洞间隔 250 ms 时约 210 下）；点满后的记法和小怪一样' },
        { key: 'maxClicksPerDragon', label: '每只龙头最多点', unit: '下',
          hint: '龙头是「龙」的横幅之后进场的那条龙身上要打的地方，单独一个上限'
            + '（没被打掉时在场约 102 秒，先等 3 秒，同一处间隔 300 ms 时约 330 下）；点满后的记法和大怪一样' },
      ],
      note: '龙头只在「龙」的横幅（强敌来袭）之后出来：横幅出现后场上的动物最多再待几秒就退场，然后龙进场。'
        + '认出龙头后先等一会儿再点（默认 3 秒，在「类别」页龙头那一行改），用「倍率」页里「龙头在场时」的倍率打，'
        + '每一下照常记。它没有「打掉」「奖励」特效：我们打掉它，屏幕上直接弹出「奖励结算」，'
        + '牌子上赢得的金币加上结算页上方三块宝藏（倍率的 100 倍），÷ 倍率就是它的倍数；'
        + '没等到结算就不见了的，到了出场时长算超时，'
        + '没到的记为不确定（奖励页挡着时不见的算被抢）。'
        + '没看到横幅时（比如连上设备时龙已经在场），场上没有别的动物才认它。',
    },
    {
      title: '自动停止', fields: [
        { key: 'stopMinutes', label: '点击满', unit: '分钟', hint: '从按「开始」算起；0 表示不按时间停' },
        { key: 'stopGainWan', label: '赚了', unit: '万', hint: '余额比本金多出这么多；0 表示不用这一条，下面几条也一样' },
        { key: 'stopGainPct', label: '赚了本金的', unit: '%' },
        { key: 'stopLossWan', label: '亏了', unit: '万', hint: '余额比本金少了这么多' },
        { key: 'stopLossPct', label: '亏了本金的', unit: '%' },
        { key: 'dayGainWan', label: '这个号今天净赚', unit: '万',
          hint: '和这个号今天的起点比，不和本金比：同一个号今天打了几场，合起来算' },
        { key: 'dayLossWan', label: '这个号今天净亏快到', unit: '万',
          hint: '再点一下就到这个数时停，会到它的点击不发。游戏里一个号一天净亏到 2 亿，分数就用不了了：'
            + '填 19800，留一点余量' },
        { key: 'stopProfit', label: '大怪的「倍数 − 击打数」达到', unit: '倍率',
          hint: '0 表示不按这个停' },
      ],
      note: '每一条填 0 表示不用；设了几条的话，哪一条先到就按哪一条停，和按「停止」一样（开着自动倍率的话先调回'
        + '平时的倍率），页面上会提示为什么停了。'
        + '本金是开始点击后第一次读到的余额（画面左下角），每次开始点击重新算；赚、亏都是现在的余额和本金比，'
        + '小怪、大怪、钥匙都算在里面，实时区上方的「盈亏」显示的就是它。看余额的几条：读到满足时先停手，之后 2 秒'
        + '读到的都满足才停，读到一次不满足（一两帧读错）就接着点；奖励页遮住余额时不算数，等露出来再看。'
        + '该停的时候屏幕上有奖励页、或者正在执行动作，先等它们完（最多 20 秒）再停，等的时候不点。'
        + '余额不够点一下（低于平时的倍率；没开自动倍率时低于游戏里现在的倍率）时总是停，不用设。'
        + '「这个号今天」的两条和这个号今天的起点比，一天按北京时间零点分。起点是程序自己认的：停下以后没断开设备、'
        + '游戏的控件一直看得见，就是同一个号接着打，沿用上一场的起点；否则按余额接，这一场开始时的余额和今天更早'
        + '某一场结束时的差不到 30 万，就是同一个号，沿着往回找到今天最早的那一场；差得多一些（100 万以内，或者刚停下'
        + ' 3 分钟内就开始、500 万以内）只在起点会更高、线更靠前时才接；接不上就是这一场的本金。点着点着过了零点，'
        + '起点换成那时的余额。认出来的起点写在实时区上方「盈亏」那一格里，开始点击后看一眼对不对：'
        + '断开设备以后在程序外面动过余额（手动打、充值、转出）的，程序看不到。'
        + '「今天净亏快到」是不让过线的：余额按确认的减去还在路上的点击算（最近 3 秒发出的都当成还在路上，'
        + '离线只剩几下时点得慢），会让净亏到这个数的那一下不发；'
        + '打大怪的倍率比剩下的还大时先退到够得着的一档，连「独自打大怪时」的倍率也不够了就停；'
        + '余额、倍率读不准时先不点；设了它、画面又读不了余额时不让开始点击。'
        + '「倍数 − 击打数」：本次点击里我们打掉的大怪读到的倍数加起来，减去击打数，就是大怪赚了多少个倍率'
        + '（一下花一个倍率，倍数 N 赢回 N 个倍率），实时区上方的「大怪盈亏」显示的就是它。'
        + '击打数是点在大怪上实际扣了钱的下数：拿画面上的余额对，扣了几个倍率就是几下（扣的钱 ÷ 倍率）；'
        + '大怪刚被打倒、超时退场时还在点的那些下游戏不收钱，不算。点出去半秒左右才对得出来，不是一点就准。'
        + '和小怪同一档点的（没开自动倍率、桌上有别人、还没升到打大怪的倍率时）扣的钱分不清是谁的，'
        + '余额过 1 亿后倍率不是整万的也看不出来，这些照旧按发出去的下数算。'
        + '只算大怪，龙头、小怪和钥匙不算；'
        + '倍率不同的大怪直接相加，不按金额折算；结算没读到倍数的不算赢，按默认倍数记的白熊、龙龟按默认倍数算。'
        + '每次开始点击从 0 算起。',
    },
    {
      title: '检测', fields: [
        { key: 'confidence', label: '地鼠的置信度下限' },
        { key: 'effectConfidence', label: '特效的置信度下限', hint: '「小怪打掉」「狮子奖励」「钥匙奖励」这类，还有「龙」' },
      ],
    },
  ],
  stake: [
    {
      title: '自动倍率',
      stake: 'rule',
      fields: [
        { key: 'stakeBankroll', label: '余额至少是倍率的', unit: '倍',
          hint: '余额不到「倍率 × 这个数」就不用那一档，退到够得着的最高一档（不低于平时的倍率）；读不出余额时只用平时的倍率。'
            + '默认 1700 约是半个凯利：每一下最多押余额的约 0.06%，余额 170 万起押 1,000，1700 万起押 1 万（不超过「独自打大怪时」的倍率）' },
        { key: 'stakeChase', label: '追分：离目标差的金币至少是倍率的', unit: '倍',
          hint: '0 表示不用。离最近的一条「赚了就停」还差的金币，够得上「倍率 × 这个数」的最高一档，就是独自打大怪时用的倍率'
            + '（不低于上面选的那一档）。填 800、上面选 5 万：差 8000 万以上用 10 万，差 1.6 亿以上用 20 万' },
      ],
      note: '只在点击时管倍率，一切以画面上读到的为准。桌上有别的玩家（左右两侧有头像）、没有大怪在场、'
        + '或者还不确定有没有别人时，用「平时的倍率」；只有自己、又有大怪在场时调到「独自打大怪时」的倍率，'
        + '大怪走了或者有人进来就调回去。倍率比平时的高时只点大怪（小怪每一下都是亏的，倍率越高亏得越多）；'
        + '比该用的还高、或者读不出现在的倍率时先不点，调好、读出来再点。'
        + '龙头在场时（从认出它起，先等的那几秒也算）用「龙头在场时」的倍率，不看桌上有没有别人；'
        + '游戏里的倍率比它高时什么都不点，调下来再点；龙头走了按上面的规则调回去。'
        + '停止点击、或者点击中把它关掉时，先把倍率调回「平时的倍率」；急停和断开来不及调，页面会提示当时的倍率。'
        + '关着的时候只管龙头：龙头在场时照样调到「龙头在场时」的倍率（调下来之前不点它），走了调回它出来之前游戏里的'
        + '倍率，停止点击时还没调回去的也调回去；别的时候不动游戏里的倍率，每一下都按游戏里现在的倍率算。'
        + '追分：目标是「点击」页「自动停止」里最近的一条「赚了就停」（赚了多少万、赚了本金的百分之几、这个号今天净赚），'
        + '一条都没设就不升档。离目标越远押得越大，照样要余额够、不过当日亏损线。'
        + '800 是 2026-12-23 用实测的倍数算出来的（一个号一天从起点打到赚够目标或者净亏 2 亿为止）：'
        + '游戏的总回本在 0.98 到 1.02 之间说不准，回本低时落后了押大一点、少打几下更容易赚到目标，回本高时一直押小的最好，'
        + '800 在哪一种下都只比各自最好的打法低 2 个点左右（目标 3500 万时赚到的机会约 76% / 83% / 88%）。'
        + '它改变的是赚到目标的机会，不是平均赚多少：平均下来赚还是亏，看的是游戏的回本。',
    },
    {
      title: '怎么切换',
      stake: 'method',
      fields: [],
      note: '点箭头：点倍率数字两边的箭头，一次一档；每点一下都按画面上的读数核对，连点 3 下倍率没变就算没切成，过一会儿再试。'
        + '面板直选：点倍率数字打开面板，再点要的那一档；没切成会改用箭头。面板直选还没有在真机上验证过。'
        + '第一次用之前，先在画面上方「倍率」一栏手动切换一次，看它切得对不对。'
        + '控件的位置是在一种比例的画面上量的（默认 1280×800），比例不同的画面读不了倍率，'
        + '要把在那种画面上量好的位置写进数据目录的 hud.json，再重启后端。',
    },
  ],
  judge: [
    {
      title: '出现和消失（防抖）', fields: [
        { key: 'appearFrames', label: '连续看到几帧才算出现', unit: '帧' },
        { key: 'appearMs', label: '并且至少持续', unit: 'ms' },
        { key: 'vanishFrames', label: '连续几帧看不到才算消失', unit: '帧' },
        { key: 'vanishMs', label: '并且至少持续', unit: 'ms' },
        { key: 'cooldownMs', label: '判定后这个洞冷却', unit: 'ms', hint: '免得把消失动画当成新的一只' },
      ],
    },
    {
      title: '小怪：打掉、被抢还是超时', fields: [
        { key: 'effectWaitMs', label: '消失后最多等特效', unit: 'ms',
          hint: '「小怪打掉」算打掉，「小怪被抢」算被抢；等满都没有（或洞里换成别的动物）：到了出场时长算超时，没到记为不确定' },
        { key: 'effectLeadMs', label: '特效最多可以早于消失', unit: 'ms' },
        { key: 'effectMargin', label: '特效位置的容差', hint: '把地鼠最后的框向外扩大这么多倍再看特效在不在里面' },
        { key: 'minVoteShare', label: '类型投票的最低占比', hint: '出现期间所有帧投票，票数不够的记为不确定' },
        { key: 'switchFrames', label: '换成另一种动物：连续', unit: '帧' },
        { key: 'switchMs', label: '换成另一种动物：至少', unit: 'ms' },
      ],
    },
    {
      title: '出场时长',
      fields: [
        { key: 'lifeToleranceMs', label: '比出场时长早多少还算超时', unit: 'ms',
          hint: '没被打掉的动物到了出场时长自己回去；早于这么多就不见了、又没看到击杀特效的记为不确定' },
        { key: 'dragonStayMs', label: '「龙」出现后最多再停留', unit: 'ms',
          hint: '「强敌来袭」时场上每只动物头上挂一个倒计时，到点离场：出场时长缩到这么久，本来剩得更少的照旧' },
      ],
      note: '每一类的出场时长在「类别」页里填，从第一次看到算起。奖励页挡住画面时不点，看不到的动物也不当作消失；'
        + '奖励页到最后压暗的「奖励结算」消失为止（白熊、龙龟的奖励后面没有结算；模型不认识「奖励结算」时，'
        + '认出奖励以后、棋盘上又看到动物之前都算奖励页，最多 15 秒）。奖励页过后还在原位的是同一只，'
        + '接着点、接着数；不在了的，到了出场时长算超时，没到算被抢（奖励页期间我们点不了）。',
    },
    {
      title: '大怪',
      fields: [
        { key: 'rewardWaitMs', label: '打倒后最多等奖励', unit: 'ms',
          hint: '等到「X奖励」算打掉，等满没有算被抢；中间来了别的奖励页的，从奖励页结束算起。'
            + '我们点过它的话，等的这段时间什么都不点。'
            + '白熊只认「白熊被抢」，两样都没有记为不确定' },
        { key: 'plainPayout', label: '白熊、龙龟按多少倍记', unit: '倍',
          hint: '我们打掉的大怪的倍数 = 结算页上赢得的金币 ÷ 打倒它时的倍率。白熊和龙龟的奖励后面没有结算页，'
            + '赢了多少写在之后头像旁的小牌子（「白熊龙龟结算」）上；模型不认识这一类时读不到，按这个数记；0 表示不记' },
      ],
      note: '大怪倒下离场才算打倒：「X打掉」出现在还站着的大怪身上只是疑似，先停手一会儿（最多 1.5 秒），它不见了才不再点、'
        + '开始等奖励；一直站着就接着点。判为打倒后又站稳 2 秒、身上也没有「X打掉」的，撤销、接着点，这一只记为不确定。'
        + '站满了出场时长才出现的「X打掉」不算打倒，按超时。',
    },
    {
      title: '异常情况', fields: [
        { key: 'maxFrameGapMs', label: '画面中断超过', unit: 'ms', hint: '中间发生了什么不知道，在场的记为不确定' },
        { key: 'staleFrameMs', label: '画面比这更旧就不点', unit: 'ms' },
        { key: 'sceneChangeHoles', label: '几个洞一起清空算换场景', unit: '个' },
        { key: 'sceneChangeMs', label: '「一起」指在这段时间内', unit: 'ms' },
      ],
    },
  ],
  picture: [
    {
      title: '预览和截图', keyframes: true, fields: [
        { key: 'previewFps', label: '预览帧率', unit: '帧/秒', hint: '10–15 合适；只影响页面预览' },
      ],
    },
    {
      title: '低置信度截图',
      lowconf: true,
      fields: [
        { key: 'lowconfMin', label: '检测框的置信度不低于', hint: '再低多半是误检，存了也没用' },
        { key: 'lowconfMax', label: '并且低于', hint: '要大于上一项；到了这个数模型已经很有把握，不用存' },
        { key: 'lowconfGapS', label: '两张之间至少隔', unit: '秒' },
        { key: 'lowconfMaxFrames', label: '每次点击最多存', unit: '张' },
      ],
      note: '点击时，画面里只要有一个框的置信度落在这个区间（模型拿不准），就把原始画面（不带框）存进当前保存位置，'
        + '每次点击存成一个视频「打地鼠低置信度 第几次 + 时间」，在数据页和标注工作台里都能看到。'
        + '模型在这一帧找到的框（低到下限的也算）作为待确认的标注，确认或改正后就能拿去训练。'
        + '同一个位置、同一类的框 10 秒内只存一张；保存位置里没有同名类别的框不写进标注。'
        + '下面「这些类型拿不准也不存」勾上的类型，框落在区间里也不算拿不准：只有它们拿不准的画面不存，'
        + '也不占间隔和张数的名额；因为别的类型存下的画面里，它们的框照样写进待确认的标注（一帧要标全，'
        + '漏标的东西会被模型当成背景学）。'
        + '只影响存图：点哪只照旧只看「点击」页「检测」里的置信度下限。',
    },
    {
      title: '不确定的画面',
      uncertain: true,
      fields: [
        { key: 'uncertainMaxFrames', label: '每次点击最多放', unit: '张',
          hint: '只数点击时放进去的，放满以后这一次点击就不再放；在标注里删掉的不退回名额，「把记录里的放进来」不算在内' },
      ],
      note: '点击时，一只动物记成不确定、原因又是下面勾选了的，就把它的原始画面（不带框）放进当前保存位置：'
        + '第一帧没看到它的那一张（模型漏认或认成别的那一帧，最值得标；跟踪器有这一帧时才有）、确认出现时的那一张，'
        + '带特效的再加特效那一张。每次点击存成一个视频「打地鼠不确定 第几次 + 时间」，在数据页和标注工作台里都能看到；'
        + '落在同一个 0.1 秒里的几张只放一张，放进来的画面没有标注，可以先用自动标注标一遍再确认。'
        + '和上面的「关键帧截图」各管各的：关键帧不存，这里也照样放。'
        + '数据页「不确定的画面」里的「把记录里的放进来」也只放勾选了原因的，但不看这里的开关和上限；'
        + '它放的是关键帧里「出现」那一张，没存关键帧的记录放不了。'
        + '原因里前四种可能是模型漏认、认错造成的，默认只勾了它们；其余的（换场景、开始或停止时还在场、画面被挡住、'
        + '点击没到……）多半和模型认得准不准无关。',
    },
    {
      title: '保留数据',
      fields: [
        { key: 'clipSeconds', label: '内存里保留最近', unit: '秒', hint: '点「保留数据」时存下的就是这么长' },
        { key: 'clipFps', label: '每秒保留', unit: '帧', hint: '越多越占内存，最多占 512 MB，超出时先丢最早的' },
      ],
      note: '连接设备后就在内存里缓存原始画面（不带框）；点画面上方的「保留数据」，把它存进当前保存位置，'
        + '成为标注工作台里的一个视频。断开或急停后还能保存断开前的画面。',
    },
  ],
}

const PARAM_TABS = Object.keys(PARAM_SECTIONS) as ParamTab[]

/** A tunable as the page writes it: fractions with two decimals. */
export function shownNumber(value: number, key: WhackNumberKey): string {
  return FRACTION_KEYS.has(key) ? value.toFixed(2) : String(value)
}

/** What the arrow keys step a number by: 10 ms at a time, a hundredth of a fraction, else one. */
export function paramStep(field: ParamField): number {
  if (FRACTION_KEYS.has(field.key)) return 0.01
  return field.unit === 'ms' ? 10 : 1
}

export function paramFieldId(key: WhackNumberKey): string {
  return `wk-param-${key}`
}

export function lifeFieldId(classId: number): string {
  return `wk-life-${classId}`
}

export function waitFieldId(classId: number): string {
  return `wk-wait-${classId}`
}

/**
 * 数字框里打了不成数的内容（如「2e」「-」）时，浏览器给的是空串，和清空了一样。记成这个：算填错、存不了，
 * 不会被当成「空着」（不知道、一出来就点）存下。
 */
export const NOT_A_NUMBER = '?'

/** 类别页数字框里现在填的：打的不成数时是 NOT_A_NUMBER。 */
export function fieldText(input: { value: string; validity: { badInput: boolean } }): string {
  return input.validity.badInput ? NOT_A_NUMBER : input.value
}

/** 交给数字框显示的：NOT_A_NUMBER 给空串，框里打的内容由浏览器留着，不会被冲掉。 */
export function shownText(text: string): string {
  return text === NOT_A_NUMBER ? '' : text
}

/**
 * 离开类别页时用：框跟着卸载，里面打的不成数的字也没了（浏览器不给读出来），状态里的 NOT_A_NUMBER 一并去掉，
 * 回来时框里是保存的值，不会是一个标着填错的空框。
 */
export function withoutUnreadable(edits: SettingsEdits): SettingsEdits {
  const readable = (record: Readonly<Record<string, string>>) =>
    Object.fromEntries(Object.entries(record).filter(([, text]) => text !== NOT_A_NUMBER))
  const found = [edits.lives, edits.waits].some(record => Object.values(record).includes(NOT_A_NUMBER))
  return found ? { ...edits, lives: readable(edits.lives), waits: readable(edits.waits) } : edits
}

// --- what is typed and not saved yet ---

/** The changes on the page that are not saved: an entry only for what was touched. */
export interface SettingsEdits {
  /** Numbers as typed. */
  texts: Readonly<Partial<Record<WhackNumberKey, string>>>
  keyframes: WhackKeyframeMode | null
  /** 低置信度截图 on or off; null while untouched. */
  lowconf: boolean | null
  /** 低置信度截图：不看的类型，整张列表（按模型里的顺序，模型里没有的在后面）；没动过时为 null。 */
  lowconfSkip: readonly string[] | null
  /** 不确定的画面：点击时放不放；没动过时为 null。 */
  uncertainFrames: boolean | null
  /** 不确定的画面：选了的原因，整张列表（按固定的顺序）；没动过时为 null。 */
  uncertainReasons: readonly WhackUncertainReason[] | null
  /** 自动倍率 on or off, its stakes and how the stake is changed; null while untouched. */
  stakeAuto: boolean | null
  stakeLow: number | null
  stakeBoss: number | null
  /** 龙头在场时的倍率。 */
  stakeDragon: number | null
  stakeMethod: WhackStakeMethod | null
  /** By class name. */
  roles: Readonly<Record<string, WhackClassRole>>
  /** Lifetimes as typed (seconds), by class name. */
  lives: Readonly<Record<string, string>>
  /** 大怪出来后先等的时间，按填的（秒），按类别名。 */
  waits: Readonly<Record<string, string>>
}

export const NO_EDITS: SettingsEdits = {
  texts: {}, keyframes: null, lowconf: null, lowconfSkip: null, uncertainFrames: null, uncertainReasons: null,
  stakeAuto: null, stakeLow: null, stakeBoss: null, stakeDragon: null, stakeMethod: null, roles: {}, lives: {}, waits: {},
}

/** 「不确定的画面」里不是数字的两项在页面上的 id：开关，和原因那一组。 */
export const UNCERTAIN_FIELD_IDS = { on: 'wk-param-uncertain-frames', reasons: 'wk-param-uncertain-reasons' } as const

/** 「低置信度截图」里不看的类型那一组在页面上的 id。 */
export const LOWCONF_SKIP_FIELD_ID = 'wk-param-lowconf-skip'

/** The ids of the settings of 自动倍率 that are picked, not typed. */
export const STAKE_FIELD_IDS = {
  auto: 'wk-param-stake-auto', low: 'wk-param-stake-low', boss: 'wk-param-stake-boss',
  dragon: 'wk-param-stake-dragon', method: 'wk-param-stake-method',
} as const

function without<T>(record: Readonly<Record<string, T>>, key: string): Record<string, T> {
  const rest = { ...record }
  delete rest[key]
  return rest
}

/**
 * What a number typed comes to. same: it is the saved one; changed: it is saved as typed; adjusted: it is saved
 * as another (out of the range, or finer than the tunable goes); invalid: not a number.
 */
export type TypedNumber =
  | { kind: 'same' }
  | { kind: 'changed'; value: number }
  | { kind: 'adjusted'; value: number }
  | { kind: 'invalid' }

export function typedNumber(key: WhackNumberKey, text: string, state: WhackConfigState): TypedNumber {
  const trimmed = text.trim()
  const typed = trimmed === '' ? Number.NaN : Number(trimmed)
  const value = clampTunable(key, typed, state)
  if (value === null) return { kind: 'invalid' }
  if (value !== typed) return { kind: 'adjusted', value }
  return value === state.config[key] ? { kind: 'same' } : { kind: 'changed', value }
}

export type TypedLife = { kind: 'same' } | { kind: 'changed'; ms: number } | { kind: 'invalid' }

function savedLife(name: string, state: WhackConfigState): number {
  return state.config.classLifeMs[name] ?? 0
}

export function typedLife(name: string, text: string, state: WhackConfigState): TypedLife {
  const ms = parseLifetime(text)
  if (ms === null) return { kind: 'invalid' }
  return ms === savedLife(name, state) ? { kind: 'same' } : { kind: 'changed', ms }
}

/** 填的「出来后先等」：same 和保存的一样，changed 按填的保存，invalid 存不了。 */
export type TypedWait = TypedLife

export function typedWait(name: string, text: string, state: WhackConfigState): TypedWait {
  const ms = parseWait(text)
  if (ms === null) return { kind: 'invalid' }
  return ms === (state.config.classWaitMs[name] ?? 0) ? { kind: 'same' } : { kind: 'changed', ms }
}

export function withText(edits: SettingsEdits, key: WhackNumberKey, text: string): SettingsEdits {
  return { ...edits, texts: { ...edits.texts, [key]: text } }
}

/** The field was left: a number that is the saved one again is no change any more. */
export function settleText(edits: SettingsEdits, key: WhackNumberKey, state: WhackConfigState): SettingsEdits {
  const text = edits.texts[key]
  if (text === undefined || typedNumber(key, text, state).kind !== 'same') return edits
  return { ...edits, texts: without(edits.texts, key) as SettingsEdits['texts'] }
}

/** The default typed in; no change when the saved number is the default. */
export function withDefault(edits: SettingsEdits, key: WhackNumberKey, state: WhackConfigState): SettingsEdits {
  return settleText(withText(edits, key, shownNumber(state.defaults[key], key)), key, state)
}

export function withKeyframes(edits: SettingsEdits, mode: WhackKeyframeMode, state: WhackConfigState): SettingsEdits {
  return { ...edits, keyframes: mode === state.config.keyframes ? null : mode }
}

export function withLowconf(edits: SettingsEdits, on: boolean, state: WhackConfigState): SettingsEdits {
  return { ...edits, lowconf: on === state.config.lowconf ? null : on }
}

/** 两张类别名的列表是不是同一些（不管顺序）。 */
function sameNames(a: readonly string[], b: readonly string[]): boolean {
  const left = new Set(a)
  const right = new Set(b)
  return left.size === right.size && [...left].every(name => right.has(name))
}

/** 低置信度截图：现在勾着的不看的类型（没动过就是保存的）。 */
export function pickedLowconfSkip(edits: SettingsEdits, state: WhackConfigState): readonly string[] {
  return edits.lowconfSkip ?? state.config.lowconfSkipClasses
}

/**
 * 低置信度截图：不看这些类型（整张列表）。按模型里的顺序、不重复，现在的模型里没有的（换模型之前勾的）留着、排在后面；
 * 和保存的是同一些就不算改动。
 */
export function withLowconfSkip(edits: SettingsEdits, names: readonly string[], state: WhackConfigState): SettingsEdits {
  const picked = lowconfSkipOf(names)
  const known = state.classes.map(entry => entry.name).filter(name => picked.includes(name))
  const next = [...known, ...picked.filter(name => !known.includes(name))]
  return { ...edits, lowconfSkip: sameNames(next, state.config.lowconfSkipClasses) ? null : next }
}

/** 低置信度截图：勾上或去掉一类。 */
export function withLowconfSkipClass(
  edits: SettingsEdits, name: string, on: boolean, state: WhackConfigState,
): SettingsEdits {
  const now = pickedLowconfSkip(edits, state)
  return withLowconfSkip(edits, on ? [...now, name] : now.filter(entry => entry !== name), state)
}

/** 不确定的画面：点击时放不放；和保存的一样就不算改动。 */
export function withUncertainFrames(edits: SettingsEdits, on: boolean, state: WhackConfigState): SettingsEdits {
  return { ...edits, uncertainFrames: on === state.config.uncertainFrames ? null : on }
}

function sameReasons(a: readonly WhackUncertainReason[], b: readonly WhackUncertainReason[]): boolean {
  const [left, right] = [uncertainReasonsOf(a), uncertainReasonsOf(b)]
  return left.length === right.length && left.every((reason, index) => reason === right[index])
}

/** 不确定的画面：现在选着的原因（没动过就是保存的）。 */
export function pickedUncertainReasons(edits: SettingsEdits, state: WhackConfigState): readonly WhackUncertainReason[] {
  return edits.uncertainReasons ?? state.config.uncertainReasons
}

/** 不确定的画面：选了这些原因（整张列表）；和保存的一样就不算改动。 */
export function withUncertainReasons(
  edits: SettingsEdits, reasons: readonly WhackUncertainReason[], state: WhackConfigState,
): SettingsEdits {
  const next = uncertainReasonsOf(reasons)
  return { ...edits, uncertainReasons: sameReasons(next, state.config.uncertainReasons) ? null : next }
}

/** 不确定的画面：勾上或去掉一种原因。 */
export function withUncertainReason(
  edits: SettingsEdits, reason: WhackUncertainReason, on: boolean, state: WhackConfigState,
): SettingsEdits {
  const now = pickedUncertainReasons(edits, state)
  return withUncertainReasons(edits, on ? [...now, reason] : now.filter(entry => entry !== reason), state)
}

export function withStakeAuto(edits: SettingsEdits, on: boolean, state: WhackConfigState): SettingsEdits {
  return { ...edits, stakeAuto: on === state.config.stakeAuto ? null : on }
}

export function withStakeLow(edits: SettingsEdits, stake: number, state: WhackConfigState): SettingsEdits {
  return { ...edits, stakeLow: stake === state.config.stakeLow ? null : stake }
}

export function withStakeBoss(edits: SettingsEdits, stake: number, state: WhackConfigState): SettingsEdits {
  return { ...edits, stakeBoss: stake === state.config.stakeBoss ? null : stake }
}

/** 选了龙头在场时的倍率；和保存的一样就不算改动。它和另外两个倍率谁高谁低都行。 */
export function withStakeDragon(edits: SettingsEdits, stake: number, state: WhackConfigState): SettingsEdits {
  return { ...edits, stakeDragon: stake === state.config.stakeDragon ? null : stake }
}

export function withStakeMethod(edits: SettingsEdits, method: WhackStakeMethod, state: WhackConfigState): SettingsEdits {
  return { ...edits, stakeMethod: method === state.config.stakeMethod ? null : method }
}

/** Why the two stakes of 自动倍率 would not be saved (the backend refuses them); null when they go together. */
export function stakeProblem(edits: SettingsEdits, state: WhackConfigState): string | null {
  const low = edits.stakeLow ?? state.config.stakeLow
  const boss = edits.stakeBoss ?? state.config.stakeBoss
  return boss < low ? '独自打大怪时的倍率不能低于平时的倍率' : null
}

/** A number as it would be saved: null while what is typed is no number. */
function nextNumber(key: WhackNumberKey, edits: SettingsEdits, state: WhackConfigState): number | null {
  const text = edits.texts[key]
  if (text === undefined) return state.config[key]
  const typed = typedNumber(key, text, state)
  return typed.kind === 'invalid' ? null : typed.kind === 'same' ? state.config[key] : typed.value
}

/** Why the band of 低置信度截图 would be saved as no band (the backend refuses it); null when it is one. */
export function lowconfBandProblem(edits: SettingsEdits, state: WhackConfigState): string | null {
  const low = nextNumber('lowconfMin', edits, state)
  const high = nextNumber('lowconfMax', edits, state)
  return low !== null && high !== null && low >= high ? '置信度的下限要小于上限' : null
}

/** An animal: it has a lifetime. */
export function isAnimal(role: WhackClassRole): boolean {
  return role === 'mole' || role === 'boss'
}

/** Another role for a class; what was typed as its lifetime goes when it is no animal any more. */
export function withRole(edits: SettingsEdits, entry: WhackClass, role: WhackClassRole): SettingsEdits {
  const roles = role === entry.role ? without(edits.roles, entry.name) : { ...edits.roles, [entry.name]: role }
  return {
    ...edits, roles,
    lives: isAnimal(role) ? edits.lives : without(edits.lives, entry.name),
    // 填的「出来后先等」只有大怪用得上
    waits: role === 'boss' ? edits.waits : without(edits.waits, entry.name),
  }
}

export function withLife(edits: SettingsEdits, name: string, text: string): SettingsEdits {
  return { ...edits, lives: { ...edits.lives, [name]: text } }
}

export function settleLife(edits: SettingsEdits, name: string, state: WhackConfigState): SettingsEdits {
  const text = edits.lives[name]
  if (text === undefined || typedLife(name, text, state).kind !== 'same') return edits
  return { ...edits, lives: without(edits.lives, name) }
}

export function withWait(edits: SettingsEdits, name: string, text: string): SettingsEdits {
  return { ...edits, waits: { ...edits.waits, [name]: text } }
}

/** 离开输入框时，填的和保存的一样就不算改动。 */
export function settleWait(edits: SettingsEdits, name: string, state: WhackConfigState): SettingsEdits {
  const text = edits.waits[name]
  if (text === undefined || typedWait(name, text, state).kind !== 'same') return edits
  return { ...edits, waits: without(edits.waits, name) }
}

// --- what the changes come to ---

/** Of a page: how many of its settings would be saved as something new, and how many cannot be saved. */
export interface TabMark {
  changed: number
  invalid: number
}

/** The roles picked that are not the saved ones (the model read again may have made one the same). */
function changedRoles(edits: SettingsEdits, state: WhackConfigState): Record<string, WhackClassRole> {
  const saved = new Map(state.classes.map(entry => [entry.name, entry.role]))
  return Object.fromEntries(Object.entries(edits.roles).filter(([name, role]) => saved.get(name) !== role))
}

function tabOf(key: WhackNumberKey): ParamTab {
  return PARAM_TABS.find(tab => PARAM_SECTIONS[tab].some(section => section.fields.some(field => field.key === key)))
    ?? 'tap'
}

export function markTabs(edits: SettingsEdits, state: WhackConfigState): Record<SettingsTab, TabMark> {
  const marks: Record<SettingsTab, TabMark> = {
    tap: { changed: 0, invalid: 0 }, stake: { changed: 0, invalid: 0 }, judge: { changed: 0, invalid: 0 },
    picture: { changed: 0, invalid: 0 }, classes: { changed: 0, invalid: 0 },
  }
  for (const [key, text] of Object.entries(edits.texts) as [WhackNumberKey, string][]) {
    const typed = typedNumber(key, text, state)
    if (typed.kind === 'invalid') marks[tabOf(key)].invalid += 1
    else if (typed.kind !== 'same') marks[tabOf(key)].changed += 1
  }
  if (edits.keyframes !== null && edits.keyframes !== state.config.keyframes) marks.picture.changed += 1
  if (edits.lowconf !== null && edits.lowconf !== state.config.lowconf) marks.picture.changed += 1
  if (lowconfBandProblem(edits, state) !== null) marks.picture.invalid += 1
  // 不看的类型那一组算一项：改了几类都是一张列表
  if (edits.lowconfSkip !== null && !sameNames(edits.lowconfSkip, state.config.lowconfSkipClasses)) {
    marks.picture.changed += 1
  }
  if (edits.uncertainFrames !== null && edits.uncertainFrames !== state.config.uncertainFrames) marks.picture.changed += 1
  // 原因那一组算一项：改了几种都是一张列表
  if (edits.uncertainReasons !== null && !sameReasons(edits.uncertainReasons, state.config.uncertainReasons)) {
    marks.picture.changed += 1
  }
  if (edits.stakeAuto !== null && edits.stakeAuto !== state.config.stakeAuto) marks.stake.changed += 1
  if (edits.stakeLow !== null && edits.stakeLow !== state.config.stakeLow) marks.stake.changed += 1
  if (edits.stakeBoss !== null && edits.stakeBoss !== state.config.stakeBoss) marks.stake.changed += 1
  if (edits.stakeDragon !== null && edits.stakeDragon !== state.config.stakeDragon) marks.stake.changed += 1
  if (edits.stakeMethod !== null && edits.stakeMethod !== state.config.stakeMethod) marks.stake.changed += 1
  if (stakeProblem(edits, state) !== null) marks.stake.invalid += 1
  marks.classes.changed += Object.keys(changedRoles(edits, state)).length
  for (const [name, text] of Object.entries(edits.lives)) {
    const typed = typedLife(name, text, state)
    if (typed.kind === 'invalid') marks.classes.invalid += 1
    else if (typed.kind === 'changed') marks.classes.changed += 1
  }
  for (const [name, text] of Object.entries(edits.waits)) {
    const typed = typedWait(name, text, state)
    if (typed.kind === 'invalid') marks.classes.invalid += 1
    else if (typed.kind === 'changed') marks.classes.changed += 1
  }
  return marks
}

export function totalMark(marks: Readonly<Record<SettingsTab, TabMark>>): TabMark {
  return Object.values(marks).reduce(
    (sum, mark) => ({ changed: sum.changed + mark.changed, invalid: sum.invalid + mark.invalid }),
    { changed: 0, invalid: 0 },
  )
}

/** Where the first setting that cannot be saved is: its page, and the id of its field. */
export function firstInvalid(edits: SettingsEdits, state: WhackConfigState): { tab: SettingsTab; fieldId: string } | null {
  for (const tab of PARAM_TABS) {
    for (const section of PARAM_SECTIONS[tab]) {
      for (const field of section.fields) {
        const text = edits.texts[field.key]
        if (text !== undefined && typedNumber(field.key, text, state).kind === 'invalid') {
          return { tab, fieldId: paramFieldId(field.key) }
        }
      }
    }
  }
  if (stakeProblem(edits, state) !== null) return { tab: 'stake', fieldId: STAKE_FIELD_IDS.boss }
  if (lowconfBandProblem(edits, state) !== null) return { tab: 'picture', fieldId: paramFieldId('lowconfMax') }
  for (const entry of state.classes) {
    const text = edits.lives[entry.name]
    if (text !== undefined && typedLife(entry.name, text, state).kind === 'invalid') {
      return { tab: 'classes', fieldId: lifeFieldId(entry.id) }
    }
    const wait = edits.waits[entry.name]
    if (wait !== undefined && typedWait(entry.name, wait, state).kind === 'invalid') {
      return { tab: 'classes', fieldId: waitFieldId(entry.id) }
    }
  }
  return null
}

/**
 * 要发出去的：只有存下来会和现在不一样的。作用、出场时长和出来后先等都整张表发（后端整张替换），
 * 没改的类别照保存的发；「不确定的画面」的原因也是整张列表发。
 */
export function buildPatch(edits: SettingsEdits, state: WhackConfigState): Partial<WhackConfig> {
  const patch: Partial<WhackConfig> = {}
  for (const [key, text] of Object.entries(edits.texts) as [WhackNumberKey, string][]) {
    const typed = typedNumber(key, text, state)
    if ((typed.kind === 'changed' || typed.kind === 'adjusted') && typed.value !== state.config[key]) {
      patch[key] = typed.value
    }
  }
  if (edits.keyframes !== null && edits.keyframes !== state.config.keyframes) patch.keyframes = edits.keyframes
  if (edits.lowconf !== null && edits.lowconf !== state.config.lowconf) patch.lowconf = edits.lowconf
  if (edits.lowconfSkip !== null && !sameNames(edits.lowconfSkip, state.config.lowconfSkipClasses)) {
    patch.lowconfSkipClasses = [...edits.lowconfSkip]
  }
  if (edits.uncertainFrames !== null && edits.uncertainFrames !== state.config.uncertainFrames) {
    patch.uncertainFrames = edits.uncertainFrames
  }
  if (edits.uncertainReasons !== null && !sameReasons(edits.uncertainReasons, state.config.uncertainReasons)) {
    patch.uncertainReasons = uncertainReasonsOf(edits.uncertainReasons)
  }
  if (edits.stakeAuto !== null && edits.stakeAuto !== state.config.stakeAuto) patch.stakeAuto = edits.stakeAuto
  if (edits.stakeLow !== null && edits.stakeLow !== state.config.stakeLow) patch.stakeLow = edits.stakeLow
  if (edits.stakeBoss !== null && edits.stakeBoss !== state.config.stakeBoss) patch.stakeBoss = edits.stakeBoss
  if (edits.stakeDragon !== null && edits.stakeDragon !== state.config.stakeDragon) patch.stakeDragon = edits.stakeDragon
  if (edits.stakeMethod !== null && edits.stakeMethod !== state.config.stakeMethod) patch.stakeMethod = edits.stakeMethod
  const roles = changedRoles(edits, state)
  if (Object.keys(roles).length > 0) patch.classRoles = { ...state.config.classRoles, ...roles }
  const lives: Record<string, number> = {}
  for (const [name, text] of Object.entries(edits.lives)) {
    const typed = typedLife(name, text, state)
    if (typed.kind === 'changed') lives[name] = typed.ms
  }
  if (Object.keys(lives).length > 0) patch.classLifeMs = { ...state.config.classLifeMs, ...lives }
  const waits: Record<string, number> = {}
  for (const [name, text] of Object.entries(edits.waits)) {
    const typed = typedWait(name, text, state)
    if (typed.kind === 'changed') waits[name] = typed.ms
  }
  if (Object.keys(waits).length > 0) patch.classWaitMs = { ...state.config.classWaitMs, ...waits }
  return patch
}

// --- 保存的请求回来以后 ---

/** 这一类现在保存的作用；没有这一类时为 undefined。 */
function savedRole(state: WhackConfigState, name: string): WhackClassRole | undefined {
  return state.classes.find(entry => entry.name === name)?.role
}

/**
 * 选的一项：请求在路上时没再动过，就是发出去了，去掉；动过的按现在选的（null 是选回了原来保存的）对着新保存的算，
 * 和它一样就不算改动。
 */
function keptChoice<T>(
  now: T | null, sent: T | null, before: T, after: T, same: (a: T, b: T) => boolean = Object.is,
): T | null {
  if (now === sent) return null
  const wanted = now ?? before
  return same(wanted, after) ? null : wanted
}

/**
 * 填的（按 key）：请求在路上时没再动过的去掉；动过的照填的留着（人可能还在打字，不去改它）。动过、又不在了的，是离开
 * 输入框时和原来保存的一样、被去掉了：按原来保存的填回去（was 给 null 时不填回），和新保存的一样就不算改动。
 */
function keptTyped(
  now: Readonly<Record<string, string | undefined>>, sent: Readonly<Record<string, string | undefined>>,
  was: (key: string) => string | null, same: (key: string, text: string) => boolean,
): Record<string, string> {
  const kept: Record<string, string> = {}
  for (const key of new Set([...Object.keys(now), ...Object.keys(sent)])) {
    const text = now[key]
    if (text === sent[key]) continue
    if (text !== undefined) {
      kept[key] = text
      continue
    }
    const before = was(key)
    if (before !== null && !same(key, before)) kept[key] = before
  }
  return kept
}

/**
 * 保存（或恢复默认）的请求回来以后，页面上还留着的改动。发出请求时就有、之后没再动的，已经存下了（恢复默认时是按说好的
 * 丢掉了），去掉；请求在路上时又改的留着，对着新保存的值重新算。sent：发出请求时的改动；before、after：请求前、后保存的。
 */
export function editsAfterSave(
  now: SettingsEdits, sent: SettingsEdits, before: WhackConfigState, after: WhackConfigState,
): SettingsEdits {
  if (now === sent) return NO_EDITS
  const was = before.config
  const is = after.config
  const roles: Record<string, WhackClassRole> = {}
  for (const name of new Set([...Object.keys(now.roles), ...Object.keys(sent.roles)])) {
    const role = now.roles[name]
    if (role === sent.roles[name]) continue
    const wanted = role ?? savedRole(before, name)
    if (wanted !== undefined && wanted !== savedRole(after, name)) roles[name] = wanted
  }
  // 出场时长只有动物那一行有、出来后先等只有大怪有：作用换成别的时，填的跟着去掉了，那不是改回了原来保存的
  const roleNow = (name: string) => now.roles[name] ?? savedRole(before, name)
  const animal = (name: string) => {
    const role = roleNow(name)
    return role !== undefined && isAnimal(role)
  }
  return {
    texts: keptTyped(now.texts, sent.texts, key => shownNumber(was[key as WhackNumberKey], key as WhackNumberKey),
      (key, text) => typedNumber(key as WhackNumberKey, text, after).kind === 'same') as SettingsEdits['texts'],
    keyframes: keptChoice(now.keyframes, sent.keyframes, was.keyframes, is.keyframes),
    lowconf: keptChoice(now.lowconf, sent.lowconf, was.lowconf, is.lowconf),
    lowconfSkip: keptChoice<readonly string[]>(now.lowconfSkip, sent.lowconfSkip, was.lowconfSkipClasses,
      is.lowconfSkipClasses, sameNames),
    uncertainFrames: keptChoice(now.uncertainFrames, sent.uncertainFrames, was.uncertainFrames, is.uncertainFrames),
    uncertainReasons: keptChoice<readonly WhackUncertainReason[]>(now.uncertainReasons, sent.uncertainReasons,
      was.uncertainReasons, is.uncertainReasons, sameReasons),
    stakeAuto: keptChoice(now.stakeAuto, sent.stakeAuto, was.stakeAuto, is.stakeAuto),
    stakeLow: keptChoice(now.stakeLow, sent.stakeLow, was.stakeLow, is.stakeLow),
    stakeBoss: keptChoice(now.stakeBoss, sent.stakeBoss, was.stakeBoss, is.stakeBoss),
    stakeDragon: keptChoice(now.stakeDragon, sent.stakeDragon, was.stakeDragon, is.stakeDragon),
    stakeMethod: keptChoice(now.stakeMethod, sent.stakeMethod, was.stakeMethod, is.stakeMethod),
    roles,
    lives: keptTyped(now.lives, sent.lives, name => animal(name) ? lifetimeText(was.classLifeMs[name] ?? 0) : null,
      (name, text) => typedLife(name, text, after).kind === 'same'),
    waits: keptTyped(now.waits, sent.waits, name => roleNow(name) === 'boss' ? waitText(was.classWaitMs[name] ?? 0) : null,
      (name, text) => typedWait(name, text, after).kind === 'same'),
  }
}

// --- the classes ---

export type ClassGroupKey = 'mole' | 'boss' | 'effect' | 'idle'

export interface ClassGroup {
  key: ClassGroupKey
  title: string
  entries: readonly WhackClass[]
}

const GROUP_OF: Readonly<Record<WhackClassRole, ClassGroupKey>> = {
  mole: 'mole', boss: 'boss', kill_self: 'effect', kill_other: 'effect', boss_hit: 'effect', boss_reward: 'effect',
  boss_stolen: 'effect', bonus: 'effect', skip: 'idle', ignore: 'idle',
}

const GROUPS: readonly { key: ClassGroupKey; title: string }[] = [
  { key: 'mole', title: '小怪' },
  { key: 'boss', title: '大怪' },
  { key: 'effect', title: '特效和奖励' },
  { key: 'idle', title: '不点的' },
]

/**
 * The model's classes by what they do as saved, in the model's order: a class stays where it is while another
 * role is picked for it, and moves once that is saved. Kinds the model has no class of are left out.
 */
export function groupClasses(classes: readonly WhackClass[]): ClassGroup[] {
  return GROUPS
    .map(group => ({ ...group, entries: classes.filter(entry => GROUP_OF[entry.role] === group.key) }))
    .filter(group => group.entries.length > 0)
}

/** 这些类别里：几类有改动；填了存不了的出场时长、出来后先等有几项（和底栏、页签一样按项数）。 */
export function markClasses(entries: readonly WhackClass[], edits: SettingsEdits, state: WhackConfigState): TabMark {
  const mark: TabMark = { changed: 0, invalid: 0 }
  for (const entry of entries) {
    const text = edits.lives[entry.name]
    const typed = text === undefined ? null : typedLife(entry.name, text, state)
    const waiting = edits.waits[entry.name]
    const wait = waiting === undefined ? null : typedWait(entry.name, waiting, state)
    const role = edits.roles[entry.name]
    const invalid = Number(typed?.kind === 'invalid') + Number(wait?.kind === 'invalid')
    if (invalid > 0) mark.invalid += invalid
    else if (typed?.kind === 'changed' || wait?.kind === 'changed' || (role !== undefined && role !== entry.role)) {
      mark.changed += 1
    }
  }
  return mark
}
