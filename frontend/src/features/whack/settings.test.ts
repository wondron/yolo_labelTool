import { describe, expect, it } from 'vitest'
import {
  NUMBER_KEYS, type WhackClass, type WhackConfig, type WhackConfigState, type WhackNumberKey,
} from '../../entities/whack'
import {
  NOT_A_NUMBER, NO_EDITS, PARAM_SECTIONS, SETTINGS_TABS, STAKE_FIELD_IDS, buildPatch, editsAfterSave, fieldText,
  firstInvalid,
  groupClasses, lifeFieldId, markClasses, markTabs, paramFieldId, paramStep, settleLife, settleText, settleWait,
  shownNumber, shownText, stakeProblem, totalMark, typedLife, typedNumber, typedWait, waitFieldId, withDefault,
  withKeyframes, lowconfBandProblem, withLife,
  withLowconf, withRole, withStakeAuto, withStakeBoss, withStakeDragon, withStakeLow, withStakeMethod, withText,
  withWait, pickedUncertainReasons, withUncertainFrames, withUncertainReason, withUncertainReasons,
  pickedLowconfSkip, withLowconfSkip, withLowconfSkipClass,
  withoutUnreadable, type ParamField, type SettingsEdits,
} from './settings'

const KEYS = Object.keys(NUMBER_KEYS) as WhackNumberKey[]

function config(patch: Partial<WhackConfig> = {}): WhackConfig {
  const numbers = Object.fromEntries(KEYS.map(key => [key, 1])) as Record<WhackNumberKey, number>
  return {
    ...numbers, confidence: 0.35, effectConfidence: 0.3, tapIntervalMs: 150, holeIntervalMs: 350, pressMs: 40,
    lowconfMin: 0.15, lowconfMax: 0.5, stakeBankroll: 500,
    keyframes: 'all', lowconf: true, lowconfSkipClasses: [], stakeAuto: false, stakeLow: 100, stakeBoss: 1000,
    stakeDragon: 100,
    stakeMethod: 'arrows',
    uncertainFrames: true, uncertainMaxFrames: 100,
    uncertainReasons: ['vanished_early', 'type_unclear', 'stood_up', 'boss_unresolved'],
    classRoles: { 狮子: 'boss', 狮子打掉: 'boss_hit', 小怪打掉: 'kill_self', 龙: 'skip' },
    classLifeMs: { 老鼠: 10600, 狮子: 51400 },
    classWaitMs: { 狮子: 1500 },
    ...patch,
  }
}

const CLASSES: readonly WhackClass[] = [
  { id: 0, name: '老鼠', role: 'mole', lifeMs: 10600 },
  { id: 1, name: '狮子打掉', role: 'boss_hit', lifeMs: 0 },
  { id: 2, name: '狮子', role: 'boss', lifeMs: 51400 },
  { id: 3, name: '小狗', role: 'mole', lifeMs: 0 },
  { id: 4, name: '小怪打掉', role: 'kill_self', lifeMs: 0 },
  { id: 5, name: '龙', role: 'skip', lifeMs: 0 },
]

const STATE: WhackConfigState = {
  config: config({ tapIntervalMs: 100 }),
  defaults: config(),
  limits: {
    tapIntervalMs: [30, 5000], confidence: [0.01, 0.99], pressMs: [10, 500], stakeBankroll: [10, 1_000_000],
    uncertainMaxFrames: [1, 5000],
  },
  classes: CLASSES,
}

function edits(patch: Partial<SettingsEdits>): SettingsEdits {
  return { ...NO_EDITS, ...patch }
}

describe('the numbers of the panel', () => {
  it('has every tunable once, under one heading', () => {
    const placed = Object.values(PARAM_SECTIONS).flatMap(sections => sections.flatMap(section => section.fields))
    expect(placed.map(field => field.key).sort()).toEqual([...KEYS].sort())
  })

  it('has a page for every heading it is put under', () => {
    expect(SETTINGS_TABS.map(tab => tab.key)).toEqual(['tap', 'stake', 'judge', 'picture', 'classes'])
    expect(Object.keys(PARAM_SECTIONS)).toEqual(['tap', 'stake', 'judge', 'picture'])
  })

  it('has the one choice on the page of the picture', () => {
    expect(PARAM_SECTIONS.picture.filter(section => section.keyframes)).toHaveLength(1)
    expect([...PARAM_SECTIONS.tap, ...PARAM_SECTIONS.judge].some(section => section.keyframes)).toBe(false)
  })

  it('writes fractions with two decimals', () => {
    expect([shownNumber(0.3, 'confidence'), shownNumber(150, 'tapIntervalMs')]).toEqual(['0.30', '150'])
  })

  it('steps milliseconds by ten, fractions by a hundredth', () => {
    const field = (key: WhackNumberKey, unit?: string): ParamField => ({ key, label: '', unit })
    expect([paramStep(field('tapIntervalMs', 'ms')), paramStep(field('confidence')), paramStep(field('appearFrames', '帧'))])
      .toEqual([10, 0.01, 1])
  })
})

