/**
 * Defensive readers for untrusted JSON (API responses).
 * Every mapper reads wire values through these, so one kind of value is read the same way everywhere.
 */

/**
 * A response object whose fields are not checked yet: only the contract's keys can be read,
 * each as `unknown`. Reading a key the contract does not define is a compile error.
 */
export type Untrusted<T> = { readonly [K in keyof T]?: unknown }

/** A plain object (not null, not an array) viewed through the contract type `T`, else null. */
export function untrusted<T>(value: unknown): Untrusted<T> | null {
  return value !== null && typeof value === 'object' && !Array.isArray(value) ? value as Untrusted<T> : null
}

/** Trimmed non-empty string, else null. Numbers are not text. */
export function asText(value: unknown): string | null {
  if (typeof value !== 'string') return null
  const trimmed = value.trim()
  return trimmed || null
}

/** Finite number, else null (numeric strings are not numbers). */
export function asFiniteNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

/** Integer of at least 0, else null. */
export function asCount(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0 ? value : null
}

/** One of `allowed`, else null. */
export function asOneOf<T extends string>(value: unknown, allowed: readonly T[]): T | null {
  return allowed.find(entry => entry === value) ?? null
}
