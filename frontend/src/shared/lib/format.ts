/** 75.4 → 1:15; with tenths → 1:15.4; an hour and more → 1:02:05. */
export function formatDuration(seconds: number, tenths = false): string {
  const units = tenths ? Math.round(seconds * 10) / 10 : Math.round(seconds)
  const hours = Math.floor(units / 3600)
  const minutes = Math.floor(units / 60) % 60
  const rest = (units % 60).toFixed(tenths ? 1 : 0).padStart(tenths ? 4 : 2, '0')
  return hours > 0 ? `${hours}:${String(minutes).padStart(2, '0')}:${rest}` : `${minutes}:${rest}`
}

/** Time still to wait, rounded the way people say it: 不到 1 分钟, 约 12 分钟, 约 1 小时 5 分钟. */
export function formatRemaining(seconds: number): string {
  if (seconds < 60) return '不到 1 分钟'
  const minutes = Math.round(seconds / 60)
  if (minutes < 60) return `约 ${minutes} 分钟`
  const hours = Math.floor(minutes / 60)
  const rest = minutes % 60
  return rest === 0 ? `约 ${hours} 小时` : `约 ${hours} 小时 ${rest} 分钟`
}

/** The last part of a Windows or POSIX path. */
export function fileName(path: string): string {
  return path.split(/[\\/]/).filter(Boolean).at(-1) ?? path
}

/** Whether two paths name the same file; Windows paths ignore case and the kind of slash. */
export function samePath(a: string, b: string): boolean {
  const normal = (path: string) => path.trim().replace(/[\\/]+/g, '/').replace(/\/$/, '').toLowerCase()
  return normal(a) === normal(b)
}

export function formatBytes(bytes: number): string {
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} GB`
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`
  return `${Math.max(1, Math.round(bytes / 1024))} KB`
}
