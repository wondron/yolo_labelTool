import { useCallback, useEffect, useState } from 'react'
import {
  ArrowLeft, ChartColumn, CircleHelp, Clapperboard, Database, Film, FolderCog, FolderOpen, Hammer, History, Menu, MessagesSquare, PackageCheck, PanelLeftClose, PanelLeftOpen, RefreshCw, ScanSearch, SquareDashedMousePointer, Tags, UploadCloud,
  WandSparkles, Workflow,
} from 'lucide-react'
import { Dialog } from './components/Dialog'
import { MessageBanner } from './components/MessageBanner'
import { isLabelling } from './entities/auto-label'
import { isCheckingLabels } from './entities/label-check'
import { isTrainExportActive } from './entities/train-export'
import { isVideoDetectActive } from './entities/video-detect'
import { isWhackActive } from './entities/whack'
import { AnnotatePanel, NO_FILTER, type FrameFilter, type FramePlace } from './features/annotate'
import { AutoLabelPanel } from './features/auto-label'
import { BackgroundJobs } from './features/background-jobs'
import { ClassConfigPanel } from './features/class-config'
import { DatasetPanel } from './features/dataset-build'
import { LabelCheckPanel, NO_CHECK_PLACE, type LabelCheckPlace } from './features/label-check'
import { VideoDetectPanel } from './features/video-detect'
import { SaveLocationDialog } from './features/save-location'
import { VideoImportPanel, useUploadQueue } from './features/video-import'
import { VideoLibraryPanel } from './features/video-library'
import { WhackActionsPanel, WhackPanel, showSettingsTab } from './features/whack'
import { WhackDataPanel, type WhackDataRequest } from './features/whack-data'
import { WhackFeishuPanel } from './features/whack-feishu'
import { WhackReplayPanel } from './features/whack-replay'
import { WhackStatsPanel, showStatsTab } from './features/whack-stats'
import { useWorkbench } from './features/workbench'

type View = 'annotate' | 'import' | 'videos' | 'classes' | 'auto' | 'dataset' | 'check' | 'detect' | 'whack' | 'whack-actions' | 'whack-stats' | 'whack-replay' | 'whack-data' | 'whack-feishu'

const NAVIGATION = [
  { key: 'annotate' as const, name: '标注工作台', icon: SquareDashedMousePointer, description: '逐帧画框，自动保存' },
  { key: 'import' as const, name: '视频导入', icon: UploadCloud, description: '多选视频，自动抽帧' },
  { key: 'videos' as const, name: '视频数据', icon: Clapperboard, description: '标注进度与删除' },
  { key: 'classes' as const, name: '类别配置', icon: Tags, description: '要识别的目标' },
  { key: 'auto' as const, name: '自动标注', icon: WandSparkles, description: '用 YOLO26 模型先标一遍，再由人确认' },
  { key: 'dataset' as const, name: '生成数据集', icon: PackageCheck, description: '划分训练集与验证集，用于 YOLO26' },
  { key: 'check' as const, name: '标注质检', icon: ScanSearch, description: '用训练好的模型把已标注的帧再推理一遍，找出和标注对不上的帧，去改标注' },
  { key: 'detect' as const, name: '检测展示', icon: Film, description: '上传测试视频，逐帧检测并生成带框成片' },
  { key: 'whack' as const, name: '来财', icon: Hammer, description: '连接安卓设备，实时检测并按洞点击地鼠，记下每只打了几下' },
  { key: 'whack-actions' as const, name: '来财动作', icon: Workflow, description: '把一串点击、滑动存成动作：摆到实时画面上点一下就执行，或绑定触发条件（类别、玩家、倍率、余额）自动执行' },
  { key: 'whack-stats' as const, name: '来财统计', icon: ChartColumn, description: '出现与结果、每类地鼠打掉要几下（众数、占比与样本数）、随时间的变化和每一只的记录' },
  { key: 'whack-replay' as const, name: '来财复盘', icon: History, description: '回看保存的对局，试试自己定的倍率规则' },
  { key: 'whack-data' as const, name: '来财数据', icon: Database, description: '记录按场次或时间段清理，先进回收站，也可以只删关键帧；自动截图；模型拿不准的低置信度截图和记成不确定的画面，拿去标注和训练' },
  { key: 'whack-feishu' as const, name: '来财飞书', icon: MessagesSquare, description: '在飞书里给机器人发指令（开始、停止、执行动作、调倍率）；大怪盈亏达标、自动停止、出错或断开时，它在会话里通知你' },
]

/** Where a group of the navigation starts, and its name. */
const GROUP_STARTS: Partial<Record<View, string>> = { import: '数据管理', whack: '来财' }

/** Pages that were renamed: an old address still opens the page that replaced it. */
const RENAMED: Readonly<Record<string, View>> = { 'detect-tap': 'whack' }