describe('a number typed', () => {
  it('is the saved one, however it is written', () => {
    expect(typedNumber('tapIntervalMs', '100', STATE)).toEqual({ kind: 'same' })
    expect(typedNumber('confidence', ' 0.350 ', STATE)).toEqual({ kind: 'same' })
  })

  it('is saved as typed inside the range', () => {
    expect(typedNumber('tapIntervalMs', '120', STATE)).toEqual({ kind: 'changed', value: 120 })
    expect(typedNumber('confidence', '0.4', STATE)).toEqual({ kind: 'changed', value: 0.4 })
  })

  it('is saved as another when out of the range or too fine', () => {
    expect(typedNumber('tapIntervalMs', '99999', STATE)).toEqual({ kind: 'adjusted', value: 5000 })
    expect(typedNumber('tapIntervalMs', '5', STATE)).toEqual({ kind: 'adjusted', value: 30 })
    expect(typedNumber('tapIntervalMs', '120.4', STATE)).toEqual({ kind: 'adjusted', value: 120 })
    expect(typedNumber('confidence', '0.123', STATE)).toEqual({ kind: 'adjusted', value: 0.12 })
    // Brought back to the saved one by the range: still not what was typed
    expect(typedNumber('tapIntervalMs', '100.2', STATE)).toEqual({ kind: 'adjusted', value: 100 })
  })

  it('is no number when empty or not one', () => {
    for (const text of ['', '   ', 'abc', '1e999']) {
      expect(typedNumber('tapIntervalMs', text, STATE)).toEqual({ kind: 'invalid' })
    }
  })

  it('is no change once the field is left on the saved number', () => {
    expect(settleText(withText(NO_EDITS, 'confidence', '0.350'), 'confidence', STATE)).toEqual(NO_EDITS)
    const typed = withText(NO_EDITS, 'tapIntervalMs', '120')
    expect(settleText(typed, 'tapIntervalMs', STATE)).toBe(typed)
    const empty = withText(NO_EDITS, 'tapIntervalMs', '')
    expect(settleText(empty, 'tapIntervalMs', STATE)).toBe(empty)
  })

  it('goes back to the default', () => {
    expect(withDefault(NO_EDITS, 'tapIntervalMs', STATE).texts).toEqual({ tapIntervalMs: '150' })
    // Already saved as the default: nothing to save
    expect(withDefault(withText(NO_EDITS, 'pressMs', '90'), 'pressMs', STATE)).toEqual(NO_EDITS)
  })
})

describe('a lifetime typed', () => {
  it('is in seconds, empty for not known', () => {
    expect(typedLife('老鼠', '10.6', STATE)).toEqual({ kind: 'same' })
    expect(typedLife('老鼠', '12', STATE)).toEqual({ kind: 'changed', ms: 12000 })
    expect(typedLife('老鼠', '', STATE)).toEqual({ kind: 'changed', ms: 0 })
    expect(typedLife('小狗', '', STATE)).toEqual({ kind: 'same' })
    expect(typedLife('小狗', '-1', STATE)).toEqual({ kind: 'invalid' })
    expect(typedLife('小狗', '601', STATE)).toEqual({ kind: 'invalid' })
  })

  it('is no change once the field is left on the saved one', () => {
    expect(settleLife(withLife(NO_EDITS, '老鼠', '10.60'), '老鼠', STATE)).toEqual(NO_EDITS)
    const typed = withLife(NO_EDITS, '老鼠', '11')
    expect(settleLife(typed, '老鼠', STATE)).toBe(typed)
  })
})

