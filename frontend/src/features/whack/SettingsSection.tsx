import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { LoaderCircle, RotateCcw, Save } from 'lucide-react'
import {
  CLASS_ROLES, FRACTION_KEYS, KEYFRAME_MODE_LABELS, KEYFRAME_MODES, ROLE_LABELS, clampTunable, getWhackConfig,
  lifetimeText, parseLifetime, putWhackConfig, resetWhackConfig, type WhackClassRole, type WhackConfig,
  type WhackConfigState, type WhackKeyframeMode, type WhackNumberKey,
} from '../../entities/whack'
import { classColor } from '../../entities/label-class'
import { errorMessage, isAbort } from '../../shared/api'
import type { ShowBanner } from './WhackPanel'

interface Field {
  key: WhackNumberKey
  label: string
  unit?: string
  hint?: string
}

const GROUPS: readonly { title: string; open?: boolean; fields: readonly Field[] }[] = [
  {
    title: '点击', open: true, fields: [
      { key: 'tapIntervalMs', label: '两次点击的最短间隔', unit: 'ms', hint: '所有洞合起来算；多只同时在场时轮流点' },
      { key: 'holeIntervalMs', label: '同一个洞两次点击的最短间隔', unit: 'ms', hint: '游戏要一点时间才认这一下' },
      { key: 'pressMs', label: '按下多久再抬起', unit: 'ms' },
      { key: 'maxClicksPerMole', label: '每只小怪最多点', unit: '下',
        hint: '点满就停手；之后到时间回去的照常算超时，停手后才被打掉的记为不确定（要几下说不准）' },
      { key: 'maxClicksPerBoss', label: '每只大怪最多点', unit: '下', hint: '大怪要打得多，单独一个上限；点满后的记法和小怪一样' },
    ],
  },
  {
    title: '检测', fields: [
      { key: 'confidence', label: '地鼠的置信度下限' },
      { key: 'effectConfidence', label: '特效的置信度下限', hint: '「小怪打掉」「狮子奖励」「钥匙奖励」这类' },
    ],
  },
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
    title: '出场时长', fields: [
      { key: 'lifeToleranceMs', label: '比出场时长早多少还算超时', unit: 'ms',
        hint: '没被打掉的动物到了出场时长自己回去；早于这么多就不见了、又没看到击杀特效的记为不确定' },
    ],
  },
  {
    title: '大怪', fields: [
      { key: 'rewardWaitMs', label: '打倒后最多等奖励', unit: 'ms',
        hint: '等到「X奖励」算打掉，等满没有算被抢。白熊只认「白熊被抢」，两样都没有记为不确定' },
    ],
  },
  {
    title: '异常情况', fields: [
      { key: 'maxFrameGapMs', label: '画面中断超过', unit: 'ms', hint: '中间发生了什么不知道，在场的记为不确定' },
      { key: 'staleFrameMs', label: '画面比这更旧就不点', unit: 'ms' },
      { key: 'sceneChangeHoles', label: '几个洞一起清空算换场景', unit: '个' },
      { key: 'sceneChangeMs', label: '「一起」指在这段时间内', unit: 'ms' },
    ],
  },
  {
    title: '预览和截图', fields: [
      { key: 'previewFps', label: '预览帧率', unit: '帧/秒', hint: '10–15 合适；只影响页面预览' },
    ],
  },
  {
    title: '保留数据', fields: [
      { key: 'clipSeconds', label: '内存里保留最近', unit: '秒', hint: '点「保留数据」时存下的就是这么长' },
      { key: 'clipFps', label: '每秒保留', unit: '帧', hint: '越多越占内存，最多占 512 MB，超出时先丢最早的' },
    ],
  },
]

function shown(value: number, key: WhackNumberKey): string {
  return FRACTION_KEYS.has(key) ? value.toFixed(2) : String(value)
}

