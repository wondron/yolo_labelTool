import { useEffect, useState } from 'react'
import type { ExportParams, TrainParams } from '../../entities/train-export'

/** What the train and export forms remember between visits and reloads. Paths left empty mean the backend's default. */
export interface TrainSettings {
  epochs: number
  device: string
  /** Kept for localStorage compat; UI no longer shows a pretrained path (server default). */
  model: string
  imgsz: number
  /** Empty = the ultralytics default. */
  batch: string
  /** Kept for localStorage compat; server ignores and forces name=train. */
  name: string
  /** Kept for localStorage compat; server ignores and forces project=runs. */
  project: string
  /** Kept for localStorage compat; server always overwrites runs/train. */
  existOk: boolean
  exportImgsz: number
  simplify: boolean
}

export const DEFAULT_SETTINGS: TrainSettings = {
  epochs: 100, device: '0', model: '', imgsz: 640, batch: '', name: 'train', project: '', existOk: false,
  exportImgsz: 640, simplify: false,
}

const KEY = 'yolo26-annotation.train-settings'

function positive(value: unknown, fallback: number): number {
  return typeof value === 'number' && Number.isInteger(value) && value >= 1 ? value : fallback
}

function text(value: unknown, fallback: string, max = 1000): string {
  return typeof value === 'string' && value.length <= max ? value : fallback
}

/** Settings read back from storage: anything missing or malformed falls back to the default. */
export function toTrainSettings(value: unknown): TrainSettings {
  const body = value !== null && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {}
  const fallback = DEFAULT_SETTINGS
  return {
    epochs: positive(body.epochs, fallback.epochs),
    device: text(body.device, fallback.device, 32).trim() || fallback.device,
    model: text(body.model, fallback.model),
    imgsz: positive(body.imgsz, fallback.imgsz),
    batch: text(body.batch, fallback.batch, 10),
    name: text(body.name, fallback.name, 200).trim() || fallback.name,
    project: text(body.project, fallback.project),
    existOk: typeof body.existOk === 'boolean' ? body.existOk : fallback.existOk,
    exportImgsz: positive(body.exportImgsz, fallback.exportImgsz),
    simplify: typeof body.simplify === 'boolean' ? body.simplify : fallback.simplify,
  }
}

function load(): TrainSettings {
  try {
    const raw = window.localStorage.getItem(KEY)
    return raw === null ? DEFAULT_SETTINGS : toTrainSettings(JSON.parse(raw))
  } catch {
    return DEFAULT_SETTINGS // storage blocked or the value is not JSON
  }
}

/** Why the training cannot start with these settings, or null. */
export function trainSettingsProblem(settings: TrainSettings): string | null {
  if (!Number.isInteger(settings.epochs) || settings.epochs < 1) return '训练轮数至少为 1'
  if (!settings.device.trim()) return '填写设备：显卡编号（如 0）或 cpu'
  if (!Number.isInteger(settings.imgsz) || settings.imgsz < 1) return '图像边长至少为 1'
  if (settings.batch.trim() !== '') {
    const batch = Number(settings.batch)
    if (!Number.isInteger(batch) || batch < 1) return '批次大小至少为 1，或留空'
  }
  return null
}

export function exportSettingsProblem(settings: TrainSettings): string | null {
  return !Number.isInteger(settings.exportImgsz) || settings.exportImgsz < 1 ? '导出的图像边长至少为 1' : null
}

export function toTrainParams(settings: TrainSettings, data: string): TrainParams {
  const { epochs, device, model, imgsz, batch, name, project, existOk } = settings
  return { data, epochs, device, model, imgsz, batch, name, project, existOk }
}

export function toExportParams(settings: TrainSettings, model: string): ExportParams {
  return { model, imgsz: settings.exportImgsz, simplify: settings.simplify }
}

/** The settings, kept in this browser. Invalid values in the form are kept too, so typing is never undone. */
export function useTrainSettings(): [TrainSettings, (patch: Partial<TrainSettings>) => void] {
  const [settings, setSettings] = useState(load)
  useEffect(() => {
    try {
      window.localStorage.setItem(KEY, JSON.stringify(settings))
    } catch { /* storage full or blocked: the settings last until the page is left */ }
  }, [settings])
  return [settings, patch => setSettings(current => ({ ...current, ...patch }))]
}