describe('a wait typed', () => {
  it('is in seconds, empty for none', () => {
    expect(typedWait('狮子', '1.5', STATE)).toEqual({ kind: 'same' })
    expect(typedWait('狮子', '2', STATE)).toEqual({ kind: 'changed', ms: 2000 })
    expect(typedWait('狮子', '', STATE)).toEqual({ kind: 'changed', ms: 0 })
    expect(typedWait('小狗', '', STATE)).toEqual({ kind: 'same' })
    expect(typedWait('小狗', '0', STATE)).toEqual({ kind: 'same' })
    expect(typedWait('狮子', '-1', STATE)).toEqual({ kind: 'invalid' })
    expect(typedWait('狮子', '31', STATE)).toEqual({ kind: 'invalid' })
  })

  it('is no change once the field is left on the saved one', () => {
    expect(settleWait(withWait(NO_EDITS, '狮子', '1.50'), '狮子', STATE)).toEqual(NO_EDITS)
    const typed = withWait(NO_EDITS, '狮子', '2')
    expect(settleWait(typed, '狮子', STATE)).toBe(typed)
  })

  it('is wrong when the box holds what is no number, not empty', () => {
    // 数字框里打了「2e」「-」：浏览器给的是空串，badInput 为真
    expect(fieldText({ value: '', validity: { badInput: true } })).toBe(NOT_A_NUMBER)
    expect(fieldText({ value: '', validity: { badInput: false } })).toBe('')
    expect(fieldText({ value: '1.5', validity: { badInput: false } })).toBe('1.5')
    expect(typedWait('狮子', NOT_A_NUMBER, STATE)).toEqual({ kind: 'invalid' })
    expect(typedLife('狮子', NOT_A_NUMBER, STATE)).toEqual({ kind: 'invalid' })
    expect(settleWait(withWait(NO_EDITS, '狮子', NOT_A_NUMBER), '狮子', STATE)).toEqual(edits({ waits: { 狮子: NOT_A_NUMBER } }))
    expect(buildPatch(edits({ waits: { 狮子: NOT_A_NUMBER } }), STATE)).toEqual({})
    // 框里显示空串：打的内容由浏览器留着
    expect([shownText(NOT_A_NUMBER), shownText(''), shownText('1.5')]).toEqual(['', '', '1.5'])
  })

  it('is forgotten when its page is left, the rest kept', () => {
    // 离开类别页时框卸载，打的字没了：回来时显示保存的值，不留一个标着填错的空框
    const typed = edits({ roles: { 狮子: 'mole' }, lives: { 狮子: NOT_A_NUMBER, 白熊: '40' },
      waits: { 狮子: '2', 牛魔王: NOT_A_NUMBER } })
    expect(withoutUnreadable(typed)).toEqual(edits({ roles: { 狮子: 'mole' }, lives: { 白熊: '40' }, waits: { 狮子: '2' } }))
    expect(markTabs(withoutUnreadable(typed), STATE).classes.invalid).toBe(0)
    const readable = edits({ lives: { 白熊: '40' }, waits: { 狮子: 'x' } })
    expect(withoutUnreadable(readable)).toBe(readable)  // 填错了、但看得见的照样留着
  })

  it('goes when the class is no boss any more', () => {
    const typed = withWait(withLife(NO_EDITS, '狮子', '50'), '狮子', '2')
    expect(withRole(typed, CLASSES[2], 'boss')).toEqual(typed)
    expect(withRole(typed, CLASSES[2], 'mole')).toEqual(edits({ roles: { 狮子: 'mole' }, lives: { 狮子: '50' } }))
    expect(withRole(typed, CLASSES[2], 'ignore')).toEqual(edits({ roles: { 狮子: 'ignore' } }))
  })

  it('is counted, checked and sent like a lifetime', () => {
    expect(markTabs(edits({ waits: { 狮子: '2', 牛魔王: 'x' } }), STATE).classes).toEqual({ changed: 1, invalid: 1 })
    expect(firstInvalid(edits({ waits: { 狮子: 'x' } }), STATE)).toEqual({ tab: 'classes', fieldId: waitFieldId(2) })
    expect(firstInvalid(edits({ lives: { 狮子: 'x' }, waits: { 狮子: 'x' } }), STATE))
      .toEqual({ tab: 'classes', fieldId: lifeFieldId(2) })
    expect(buildPatch(edits({ waits: { 狮子: '2', 小狗: '' } }), STATE)).toEqual({ classWaitMs: { 狮子: 2000 } })
    expect(buildPatch(edits({ waits: { 狮子: '1.5' } }), STATE)).toEqual({})
    // 和保存的比，不和默认的比；整张表一起发：后端整张替换，没发的类会回到默认的等待
    const saved = {
      ...STATE,
      config: config({ classWaitMs: { 狮子: 1500, 牛魔王: 1000 } }),
      defaults: config({ classWaitMs: { 狮子: 1500, 牛魔王: 2000 } }),
    }
    expect(buildPatch(edits({ waits: { 狮子: '2' } }), saved)).toEqual({ classWaitMs: { 狮子: 2000, 牛魔王: 1000 } })
    expect(typedWait('牛魔王', '1', saved)).toEqual({ kind: 'same' })
    expect(typedWait('牛魔王', '2', saved)).toEqual({ kind: 'changed', ms: 2000 })
  })
})

describe('the choices', () => {
  it('keeps a role only while it is not the saved one', () => {
    const picked = withRole(NO_EDITS, CLASSES[3], 'boss')
    expect(picked.roles).toEqual({ 小狗: 'boss' })
    expect(withRole(picked, CLASSES[3], 'mole')).toEqual(NO_EDITS)
  })

  it('drops the lifetime typed for a class that is no animal any more', () => {
    const typed = withLife(NO_EDITS, '小狗', 'abc')
    expect(withRole(typed, CLASSES[3], 'boss').lives).toEqual({ 小狗: 'abc' })
    expect(withRole(typed, CLASSES[3], 'ignore')).toEqual(edits({ roles: { 小狗: 'ignore' } }))
  })

  it('keeps the keyframe mode only while it is not the saved one', () => {
    expect(withKeyframes(NO_EDITS, 'none', STATE).keyframes).toBe('none')
    expect(withKeyframes(edits({ keyframes: 'none' }), 'all', STATE)).toEqual(NO_EDITS)
  })

  it('keeps 低置信度截图 on or off only while it is not the saved one', () => {
    expect(withLowconf(NO_EDITS, false, STATE).lowconf).toBe(false)
    expect(withLowconf(edits({ lowconf: false }), true, STATE)).toEqual(NO_EDITS)
    expect(markTabs(edits({ lowconf: false }), STATE).picture).toEqual({ changed: 1, invalid: 0 })
    expect(buildPatch(edits({ lowconf: false }), STATE)).toEqual({ lowconf: false })
  })
})

