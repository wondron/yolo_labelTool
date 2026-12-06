/** The JSON the backend sends and accepts (backend/app/schemas). Read responses through shared/lib/parse. */

export interface ErrorResponseWire {
  ok: false
  error: string
  detail: string
  trace_id: string
}

// -- /api/workspace -----------------------------------------------------------------------

export interface VideoLimitsWire {
  extensions: string[]
  max_video_bytes: number
  max_frames_per_video: number
  default_interval_seconds: number
  min_interval_seconds: number
  max_interval_seconds: number
}

export interface WorkspaceResponseWire {
  ok: true
  path: string
  available: boolean
  problem: string | null
  free_bytes: number | null
  limits: VideoLimitsWire
}

// -- /api/classes -------------------------------------------------------------------------

export interface ClassItemWire {
  id: number
  name: string
}

export interface ClassListResponseWire {
  ok: true
  classes: ClassItemWire[]
}

export interface ClassUsageResponseWire {
  ok: true
  boxes: Record<string, number>
}

// -- /api/videos --------------------------------------------------------------------------

export type VideoStatusWire = 'queued' | 'extracting' | 'ready' | 'failed' | 'interrupted'

export interface VideoItemWire {
  key: string
  name: string
  size_bytes: number
  width: number
  height: number
  fps: number
  duration_seconds: number
  interval_seconds: number
  imported_at: string
  status: VideoStatusWire
  progress: number
  added: number | null
  error: string | null
  warning: string | null
  frame_count: number
  done_count: number
  suggested_count: number
  skipped_count: number
  cover_index: number | null
}

export interface VideoListResponseWire {
  ok: true
  videos: VideoItemWire[]
}

export interface VideoResponseWire {
  ok: true
  video: VideoItemWire
}

// -- /api/videos/{key}/frames ---------------------------------------------------------------

export type FrameStatusWire = 'pending' | 'suggested' | 'done' | 'skipped'

export interface FrameItemWire {
  index: number
  seconds: number
  status: FrameStatusWire
  has_boxes: boolean
}

export interface FrameListResponseWire {
  ok: true
  frames: FrameItemWire[]
}

export interface BoxWire {
  class_id: number
  x1: number
  y1: number
  x2: number
  y2: number
  /** Only the boxes of a suggested frame have one. */
  confidence?: number | null
}

export interface AnnotationResponseWire {
  ok: true
  status: FrameStatusWire
  version: string
  boxes: BoxWire[]
}

export interface SaveAnnotationRequestWire {
  version: string
  status: FrameStatusWire
  boxes: BoxWire[]
}

// -- /api/auto-label and /api/videos/{key}/suggestions ----------------------------------------

export type AutoLabelStatusWire = 'loading' | 'running' | 'finished' | 'cancelled' | 'failed'

export interface AutoLabelChoicesWire {
  model_path: string
  confidence: number
  class_map: Record<string, number>
}

export interface AutoLabelJobWire {
  status: AutoLabelStatusWire
  device: string | null
  video_keys: string[]
  total: number
  done: number
  labelled: number
  boxes: number
  error: string | null
}

export interface AutoLabelResponseWire {
  ok: true
  choices: AutoLabelChoicesWire
  job: AutoLabelJobWire | null
}

export interface ReadModelResponseWire {
  ok: true
  model_path: string
  classes: string[]
}

export interface StartAutoLabelRequestWire {
  model_path: string
  confidence: number
  video_keys: string[]
  class_map: Record<string, number>
}

export interface SuggestionsResponseWire {
  ok: true
  frames: number
}

// -- /api/dataset ---------------------------------------------------------------------------

export type SplitModeWire = 'time' | 'video' | 'random'

export interface BuildDatasetRequestWire {
  video_keys: string[]
  split: SplitModeWire
  val_ratio: number
}

export interface SplitStatsWire {
  images: number
  backgrounds: number
  boxes: number
}

export interface DatasetClassWire {
  id: number
  name: string
  train: number
  val: number
}

export interface BuildDatasetResponseWire {
  ok: true
  yaml_path: string
  train: SplitStatsWire
  val: SplitStatsWire
  classes: DatasetClassWire[]
}

// -- /api/train-export ----------------------------------------------------------------------

export type TrainExportKindWire = 'train' | 'export'
export type TrainExportStatusWire = 'starting' | 'running' | 'cancelling' | 'finished' | 'cancelled' | 'failed'

export interface TrainExportDefaultsWire {
  default_data_path: string
  default_project: string
  default_pretrained_weights: string | null
  default_model_path: string
}

export interface TrainExportJobWire {
  id: string
  kind: TrainExportKindWire
  status: TrainExportStatusWire
  current_epoch: number | null
  total_epochs: number | null
  metrics_note: string | null
  error: string | null
  data_path: string | null
  run_dir: string | null
  best_pt_path: string | null
  last_pt_path: string | null
  onnx_path: string | null
  used_weights_path: string | null
  log_tail: string[]
  log_line_count: number
  log_truncated: boolean
}

export interface TrainExportStatusResponseWire {
  ok: true
  defaults: TrainExportDefaultsWire
  job: TrainExportJobWire | null
}

export interface TrainExportJobResponseWire {
  ok: true
  job: TrainExportJobWire | null
}

export interface StartTrainRequestWire {
  data: string
  epochs: number
  device: string
  model?: string | null
  imgsz: number
  batch?: number | null
  /** Ignored by the server (fixed runs/train); omit from new clients. */
  name?: string
  /** Ignored by the server (fixed runs); omit from new clients. */
  project?: string | null
  /** Ignored by the server (always overwrite); omit from new clients. */
  exist_ok?: boolean
}

