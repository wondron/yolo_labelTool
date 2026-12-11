import { ChevronRight } from 'lucide-react'
import {
  CLASS_ROLES, MAX_LIFETIME_MS, ROLE_LABELS, lifetimeText, type WhackClass, type WhackClassRole,
  type WhackConfigState,
} from '../../entities/whack'
import { classColor } from '../../entities/label-class'
import {
  groupClasses, isAnimal, lifeFieldId, markClasses, typedLife, type ClassGroup, type SettingsEdits,
} from './settings'

function ClassRow({ entry, state, role, life, onRole, onLife, onSettleLife }: {
  entry: WhackClass
  state: WhackConfigState
  /** As picked; undefined while untouched. */
  role: WhackClassRole | undefined
  /** As typed (seconds); undefined while untouched. */
  life: string | undefined
  onRole: (entry: WhackClass, role: WhackClassRole) => void
  onLife: (name: string, text: string) => void
  onSettleLife: (name: string) => void
}) {
  const current = role ?? entry.role
  const animal = isAnimal(current)
  const typed = life === undefined ? null : typedLife(entry.name, life, state)
  const fallback = state.defaults.classLifeMs[entry.name] ?? 0
  const roleEdited = role !== undefined && role !== entry.role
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
            id={lifeFieldId(entry.id)}
            className={typed !== null && typed.kind !== 'same' ? 'wk-edited' : undefined}
            type="number" inputMode="decimal" min={0} max={MAX_LIFETIME_MS / 1000} step={0.1} placeholder="不知道"
            aria-label={`${entry.name}的出场时长（秒）`}
            title={fallback > 0 ? `默认 ${lifetimeText(fallback)} 秒` : '没有默认值'}
            value={life ?? lifetimeText(state.config.classLifeMs[entry.name] ?? 0)}
            aria-invalid={typed?.kind === 'invalid'}
            onChange={event => onLife(entry.name, event.target.value)}
            onBlur={() => onSettleLife(entry.name)}
          />
          <small>秒</small>
        </span>
      )}
      {typed?.kind === 'invalid' && (
        <p className="wk-class-problem">要填 0–{MAX_LIFETIME_MS / 1000} 之间的秒数；空着表示不知道。</p>
      )}
    </li>
  )
}

function Group({ group, state, edits, onRole, onLife, onSettleLife }: {
  group: ClassGroup
  state: WhackConfigState
  edits: SettingsEdits
  onRole: (entry: WhackClass, role: WhackClassRole) => void
  onLife: (name: string, text: string) => void
  onSettleLife: (name: string) => void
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
            life={edits.lives[entry.name]} onRole={onRole} onLife={onLife} onSettleLife={onSettleLife} />
        ))}
      </ul>
    </details>
  )
}

/** What each class of the model does and how long its animals stay up, by kind; a class moves once saved. */
export function SettingsClasses({ state, edits, onRole, onLife, onSettleLife }: {
  state: WhackConfigState
  edits: SettingsEdits
  onRole: (entry: WhackClass, role: WhackClassRole) => void
  onLife: (name: string, text: string) => void
  onSettleLife: (name: string) => void
}) {
  if (state.classes.length === 0) {
    return <p className="wk-muted wk-classes-none">读不到模型的类别：确认默认模型存在，或先连接设备。</p>
  }
  return (
    <>
      {groupClasses(state.classes).map(group => (
        <Group key={group.key} group={group} state={state} edits={edits} onRole={onRole} onLife={onLife}
          onSettleLife={onSettleLife} />
      ))}
      <details className="wk-more wk-rules">
        <summary>作用和出场时长怎么用</summary>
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
      </details>
    </>
  )
}
