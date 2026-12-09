"""通过 scrcpy（https://github.com/Genymobile/scrcpy）获取画面和触摸，协议为 server 3.x。

帧来自 server 的 H.264 流，在这里用 PyAV 解码；点击是其
控制套接字上的触摸事件。不经过 `adb shell screencap` 或 `adb shell input tap`。

连接方式与官方客户端在 tunnel_forward=true 时的做法相同：

    adb push scrcpy-server /data/local/tmp/scrcpy-server.jar
    adb shell CLASSPATH=/data/local/tmp/scrcpy-server.jar app_process / com.genymobile.scrcpy.Server <version> scid=<hex> …
    通过 adb server 打开 localabstract:scrcpy_<scid> 两次：先是视频，然后是控制

version 参数必须等于 server 自身的版本，该版本从 jar 中读取（见 read_server_version）。

视频套接字：一个哑字节（仅第一个套接字：即使 server 还没开始监听，adb 也会接受连接，
因此这个字节证明它确实在那里），64 字节设备名，codec id + width + height
（3 × u32），然后是数据包，每个前面有一个 12 字节的头：

    u64  第 63 位：配置包（SPS/PPS），第 62 位：关键帧，其余位：PTS（µs）
    u32  紧随其后的数据包大小

配置包与下一个数据包一起解码，与官方客户端的做法相同。

控制套接字，INJECT_TOUCH_EVENT（32 字节，大端）：

    u8 type = 2, u8 action (0 按下, 1 抬起), u64 pointer id, i32 x, i32 y, u16 width, u16 height,
    u16 pressure (0xffff = 1.0), u32 action button, u32 buttons

x 和 y 是所接收视频的像素，width × height 是它的尺寸：server 把它们映射到
真实屏幕（包括旋转和 max_size），并丢弃为其他尺寸生成的事件，因此点击
总是使用它们所瞄准的那一帧的尺寸。滑动是手指按下、移动（action 2）和抬起。

INJECT_KEYCODE（14 字节，大端），用于流程的返回键：

    u8 type = 0, u8 action (0 按下, 1 抬起), i32 keycode (4：返回), i32 repeat, i32 metastate

为什么不用 scrcpy-core 包（scrcpy.Client）？它把 server 的 12 字节数据包头留在
交给 H.264 解析器的字节里，给出的帧不带到达时间，并且把
连接步骤放在名称修饰的私有方法里，无法替换。当没有安装其他 scrcpy 时，
仍会使用它自带的 server jar（find_server_jar）。
"""

from __future__ import annotations

import collections
import importlib.util
import logging
import random
import re
import shutil
import socket
import struct
import subprocess
import threading
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from app.clients import adb as adb_client
from app.clients.controller import Controller, ControllerError, Frame, FrameSlot, TapTiming
from app.core import errors

logger = logging.getLogger("scrcpy")

DEVICE_JAR = "/data/local/tmp/scrcpy-server.jar"
MIN_MAJOR_VERSION = 3
CODEC_H264 = 0x68323634  # "h264"
CODEC_DISABLED, CODEC_ERROR = 0, 1
PACKET_FLAG_CONFIG = 1 << 63
PACKET_FLAG_KEY_FRAME = 1 << 62
PTS_MASK = PACKET_FLAG_KEY_FRAME - 1
DEVICE_NAME_LENGTH = 64
TYPE_INJECT_KEYCODE = 0
TYPE_INJECT_TOUCH_EVENT = 2
ACTION_DOWN, ACTION_UP, ACTION_MOVE = 0, 1, 2
KEY_ACTION_DOWN, KEY_ACTION_UP = 0, 1
AKEYCODE_BACK = 4
# server 的「通用手指」：触摸屏事件，而不是鼠标点击（游戏可能忽略鼠标）
POINTER_ID_GENERIC_FINGER = -2

PACKET_HEADER = struct.Struct(">QI")
CODEC_META = struct.Struct(">III")
TOUCH_EVENT = struct.Struct(">BBqiiHHHII")
KEYCODE_EVENT = struct.Struct(">BBiii")
_VERSION_IN_DEX = re.compile(rb"The server version \(([0-9][0-9A-Za-z.+\-]*)\) does not match the client")
_READ_TIMEOUT = 0.5
_SWIPE_STEP_S = 0.016  # 滑动时手指以这个频率移动


