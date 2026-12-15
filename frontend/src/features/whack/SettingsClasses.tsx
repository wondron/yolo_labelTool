import { useLayoutEffect, useRef } from 'react'
import { ChevronRight } from 'lucide-react'
import {
  CLASS_ROLES, MAX_BOSS_WAIT_MS, MAX_LIFETIME_MS, ROLE_LABELS, lifetimeText, waitText, type WhackClass,
  type WhackClassRole, type WhackConfigState,
} from '../../entities/whack'
import { classColor } from '../../entities/label-class'
import {
  NOT_A_NUMBER, fieldText, groupClasses, isAnimal, lifeFieldId, markClasses, shownText, typedLife, typedWait,
  waitFieldId,
  type ClassGroup, type SettingsEdits,
} from './settings'

function ClassRow({ entry, state, role, life, wait, onRole, onLife, onSettleLife, onWait, onSettleWait }: {
  entry: WhackClass
  state: WhackConfigState
  /** As picked; undefined while untouched. */
  role: WhackClassRole | undefined
  /** As typed (seconds); undefined while untouched. */
  life: string | undefined
  /** 填的「出来后先等」（秒）；没动过时 undefined。 */
  wait: string | undefined
  onRole: (entry: WhackClass, role: WhackClassRole) => void
  onLife: (name: string, text: string) => void
  onSettleLife: (name: string) => void
  onWait: (name: string, text: string) => void
  onSettleWait: (name: string) => void
}) {
  const current = role ?? entry.role
  const animal = isAnimal(current)
  const typed = life === undefined ? null : typedLife(entry.name, life, state)
  const fallback = state.defaults.classLifeMs[entry.name] ?? 0
  // 只有大怪有「出来后先等」：在它那一行下面另起一行
  const boss = current === 'boss'
  const typedPause = wait === undefined ? null : typedWait(entry.name, wait, state)
  const pauseFallback = state.defaults.classWaitMs[entry.name] ?? 0
  const roleEdited = role !== undefined && role !== entry.role
  const lifeProblem = `${lifeFieldId(entry.id)}-problem`
  const waitProblem = `${waitFieldId(entry.id)}-problem`
  // 框里从空打成「-」「e」时值还是空串，React 不报 onChange；onInput 每次都报，所以两个都接上
  const typeLife = (input: HTMLInputElement) => onLife(entry.name, fieldText(input))
  const typeWait = (input: HTMLInputElement) => onWait(entry.name, fieldText(input))
  const lifeInput = useRef<HTMLInputElement>(null)
  const waitInput = useRef<HTMLInputElement>(null)
  // 放弃、恢复默认以后该显示空框时，框里打坏了的值也是空串，React 见两边一样就不去改它：在这里清掉
  useLayoutEffect(() => {
    for (const [input, text] of [[lifeInput.current, life], [waitInput.current, wait]] as const) {
      if (input !== null && text !== NOT_A_NUMBER && input.validity.badInput) input.value = ''
    }
  })
  return (
    <li>
      <span className="mg-swatch" style={{ background: classColor(entry.id) }} aria-hidden="true" />
      <span className="wk-class-name" title={entry.name}>{entry.name}</span>
      <select className={`wk-class-role${animal ? '' : ' wk-class-role-wide'}${roleEdited ? ' wk-edited' : ''}`}
        aria-label={`${entry.name}的作用`} value={current}
        onChange={event => onRole(entry, event.target.value as WhackClassRole)}>
        {CLASS_ROLES.map(option => <option key={option} value={option}>{ROLE_LABELS[option]}</option>)}
      </select>
      {animal && (
        <span className="wk-class-life">
          <input
            ref={lifeInput}
            id={lifeFieldId(entry.id)}
            className={typed !== null && typed.kind !== 'same' ? 'wk-edited' : undefined}
            type="number" inputMode="decimal" min={0} max={MAX_LIFETIME_MS / 1000} step={0.1} placeholder="不知道"
            aria-label={`${entry.name}的出场时长（秒）`}
            title={fallback > 0 ? `默认 ${lifetimeText(fallback)} 秒` : '没有默认值'}
            value={shownText(life ?? lifetimeText(state.config.classLifeMs[entry.name] ?? 0))}
            aria-invalid={typed?.kind === 'invalid'}
            aria-describedby={typed?.kind === 'invalid' ? lifeProblem : undefined}
            onInput={event => typeLife(event.currentTarget)}
            onChange={event => typeLife(event.currentTarget)}
            onBlur={() => onSettleLife(entry.name)}
          />
          <small>秒</small>
        </span>
      )}
      {boss && (
        <>
          <label className="wk-class-wait-label" htmlFor={waitFieldId(entry.id)}>出来后先等</label>
          <span className="wk-class-life wk-class-wait">
            <input
              ref={waitInput}
              id={waitFieldId(entry.id)}
              className={typedPause !== null && typedPause.kind !== 'same' ? 'wk-edited' : undefined}
              type="number" inputMode="decimal" min={0} max={MAX_BOSS_WAIT_MS / 1000} step={0.05} placeholder="不等"
              aria-label={`${entry.name}出来后先等（秒）`}
              title={pauseFallback > 0 ? `默认 ${waitText(pauseFallback)} 秒` : '默认不等'}
              value={shownText(wait ?? waitText(state.config.classWaitMs[entry.name] ?? 0))}
              aria-invalid={typedPause?.kind === 'invalid'}
              aria-describedby={typedPause?.kind === 'invalid' ? waitProblem : undefined}
              onInput={event => typeWait(event.currentTarget)}
              onChange={event => typeWait(event.currentTarget)}
              onBlur={() => onSettleWait(entry.name)}
            />
            <small>秒</small>
          </span>
        </>
      )}
      {typed?.kind === 'invalid' && (
        <p className="wk-class-problem" id={lifeProblem}>要填 0–{MAX_LIFETIME_MS / 1000} 之间的秒数；空着表示不知道。</p>
      )}
      {typedPause?.kind === 'invalid' && (
        <p className="wk-class-problem" id={waitProblem}>
          「出来后先等」要填 0–{MAX_BOSS_WAIT_MS / 1000} 之间的秒数；空着表示一出来就点。
        </p>
      )}
    </li>
  )
}

