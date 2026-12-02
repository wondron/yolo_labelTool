import { asText, untrusted } from '../lib/parse'
import type { ErrorResponseWire } from './wire'

/** A failed API call. `message` is ready to show; the other fields are for branching. */
export class ApiError extends Error {
  /** HTTP status; null when no response arrived. */
  readonly status: number | null
  /** Wire `error` code (e.g. FRAME_CONFLICT); null when the body had none. */
  readonly code: string | null

  constructor(message: string, status: number | null = null, code: string | null = null) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
  }
}

/** ApiError for a non-2xx response; `payload` is the parsed body, or null when it was not JSON. */
export function apiErrorFromResponse(payload: unknown, status: number, action: string): ApiError {
  const body = untrusted<ErrorResponseWire>(payload)
  const code = asText(body?.error)
  // The backend writes its details for the person using the page
  const detail = asText(body?.detail) ?? `HTTP ${status}，请查看后端日志`
  // Only for failures that need the backend log to understand
  const trace = code === 'INTERNAL_ERROR' && asText(body?.trace_id) ? `（追踪号 ${asText(body?.trace_id)}）` : ''
  return new ApiError(`${action}失败：${detail}${trace}`, status, code)
}

/** A mapper's result; null (the body is not the contract's shape) becomes ApiError. */
export function checked<T>(value: T | null, action: string): T {
  if (value === null) throw new ApiError(`${action}失败：接口返回的数据不完整，请确认前后端是同一版本。`)
  return value
}

/** What to show for anything thrown by an API call. */
export function errorMessage(error: unknown): string {
  return error instanceof Error && error.message ? error.message : '操作失败，请重试。'
}

export function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError'
}
