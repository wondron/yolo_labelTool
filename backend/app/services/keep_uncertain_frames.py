"""不确定的画面：打地鼠记成不确定（uncertain）的动物，把它们的画面放进保存位置，可以像导入的视频一样标注。
有的不确定是模型认错了类型、漏认了几帧造成的：这些画面标好之后拿去再训练。

    images/<key>/<key>_012345.jpg    开始点击后 1234.5 s 的那一帧（每秒 FPS 帧，和低置信度截图的编号一样）
    videos/<key>.json                随这个场次的第一张写入，之后每次放进来都更新（时长和大小）

每个场次一个视频，名字和 key 由场次决定（「来财不确定 第31次 2026-12-11 22:30:46」），所以从记录里放进来
的和点击时放进来的进同一个视频。帧号由画面的时间决定：落在同一个 0.1 秒里的算同一张（几只动物常在同一帧
里被确认），只放一张；已经有的、在页面上删掉的那一张都不再放，所以从记录里放可以重复做。开始点击之前的画面
没有帧号，不放（这样的都是开始时已经在场的）。

只放原因选了的（设置里的 uncertain_reasons，默认是可能和模型漏认、认错有关的那几种）。两条路进来：
    - 点击时（keep）：设置里开着（uncertain_frames）时，这样一只动物的原始画面（不带框）：第一帧没看到它时
      （模型漏认或认成别的那一帧，最值得标；跟踪器有这一帧时才有）、确认出现时各一张，带特效的再加特效那一张。
      由 whack.db 的写入线程交来（WhackStore.uncertain_sink），放不放由引擎按设置定。一个场次最多放
      uncertain_max_frames 张：在这个进程里数，页面上删掉的不退回名额，从记录里放的不算在内。第一帧没看到它
      的那一帧不存在关键帧里，只从这里放进来。
    - 从记录里（import_records）：已经在 whack.db 里、记成不确定的动物，它「确认出现时」的关键帧。另外两张
      关键帧上画着框和点击的位置，拿去训练会让模型学到这些线，不放。不看开关和上限。

放进来的帧不带标注（未标注）：可以用自动标注让模型先标一遍，再确认或改正。
"""

from __future__ import annotations

import hashlib
import io
import logging
import shutil
import threading
from collections.abc import Collection, Iterable, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone

from PIL import Image

from app.clients.video_reader import encode_jpeg
from app.core import errors
from app.core.config.settings import VideoSettings
from app.repositories.videos import SOURCE_UNCERTAIN, VideoRecord, VideosRepository, make_key
from app.repositories.workspace import Workspace
from app.services.keep_hard_frames import FPS
from app.services.whack.store import SessionClock, UncertainKeyframe, UncertainShots

logger = logging.getLogger("import")

_FREE_SPACE_MARGIN = 64 * 2**20
_COUNTED_SESSIONS = 8  # 点击时放了几张，记最近这么多个场次的（上一场迟到的结果还会交来）


@dataclass(slots=True)
class KeepResult:
    """放了多少张，没放的各是为什么。"""

    videos: int = 0  # 放进了画面的视频（场次）
    added: int = 0
    existing: int = 0  # 这一张已经有了（同一帧，或同一个 0.1 秒里的另一帧），或在页面上删掉了
    before_start: int = 0  # 开始点击之前的画面
    missing: int = 0  # 关键帧文件不在了，或读不出来
    other_size: int = 0  # 画面尺寸和这个场次的视频不一样
    other_reason: int = 0  # 从记录里放时：记成不确定的原因没有选
    over_limit: int = 0  # 点击时：这个场次已经放满了上限

    def to_json(self) -> dict[str, int]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class _Picture:
    t: float
    jpeg: bytes
    width: int
    height: int


def frame_index(t: float, t_start: float) -> int | None:
    """场次时钟上 t 时刻的画面的帧号：开始点击后的第几个 0.1 秒；开始之前为 None。"""
    index = round((t - t_start) * FPS)
    return index if index >= 0 else None


def video_name(session: SessionClock) -> str:
    try:
        started = datetime.fromisoformat(session.started_at)
    except ValueError:
        return f"来财不确定 第{session.session_id}次"
    return f"来财不确定 第{session.session_id}次 {started:%Y-%m-%d %H:%M:%S}"