/** 打开网页时（地址里没写 view）先看的页面。 */
const HOME: View = 'whack'

const SHORTCUTS: readonly { keys: readonly string[]; action: string }[] = [
  { keys: ['拖动'], action: '画框；在选中的框里拖动是移动，拖边角是改大小' },
  { keys: ['Shift', '拖动'], action: '在选中的框里面再画一个框' },
  { keys: ['1', '…', '9'], action: '选择类别；选中框时改它的类别' },
  { keys: ['W', '→'], action: '下一帧' },
  { keys: ['Q', '←'], action: '上一帧' },
  { keys: ['C'], action: '复制上一帧的框' },
  { keys: ['A'], action: '用当前模型（「自动标注」页选的）标注这一帧，替换已有的标注；Ctrl+Z 恢复' },
  { keys: ['S'], action: '确认模型标的框，并到下一帧' },
  { keys: ['N'], action: '画面里没有目标（负样本），并到下一帧' },
  { keys: ['X'], action: '跳过这一帧，不放进数据集' },
  { keys: ['Delete'], action: '删除选中的框' },
  { keys: ['Shift', 'Delete'], action: '直接删除这张图片和它的标注，不再确认、不能恢复；多张一起删在左侧列表点「选择」' },
  { keys: ['/'], action: '搜索图片名称（可以粘贴文件名或路径），回车打开找到的第一张；旁边的按钮按类型和视频范围筛选' },
  { keys: ['Ctrl', 'Z'], action: '撤销；Ctrl+Y 重做' },
  { keys: ['滚轮'], action: '缩放；右下角可填写倍率；按住空格或中键拖动画面，F 适应窗口' },
  { keys: ['全屏'], action: '右下角按钮把画布全屏，Esc 退出' },
]

function readAddress(): { view: View; place: FramePlace } {
  const params = new URLSearchParams(window.location.search)
  const asked = params.get('view')
  // 以前标注工作台的地址不写 view，只带视频和帧号：这样的地址（收藏的、刷新开着的页）照旧打开标注工作台
  const older = asked === null && (params.has('video') || params.has('frame'))
  const view = NAVIGATION.find(entry => entry.key === asked)?.key ?? RENAMED[asked ?? ''] ?? (older ? 'annotate' : HOME)
  const frame = params.get('frame') ?? ''
  return { view, place: { videoKey: params.get('video'), index: /^\d+$/.test(frame) ? Number(frame) : null } }
}