describe('自动倍率', () => {
  it('has its switch, its two stakes and its number on one page, how to change the stake under another heading', () => {
    expect(PARAM_SECTIONS.stake.map(section => [section.stake, section.fields.map(field => field.key)]))
      .toEqual([['rule', ['stakeBankroll', 'stakeChase']], ['method', []]])
    const others = [...PARAM_SECTIONS.tap, ...PARAM_SECTIONS.judge, ...PARAM_SECTIONS.picture]
    expect(others.some(section => section.stake)).toBe(false)
  })

  it('keeps what is picked only while it is not the saved one', () => {
    expect(withStakeAuto(NO_EDITS, true, STATE).stakeAuto).toBe(true)
    expect(withStakeAuto(edits({ stakeAuto: true }), false, STATE)).toEqual(NO_EDITS)
    expect(withStakeLow(NO_EDITS, 1000, STATE).stakeLow).toBe(1000)
    expect(withStakeLow(edits({ stakeLow: 1000 }), 100, STATE)).toEqual(NO_EDITS)
    expect(withStakeBoss(NO_EDITS, 50000, STATE).stakeBoss).toBe(50000)
    expect(withStakeBoss(edits({ stakeBoss: 50000 }), 1000, STATE)).toEqual(NO_EDITS)
    expect(withStakeDragon(NO_EDITS, 1000, STATE).stakeDragon).toBe(1000)
    expect(withStakeDragon(edits({ stakeDragon: 1000 }), 100, STATE)).toEqual(NO_EDITS)
    expect(withStakeMethod(NO_EDITS, 'panel', STATE).stakeMethod).toBe('panel')
    expect(withStakeMethod(edits({ stakeMethod: 'panel' }), 'arrows', STATE)).toEqual(NO_EDITS)
  })

  it('does not take a boss stake below the usual one, as they would be saved', () => {
    expect(stakeProblem(NO_EDITS, STATE)).toBeNull()
    expect(stakeProblem(edits({ stakeLow: 1000 }), STATE)).toBeNull() // the same stake: it just never goes up
    expect(stakeProblem(edits({ stakeLow: 10000 }), STATE)).toBe('独自打大怪时的倍率不能低于平时的倍率')
    expect(stakeProblem(edits({ stakeLow: 10000, stakeBoss: 50000 }), STATE)).toBeNull()
    expect(stakeProblem(edits({ stakeBoss: 100 }), STATE)).toBeNull()
    const high: typeof STATE = { ...STATE, config: { ...STATE.config, stakeLow: 1000, stakeBoss: 10000 } }
    expect(stakeProblem(edits({ stakeBoss: 100 }), high)).toBe('独自打大怪时的倍率不能低于平时的倍率')
  })

  it('龙头的倍率和另外两个谁高谁低都行', () => {
    const high: typeof STATE = { ...STATE, config: { ...STATE.config, stakeLow: 1000, stakeBoss: 10000 } }
    expect(stakeProblem(edits({ stakeDragon: 100 }), high)).toBeNull()
    expect(stakeProblem(edits({ stakeDragon: 200000 }), high)).toBeNull()
    expect(markTabs(edits({ stakeDragon: 200000 }), high).stake).toEqual({ changed: 1, invalid: 0 })
    expect(firstInvalid(edits({ stakeDragon: 200000 }), high)).toBeNull()
  })

  it('counts on its page, and is found there when it cannot be saved', () => {
    const picked = edits({ stakeAuto: true, stakeBoss: 10000, stakeMethod: 'panel', texts: { stakeBankroll: '300' } })
    expect(markTabs(picked, STATE).stake).toEqual({ changed: 4, invalid: 0 })
    expect(firstInvalid(picked, STATE)).toBeNull()
    const wrong = edits({ stakeLow: 10000 })
    expect(markTabs(wrong, STATE).stake).toEqual({ changed: 1, invalid: 1 })
    expect(firstInvalid(wrong, STATE)).toEqual({ tab: 'stake', fieldId: STAKE_FIELD_IDS.boss })
    expect(firstInvalid(edits({ texts: { stakeBankroll: 'x' } }), STATE))
      .toEqual({ tab: 'stake', fieldId: paramFieldId('stakeBankroll') })
  })

  it('sends only what is new', () => {
    expect(buildPatch(edits({ stakeAuto: true, stakeBoss: 10000, texts: { stakeBankroll: '5' } }), STATE))
      .toEqual({ stakeAuto: true, stakeBoss: 10000, stakeBankroll: 10 })
    expect(buildPatch(edits({ stakeAuto: false, stakeLow: 100, stakeBoss: 1000, stakeMethod: 'arrows' }), STATE)).toEqual({})
    expect(buildPatch(edits({ stakeMethod: 'panel', stakeLow: 1000 }), STATE)).toEqual({ stakeMethod: 'panel', stakeLow: 1000 })
    // 龙头的倍率：和保存的一样就不发
    expect(buildPatch(edits({ stakeDragon: 1000 }), STATE)).toEqual({ stakeDragon: 1000 })
    expect(buildPatch(edits({ stakeDragon: 100 }), STATE)).toEqual({})
  })
})

