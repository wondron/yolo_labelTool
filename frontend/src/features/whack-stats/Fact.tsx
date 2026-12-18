/** 一个数：叫什么、多少（单位用小字跟在后面）、下面一行说它是怎么来的。放在 .ws-figures 的一排里。 */
export function Fact({ label, value, unit, detail, title }: {
  label: string
  value: string
  unit?: string
  detail: string
  title?: string
}) {
  return (
    <div className="ws-figure" title={title}>
      <dt>{label}</dt>
      <dd>
        <span className="ws-figure-value"><strong>{value}</strong>{unit}</span>
        <small>{detail}</small>
      </dd>
    </div>
  )
}