function Group({ group, state, edits, onRole, onLife, onSettleLife, onWait, onSettleWait }: {
  group: ClassGroup
  state: WhackConfigState
  edits: SettingsEdits
  onRole: (entry: WhackClass, role: WhackClassRole) => void
  onLife: (name: string, text: string) => void
  onSettleLife: (name: string) => void
  onWait: (name: string, text: string) => void
  onSettleWait: (name: string) => void
}) {
  const mark = markClasses(group.entries, edits, state)
  const animals = group.key === 'mole' || group.key === 'boss'
  return (
    // The effects are many and set by their names: folded until looked for
    <details className="wk-cgroup" open={group.key !== 'effect'}>
      <summary>
        <ChevronRight size={14} className="wk-cgroup-caret" aria-hidden="true" />
        <h3>{group.title}</h3>
        <small>{group.entries.length} 类</small>
        {mark.invalid > 0 ? <span className="wk-cgroup-mark wk-cgroup-mark-bad">{mark.invalid} 项填得不对</span>
          : mark.changed > 0 ? <span className="wk-cgroup-mark">{mark.changed} 类未保存</span> : null}
      </summary>
      {animals && (
        <div className="wk-classes-head" aria-hidden="true"><span>作用</span><span>出场时长</span></div>
      )}
      <ul className="wk-classes">
        {group.entries.map(entry => (
          <ClassRow key={entry.id} entry={entry} state={state} role={edits.roles[entry.name]}
            life={edits.lives[entry.name]} wait={edits.waits[entry.name]} onRole={onRole} onLife={onLife}
            onSettleLife={onSettleLife} onWait={onWait} onSettleWait={onSettleWait} />
        ))}
      </ul>
    </details>
  )
}

/** 模型每一类的作用、出场时长，大怪还有出来后先等，按作用分组；改了作用的类别保存后换组。 */
export function SettingsClasses({ state, edits, onRole, onLife, onSettleLife, onWait, onSettleWait }: {
  state: WhackConfigState
  edits: SettingsEdits
  onRole: (entry: WhackClass, role: WhackClassRole) => void
  onLife: (name: string, text: string) => void
  onSettleLife: (name: string) => void
  onWait: (name: string, text: string) => void
  onSettleWait: (name: string) => void
}) {
  if (state.classes.length === 0) {
    return <p className="wk-muted wk-classes-none">读不到模型的类别：确认默认模型存在，或先连接设备。</p>
  }
  return (
    <>
      {groupClasses(state.classes).map(group => (
        <Group key={group.key} group={group} state={state} edits={edits} onRole={onRole} onLife={onLife}
          onSettleLife={onSettleLife} onWait={onWait} onSettleWait={onSettleWait} />
      ))}
      <details className="wk-more wk-rules">
        <summary>作用、出场时长和出来后先等怎么用</summary>
        <p className="wk-hint">
          {'小怪的特效出现在它的框里才算它的；大怪的「X打掉」「X奖励」「X被抢」按名字归到同名的大怪；'
            + '「X打掉」和「X」的框几乎重合时算「X」（模型认重了），不算打倒。'
            + '大怪奖励、「随机奖励」（如钥匙奖励）和它们后面的「奖励结算」出现时屏幕点不了，暂停点击，直到它消失。'
            + '白熊、龙龟奖励之后头像旁写着赢了多少的「白熊龙龟结算」不挡画面，按名字认出它、读它们的倍数，作用用「不参与」。'
            + '「不能点」的占着洞但不点；没列出的类别当小怪。'}
        </p>
        <p className="wk-hint">
          {'出场时长是每类没被打掉时从出现到回去的时间（秒），按记录实测；空着表示不知道，这一类不见了又没有击杀特效就算超时。'
            + '改了作用的类别保存后换到对应的一组。'}
        </p>
        <p className="wk-hint">
          {'大怪那一行下面的「出来后先等」：从第一次看到它算起，等满这么久（秒）才点它，空着是一出来就点；'
            + '同一只被认成过几种大怪的（比如狮子有几帧被认成白熊），按等得最久的那种等。等的时候照常点小怪，'
            + '开着自动倍率的话先把倍率调好（倍率比平时高时只点大怪，所以这段时间什么都不点）。'
            + '默认值按第 13–32 场的记录定：狮子出场头约 1.25 秒、牛魔王和腾蛇头约 1.75–2 秒几乎打不中，点了照样扣钱，'
            + '所以狮子等 1.5 秒、牛魔王和腾蛇等 2 秒；白熊、龙龟、火焰鸟一出来就打得中，不等。超过 2.5 秒没有更多好处。'}
        </p>
        <p className="wk-hint">
          {'「龙头」是「龙」的横幅之后进场的那条龙身上要打的地方，作用用「大怪：要点」：它不站在洞上，有自己的位置，'
            + '默认出场 102.2 秒、出来后先等 3 秒，都可以在它那一行改；打它的倍率和点击上限在「倍率」「点击」两页。'
            + '不想点它就把作用改成「不能点」。'}
        </p>
      </details>
    </>
  )
}
