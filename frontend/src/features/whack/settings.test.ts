import { describe, expect, it } from 'vitest'
import {
  NUMBER_KEYS, type WhackClass, type WhackConfig, type WhackConfigState, type WhackNumberKey,
} from '../../entities/whack'
import {
  NO_EDITS, PARAM_SECTIONS, SETTINGS_TABS, STAKE_FIELD_IDS, buildPatch, firstInvalid, groupClasses, lifeFieldId,
  markClasses, markTabs, paramFieldId, paramStep, settleLife, settleText, shownNumber, stakeProblem, totalMark,
  typedLife, typedNumber, withDefault, withKeyframes, lowconfBandProblem, withLife, withLowconf, withRole,
  withStakeAuto, withStakeBoss, withStakeLow, withStakeMethod, withText, type ParamField, type SettingsEdits,
} from './settings'

const KEYS = Object.keys(NUMBER_KEYS) as WhackNumberKey[]

function config(patch: Partial<WhackConfig> = {}): WhackConfig {
  const numbers = Object.fromEntries(KEYS.map(key => [key, 1])) as Record<WhackNumberKey, number>
  return {
    ...numbers, confidence: 0.35, effectConfidence: 0.3, tapIntervalMs: 150, holeIntervalMs: 350, pressMs: 40,
    lowconfMin: 0.15, lowconfMax: 0.5, stakeBankroll: 500,
    keyframes: 'all', lowconf: true, stakeAuto: false, stakeLow: 100, stakeBoss: 1000, stakeMethod: 'arrows',
    classRoles: { 狮子: 'boss', 狮子打掉: 'boss_hit', 小怪打掉: 'kill_self', 龙: 'skip' },
    classLifeMs: { 老鼠: 10600, 狮子: 51400 },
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
  limits: { tapIntervalMs: [30, 5000], confidence: [0.01, 0.99], pressMs: [10, 500], stakeBankroll: [10, 1_000_000] },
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
      .toEqual([['rule', ['stakeBankroll']], ['method', []]])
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
})