def touch_message(action: int, x: int, y: int, width: int, height: int, pressure: float) -> bytes:
    fixed = 0xFFFF if pressure >= 1.0 else max(0, int(pressure * 0x10000))
    return TOUCH_EVENT.pack(TYPE_INJECT_TOUCH_EVENT, action, POINTER_ID_GENERIC_FINGER, x, y, width, height,
                            fixed, 0, 0)


def key_message(action: int, keycode: int) -> bytes:
    return KEYCODE_EVENT.pack(TYPE_INJECT_KEYCODE, action, keycode, 0, 0)


# -- server jar ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ServerJar:
    path: Path
    version: str
    source: str  # config | scrcpy（已安装的 scrcpy） | scrcpy-core（Python 包自带的副本）


def read_server_version(path: Path) -> str | None:
    """scrcpy-server jar 所坚持的版本，取自版本不匹配时它会给出的消息。"""
    try:
        with zipfile.ZipFile(path) as jar:
            dex = jar.read("classes.dex")
    except (OSError, KeyError, zipfile.BadZipFile):
        return None
    match = _VERSION_IN_DEX.search(dex)
    return match.group(1).decode("ascii") if match else None


def _major(version: str) -> int:
    head = version.split(".", 1)[0]
    return int(head) if head.isdigit() else 0


def find_server_jar(configured: Path | None) -> ServerJar:
    """配置的 scrcpy-server；否则是 PATH 上 scrcpy 旁边的那个；否则是 scrcpy-core 自带的副本。"""
    candidates: list[tuple[Path, str]] = []
    if configured is not None:
        candidates.append((configured, "config"))
    else:
        exe = shutil.which("scrcpy")
        if exe:
            candidates.append((Path(exe).resolve().parent / "scrcpy-server", "scrcpy"))
        try:
            spec = importlib.util.find_spec("scrcpy")  # scrcpy-core 包；不导入
        except (ImportError, ValueError):
            spec = None
        if spec is not None and spec.origin:
            candidates.append((Path(spec.origin).parent / "scrcpy-server.jar", "scrcpy-core"))
    rejected: list[str] = []
    for path, source in candidates:
        if not path.is_file():
            continue
        version = read_server_version(path)
        if version and _major(version) >= MIN_MAJOR_VERSION:
            return ServerJar(path=path, version=version, source=source)
        rejected.append(version or "无法识别版本")
    if rejected:
        raise errors.scrcpy_server_not_found(
            f"找到的 scrcpy-server 版本不可用（{'、'.join(rejected)}），需要 scrcpy {MIN_MAJOR_VERSION}.x 的 scrcpy-server")
    if configured is not None:
        raise errors.scrcpy_server_not_found("config.yaml 里 WHACK_CONFIG.scrcpy_server 指向的文件不存在")
    raise errors.scrcpy_server_not_found(
        "找不到 scrcpy-server：请安装 scrcpy 3.x 并把它的目录加入 PATH，或在 config.yaml 的 WHACK_CONFIG.scrcpy_server 填写 scrcpy-server 文件的路径")


# -- 控制器 ---------------------------------------------------------------------------


class _Closed(Exception):
    """读取正在等待时 close() 被调用。"""


def _to_bgr(frame: Any) -> np.ndarray:
    return frame.to_ndarray(format="bgr24")


