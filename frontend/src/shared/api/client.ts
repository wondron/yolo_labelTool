import { ApiError, apiErrorFromResponse } from './errors'

/** API origin without a trailing slash; '' means same origin (the Vite proxy). */
const API_ROOT = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/+$/, '')

const UNREACHABLE = '无法连接标注服务，请确认后端已启动。'

export function apiUrl(path: string, query?: URLSearchParams): string {
  const search = query?.toString()
  return `${API_ROOT}${path}${search ? `?${search}` : ''}`
}

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
  /** JSON body. */
  json?: unknown
  signal?: AbortSignal
  /** What failed, for the message: 「{action}失败：…」 */
  action: string
}

/** Parsed JSON of a 2xx response; everything else becomes ApiError, an abort is rethrown. */
export async function requestJson(path: string, { method = 'GET', json, signal, action }: RequestOptions): Promise<unknown> {
  const init: RequestInit = { method, signal }
  if (json !== undefined) {
    init.body = JSON.stringify(json)
    init.headers = { 'Content-Type': 'application/json' }
  }
  let response: Response
  let payload: unknown = null
  try {
    response = await fetch(apiUrl(path), init)
    payload = await response.json().catch(error => {
      if (signal?.aborted) throw error
      return null
    })
  } catch (error) {
    if (signal?.aborted) throw error
    throw new ApiError(UNREACHABLE)
  }
  // Without a backend the Vite proxy answers 500 with no JSON
  if (!response.ok && payload === null && response.status >= 500) throw new ApiError(UNREACHABLE, response.status)
  if (!response.ok) throw apiErrorFromResponse(payload, response.status, action)
  return payload
}

export interface UploadOptions {
  query: URLSearchParams
  /** 0..1 of the file sent. */
  onProgress: (fraction: number) => void
  signal: AbortSignal
  action: string
}

/** POST a file as the raw request body. XMLHttpRequest, because fetch cannot report upload progress. */
export function uploadFile(path: string, file: File, { query, onProgress, signal, action }: UploadOptions): Promise<unknown> {
  return new Promise((resolve, reject) => {
    const aborted = () => new DOMException('上传已停止', 'AbortError')
    if (signal.aborted) { reject(aborted()); return }
    const request = new XMLHttpRequest()
    const stop = () => request.abort()
    request.open('POST', apiUrl(path, query))
    request.setRequestHeader('Content-Type', 'application/octet-stream')
    request.upload.onprogress = event => { if (event.lengthComputable) onProgress(event.loaded / event.total) }
    request.onload = () => {
      let payload: unknown = null
      try { payload = JSON.parse(request.responseText) } catch { /* not JSON: handled below */ }
      if (request.status >= 200 && request.status < 300) resolve(payload)
      else if (payload === null && request.status >= 500) reject(new ApiError(UNREACHABLE, request.status))
      else reject(apiErrorFromResponse(payload, request.status, action))
    }
    request.onerror = () => reject(new ApiError(UNREACHABLE))
    request.onabort = () => reject(aborted())
    request.onloadend = () => signal.removeEventListener('abort', stop)
    signal.addEventListener('abort', stop, { once: true })
    request.send(file)
  })
}
