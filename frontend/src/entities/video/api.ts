import { checked, requestJson, uploadFile } from '../../shared/api'
import { toVideoDetail, toVideoList, type Video } from './model'

export async function listVideos(signal?: AbortSignal): Promise<Video[]> {
  const action = '读取视频列表'
  return checked(toVideoList(await requestJson('/api/videos', { signal, action })), action)
}

export interface UploadVideoOptions {
  intervalSeconds: number
  onProgress: (fraction: number) => void
  signal: AbortSignal
}

/** Resolves when the video is stored and its extraction is queued; progress is in listVideos(). */
export async function uploadVideo(file: File, { intervalSeconds, onProgress, signal }: UploadVideoOptions): Promise<Video> {
  const action = '上传'
  const query = new URLSearchParams({ name: file.name, interval_seconds: String(intervalSeconds) })
  return checked(toVideoDetail(await uploadFile('/api/videos', file, { query, onProgress, signal, action })), action)
}

/** Deletes the extracted frames and the labels; the original file on the user's disk is untouched. */
export async function deleteVideo(key: string): Promise<void> {
  await requestJson(`/api/videos/${encodeURIComponent(key)}`, { method: 'DELETE', action: '删除视频' })
}