def started_utc(session: SessionClock) -> str:
    """场次开始的时间（UTC）：用作视频的 imported_at，这样列表按场次先后排（一次放进几十个场次时也一样）；
    读不出来时用现在。"""
    try:
        started = datetime.fromisoformat(session.started_at)
    except ValueError:
        started = datetime.now(timezone.utc)
    if started.tzinfo is None:
        started = started.astimezone()  # 没写时区：本机时间
    return started.astimezone(timezone.utc).isoformat(timespec="seconds")


def video_sha256(session: SessionClock) -> str:
    """由场次决定：同一个场次总是同一个视频。"""
    return hashlib.sha256(f"{SOURCE_UNCERTAIN}\n{session.session_id}\n{session.started_at}".encode()).hexdigest()


def _jpeg_size(jpeg: bytes) -> tuple[int, int] | None:
    """宽、高，只读文件头；读不出来为 None。"""
    try:
        with Image.open(io.BytesIO(jpeg)) as image:
            return image.size
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


class KeepUncertainFramesUseCase:
    def __init__(self, videos: VideosRepository, settings: VideoSettings) -> None:
        self._videos = videos
        self._settings = settings
        # 点击时（whack.db 的写入线程）和从记录里放（页面的请求）可能同时往同一个视频里放
        self._lock = threading.Lock()
        # 场次 id -> 点击时已经放了几张，只留最近几个场次的；只有交画面来的那个线程用
        self._kept: dict[int, int] = {}

    def keep(self, workspace: Workspace, item: UncertainShots, *, limit: int | None = None) -> KeepResult:
        """点击时：一只记成不确定的动物的原始画面。limit：这个场次点击时最多放几张（None：不限），放满以后的
        不放。"""
        result = KeepResult()
        session_id = item.session.session_id
        kept = self._kept.get(session_id, 0)
        room = None if limit is None else max(0, limit - kept)
        if room == 0:
            result.over_limit = len(item.shots)
            return result
        pictures = []
        for t, image in item.shots:
            height, width = image.shape[:2]
            pictures.append(_Picture(t, encode_jpeg(image, self._settings.jpeg_quality), width, height))
        try:
            self._put(workspace, item.session, pictures, result, room=room)
        finally:
            if result.added:
                self._kept[session_id] = kept + result.added
                for old in sorted(self._kept)[:-_COUNTED_SESSIONS]:
                    del self._kept[old]
                if limit is not None and kept + result.added >= limit:
                    logger.info("第 %d 场的不确定的画面已放满上限 %d 张，后面的不再放", session_id, limit)
        return result

    def import_records(self, workspace: Workspace, keyframes: Iterable[UncertainKeyframe], *,
                       reasons: Collection[str] | None = None) -> KeepResult:
        """从记录里：每只记成不确定的动物「确认出现时」的关键帧。可以重复做：放过的不会再放一次。
        reasons：只放记成不确定的原因在这里面的（None：都放）。"""
        result = KeepResult()
        by_session: dict[int, tuple[SessionClock, list[UncertainKeyframe]]] = {}
        for keyframe in keyframes:
            if reasons is not None and keyframe.reason not in reasons:
                result.other_reason += 1
                continue
            by_session.setdefault(keyframe.session.session_id, (keyframe.session, []))[1].append(keyframe)
        for session, items in by_session.values():
            pictures = []
            for keyframe in sorted(items, key=lambda entry: entry.t):
                if frame_index(keyframe.t, session.t_start) is None:
                    result.before_start += 1
                    continue
                try:
                    jpeg = keyframe.path.read_bytes()
                except OSError:  # 中途被移到了回收站，或文件坏了
                    result.missing += 1
                    continue
                size = _jpeg_size(jpeg)
                if size is None:
                    result.missing += 1
                    continue
                pictures.append(_Picture(keyframe.t, jpeg, *size))
            self._put(workspace, session, pictures, result)
        logger.info("从记录里放不确定的画面：放进 %d 个视频共 %d 张；没放的有：已有或删掉过的 %d 张，开始点击之前的 %d 张，"
                    "关键帧读不出的 %d 张，尺寸不一样的 %d 张，原因没选的 %d 只", result.videos, result.added,
                    result.existing, result.before_start, result.missing, result.other_size, result.other_reason)
        return result

    def _put(self, workspace: Workspace, session: SessionClock, pictures: Sequence[_Picture],
             result: KeepResult, *, room: int | None = None) -> None:
        """把一个场次的这些画面放进它的视频；视频还没有时随第一张建立。room：最多再放几张（None：不限）。"""
        placed = []
        for picture in pictures:
            index = frame_index(picture.t, session.t_start)
            if index is None:
                result.before_start += 1
            else:
                placed.append((index, picture))
        if not placed:
            return
        added, last = 0, -1
        record: VideoRecord | None = None
        fresh: VideoRecord | None = None  # 这一次新建的视频
        try:
            with self._lock:
                try:
                    for index, picture in placed:
                        with workspace.lock:  # 页面在同一把锁下删除视频和帧、保存标注
                            if record is None:
                                record = self._existing(workspace, session)
                                if record is None:
                                    record = fresh = self._create(workspace, session, picture)
                            elif not (workspace.videos_dir / f"{record.key}.json").is_file():
                                break  # 放的时候在页面上被删掉了：不要了
                            if (picture.width, picture.height) != (record.width, record.height):
                                result.other_size += 1
                                continue
                            if index in record.deleted_frames or self._videos.has_frame(workspace, record.key, index):
                                result.existing += 1
                                continue
                            if room is not None and added >= room:
                                result.over_limit += 1
                                continue
                            free = shutil.disk_usage(workspace.root).free
                            if free < len(picture.jpeg) + _FREE_SPACE_MARGIN:
                                raise errors.insufficient_storage(
                                    f"保存目录所在磁盘只剩 {free / 2**20:.0f} MB，不确定的画面没有放完")
                            self._videos.add_frame(workspace, record.key, index, picture.jpeg)
                            added, last = added + 1, max(last, index)
                finally:  # 中途出错停下时也做：已经放进去的照样算进视频的大小
                    result.added += added
                    if added and record is not None:
                        result.videos += 1
                        self._settle(workspace, record.key, last)
                    elif fresh is not None:  # 一张也没放成：不留一个空视频
                        with workspace.lock:
                            try:
                                self._videos.delete(workspace, fresh)
                            except OSError:
                                logger.warning("空视频 %s 删不掉", fresh.key)
        except OSError as exc:
            raise errors.storage_error(exc) from exc

    def _settle(self, workspace: Workspace, key: str, last: int) -> None:
        """放进了几张之后：视频的大小按它现有的帧重新算，时长到放进去的最后一帧。从文件重新读记录：页面可能
        刚删掉了其中几张（deleted_frames），或把整个视频删了。"""
        with workspace.lock:
            if not (workspace.videos_dir / f"{key}.json").is_file():
                return
            current = self._videos.get(workspace, key)
            self._videos.save(workspace, replace(
                current, size_bytes=self._videos.frames_bytes(workspace, key),
                duration_seconds=max(current.duration_seconds, (last + 1) / FPS)))

    def _existing(self, workspace: Workspace, session: SessionClock) -> VideoRecord | None:
        sha256 = video_sha256(session)
        return next((record for record in self._videos.list(workspace)
                     if record.source == SOURCE_UNCERTAIN and record.sha256 == sha256), None)

    def _create(self, workspace: Workspace, session: SessionClock, first: _Picture) -> VideoRecord:
        """这个场次的视频，画面尺寸取第一张的。"""
        name = video_name(session)
        sha256 = video_sha256(session)
        record = VideoRecord(
            key=make_key(name, sha256),
            name=name,
            sha256=sha256,
            size_bytes=0,
            width=first.width,
            height=first.height,
            fps=float(FPS),
            duration_seconds=0.0,
            interval_seconds=round(1 / FPS, 3),
            imported_at=started_utc(session),
            complete=True,
            source=SOURCE_UNCERTAIN,
        )
        self._videos.save(workspace, record)
        logger.info("第 %d 场的不确定的画面存到视频 %s", session.session_id, record.key)
        return record
