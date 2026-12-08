"""Screen and touch through scrcpy (https://github.com/Genymobile/scrcpy), protocol of server 3.x.

Frames come from the server's H.264 stream and are decoded here with PyAV; taps are touch events on its
control socket. Nothing goes through `adb shell screencap` or `adb shell input tap`.

The connection, made the way the official client makes it with tunnel_forward=true:

    adb push scrcpy-server /data/local/tmp/scrcpy-server.jar
    adb shell CLASSPATH=/data/local/tmp/scrcpy-server.jar app_process / com.genymobile.scrcpy.Server <version> scid=<hex> …
    open localabstract:scrcpy_<scid> twice through the adb server: video first, then control

The version argument must equal the server's own version, which is read from the jar (see read_server_version).

Video socket: one dummy byte (first socket only: adb accepts a connection even before the server
listens, so the byte proves it is really there), 64 bytes device name, codec id + width + height
(3 × u32), then packets, each after a 12-byte header:

    u64  bit 63: config packet (SPS/PPS), bit 62: key frame, the other bits: PTS in µs
    u32  size of the packet that follows

A config packet is decoded together with the next packet, as the official client does.

Control socket, INJECT_TOUCH_EVENT (32 bytes, big-endian):

    u8 type = 2, u8 action (0 down, 1 up), u64 pointer id, i32 x, i32 y, u16 width, u16 height,
    u16 pressure (0xffff = 1.0), u32 action button, u32 buttons

x and y are pixels of the video as received and width × height its size: the server maps them onto
the real screen (rotation and max_size included) and drops events made for another size, so taps
always use the size of the frame they were aimed at. A swipe is a finger down, moves (action 2) and up.

INJECT_KEYCODE (14 bytes, big-endian), for the back key of flows:

    u8 type = 0, u8 action (0 down, 1 up), i32 keycode (4: back), i32 repeat, i32 metastate

Why not the scrcpy-core package (scrcpy.Client)? It leaves the server's 12-byte packet headers inside
the bytes it hands to the H.264 parser, gives frames without their arrival time, and keeps its
connection steps in name-mangled private methods that cannot be replaced. Its bundled server jar is
still used when no other scrcpy is installed (find_server_jar).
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
# The server's "generic finger": a touchscreen event, not a mouse click (games may ignore mice)
POINTER_ID_GENERIC_FINGER = -2

PACKET_HEADER = struct.Struct(">QI")
CODEC_META = struct.Struct(">III")
TOUCH_EVENT = struct.Struct(">BBqiiHHHII")
KEYCODE_EVENT = struct.Struct(">BBiii")
_VERSION_IN_DEX = re.compile(rb"The server version \(([0-9][0-9A-Za-z.+\-]*)\) does not match the client")
_READ_TIMEOUT = 0.5
_SWIPE_STEP_S = 0.016  # a swipe moves the finger this often


def touch_message(action: int, x: int, y: int, width: int, height: int, pressure: float) -> bytes:
    fixed = 0xFFFF if pressure >= 1.0 else max(0, int(pressure * 0x10000))
    return TOUCH_EVENT.pack(TYPE_INJECT_TOUCH_EVENT, action, POINTER_ID_GENERIC_FINGER, x, y, width, height,
                            fixed, 0, 0)


def key_message(action: int, keycode: int) -> bytes:
    return KEYCODE_EVENT.pack(TYPE_INJECT_KEYCODE, action, keycode, 0, 0)


# -- the server jar ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ServerJar:
    path: Path
    version: str
    source: str  # config | scrcpy (an installed scrcpy) | scrcpy-core (the Python package's copy)


def read_server_version(path: Path) -> str | None:
    """The version a scrcpy-server jar insists on, from the message it would give on a mismatch."""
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
    """The configured scrcpy-server; else the one next to scrcpy on PATH; else scrcpy-core's copy."""
    candidates: list[tuple[Path, str]] = []
    if configured is not None:
        candidates.append((configured, "config"))
    else:
        exe = shutil.which("scrcpy")
        if exe:
            candidates.append((Path(exe).resolve().parent / "scrcpy-server", "scrcpy"))
        try:
            spec = importlib.util.find_spec("scrcpy")  # the scrcpy-core package; not imported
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


# -- the controller ---------------------------------------------------------------------------


class _Closed(Exception):
    """close() was called while a read was waiting."""


def _to_bgr(frame: Any) -> np.ndarray:
    return frame.to_ndarray(format="bgr24")


class ScrcpyController(Controller):
    """One device through one scrcpy server: a capture thread decoding the stream, taps on the control socket."""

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

    # -- what tests replace -------------------------------------------------------------------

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

    # -- connecting ---------------------------------------------------------------------------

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
        """What the server said last, put the way people can act on."""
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
                time.sleep(0.2)  # let the log thread read the server's last words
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
            sock.close()  # adb accepted before the server listened: try again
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

    # -- reading ------------------------------------------------------------------------------

    def _read(self, sock: socket.socket, size: int) -> bytes:
        """Exactly size bytes; wakes up regularly to notice close()."""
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
        try:  # frames out as soon as they are decoded, not after a reorder delay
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
        except Exception:  # noqa: BLE001 - the thread must report, not die silently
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
        """Device messages (clipboard and the like) are not used, but must be read so the server never blocks."""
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

    # -- the Controller interface ----------------------------------------------------------------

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
                control.sendall(up)  # always lifted, even when abort cut the press short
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
                        break  # stopped where it is
                    share = index / moves
                    px, py = pixel(x1 + (x2 - x1) * share, y1 + (y2 - y1) * share)
                    control.sendall(touch_message(ACTION_MOVE, px, py, width, height, 1.0))
                control.sendall(touch_message(ACTION_UP, px, py, width, height, 0.0))  # always lifted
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