describe('不确定的画面', () => {
  it('在「画面」页有自己的一节：开关、每次点击最多放几张、只放哪些原因的', () => {
    const sections = PARAM_SECTIONS.picture.filter(section => section.uncertain)
    expect(sections.map(section => [section.title, section.fields.map(field => field.key)]))
      .toEqual([['不确定的画面', ['uncertainMaxFrames']]])
    const others = [...PARAM_SECTIONS.tap, ...PARAM_SECTIONS.stake, ...PARAM_SECTIONS.judge]
    expect(others.some(section => section.uncertain)).toBe(false)
  })

  it('开关和保存的一样就不算改动', () => {
    expect(withUncertainFrames(NO_EDITS, false, STATE).uncertainFrames).toBe(false)
    expect(withUncertainFrames(edits({ uncertainFrames: false }), true, STATE)).toEqual(NO_EDITS)
    expect(markTabs(edits({ uncertainFrames: false }), STATE).picture).toEqual({ changed: 1, invalid: 0 })
    expect(buildPatch(edits({ uncertainFrames: false }), STATE)).toEqual({ uncertainFrames: false })
    expect(buildPatch(edits({ uncertainFrames: true }), STATE)).toEqual({})
  })

  it('勾上、去掉一种原因：整张列表按固定的顺序，勾回保存的那几种就不算改动', () => {
    expect(pickedUncertainReasons(NO_EDITS, STATE)).toEqual(['vanished_early', 'type_unclear', 'stood_up', 'boss_unresolved'])
    const more = withUncertainReason(NO_EDITS, 'hidden', true, STATE)
    expect(more.uncertainReasons).toEqual(['vanished_early', 'type_unclear', 'stood_up', 'boss_unresolved', 'hidden'])
    const fewer = withUncertainReason(more, 'type_unclear', false, STATE)
    expect(fewer.uncertainReasons).toEqual(['vanished_early', 'stood_up', 'boss_unresolved', 'hidden'])
    expect(pickedUncertainReasons(fewer, STATE)).toBe(fewer.uncertainReasons)
    // 勾了已经勾着的、去掉没勾的：什么都不变
    expect(withUncertainReason(NO_EDITS, 'stood_up', true, STATE)).toEqual(NO_EDITS)
    expect(withUncertainReason(NO_EDITS, 'left', false, STATE)).toEqual(NO_EDITS)
    // 一步步勾回保存的那几种
    expect(withUncertainReason(withUncertainReason(fewer, 'hidden', false, STATE), 'type_unclear', true, STATE)).toEqual(NO_EDITS)
  })

  it('一种都不勾也能保存；整组换成默认的那几种', () => {
    let none = NO_EDITS
    for (const reason of STATE.config.uncertainReasons) none = withUncertainReason(none, reason, false, STATE)
    expect(none.uncertainReasons).toEqual([])
    expect(markTabs(none, STATE).picture).toEqual({ changed: 1, invalid: 0 })
    expect(firstInvalid(none, STATE)).toBeNull()
    expect(buildPatch(none, STATE)).toEqual({ uncertainReasons: [] })
    // 保存的不是默认的那几种时，改回默认算一项改动；本来就是默认的不算
    const saved: typeof STATE = { ...STATE, config: { ...STATE.config, uncertainReasons: ['left'] } }
    const back = withUncertainReasons(NO_EDITS, saved.defaults.uncertainReasons, saved)
    expect(back.uncertainReasons).toEqual(['vanished_early', 'type_unclear', 'stood_up', 'boss_unresolved'])
    expect(withUncertainReasons(NO_EDITS, STATE.defaults.uncertainReasons, STATE)).toEqual(NO_EDITS)
    // 顺序不一样、有重复的：按固定的顺序、不重复
    expect(withUncertainReasons(NO_EDITS, ['left', 'vanished_early', 'left'], STATE).uncertainReasons)
      .toEqual(['vanished_early', 'left'])
  })

  it('改了几种原因都只算一项，和开关、上限一起发', () => {
    const picked = edits({
      uncertainFrames: false, uncertainReasons: ['vanished_early', 'hidden', 'left'], texts: { uncertainMaxFrames: '30' },
    })
    expect(markTabs(picked, STATE).picture).toEqual({ changed: 3, invalid: 0 })
    expect(buildPatch(picked, STATE)).toEqual({
      uncertainFrames: false, uncertainReasons: ['vanished_early', 'hidden', 'left'], uncertainMaxFrames: 30,
    })
    // 和保存的一样的那一张列表不发
    expect(buildPatch(edits({ uncertainReasons: [...STATE.config.uncertainReasons] }), STATE)).toEqual({})
    expect(markTabs(edits({ uncertainReasons: [...STATE.config.uncertainReasons] }), STATE).picture)
      .toEqual({ changed: 0, invalid: 0 })
  })

  it('每次点击最多放几张：填得不对时在「画面」页找到它，超出范围的按范围存', () => {
    expect(firstInvalid(edits({ texts: { uncertainMaxFrames: 'x' } }), STATE))
      .toEqual({ tab: 'picture', fieldId: paramFieldId('uncertainMaxFrames') })
    expect(markTabs(edits({ texts: { uncertainMaxFrames: '' } }), STATE).picture).toEqual({ changed: 0, invalid: 1 })
    expect(buildPatch(edits({ texts: { uncertainMaxFrames: '99999' } }), STATE)).toEqual({ uncertainMaxFrames: 5000 })
    expect(buildPatch(edits({ texts: { uncertainMaxFrames: '0' } }), STATE)).toEqual({ uncertainMaxFrames: 1 })
  })
})

