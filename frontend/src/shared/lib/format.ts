/** 75.4 → 1:15; with tenths → 1:15.4; an hour and more → 1:02:05. */
export function formatDuration(seconds: number, tenths = false): string {
  const units = tenths ? Math.round(seconds * 10) / 10 : Math.round(seconds)
  const hours = Math.floor(units / 3600)
  const minutes = Math.floor(units / 60) % 60
  const rest = (units % 60).toFixed(tenths ? 1 : 0).padStart(tenths ? 4 : 2, '0')
  return hours > 0 ? `${hours}:${String(minutes).padStart(2, '0')}:${rest}` : `${minutes}:${rest}`
}

export function formatBytes(bytes: number): string {
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} GB`
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`
  return `${Math.max(1, Math.round(bytes / 1024))} KB`
}
