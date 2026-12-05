import { describe, expect, it } from 'vitest'
import { DEFAULT_SETTINGS, toTrainSettings, trainSettingsProblem } from './settings'

describe('train settings', () => {
  it('falls back field by field when what was stored is missing or wrong', () => {
    expect(toTrainSettings(null)).toEqual(DEFAULT_SETTINGS)
    expect(toTrainSettings({ epochs: 30, device: 'cpu', imgsz: -1, batch: 16, existOk: 'yes', name: '  ' })).toEqual({
      ...DEFAULT_SETTINGS, epochs: 30, device: 'cpu',
    })
    // An emptied number field is stored as null by JSON
    expect(toTrainSettings(JSON.parse(JSON.stringify({ ...DEFAULT_SETTINGS, epochs: Number.NaN }))).epochs).toBe(100)
  })

  it('says why training cannot start', () => {
    expect(trainSettingsProblem(DEFAULT_SETTINGS)).toBeNull()
    expect(trainSettingsProblem({ ...DEFAULT_SETTINGS, epochs: Number.NaN })).toBe('训练轮数至少为 1')
    expect(trainSettingsProblem({ ...DEFAULT_SETTINGS, device: ' ' })).toMatch(/设备/)
    expect(trainSettingsProblem({ ...DEFAULT_SETTINGS, batch: '1.5' })).toBe('批次大小至少为 1，或留空')
    expect(trainSettingsProblem({ ...DEFAULT_SETTINGS, batch: '16' })).toBeNull()
    // project / name / existOk are no longer UI escape hatches; blank name must not block start
    expect(trainSettingsProblem({ ...DEFAULT_SETTINGS, name: '  ' })).toBeNull()
  })
})