// 页面上勾的是要看的类型（「只存这些类型拿不准的」）；这里记的、发出去的是反过来的那一张：不看的，也就是没勾的
describe('低置信度截图不看的类型', () => {
  it('算进不看的、拿出来一类：整张列表按模型里的顺序，回到保存的那些就不算改动', () => {
    expect(pickedLowconfSkip(NO_EDITS, STATE)).toEqual([])
    const one = withLowconfSkipClass(NO_EDITS, '小怪打掉', true, STATE)
    expect(one.lowconfSkip).toEqual(['小怪打掉'])
    // 后算进来的老鼠在模型里排在前面
    const two = withLowconfSkipClass(one, '老鼠', true, STATE)
    expect(two.lowconfSkip).toEqual(['老鼠', '小怪打掉'])
    expect(pickedLowconfSkip(two, STATE)).toBe(two.lowconfSkip)
    // 已经不看的再算进来、本来就看的再拿出来：什么都不变
    expect(withLowconfSkipClass(two, '老鼠', true, STATE)).toEqual(two)
    expect(withLowconfSkipClass(NO_EDITS, '老鼠', false, STATE)).toEqual(NO_EDITS)
    // 一步步拿出来，回到保存的（每一类都看）
    expect(withLowconfSkipClass(withLowconfSkipClass(two, '小怪打掉', false, STATE), '老鼠', false, STATE))
      .toEqual(NO_EDITS)
  })

  it('改了几类都只算一项，在「画面」页；整张发出去，和保存的是同一些就不发', () => {
    const picked = withLowconfSkip(NO_EDITS, ['小怪打掉', '龙'], STATE)
    expect(markTabs(picked, STATE).picture).toEqual({ changed: 1, invalid: 0 })
    expect(firstInvalid(picked, STATE)).toBeNull()
    expect(buildPatch(picked, STATE)).toEqual({ lowconfSkipClasses: ['小怪打掉', '龙'] })
    const saved: WhackConfigState = { ...STATE, config: { ...STATE.config, lowconfSkipClasses: ['龙', '小怪打掉'] } }
    // 顺序不一样也是同一些
    expect(withLowconfSkip(NO_EDITS, ['小怪打掉', '龙'], saved)).toEqual(NO_EDITS)
    expect(buildPatch(edits({ lowconfSkip: ['小怪打掉', '龙'] }), saved)).toEqual({})
    expect(markTabs(edits({ lowconfSkip: ['小怪打掉', '龙'] }), saved).picture).toEqual({ changed: 0, invalid: 0 })
    // 全拿出来也要发：空的就是每一类都看
    expect(buildPatch(withLowconfSkip(NO_EDITS, [], saved), saved)).toEqual({ lowconfSkipClasses: [] })
  })

  it('现在的模型里没有的留着，排在后面；拿出来（页面上勾上）就不留了', () => {
    const saved: WhackConfigState = { ...STATE, config: { ...STATE.config, lowconfSkipClasses: ['换了模型才有的'] } }
    const more = withLowconfSkipClass(NO_EDITS, '小狗', true, saved)
    expect(more.lowconfSkip).toEqual(['小狗', '换了模型才有的'])
    expect(withLowconfSkipClass(more, '换了模型才有的', false, saved).lowconfSkip).toEqual(['小狗'])
  })

  it('在路上时又改的留着，对着新保存的算', () => {
    const sent = withLowconfSkipClass(NO_EDITS, '小怪打掉', true, STATE)
    const after = { ...STATE, config: { ...STATE.config, lowconfSkipClasses: pickedLowconfSkip(sent, STATE) } }
    expect(editsAfterSave(sent, sent, STATE, after)).toEqual(NO_EDITS)
    const now = withLowconfSkipClass(sent, '龙', true, STATE)
    expect(editsAfterSave(now, sent, STATE, after).lowconfSkip).toEqual(['小怪打掉', '龙'])
    // 算进来又拿出去：和新保存的一样
    expect(editsAfterSave(withLowconfSkipClass(now, '龙', false, STATE), sent, STATE, after)).toEqual(NO_EDITS)
  })
})

