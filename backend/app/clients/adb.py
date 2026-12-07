"""adb for the whack-a-mole page: list devices, push a file, start a shell command, open a device socket.

Screens and taps do not go through adb shell (no screencap, no input tap): they go through scrcpy, see
app.clients.scrcpy_client. adb only carries scrcpy's server and its sockets.

Device sockets are opened through the adb server's own protocol (what `adb forward` uses inside), so no
local port is allocated and nothing is left behind when the process ends:

    connect 127.0.0.1:5037 → "host:transport:<serial>" → OKAY → "localabstract:<name>" → OKAY → raw stream

Each request is its length as 4 hex digits, then the text; the answer is OKAY, or FAIL with a message.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import socket
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from app.core import errors

logger = logging.getLogger("adb")

_ADB_TIMEOUT = 20.0
_PUSH_TIMEOUT = 60.0
_DEVICES_RE = re.compile(r"^(?P<serial>\S+)\s+(?P<state>\S+)(?P<rest>.*)$")
_PROP_RE = re.compile(r"(?P<key>\w+):(?P<value>\S+)")
NOT_FOUND_MESSAGE = "本机找不到 adb：请安装 Android platform-tools 并加入 PATH，或在 config.yaml 的 WHACK_CONFIG.adb 填写 adb.exe 的路径"
# Windows: no console window flashing up for each adb call
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass(frozen=True, slots=True)
class AdbDevice:
    serial: str
    state: str  # device | unauthorized | offline | …, lower case
    transport: Literal["usb", "tcp"]
    product: str | None
    model: str | None


class AdbRequestError(Exception):
    """The adb server answered FAIL (or not at all) to a request."""


def find_adb(preferred: Path | None = None) -> str | None:
    """The adb executable: the configured one, PATH, the Android SDK, ANDROID_HOME. Never raises."""
    if preferred is not None:
        return str(preferred) if preferred.is_file() else None
    found = shutil.which("adb")
    if found:
        return found
    candidates: list[Path] = []
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates.append(Path(local) / "Android" / "Sdk" / "platform-tools")
    for name in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        if os.environ.get(name):
            candidates.append(Path(os.environ[name]) / "platform-tools")
    for folder in candidates:
        for exe in ("adb.exe", "adb"):
            if (folder / exe).is_file():
                return str(folder / exe)
    return None


def require_adb(preferred: Path | None = None) -> str:
    path = find_adb(preferred)
    if not path:
        raise errors.adb_not_found(NOT_FOUND_MESSAGE)
    return path


def _run(adb: str, args: list[str], *, timeout: float = _ADB_TIMEOUT) -> tuple[int, str]:
    try:
        completed = subprocess.run([adb, *args], capture_output=True, timeout=timeout, check=False,
                                   creationflags=_NO_WINDOW)
    except FileNotFoundError as exc:
        raise errors.adb_not_found(NOT_FOUND_MESSAGE) from exc
    except subprocess.TimeoutExpired as exc:
        raise errors.device_offline(f"adb 没有在 {timeout:.0f} 秒内完成，请重新插拔设备后再试") from exc
    out = (completed.stdout or b"").decode("utf-8", errors="replace")
    err = (completed.stderr or b"").decode("utf-8", errors="replace")
    return completed.returncode, out if out.strip() else err


def _transport_of(serial: str) -> Literal["usb", "tcp"]:
    return "tcp" if ":" in serial and serial.rsplit(":", 1)[-1].isdigit() else "usb"


def parse_devices(text: str) -> list[AdbDevice]:
    """The devices in the output of `adb devices -l`."""
    devices: list[AdbDevice] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("List of devices", "*")):
            continue
        match = _DEVICES_RE.match(line)
        if not match:
            continue
        props = {m.group("key"): m.group("value") for m in _PROP_RE.finditer(match.group("rest") or "")}
        devices.append(AdbDevice(
            serial=match.group("serial"),
            state=match.group("state").lower(),
            transport=_transport_of(match.group("serial")),
            product=props.get("product") or props.get("device"),
            model=(props.get("model") or "").replace("_", " ") or None,
        ))
    return devices


def list_devices(adb: str) -> list[AdbDevice]:
    """Starts the adb server when it is not running (as every adb command does)."""
    code, text = _run(adb, ["devices", "-l"])
    if code != 0:
        logger.warning("adb devices failed (%s): %s", code, text.strip()[:200])
        return []
    return parse_devices(text)


def require_ready_device(adb: str, serial: str | None) -> AdbDevice:
    """The device to use: the one named, or the only one connected. Raises with a reason people can act on."""
    devices = list_devices(adb)
    if serial:
        device = next((d for d in devices if d.serial == serial), None)
        if device is None:
            raise errors.device_not_found(f"设备 {serial} 没有连接，请检查 USB 线或刷新设备列表")
        candidates = [device]
    else:
        candidates = devices
    ready = [d for d in candidates if d.state == "device"]
    if len(ready) == 1:
        return ready[0]
    if len(ready) > 1:
        raise errors.validation_error("连接了多台设备，请在页面上选择一台")
    if any(d.state == "unauthorized" for d in candidates):
        raise errors.device_unauthorized("设备还没有允许 USB 调试：请在手机上点「允许」，小米还需打开「USB 调试（安全设置）」")
    if any(d.state == "offline" for d in candidates):
        raise errors.device_offline("设备处于 offline，请重新插拔 USB 线")
    raise errors.device_not_found("没有已连接的安卓设备，请用 USB 连接手机并打开 USB 调试")


def push(adb: str, serial: str, local: Path, remote: str) -> None:
    code, text = _run(adb, ["-s", serial, "push", str(local), remote], timeout=_PUSH_TIMEOUT)
    if code != 0:
        logger.warning("adb push failed (%s): %s", code, text.strip()[:300])
        raise errors.scrcpy_failed("无法把 scrcpy-server 传到设备上，请确认设备已授权 USB 调试")


def start_shell(adb: str, serial: str, args: list[str]) -> subprocess.Popen[bytes]:
    """`adb -s serial shell args…`, running; its output (stdout and stderr together) is readable."""
    try:
        return subprocess.Popen([adb, "-s", serial, "shell", *args], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=_NO_WINDOW)
    except OSError as exc:
        raise errors.adb_not_found(NOT_FOUND_MESSAGE) from exc


def server_address() -> tuple[str, int]:
    """Where the adb server listens: 127.0.0.1 and ANDROID_ADB_SERVER_PORT, 5037 by default."""
    raw = os.environ.get("ANDROID_ADB_SERVER_PORT", "")
    port = int(raw) if raw.isdigit() and 0 < int(raw) < 65536 else 5037
    return "127.0.0.1", port


def _recv_exact(sock: socket.socket, size: int) -> bytes:
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise AdbRequestError("adb server closed the connection")
        data += chunk
    return bytes(data)


def _request(sock: socket.socket, text: str) -> None:
    payload = text.encode("utf-8")
    sock.sendall(b"%04x" % len(payload) + payload)
    status = _recv_exact(sock, 4)
    if status == b"OKAY":
        return
    if status == b"FAIL":
        length = int(_recv_exact(sock, 4), 16)
        raise AdbRequestError(_recv_exact(sock, length).decode("utf-8", errors="replace"))
    raise AdbRequestError(f"unexpected answer {status!r}")


def open_local_abstract(serial: str, name: str, *, timeout: float) -> socket.socket:
    """A socket connected to the abstract unix socket `name` on the device (the adb server must run)."""
    sock = socket.create_connection(server_address(), timeout=timeout)
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        _request(sock, f"host:transport:{serial}")
        _request(sock, f"localabstract:{name}")
    except BaseException:
        sock.close()
        raise
    return sock
