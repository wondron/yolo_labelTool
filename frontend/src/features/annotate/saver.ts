import { ApiError, errorMessage } from '../../shared/api'
import type { Snapshot } from './editor'

export type SaveState =
  | { kind: 'saved' }
  | { kind: 'unsaved' }
  | { kind: 'saving' }
  /** conflict: the files were changed elsewhere, so trying again cannot help. */
  | { kind: 'failed'; message: string; conflict: boolean }

interface Options {
  /** Version of the files `saved` was read from. */
  version: string
  saved: Snapshot
  /** Write a snapshot over `version`; resolves to the new version. */
  save: (version: string, snapshot: Snapshot) => Promise<string>
  onState: (state: SaveState) => void
  /** Called after a snapshot reached the files, in place of `before`. */
  onSaved: (snapshot: Snapshot, before: Snapshot) => void
  delayMs?: number
}

/**
 * Saves one frame shortly after each change. Writes never overlap, each uses the version the one
 * before it returned, and changes made meanwhile are written by a following one.
 */
export class AnnotationSaver {
  private version: string
  private saved: Snapshot
  private current: Snapshot
  private timer: ReturnType<typeof setTimeout> | null = null
  private running: Promise<boolean> | null = null
  private abandoned = false
  private readonly options: Options

  constructor(options: Options) {
    this.options = options
    this.version = options.version
    this.saved = options.saved
    this.current = options.saved
  }

  get isSaved(): boolean {
    return this.current === this.saved
  }

  update(snapshot: Snapshot): void {
    if (this.abandoned || snapshot === this.current) return
    this.current = snapshot
    this.cancelTimer()
    if (this.running) return // its loop picks the change up
    if (this.isSaved) { this.options.onState({ kind: 'saved' }); return } // undone back to what is on disk
    this.options.onState({ kind: 'unsaved' })
    this.timer = setTimeout(() => void this.flush(), this.options.delayMs ?? 400)
  }

  /** Write everything now. False when it failed; the changes are kept and flush() may be tried again. */
  flush(): Promise<boolean> {
    this.cancelTimer()
    this.running ??= this.write().finally(() => { this.running = null })
    return this.running
  }

  /** Give up on unsaved changes. */
  discard(): void {
    this.cancelTimer()
    this.current = this.saved
  }

  /**
   * The frame is being deleted: nothing more is written, not even what is unsaved. Resolves once the write
   * under way, if any, has ended, so none can arrive after the frame is gone.
   */
  async abandon(): Promise<void> {
    this.abandoned = true
    this.discard()
    await this.running
  }

  private async write(): Promise<boolean> {
    while (!this.isSaved && !this.abandoned) {
      const snapshot = this.current
      this.options.onState({ kind: 'saving' })
      try {
        this.version = await this.options.save(this.version, snapshot)
      } catch (error) {
        const conflict = error instanceof ApiError && error.code === 'FRAME_CONFLICT'
        this.options.onState({ kind: 'failed', message: errorMessage(error), conflict })
        return false
      }
      const before = this.saved
      this.saved = snapshot // anything that changed meanwhile, an undo included, differs from it and is written next
      this.options.onSaved(snapshot, before)
    }
    this.options.onState({ kind: 'saved' })
    return true
  }

  private cancelTimer(): void {
    if (this.timer !== null) clearTimeout(this.timer)
    this.timer = null
  }
}