describe('the band of 低置信度截图', () => {
  it('has its lower end below its upper one, as they would be saved', () => {
    expect(lowconfBandProblem(NO_EDITS, STATE)).toBeNull()
    expect(lowconfBandProblem(edits({ texts: { lowconfMin: '0.3', lowconfMax: '0.4' } }), STATE)).toBeNull()
    expect(lowconfBandProblem(edits({ texts: { lowconfMin: '0.5' } }), STATE)).toBe('置信度的下限要小于上限')
    expect(lowconfBandProblem(edits({ texts: { lowconfMax: '0.15' } }), STATE)).toBe('置信度的下限要小于上限')
    expect(lowconfBandProblem(edits({ texts: { lowconfMin: 'abc' } }), STATE)).toBeNull()  // told apart already
  })

  it('cannot be saved the wrong way round', () => {
    const swapped = edits({ texts: { lowconfMin: '0.6', lowconfMax: '0.4' } })
    expect(markTabs(swapped, STATE).picture).toEqual({ changed: 2, invalid: 1 })
    expect(firstInvalid(swapped, STATE)).toEqual({ tab: 'picture', fieldId: paramFieldId('lowconfMax') })
  })
})

describe('what the changes come to', () => {
  const several = edits({
    texts: { tapIntervalMs: '99999', pressMs: '', confidence: '0.35', appearFrames: '4' },
    keyframes: 'uncertain',
    roles: { 小狗: 'boss' },
    lives: { 老鼠: '12', 狮子: 'x', 小狗: '' },
  })

  it('counts by page what would be saved and what cannot be', () => {
    expect(markTabs(several, STATE)).toEqual({
      tap: { changed: 1, invalid: 1 },
      stake: { changed: 0, invalid: 0 },
      judge: { changed: 1, invalid: 0 },
      picture: { changed: 1, invalid: 0 },
      classes: { changed: 2, invalid: 1 },
    })
    expect(totalMark(markTabs(several, STATE))).toEqual({ changed: 5, invalid: 2 })
    expect(totalMark(markTabs(NO_EDITS, STATE))).toEqual({ changed: 0, invalid: 0 })
  })

  it('finds the first that cannot be saved, in the order of the pages', () => {
    expect(firstInvalid(several, STATE)).toEqual({ tab: 'tap', fieldId: paramFieldId('pressMs') })
    expect(firstInvalid(edits({ lives: { 狮子: 'x', 老鼠: '-3' } }), STATE))
      .toEqual({ tab: 'classes', fieldId: lifeFieldId(0) })
    expect(firstInvalid(edits({ texts: { tapIntervalMs: '120' } }), STATE)).toBeNull()
  })

  it('sends only what is new, the tables whole', () => {
    expect(buildPatch(edits({ ...several, texts: { tapIntervalMs: '99999', confidence: '0.35', appearFrames: '4' }, lives: { 老鼠: '12', 小狗: '' } }), STATE))
      .toEqual({
        tapIntervalMs: 5000,
        appearFrames: 4,
        keyframes: 'uncertain',
        classRoles: { 狮子: 'boss', 狮子打掉: 'boss_hit', 小怪打掉: 'kill_self', 龙: 'skip', 小狗: 'boss' },
        classLifeMs: { 老鼠: 12000, 狮子: 51400 },
      })
  })

  it('sends nothing when all is as saved', () => {
    expect(buildPatch(NO_EDITS, STATE)).toEqual({})
    expect(buildPatch(edits({ texts: { tapIntervalMs: '100.2' }, roles: { 老鼠: 'mole' }, lives: { 老鼠: '10.6' } }), STATE))
      .toEqual({})
  })
})

describe('the classes', () => {
  it('are grouped by what they do as saved, in the order of the model', () => {
    expect(groupClasses(CLASSES).map(group => [group.title, group.entries.map(entry => entry.name)])).toEqual([
      ['小怪', ['老鼠', '小狗']],
      ['大怪', ['狮子']],
      ['特效和奖励', ['狮子打掉', '小怪打掉']],
      ['不点的', ['龙']],
    ])
  })

  it('leave out the kinds the model has none of', () => {
    expect(groupClasses(CLASSES.slice(0, 1)).map(group => group.key)).toEqual(['mole'])
    expect(groupClasses([])).toEqual([])
  })

  it('are counted once each, whatever was changed of them', () => {
    const changes = edits({ roles: { 小狗: 'boss' }, lives: { 小狗: '15', 老鼠: 'x', 狮子: '51.4' } })
    expect(markClasses(CLASSES.filter(entry => entry.role === 'mole'), changes, STATE)).toEqual({ changed: 1, invalid: 1 })
    expect(markClasses(CLASSES.filter(entry => entry.role === 'boss'), changes, STATE)).toEqual({ changed: 0, invalid: 0 })
  })

  it('count a boss with its wait changed once, and one typed wrong as such', () => {
    const bosses = CLASSES.filter(entry => entry.role === 'boss')
    expect(markClasses(bosses, edits({ waits: { 狮子: '2' }, lives: { 狮子: '60' } }), STATE))
      .toEqual({ changed: 1, invalid: 0 })
    expect(markClasses(bosses, edits({ waits: { 狮子: '2' } }), STATE)).toEqual({ changed: 1, invalid: 0 })
    expect(markClasses(bosses, edits({ waits: { 狮子: 'x' } }), STATE)).toEqual({ changed: 0, invalid: 1 })
    expect(markClasses(bosses, edits({ waits: { 狮子: '1.5' } }), STATE)).toEqual({ changed: 0, invalid: 0 })
    // 填错的按项数，和底栏一样
    const both = edits({ lives: { 狮子: 'x' }, waits: { 狮子: NOT_A_NUMBER } })
    expect(markClasses(bosses, both, STATE)).toEqual({ changed: 0, invalid: 2 })
    expect(markTabs(both, STATE).classes).toEqual({ changed: 0, invalid: 2 })
  })
})