class ScrcpyController(Controller):
    """通过一个 scrcpy server 连接的一台设备：一个解码流的采集线程，点击走控制套接字。"""

    def __init__(self, *, serial: str, adb: str, server: ServerJar, max_size: int = 1280,
                 video_bit_rate: int = 8_000_000, max_fps: int = 60, connect_timeout: float = 10.0) -> None:
        self.serial = serial
        self._adb = adb
        self._server = server
        self._max_size = max_size
        self._bit_rate = video_bit_rate
        self._max_fps = max_fps
        self._connect_timeout = connect_timeout
        self._slot = FrameSlot()
        self._closing = threading.Event()
        self._send_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._dead: str | None = None
        self._process: subprocess.Popen[bytes] | None = None
        self._video: socket.socket | None = None
        self._control: socket.socket | None = None
        self._threads: list[threading.Thread] = []
        self._server_log: collections.deque[str] = collections.deque(maxlen=40)
        self.device_name: str | None = None
        self.codec_size: tuple[int, int] | None = None
        self.frame_size: tuple[int, int] | None = None
        self.frames = 0
        self.decode_errors = 0
        self.bytes = 0
        self.fps = 0.0
        self._fps_count = 0
        self._fps_since = time.perf_counter()

    # -- 测试会替换的部分 -------------------------------------------------------------------

    def _start_server(self, scid: int) -> subprocess.Popen[bytes] | None:
        adb_client.push(self._adb, self.serial, self._server.path, DEVICE_JAR)
        options = [
            f"scid={scid:08x}", "log_level=info", "video=true", "audio=false", "control=true",
            "tunnel_forward=true", "video_codec=h264", f"max_size={self._max_size}",
            f"video_bit_rate={self._bit_rate}", "stay_awake=true", "power_off_on_close=false",
            "clipboard_autosync=false", "cleanup=true", "send_device_meta=true", "send_frame_meta=true",
            "send_dummy_byte=true", "send_codec_meta=true",
        ]
        if self._max_fps > 0:
            options.append(f"max_fps={self._max_fps}")
        command = [f"CLASSPATH={DEVICE_JAR}", "app_process", "/", "com.genymobile.scrcpy.Server",
                   self._server.version, *options]
        logger.info("starting scrcpy-server %s (%s) on %s", self._server.version, self._server.source, self.serial)
        return adb_client.start_shell(self._adb, self.serial, command)

    def _open_socket(self, name: str, timeout: float) -> socket.socket:
        return adb_client.open_local_abstract(self.serial, name, timeout=timeout)

    # -- 连接 ---------------------------------------------------------------------------

    def open(self) -> None:
        scid = random.getrandbits(31)
        name = f"scrcpy_{scid:08x}"
        try:
            self._process = self._start_server(scid)
            if self._process is not None and self._process.stdout is not None:
                self._spawn(self._drain_server, "scrcpy-server-log")
            deadline = time.perf_counter() + self._connect_timeout
            self._video = self._connect(name, deadline, first=True)
            self._control = self._connect(name, deadline, first=False)
            self._video.settimeout(max(1.0, deadline - time.perf_counter()))
            raw_name = self._read_open(self._video, DEVICE_NAME_LENGTH)
            self.device_name = raw_name.split(b"\0", 1)[0].decode("utf-8", errors="replace").strip() or None
            codec, width, height = CODEC_META.unpack(self._read_open(self._video, CODEC_META.size))
        except errors.AppError:
            self.close()
            raise
        except (OSError, ConnectionError) as exc:
            self.close()
            raise errors.scrcpy_failed(f"连接 scrcpy-server 失败：{self._why()}") from exc
        if codec in (CODEC_DISABLED, CODEC_ERROR) or codec != CODEC_H264:
            self.close()
            raise errors.scrcpy_failed(f"设备没能开始 H.264 录屏：{self._why()}")
        self.codec_size = (width, height)
        self._video.settimeout(_READ_TIMEOUT)
        self._control.settimeout(_READ_TIMEOUT)
        self._spawn(self._video_loop, "scrcpy-video")
        self._spawn(self._control_loop, "scrcpy-control")
        logger.info("scrcpy connected to %s (%s), %dx%d", self.serial, self.device_name, width, height)

    def _spawn(self, target: Any, name: str) -> None:
        thread = threading.Thread(target=target, name=name, daemon=True)
        self._threads.append(thread)
        thread.start()

    def _server_exited(self) -> bool:
        return self._process is not None and self._process.poll() is not None

    def _why(self) -> str:
        """server 最后说的话，整理成人们可以据此处理的形式。"""
        lines = [line for line in self._server_log if line.strip()]
        text = " ".join(lines[-3:])
        if "does not match the client" in text:
            return "scrcpy-server 的版本与启动参数不一致，请换一个 scrcpy 3.x 的 scrcpy-server"
        if "Unknown server option" in text:
            return "这个 scrcpy-server 不认识本程序用的启动参数，请使用 scrcpy 3.x 的 scrcpy-server"
        if self._server_exited():
            return f"scrcpy-server 已退出（{lines[-1][:200] if lines else '没有输出'}）"
        return lines[-1][:200] if lines else "设备没有响应，请重新插拔 USB 线后再试"

    def _connect(self, name: str, deadline: float, *, first: bool) -> socket.socket:
        while True:
            if self._closing.is_set():
                raise ConnectionError("closed")
            if self._server_exited():
                time.sleep(0.2)  # 让日志线程读到 server 最后的输出
                raise errors.scrcpy_failed(f"scrcpy-server 没有启动：{self._why()}")
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                raise errors.scrcpy_failed(f"连接 scrcpy-server 超时：{self._why()}")
            try:
                sock = self._open_socket(name, timeout=min(2.0, remaining))
            except (OSError, adb_client.AdbRequestError):
                time.sleep(0.1)
                continue
            if not first:
                return sock
            try:
                sock.settimeout(min(2.0, max(0.1, deadline - time.perf_counter())))
                byte = sock.recv(1)
            except OSError:
                byte = b""
            if byte == b"\x00":
                return sock
            sock.close()  # adb 在 server 开始监听之前就接受了：再试一次
            time.sleep(0.1)

    def _read_open(self, sock: socket.socket, size: int) -> bytes:
        data = bytearray()
        while len(data) < size:
            chunk = sock.recv(size - len(data))
            if not chunk:
                raise ConnectionError("closed by the server")
            data += chunk
        return bytes(data)

    def _drain_server(self) -> None:
        process = self._process
        assert process is not None and process.stdout is not None
        for raw in iter(process.stdout.readline, b""):
            line = raw.decode("utf-8", errors="replace").rstrip()
            if line:
                self._server_log.append(line)
                logger.info("[device] %s", line)

    # -- 读取 ------------------------------------------------------------------------------

    def _read(self, sock: socket.socket, size: int) -> bytes:
        """恰好 size 个字节；定期醒来以发现 close()。"""
        buffer = bytearray(size)
        view = memoryview(buffer)
        got = 0
        while got < size:
            try:
                count = sock.recv_into(view[got:], size - got)
            except socket.timeout:
                if self._closing.is_set():
                    raise _Closed() from None
                continue
            if count == 0:
                raise ConnectionError("closed by the server")
            got += count
        return bytes(buffer)

    def _video_loop(self) -> None:
        try:
            import av
        except ImportError:
            self._fail("后端环境里没有 PyAV（pip install av），无法解码画面")
            return
        codec = av.CodecContext.create("h264", "r")
        try:  # 帧解码后立即输出，不等重排序延迟
            codec.flags = int(codec.flags) | int(av.codec.context.Flags.low_delay)
        except (AttributeError, TypeError, ValueError):
            pass
        config = b""
        assert self._video is not None
        try:
            while not self._closing.is_set():
                pts_flags, size = PACKET_HEADER.unpack(self._read(self._video, PACKET_HEADER.size))
                payload = self._read(self._video, size)
                self.bytes += PACKET_HEADER.size + size
                if pts_flags & PACKET_FLAG_CONFIG:
                    config = payload
                    continue
                if config:
                    payload, config = config + payload, b""
                packet = av.Packet(payload)
                packet.pts = pts_flags & PTS_MASK
                try:
                    decoded = codec.decode(packet)
                except av.error.FFmpegError:
                    self.decode_errors += 1
                    continue
                for frame in decoded:
                    self._publish(frame)
        except _Closed:
            pass
        except (OSError, ConnectionError):
            if not self._closing.is_set():
                self._fail("画面连接断开了：设备可能被拔出、锁屏或 scrcpy-server 已退出")
        except Exception:  # noqa: BLE001 - 线程必须报告，而不是静默死掉
            logger.exception("scrcpy video loop failed")
            self._fail("解码画面失败，请查看后端日志")

    def _publish(self, frame: Any) -> None:
        now = time.perf_counter()
        self._slot.publish(frame, _to_bgr, now)
        self.frames += 1
        self.frame_size = (int(frame.width), int(frame.height))
        self._fps_count += 1
        elapsed = now - self._fps_since
        if elapsed >= 1.0:
            self.fps = self._fps_count / elapsed
            self._fps_count, self._fps_since = 0, now

    def _control_loop(self) -> None:
        """设备消息（剪贴板之类）不会被使用，但必须读取，这样 server 永远不会阻塞。"""
        assert self._control is not None
        try:
            while not self._closing.is_set():
                try:
                    data = self._control.recv(4096)
                except socket.timeout:
                    continue
                if not data:
                    if not self._closing.is_set():
                        self._fail("控制连接断开了：设备可能被拔出或 scrcpy-server 已退出")
                    return
        except OSError:
            if not self._closing.is_set():
                self._fail("控制连接断开了：设备可能被拔出或 scrcpy-server 已退出")

    def _fail(self, reason: str) -> None:
        with self._state_lock:
            if self._dead is None:
                self._dead = reason
                logger.warning("scrcpy %s: %s", self.serial, reason)
        self._slot.close()

    # -- Controller 接口 ----------------------------------------------------------------

    @property
    def alive(self) -> bool:
        return not self._closing.is_set() and self._dead is None and self._video is not None

    @property
    def error(self) -> str | None:
        return self._dead

    def info(self) -> dict[str, Any]:
        width, height = self.frame_size or self.codec_size or (None, None)
        return {
            "serial": self.serial, "name": self.device_name, "width": width, "height": height,
            "fps": round(self.fps, 1), "frames": self.frames, "decode_errors": self.decode_errors,
            "server_version": self._server.version, "server_source": self._server.source,
        }

    def grab(self, after_seq: int = 0, timeout: float = 0.0) -> Frame | None:
        return self._slot.wait(after_seq, timeout)

    def tap(self, x: float, y: float, *, width: int, height: int, press_s: float,
            abort: threading.Event | None = None) -> TapTiming:
        control = self._control
        if not self.alive or control is None:
            raise ControllerError(self._dead or "设备未连接")
        px = min(max(int(round(x)), 0), width - 1)
        py = min(max(int(round(y)), 0), height - 1)
        down = touch_message(ACTION_DOWN, px, py, width, height, 1.0)
        up = touch_message(ACTION_UP, px, py, width, height, 0.0)
        with self._send_lock:
            try:
                control.sendall(down)
                t_down = time.perf_counter()
                if press_s > 0:
                    (abort if abort is not None else self._closing).wait(press_s)
                control.sendall(up)  # 总会抬起，即使 abort 提前截断了按下
                t_up = time.perf_counter()
            except OSError as exc:
                self._fail("点击发送失败：控制连接已断开")
                raise ControllerError("点击发送失败：控制连接已断开") from exc
        return TapTiming(t_down, t_up)

    def swipe(self, x1: float, y1: float, x2: float, y2: float, *, width: int, height: int, duration_s: float,
              abort: threading.Event | None = None) -> TapTiming:
        control = self._control
        if not self.alive or control is None:
            raise ControllerError(self._dead or "设备未连接")

        def pixel(x: float, y: float) -> tuple[int, int]:
            return min(max(int(round(x)), 0), width - 1), min(max(int(round(y)), 0), height - 1)

        stop = abort if abort is not None else self._closing
        moves = max(1, int(duration_s / _SWIPE_STEP_S))
        px, py = pixel(x1, y1)
        with self._send_lock:
            try:
                control.sendall(touch_message(ACTION_DOWN, px, py, width, height, 1.0))
                t_down = time.perf_counter()
                for index in range(1, moves + 1):
                    if stop.wait(max(0.0, t_down + duration_s * index / moves - time.perf_counter())):
                        break  # 停在当前位置
                    share = index / moves
                    px, py = pixel(x1 + (x2 - x1) * share, y1 + (y2 - y1) * share)
                    control.sendall(touch_message(ACTION_MOVE, px, py, width, height, 1.0))
                control.sendall(touch_message(ACTION_UP, px, py, width, height, 0.0))  # 总会抬起
                t_up = time.perf_counter()
            except OSError as exc:
                self._fail("滑动发送失败：控制连接已断开")
                raise ControllerError("滑动发送失败：控制连接已断开") from exc
        return TapTiming(t_down, t_up)

    def back(self) -> None:
        control = self._control
        if not self.alive or control is None:
            raise ControllerError(self._dead or "设备未连接")
        with self._send_lock:
            try:
                control.sendall(key_message(KEY_ACTION_DOWN, AKEYCODE_BACK) + key_message(KEY_ACTION_UP, AKEYCODE_BACK))
            except OSError as exc:
                self._fail("返回键发送失败：控制连接已断开")
                raise ControllerError("返回键发送失败：控制连接已断开") from exc

    def close(self) -> None:
        self._closing.set()
        for sock in (self._video, self._control):
            if sock is None:
                continue
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()
        process = self._process
        if process is not None and process.poll() is None:
            try:
                process.kill()
            except OSError:
                pass
        self._slot.close()
        for thread in self._threads:
            if thread is not threading.current_thread():
                thread.join(2.0)
        if process is not None:
            try:
                process.wait(2.0)
            except subprocess.TimeoutExpired:
                pass
            if process.stdout is not None:
                process.stdout.close()