export default function App() {
  const { connection, workspace, problem, classes, videos, autoLabel, labelCheck, trainExport, videoDetect, whack, reconnect, refreshVideos, adoptWorkspace } = useWorkbench()
  const [{ view, place }, setAddress] = useState(readAddress)
  const [mobileNav, setMobileNav] = useState(false)
  const [navCollapsed, setNavCollapsed] = useState(false)
  const [locationOpen, setLocationOpen] = useState(false)
  const [helpOpen, setHelpOpen] = useState(false)
  const [interval, setInterval] = useState<string | null>(null)
  const [filter, setFilter] = useState<FrameFilter>(NO_FILTER)
  // The model auto labelling shows next: the one picked there last, or one just exported on the dataset page
  const [autoModelPath, setAutoModelPath] = useState<string | null>(null)
  // A piece of time picked on the statistics, on its way to the records page to be taken out
  const [dataRequest, setDataRequest] = useState<WhackDataRequest | null>(null)
  const takeDataRequest = useCallback(() => setDataRequest(null), [])
  // 标注质检页上看到哪儿了：那一页换走时不留着，回来时凭它回到原来的筛选、那一页和去改的那一帧
  const [checkPlace, setCheckPlace] = useState<LabelCheckPlace>(NO_CHECK_PLACE)
  const queue = useUploadQueue(() => void refreshVideos())

  // A reload comes back to the same page and frame
  useEffect(() => {
    // 每一页都写上 view：不写的地址留给刚打开网页的时候和以前标注工作台的地址（见 readAddress）
    const params = new URLSearchParams({ view })
    if (place.videoKey) params.set('video', place.videoKey)
    if (place.index !== null) params.set('frame', String(place.index))
    window.history.replaceState(null, '', `${window.location.pathname}?${params}`)
  }, [view, place])

  const setPlace = useCallback((next: FramePlace) => setAddress(current => ({ ...current, place: next })), [])

  function navigate(next: View) {
    setAddress(current => ({ ...current, view: next }))
    setMobileNav(false)
    void refreshVideos() // the counts of what was just annotated
  }

  function annotate(videoKey?: string) {
    if (videoKey !== undefined && videoKey !== place.videoKey) setPlace({ videoKey, index: null })
    navigate('annotate')
  }

  /** 检查一个视频里模型标的框：只看这个视频的待确认帧，之前的名称、类型和范围不留。 */
  function review(videoKey: string) {
    setFilter({ ...NO_FILTER, status: 'suggested' })
    setPlace({ videoKey, index: null })
    navigate('annotate')
  }

  /** A video at one of its frames: shown whatever its state, so the filter shows them all. */
  function annotateFrame(videoKey: string, index: number | null) {
    if (index === null) {
      annotate(videoKey)
      return
    }
    setFilter(NO_FILTER)
    setPlace({ videoKey, index })
    navigate('annotate')
  }

  function autoLabelWith(modelPath: string) {
    setAutoModelPath(modelPath)
    navigate('auto')
  }

  const page = NAVIGATION.find(entry => entry.key === view)!
  const usable = connection === 'online' && workspace?.available === true
  const badges: Partial<Record<View, number>> = {
    videos: videos.length, classes: classes.length, auto: videos.reduce((sum, video) => sum + video.suggestedCount, 0),
  }
  const running: Partial<Record<View, boolean>> = {
    dataset: isTrainExportActive(trainExport?.job), auto: isLabelling(autoLabel?.job),
    check: isCheckingLabels(labelCheck?.job),
    detect: isVideoDetectActive(videoDetect?.job),
    whack: isWhackActive(whack),
  }
  const locationName = workspace?.path.split(/[\\/]/).filter(Boolean).at(-1) ?? '—'

  return <div className={`app-shell ${navCollapsed ? 'nav-collapsed' : ''}`}>
    {mobileNav && <button type="button" className="sidebar-scrim" aria-label="关闭导航" onClick={() => setMobileNav(false)} />}
    <aside className={`sidebar ${mobileNav ? 'sidebar-open' : ''}`}>
      <div className="sidebar-heading"><span>导航</span><button type="button" className="icon-button collapse-navigation" aria-label={navCollapsed ? '展开侧栏' : '收起侧栏'} title={navCollapsed ? '展开侧栏' : '收起侧栏'} aria-expanded={!navCollapsed} onClick={() => setNavCollapsed(value => !value)}>{navCollapsed ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />}</button></div>
      <nav aria-label="主导航"><span className="nav-group-label">标注</span>
        {NAVIGATION.map(({ key, icon: Icon, name }, position) => <div key={key}>
          {position > 0 && GROUP_STARTS[key] && <span className="nav-group-label nav-group-second">{GROUP_STARTS[key]}</span>}
          <button type="button" className={`nav-item ${view === key ? 'active' : ''}`} onClick={() => navigate(key)} aria-label={name} title={name} aria-current={view === key ? 'page' : undefined}>
            <span className="nav-icon"><Icon size={16} strokeWidth={1.6} />{running[key] && <span className="nav-running" title="正在进行" aria-hidden="true" />}</span><span className="nav-label">{name}</span>{badges[key] ? <small>{badges[key]}</small> : null}
          </button>
        </div>)}
      </nav>
      <div className="sidebar-bottom">
        <button type="button" className="sidebar-connection" title="重新检查连接" onClick={reconnect}><span className={`status-dot ${connection}`} /><span>{connection === 'online' ? '标注服务已连接' : connection === 'checking' ? '正在连接…' : '标注服务未连接'}</span><RefreshCw size={14} /></button>
        <button type="button" className="sidebar-footer" disabled={!workspace || queue.running} title={queue.running ? '正在上传，完成后才能更换保存位置' : workspace ? `保存位置：${workspace.path}` : undefined} onClick={() => setLocationOpen(true)}><span className="avatar"><FolderOpen size={16} /></span><span>保存位置<small>{locationName}</small></span></button>
      </div>
    </aside>

    <div className="main-shell">
      <header className="topbar">
        <div className="topbar-left">
          <button type="button" className="icon-button mobile-menu" aria-label="展开导航" onClick={() => setMobileNav(true)}><Menu size={20} /></button>
          <div className="topbar-title"><h1>{page.name}</h1><span>YOLO26 视频标注 / {page.description}</span></div>
        </div>
        <div className="topbar-actions">
          {/* 从标注质检过来改一帧：改完一点就回去，还在原来那一帧 */}
          {view === 'annotate' && checkPlace.focus && usable && <button type="button" className="mg-btn mg-small mg-secondary"
            title="回到标注质检的列表，还在刚才那一帧" onClick={() => navigate('check')}><ArrowLeft size={14} />回到标注质检</button>}
          {connection === 'online' && <BackgroundJobs page={view === 'dataset' || view === 'auto' || view === 'check' || view === 'detect' || view === 'whack' ? view : 'other'}
            onDataset={() => navigate('dataset')} onAutoLabel={() => navigate('auto')} onCheck={() => navigate('check')} onDetect={() => navigate('detect')}
            onWhack={() => navigate('whack')} onReview={review} />}
          <button type="button" className="icon-button" title="快捷键" aria-label="快捷键" onClick={() => setHelpOpen(true)}><CircleHelp size={17} /></button>
          <button type="button" className="icon-button" title="保存位置" aria-label="保存位置" disabled={!workspace || queue.running} onClick={() => setLocationOpen(true)}><FolderCog size={17} /></button>
        </div>
      </header>
      <main className={view === 'annotate' ? 'annotate-page' : 'management-page'}>
        {connection === 'offline' && <MessageBanner kind="error">无法连接标注服务，请在 backend 目录运行 <code>python main.py</code>。会自动重试，已画的框不会丢。</MessageBanner>}
        {workspace?.problem && <MessageBanner kind="error">{workspace.problem} <button type="button" className="mg-text-button" onClick={() => setLocationOpen(true)}>换一个保存位置</button></MessageBanner>}
        {problem && <MessageBanner kind="error">{problem} <button type="button" className="mg-text-button" onClick={reconnect}>重试</button></MessageBanner>}
        {/* Stays mounted: switching pages must not lose the frame, the zoom or a change being saved */}
        {workspace?.available && <div className="an-view" hidden={view !== 'annotate'}>
          <AnnotatePanel key={workspace.path} visible={view === 'annotate'} place={place} filter={filter} modelPath={autoModelPath}
            onPlace={setPlace} onFilter={setFilter} onImport={() => navigate('import')} />
        </div>}
        {usable && view === 'import' && <VideoImportPanel queue={queue} interval={interval ?? String(workspace.limits.defaultIntervalSeconds)} onIntervalChange={setInterval} workspace={workspace} onAnnotate={annotate} />}
        {usable && view === 'videos' && <VideoLibraryPanel onAnnotate={annotate} onImport={() => navigate('import')} />}
        {usable && view === 'classes' && <ClassConfigPanel />}
        {usable && view === 'auto' && <AutoLabelPanel key={workspace.path} modelPath={autoModelPath} onModelPath={setAutoModelPath}
          onReview={review} onImport={() => navigate('import')} onTrain={() => navigate('dataset')} />}
        {usable && view === 'dataset' && <DatasetPanel key={workspace.path} onAnnotate={() => annotate()} onAutoLabel={() => navigate('auto')}
          onUseModel={autoLabelWith} />}
        {usable && view === 'check' && <LabelCheckPanel key={workspace.path} place={checkPlace} onPlace={setCheckPlace}
          onAnnotate={annotateFrame} onTrain={() => navigate('dataset')} onLabel={() => annotate()} />}
        {connection === 'online' && view === 'detect' && <VideoDetectPanel />}
        {connection === 'online' && view === 'whack' && <WhackPanel onStats={() => navigate('whack-stats')}
          onBalance={() => { showStatsTab('balance'); navigate('whack-stats') }} onAnnotate={annotate}
          onActions={() => navigate('whack-actions')} />}
        {connection === 'online' && view === 'whack-actions' && <WhackActionsPanel onLive={() => navigate('whack')} />}
        {connection === 'online' && view === 'whack-stats' && <WhackStatsPanel onLive={() => navigate('whack')}
          onPurge={request => { setDataRequest(request); navigate('whack-data') }} />}
        {connection === 'online' && view === 'whack-replay' && <WhackReplayPanel onLive={() => navigate('whack')} />}
        {connection === 'online' && view === 'whack-data' && <WhackDataPanel onLive={() => navigate('whack')}
          onSettings={() => { showSettingsTab('picture'); navigate('whack') }} onAnnotate={annotateFrame} onReview={review}
          request={dataRequest} onRequestTaken={takeDataRequest} />}
        {connection === 'online' && view === 'whack-feishu' && <WhackFeishuPanel onActions={() => navigate('whack-actions')} />}
      </main>
    </div>

    {locationOpen && workspace && <SaveLocationDialog workspace={workspace} onClose={() => setLocationOpen(false)}
      onChosen={next => {
        adoptWorkspace(next)
        setPlace({ videoKey: null, index: null })
        setFilter(NO_FILTER)
        setAutoModelPath(null)
        setCheckPlace(NO_CHECK_PLACE)
      }} />}
    {helpOpen && <Dialog title="标注快捷键" onClose={() => setHelpOpen(false)}>
      <div className="dialog-content"><dl className="shortcuts">{SHORTCUTS.map(({ keys, action }) => <div key={action} style={{ display: 'contents' }}>
        <dt>{keys.map(key => key === '…' ? key : <kbd key={key}>{key}</kbd>)}</dt><dd>{action}</dd>
      </div>)}</dl></div>
    </Dialog>}
  </div>
}
