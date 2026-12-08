import type { WhackForecast } from './model'

/** A number of taps the way people say it: 12; 「4–5」 for a median halfway between two. Never a part of a tap. */
export function tapsText(value: number): string {
  if (Number.isInteger(value)) return String(value)
  return `${Math.floor(value)}–${Math.ceil(value)}`
}

/** A range of taps, widened to whole taps: 2.25 … 7.75 reads 「2–8」. */
export function tapsRange(low: number, high: number): string {
  const from = Math.floor(low)
  const to = Math.ceil(high)
  return from === to ? String(from) : `${from}–${to}`
}

/** +5.5, −0.8: a change with its sign (a real minus, as wide as the plus). */
export function signed(value: number, digits = 1): string {
  const text = Math.abs(value).toFixed(digits).replace(/\.0+$/, '')
  return `${value < 0 ? '−' : '+'}${text}`
}

function average(value: number): string {
  return Number.isInteger(value) ? String(value) : value.toFixed(1)
}

/** 「约 12 下」: what the next one of the type will take. */
export function forecastText(forecast: WhackForecast): string {
  return `约 ${tapsText(forecast.expected)} 下`
}

/** Where the latest ones fell: 「一半左右在 5–18 下之间，九成不超过 25 下」. */
export function forecastSpread(forecast: WhackForecast): string {
  // Whole taps: the middle half widened, the ninth decile cut (as many stayed under 9 as under 9.2)
  const most = Math.max(Math.floor(forecast.p90), Math.ceil(forecast.high))
  return `一半左右在 ${tapsRange(forecast.low, forecast.high)} 下之间，九成不超过 ${most} 下`
}

/**
 * How many taps more (or, negative, fewer) the latest ones took than those before them, on average. null
 * unless the two differ clearly, and also when the averages point the other way than the ranks the
 * comparison goes by (one long fight among those before does that): then there is no honest number to show.
 */
export function trendChange(forecast: WhackForecast): number | null {
  if (forecast.beforeMean === null || (forecast.trend !== 'up' && forecast.trend !== 'down')) return null
  const change = forecast.recentMean - forecast.beforeMean
  return change !== 0 && (change > 0) === (forecast.trend === 'up') ? change : null
}

/** The latest ones against those before them, in a sentence. */
export function forecastComparison(forecast: WhackForecast): string {
  if (forecast.trend === null || forecast.beforeMean === null) return '之前的样本还不够，暂时看不出有没有变化'
  const means = `平均 ${average(forecast.beforeMean)} → ${average(forecast.recentMean)} 下`
  // The averages always differ a little: say that this much is what chance alone does
  if (forecast.trend === 'flat') return `和之前 ${forecast.before} 只相比，差别在正常波动之内（${means}）`
  const more = forecast.trend === 'up'
  // The averages may point the other way than the ranks: then they stay out of the sentence
  return trendChange(forecast) === null
    ? `比之前 ${forecast.before} 只普遍要${more ? '多' : '少'}点几下`
    : `比之前 ${forecast.before} 只明显${more ? '多' : '少'}（${means}）`
}

/** Everything about a forecast in one line, for a tooltip. */
export function forecastTitle(className: string, forecast: WhackForecast): string {
  return `${className}：照最近被打掉的 ${forecast.recent} 只，下一只${forecastText(forecast)}（${forecastSpread(forecast)}）`
}