export interface StartExportRequestWire {
  model?: string | null
  imgsz: number
  simplify: boolean
}

export interface ApplyDefaultOnnxRequestWire {
  onnx_path: string
  update_workspace_model_path?: boolean
}

export interface ApplyDefaultOnnxResponseWire {
  ok: true
  default_model_path: string
  backup_path: string | null
  workspace_model_path: string | null
}

// --- Video detect demo (`/api/video-detect*`) ---

export type VideoDetectJobStatusWire =
  | 'starting'
  | 'running'
  | 'cancelling'
  | 'finished'
  | 'cancelled'
  | 'failed'

export type VideoDetectDefaultsWire = {
  model_source: 'default'
  model_name: string
  confidence: number
  max_video_bytes: number
  extensions: string[]
}

export type VideoDetectSourceWire = {
  id: string
  name: string
  size_bytes: number
  width: number
  height: number
  fps: number
  duration_seconds: number
}

export type VideoDetectJobWire = {
  id: string
  status: VideoDetectJobStatusWire
  current_frame: number | null
  total_frames: number | null
  boxes_total: number
  error: string | null
  source_id: string
  source_name: string
  model_source: 'default' | 'custom'
  model_name: string
  confidence: number
  device: string | null
  result_ready: boolean
  result_name: string | null
  result_media_type: string | null
  result_url: string | null
  download_url: string | null
  log_tail: string[]
  log_line_count: number
  log_truncated: boolean
}

export type VideoDetectStatusWire = {
  ok: true
  defaults: VideoDetectDefaultsWire
  source: VideoDetectSourceWire | null
  job: VideoDetectJobWire | null
}

export type VideoDetectSourceResponseWire = {
  ok: true
  source: VideoDetectSourceWire
}

export type VideoDetectSourceDeleteWire = {
  ok: true
  deleted: string | null
}

export type VideoDetectJobResponseWire = {
  ok: true
  job: VideoDetectJobWire | null
}

export type VideoDetectStartRequestWire = {
  source_id: string
  confidence?: number | null
  model_path?: string | null
}

// --- Detect and tap (`/api/detect-tap*`) ---

export type DetectTapJobStatusWire =
  | 'starting'
  | 'running'
  | 'cancelling'
  | 'finished'
  | 'cancelled'
  | 'failed'

export type DetectTapModeWire = 'rescan' | 'same_frame'

export type DetectTapDefaultsWire = {
  model_source: 'default'
  model_name: string
  model_path: string
  confidence: number
  tap_interval_ms: number
  max_taps: number
  mode: 'rescan'
  confidence_min: number
  confidence_max: number
  tap_interval_ms_min: number
  tap_interval_ms_max: number
  max_taps_min: number
  max_taps_max: number
}

export type DetectTapDeviceWire = {
  adb_available: boolean
  connected: boolean
  serial: string | null
  transport: 'usb' | 'tcp' | 'none'
  state: string
  product: string | null
  model: string | null
  wm_size_width: number | null
  wm_size_height: number | null
  wm_density: number | null
  capture_width: number | null
  capture_height: number | null
}

export type DetectTapDetectionWire = {
  class_id: number
  class_name: string
  confidence: number
  x1: number
  y1: number
  x2: number
  y2: number
  center_x: number
  center_y: number
  tap_x: number
  tap_y: number
  selected: boolean
}

export type DetectTapPreviewWire = {
  id: string
  created_at: string
  image_url: string
  media_type: string
  capture_width: number
  capture_height: number
  wm_size_width: number
  wm_size_height: number
  scale_x: number
  scale_y: number
  model_source: 'default' | 'custom'
  model_name: string
  confidence: number
  detections: DetectTapDetectionWire[]
}

export type DetectTapLastTapWire = {
  class_id: number
  class_name: string
  tap_x: number
  tap_y: number
  confidence: number
}

export type DetectTapJobWire = {
  id: string
  status: DetectTapJobStatusWire
  mode: DetectTapModeWire
  class_ids: number[]
  class_names: string[]
  confidence: number
  tap_interval_ms: number
  max_taps: number
  taps_done: number
  current_step: string
  last_tap: DetectTapLastTapWire | null
  model_source: 'default' | 'custom'
  model_name: string
  preview_id: string | null
  device_serial: string | null
  error: string | null
  log_tail: string[]
  log_line_count: number
  log_truncated: boolean
  started_at: string | null
  finished_at: string | null
}

export type DetectTapStatusWire = {
  ok: true
  defaults: DetectTapDefaultsWire
  device: DetectTapDeviceWire
  preview: DetectTapPreviewWire | null
  job: DetectTapJobWire | null
}

export type DetectTapPreviewResponseWire = {
  ok: true
  preview: DetectTapPreviewWire
  device: DetectTapDeviceWire
}

export type DetectTapJobResponseWire = {
  ok: true
  job: DetectTapJobWire | null
}

export type DetectTapPreviewRequestWire = {
  confidence?: number | null
  model_path?: string | null
  class_ids?: number[] | null
}

export type DetectTapRunRequestWire = {
  class_ids: number[]
  confidence?: number | null
  model_path?: string | null
  tap_interval_ms?: number | null
  max_taps?: number | null
  mode?: DetectTapModeWire | null
  preview_id?: string | null
}