/** The tunables and what each class of the model does; changes apply at once, also while tapping. */
export function SettingsSection({ onBanner }: { onBanner: ShowBanner }) {
  const [state, setState] = useState<WhackConfigState | null>(null)
  const [texts, setTexts] = useState<Partial<Record<WhackNumberKey, string>>>({})
  const [keyframes, setKeyframes] = useState<WhackKeyframeMode | null>(null)
  const [roles, setRoles] = useState<Record<string, WhackClassRole>>({})
  const [lives, setLives] = useState<Record<string, string>>({})  // class name → seconds as typed
  const [saving, setSaving] = useState(false)
  const [confirmReset, setConfirmReset] = useState(false)

  const adopt = useCallback((next: WhackConfigState) => {
    setState(next)
    setTexts({})
    setKeyframes(null)
    setRoles({})
    setLives({})
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    getWhackConfig(controller.signal)
      .then(adopt)
      .catch(error => { if (!isAbort(error)) onBanner({ kind: 'error', text: errorMessage(error) }) })
    return () => controller.abort()
  }, [adopt, onBanner])

  if (!state) {
    return <section className="mg-panel"><div className="mg-panel-heading"><div><h2>参数</h2></div></div>
      <div className="wk-panel-body"><p className="wk-muted">正在读取参数…</p></div></section>
  }

  const config = state.config
  const edited = Object.keys(texts).length > 0 || keyframes !== null || Object.keys(roles).length > 0
    || Object.keys(lives).length > 0
  const invalid = (Object.entries(texts) as [WhackNumberKey, string][])
    .filter(([key, text]) => text.trim() === '' || clampTunable(key, Number(text), state) === null)
    .map(([key]) => key)
  const invalidLives = Object.entries(lives).filter(([, text]) => parseLifetime(text) === null).map(([name]) => name)
  // The animals: what has a lifetime (with the roles as edited)
  const animals = state.classes.filter(entry => {
    const role = roles[entry.name] ?? entry.role
    return role === 'mole' || role === 'boss'
  })

  async function save(event: FormEvent) {
    event.preventDefault()
    if (!state || invalid.length > 0 || invalidLives.length > 0) return
    const patch: Partial<WhackConfig> = {}
    for (const [key, text] of Object.entries(texts) as [WhackNumberKey, string][]) {
      const value = clampTunable(key, Number(text), state)
      if (value !== null && value !== state.config[key]) patch[key] = value
    }
    if (keyframes !== null && keyframes !== state.config.keyframes) patch.keyframes = keyframes
    if (Object.keys(roles).length > 0) patch.classRoles = { ...state.config.classRoles, ...roles }
    const changedLives: Record<string, number> = {}
    for (const [name, text] of Object.entries(lives)) {
      const ms = parseLifetime(text)
      if (ms !== null && ms !== (state.config.classLifeMs[name] ?? 0)) changedLives[name] = ms
    }
    if (Object.keys(changedLives).length > 0) patch.classLifeMs = { ...state.config.classLifeMs, ...changedLives }
    if (Object.keys(patch).length === 0) { adopt(state); return }
    setSaving(true)
    try {
      adopt(await putWhackConfig(patch))
      onBanner({ kind: 'success', text: '参数已保存，立即生效。' })
    } catch (error) {
      onBanner({ kind: 'error', text: errorMessage(error) })
    } finally {
      setSaving(false)
    }
  }

  async function reset() {
    setSaving(true)
    setConfirmReset(false)
    try {
      adopt(await resetWhackConfig())
      onBanner({ kind: 'success', text: '参数和类别作用已恢复默认。' })
    } catch (error) {
      onBanner({ kind: 'error', text: errorMessage(error) })
    } finally {
      setSaving(false)
    }
  }

  function numberField(field: Field) {
    const limits = state!.limits[field.key]
    const fraction = FRACTION_KEYS.has(field.key)
    const text = texts[field.key] ?? shown(config[field.key], field.key)
    const bad = invalid.includes(field.key)
    const changed = texts[field.key] !== undefined
    const fallback = state!.defaults[field.key]
    return (
      <label key={field.key} className={`wk-setting${changed ? ' wk-setting-changed' : ''}`}>
        <span>{field.label}{field.unit ? <small>（{field.unit}）</small> : null}</span>
        <input
          type="number"
          inputMode={fraction ? 'decimal' : 'numeric'}
          min={limits?.[0]}
          max={limits?.[1]}
          step={fraction ? 0.01 : 1}
          value={text}
          aria-invalid={bad}
          onChange={event => setTexts(current => ({ ...current, [field.key]: event.target.value }))}
        />
        <small className="wk-setting-hint">
          {field.hint ? `${field.hint}。` : ''}默认 {shown(fallback, field.key)}
          {limits ? `，范围 ${shown(limits[0], field.key)}–${shown(limits[1], field.key)}` : ''}
        </small>
      </label>
    )
  }

  return (
    <section className="mg-panel wk-settings">
      <div className="mg-panel-heading">
        <div><h2>参数</h2></div>
        {confirmReset ? (
          <span className="wk-confirm">
            恢复全部默认？
            <button type="button" className="mg-text-button" disabled={saving} onClick={() => void reset()}>恢复</button>
            <button type="button" className="mg-text-button" onClick={() => setConfirmReset(false)}>取消</button>
          </span>
        ) : (
          <button type="button" className="mg-text-button" disabled={saving} onClick={() => setConfirmReset(true)}>
            <RotateCcw size={14} />恢复默认
          </button>
        )}
      </div>
      <form className="wk-panel-body" onSubmit={event => void save(event)}>
        {GROUPS.map(group => (
          <details key={group.title} className="wk-group" open={group.open}>
            <summary>{group.title}</summary>
            {group.fields.map(numberField)}
            {group.title === '预览和截图' && (
              <label className={`wk-setting${keyframes !== null ? ' wk-setting-changed' : ''}`}>
                <span>关键帧截图</span>
                <select value={keyframes ?? config.keyframes}
                  onChange={event => setKeyframes(event.target.value as WhackKeyframeMode)}>
                  {KEYFRAME_MODES.map(mode => <option key={mode} value={mode}>{KEYFRAME_MODE_LABELS[mode]}</option>)}
                </select>
                <small className="wk-setting-hint">出现、最后一帧和特效三张，存在数据目录 keyframes 下</small>
              </label>
            )}
            {group.title === '出场时长' && (
              animals.length === 0 ? (
                <p className="wk-muted">读不到模型的类别：确认默认模型存在，或先连接设备。</p>
              ) : (
                <>
                  <ul className="wk-roles wk-lives">
                    {animals.map(entry => {
                      const current = state.config.classLifeMs[entry.name] ?? 0
                      const fallback = state.defaults.classLifeMs[entry.name] ?? 0
                      const changed = lives[entry.name] !== undefined
                      return (
                        <li key={entry.id} className={changed ? 'wk-setting-changed' : undefined}>
                          <span className="mg-swatch" style={{ background: classColor(entry.id) }} aria-hidden="true" />
                          <span className="wk-role-name" title={entry.name}>{entry.name}</span>
                          <input
                            type="number" inputMode="decimal" min={0} step={0.1} placeholder="不知道"
                            aria-label={`${entry.name}的出场时长（秒）`}
                            title={fallback > 0 ? `默认 ${lifetimeText(fallback)} 秒` : '没有默认值'}
                            value={lives[entry.name] ?? lifetimeText(current)}
                            aria-invalid={invalidLives.includes(entry.name)}
                            onChange={event => setLives(edits => ({ ...edits, [entry.name]: event.target.value }))}
                          />
                          <small>秒</small>
                        </li>
                      )
                    })}
                  </ul>
                  <p className="wk-hint">
                    {'每类没被打掉时从出现到回去的时间（秒），按记录实测；空着表示不知道，这一类不见了又没有击杀特效就算超时。'
                      + '奖励挡住画面时看不到的动物不当作消失：奖励过后还在就是同一只，不在了按出场时长判断是不是超时。'}
                  </p>
                </>
              )
            )}
            {group.title === '大怪' && (
              <p className="wk-hint">
                {'大怪倒下离场才算打倒：「X打掉」出现在还站着的大怪身上只是疑似，先停手一会儿（最多 1.5 秒），它不见了才不再点、'
                  + '开始等奖励；一直站着就接着点。判为打倒后又站稳 2 秒、身上也没有「X打掉」的，撤销、接着点，这一只记为不确定。'
                  + '站满了出场时长才出现的「X打掉」不算打倒，按超时。'}
              </p>
            )}
            {group.title === '保留数据' && (
              <p className="wk-hint">
                {'连接设备后就在内存里缓存原始画面（不带框）；点画面上方的「保留数据」，把它存进当前保存位置，'
                  + '成为标注工作台里的一个视频。断开或急停后还能保存断开前的画面。'}
              </p>
            )}
          </details>
        ))}

        <details className="wk-group" open>
          <summary>类别的作用</summary>
          {state.classes.length === 0 ? (
            <p className="wk-muted">读不到模型的类别：确认默认模型存在，或先连接设备。</p>
          ) : (
            <ul className="wk-roles">
              {state.classes.map(entry => {
                const role = roles[entry.name] ?? entry.role
                return (
                  <li key={entry.id} className={roles[entry.name] !== undefined ? 'wk-setting-changed' : undefined}>
                    <span className="mg-swatch" style={{ background: classColor(entry.id) }} aria-hidden="true" />
                    <span className="wk-role-name" title={entry.name}>{entry.name}</span>
                    <select aria-label={`${entry.name}的作用`} value={role}
                      onChange={event => setRoles(current => ({ ...current, [entry.name]: event.target.value as WhackClassRole }))}>
                      {CLASS_ROLES.map(option => <option key={option} value={option}>{ROLE_LABELS[option]}</option>)}
                    </select>
                  </li>
                )
              })}
            </ul>
          )}
          <p className="wk-hint">
            {'小怪的特效出现在它的框里才算它的；大怪的「X打掉」「X奖励」「X被抢」按名字归到同名的大怪；'
              + '「X打掉」和「X」的框几乎重合时算「X」（模型认重了），不算打倒。'
              + '大怪奖励和「随机奖励」（如钥匙奖励）出现时屏幕点不了，暂停点击，直到它消失。'
              + '「不能点」的占着洞但不点；没列出的类别当小怪。'}
          </p>
        </details>

        <div className="wk-buttons">
          {edited && (
            <button type="button" className="mg-btn mg-secondary" disabled={saving} onClick={() => adopt(state)}>放弃修改</button>
          )}
          <button type="submit" className="mg-btn mg-primary"
            disabled={!edited || saving || invalid.length > 0 || invalidLives.length > 0}>
            {saving ? <LoaderCircle size={15} className="wk-spin" /> : <Save size={15} />}保存参数
          </button>
        </div>
        {invalid.length > 0 && <p className="mg-field-error">有参数不是数字，请改正后再保存。</p>}
        {invalidLives.length > 0 && (
          <p className="mg-field-error">出场时长要是 0–600 之间的秒数（空着表示不知道）：{invalidLives.join('、')}</p>
        )}
      </form>
    </section>
  )
}