describe('保存的请求回来以后', () => {
  // 原来保存的：两次点击的间隔 100、平时的倍率 100；这次存下了 200、1000
  const SAVED: WhackConfigState = { ...STATE, config: { ...STATE.config, tapIntervalMs: 200, stakeLow: 1000 } }
  const SENT = edits({ texts: { tapIntervalMs: '200' }, stakeLow: 1000 })

  it('发出去时就有、之后没再动的已经存下了，都去掉', () => {
    expect(editsAfterSave(SENT, SENT, STATE, SAVED)).toEqual(NO_EDITS)
    // 不是同一份、但每一项都和发出去的一样（比如改了又改回来）也一样
    expect(editsAfterSave({ ...SENT, texts: { ...SENT.texts } }, SENT, STATE, SAVED)).toEqual(NO_EDITS)
  })

  it('请求在路上时又改的留着', () => {
    const now = edits({ texts: { tapIntervalMs: '200', pressMs: '60' }, stakeLow: 1000, stakeBoss: 5000, lowconf: false })
    expect(editsAfterSave(now, SENT, STATE, SAVED)).toEqual(edits({ texts: { pressMs: '60' }, stakeBoss: 5000, lowconf: false }))
  })

  it('发出去的那一项在路上时又改了：按现在填的、选的留着', () => {
    const now = edits({ texts: { tapIntervalMs: '250' }, stakeLow: 5000 })
    expect(editsAfterSave(now, SENT, STATE, SAVED)).toEqual(now)
  })

  it('在路上时改回了原来保存的：原来的值留着，对新保存的来说是一项改动', () => {
    // 填回 100、离开输入框，选回 100：和那时保存的一样，就都不算改动了
    const now = edits({})
    expect(editsAfterSave(now, SENT, STATE, SAVED)).toEqual(edits({ texts: { tapIntervalMs: '100' }, stakeLow: 100 }))
  })

  it('在路上时选的和新保存的一样：不算改动', () => {
    const adjusted = { ...SAVED, config: { ...SAVED.config, stakeLow: 5000 } }
    expect(editsAfterSave(edits({ stakeLow: 5000 }), edits({ stakeLow: 1000 }), STATE, adjusted)).toEqual(NO_EDITS)
  })

  it('作用和出场时长：在路上时改的留着；作用换成不是动物的，跟着去掉的出场时长不填回去', () => {
    const sent = edits({ lives: { 老鼠: '12' } })
    const after = { ...STATE, config: { ...STATE.config, classLifeMs: { ...STATE.config.classLifeMs, 老鼠: 12_000 } } }
    // 在路上时把老鼠改成「不点」，小狗的出场时长填 8 秒
    const now = withLife(withRole(sent, CLASSES[0], 'skip'), '小狗', '8')
    expect(editsAfterSave(now, sent, STATE, after)).toEqual(edits({ roles: { 老鼠: 'skip' }, lives: { 小狗: '8' } }))
    // 老鼠的出场时长在路上时改回了原来的 10.6 秒（离开输入框时就去掉了）：留着
    expect(editsAfterSave(edits({}), sent, STATE, after)).toEqual(edits({ lives: { 老鼠: '10.6' } }))
  })

  it('恢复默认：确认时没保存的按说好的丢掉，请求在路上时改的留着', () => {
    const defaults = { ...STATE, config: STATE.defaults }
    const sent = edits({ texts: { pressMs: '60' } })
    const now = edits({ texts: { pressMs: '60' }, keyframes: 'none' })
    expect(editsAfterSave(now, sent, STATE, defaults)).toEqual(edits({ keyframes: 'none' }))
  })

  it('原因那一组：在路上时又勾的留着，整张列表按固定的顺序', () => {
    const sent = withUncertainReason(NO_EDITS, 'frame_gap', true, STATE)
    const after = { ...STATE, config: { ...STATE.config, uncertainReasons: pickedUncertainReasons(sent, STATE) } }
    expect(editsAfterSave(withUncertainReason(withUncertainReason(sent, 'hidden', true, STATE), 'hidden', false, STATE),
      sent, STATE, after)).toEqual(NO_EDITS)
    const now = withUncertainReason(sent, 'hidden', true, STATE)
    expect(editsAfterSave(now, sent, STATE, after).uncertainReasons)
      .toEqual(['vanished_early', 'type_unclear', 'stood_up', 'boss_unresolved', 'hidden', 'frame_gap'])
  })
})
