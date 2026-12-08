import { checked, requestJson, uploadFile } from '../../shared/api'
import type { DeleteFramesRequestWire } from '../../shared/api'
import { toDeletedFrames, toVideoDetail, toVideoList, type DeletedFrames, type Video } from './model'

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

/**
 * Deletes these frames' images and every label of them, for good. Frames already gone are left out of the
 * count, so a failed request can be sent again as it was; importing the video again does not bring them back.
 */
export async function deleteFrames(key: string, indexes: readonly number[]): Promise<DeletedFrames> {
  const action = '删除图片'
  const json: DeleteFramesRequestWire = { indexes: [...indexes] }
  const body = await requestJson(`/api/videos/${encodeURIComponent(key)}/frames/delete`, { method: 'POST', json, action })
  return checked(toDeletedFrames(body), action)
}

/** Deletes the extracted frames and the labels; the original file on the user's disk is untouched. */
export async function deleteVideo(key: string): Promise<void> {
  await requestJson(`/api/videos/${encodeURIComponent(key)}`, { method: 'DELETE', action: '删除视频' })
}
