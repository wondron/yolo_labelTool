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
