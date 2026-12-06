"""Thin adb wrappers for detect-and-tap (devices, screencap, wm size, input tap)."""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from typing import Literal

from app.core import errors

logger = logging.getLogger("adb")

_ADB_TIMEOUT = 20.0
_SCREENCAP_TIMEOUT = 30.0
_DEVICES_RE = re.compile(
    r"^(?P<serial>\S+)\s+(?P<state>\S+)(?P<rest>.*)$"
)
_PROP_RE = re.compile(r"(?P<key>\w+):(?P<value>\S+)")
_SIZE_RE = re.compile(r"(?P<label>Physical|Override)\s+size:\s*(?P<w>\d+)\s*[x×]\s*(?P<h>\d+)", re.I)
_DENSITY_RE = re.compile(r"Physical density:\s*(?P<d>\d+)", re.I)
_ROT_FIELD_RE = re.compile(
    r"(?P<key>mCurrentOrientation|currentOrientation|mRotation|rotation)\s*=\s*(?P<val>[0-3])\b",
    re.I,
)


@dataclass(frozen=True, slots=True)
class AdbDevice:
    serial: str
    state: str
    transport: Literal["usb", "tcp", "none"]
    product: str | None
    model: str | None


def find_adb() -> str | None:
    """Return adb executable path if resolvable; never raise."""
    found = shutil.which("adb")
    if found:
        return found
    # Common Windows SDK location (optional; still no drive letter in error details).
    home = os.environ.get("LOCALAPPDATA") or os.environ.get("USERPROFILE")
    if home:
        candidate = os.path.join(home, "Android", "Sdk", "platform-tools", "adb.exe")
        if os.path.isfile(candidate):
            return candidate
    android_home = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    if android_home:
        candidate = os.path.join(android_home, "platform-tools", "adb.exe")
        if os.path.isfile(candidate):
            return candidate
        candidate = os.path.join(android_home, "platform-tools", "adb")
        if os.path.isfile(candidate):
            return candidate
    return None


def require_adb() -> str:
    path = find_adb()
    if not path:
        raise errors.adb_not_found("本机找不到 adb，请安装 Android platform-tools 并加入 PATH")
    return path


def _run(
    adb: str,
    args: list[str],
    *,
    timeout: float = _ADB_TIMEOUT,
    binary: bool = False,
) -> tuple[int, bytes | str]:
    cmd = [adb, *args]
    try:
        completed = subprocess.run(
            cmd,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise errors.adb_not_found("本机找不到 adb，请安装 Android platform-tools 并加入 PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise errors.internal_error("adb 命令超时") from exc
    if binary:
        return completed.returncode, completed.stdout
    out = (completed.stdout or b"").decode("utf-8", errors="replace")
    err = (completed.stderr or b"").decode("utf-8", errors="replace")
    return completed.returncode, out if out.strip() else err


def _transport_of(serial: str) -> Literal["usb", "tcp", "none"]:
    if ":" in serial and serial.rsplit(":", 1)[-1].isdigit():
        return "tcp"
    return "usb"


def list_devices(adb: str | None = None) -> list[AdbDevice]:
    exe = adb or require_adb()
    code, text = _run(exe, ["devices", "-l"])
    if code != 0:
        logger.warning("adb devices failed code=%s", code)
        return []
    devices: list[AdbDevice] = []
    for line in str(text).splitlines():
        line = line.strip()
        if not line or line.startswith("List of devices"):
            continue
        match = _DEVICES_RE.match(line)
        if not match:
            continue
        serial = match.group("serial")
        state = match.group("state").lower()
        rest = match.group("rest") or ""
        props = {m.group("key"): m.group("value") for m in _PROP_RE.finditer(rest)}
        devices.append(
            AdbDevice(
                serial=serial,
                state=state,
                transport=_transport_of(serial),
                product=props.get("product") or props.get("device"),
                model=(props.get("model") or "").replace("_", " ") or None,
            )
        )
    return devices


def require_single_ready_device(adb: str | None = None) -> AdbDevice:
    """Exactly one state=device; else DEVICE_NOT_FOUND / VALIDATION_ERROR / UNAUTHORIZED / OFFLINE."""
    exe = adb or require_adb()
    devices = list_devices(exe)
    ready = [d for d in devices if d.state == "device"]
    if len(ready) == 1:
        return ready[0]
    if len(ready) > 1:
        raise errors.validation_error("检测到多台已连接设备，请只保留一台或断开其它设备后再试")
    # No ready device: prefer specific states if any listed
    if any(d.state == "unauthorized" for d in devices):
        raise errors.device_unauthorized("设备未授权 USB 调试，请在平板上点「允许」")
    if any(d.state == "offline" for d in devices):
        raise errors.device_offline("设备 offline，请重新插拔或重连无线调试")
    raise errors.device_not_found("没有已连接的安卓设备，请用 USB 或无线调试连接后再试")


def parse_wm_size(text: str) -> tuple[int, int]:
    """Prefer Override size when present, else Physical size."""
    override: tuple[int, int] | None = None
    physical: tuple[int, int] | None = None
    for match in _SIZE_RE.finditer(text):
        size = (int(match.group("w")), int(match.group("h")))
        if match.group("label").lower().startswith("override"):
            override = size
        else:
            physical = size
    chosen = override or physical
    if chosen is None:
        raise errors.screencap_failed("无法读取设备分辨率（wm size）")
    return chosen


def wm_size(serial: str, adb: str | None = None) -> tuple[int, int]:
    exe = adb or require_adb()
    code, text = _run(exe, ["-s", serial, "shell", "wm", "size"])
    if code != 0:
        raise errors.screencap_failed("无法读取设备分辨率（wm size）")
    return parse_wm_size(str(text))


def wm_density(serial: str, adb: str | None = None) -> int | None:
    exe = adb or require_adb()
    code, text = _run(exe, ["-s", serial, "shell", "wm", "density"])
    if code != 0:
        return None
    match = _DENSITY_RE.search(str(text))
    return int(match.group("d")) if match else None


def screencap_png(serial: str, adb: str | None = None) -> bytes:
    exe = adb or require_adb()
    code, data = _run(
        exe,
        ["-s", serial, "exec-out", "screencap", "-p"],
        timeout=_SCREENCAP_TIMEOUT,
        binary=True,
    )
    assert isinstance(data, (bytes, bytearray))
    if code != 0 or not data or len(data) < 24:
        raise errors.screencap_failed("截屏失败，请确认设备已授权调试且屏幕可用")
    # Some Windows adb versions used to replace \n with \r\n in PNG; modern exec-out is binary-safe.
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        # Attempt legacy CRLF repair
        repaired = data.replace(b"\r\n", b"\n")
        if repaired[:8] == b"\x89PNG\r\n\x1a\n":
            data = repaired
        else:
            raise errors.screencap_failed("截屏数据不是有效 PNG")
    return bytes(data)


def input_tap(serial: str, tap_x: int, tap_y: int, adb: str | None = None) -> None:
    exe = adb or require_adb()
    code, text = _run(
        exe,
        ["-s", serial, "shell", "input", "tap", str(int(tap_x)), str(int(tap_y))],
    )
    if code != 0:
        logger.warning("input tap failed code=%s", code)
        raise errors.tap_inject_failed(
            "点击注入失败：请检查是否开启「USB 调试（安全设置）」或无线调试授权，并确认屏幕未锁屏"
        )
    lowered = str(text).lower()
    if "error" in lowered or "exception" in lowered or "security" in lowered:
        raise errors.tap_inject_failed(
            "点击注入失败：请检查是否开启「USB 调试（安全设置）」或无线调试授权，并确认屏幕未锁屏"
        )


def parse_display_rotation_text(text: str) -> int | None:
    """Best-effort parse R∈{0,1,2,3} from dumpsys output. Prefer default/built-in segment."""
    if not text:
        return None
    segments = re.split(r"\n(?=\s*Display(?:\s+id|=|\s+#))", text, flags=re.I)
    if len(segments) <= 1:
        segments = [text]
    preferred: list[str] = []
    others: list[str] = []
    for seg in segments:
        key = seg.lower()
        if "default" in key or "built-in" in key or "builtin" in key or "type_internal" in key:
            preferred.append(seg)
        else:
            others.append(seg)
    for seg in preferred + others:
        matches = list(_ROT_FIELD_RE.finditer(seg))
        if matches:
            return int(matches[-1].group("val"))
    matches = list(_ROT_FIELD_RE.finditer(text))
    return int(matches[-1].group("val")) if matches else None


def parse_user_rotation(text: str) -> int | None:
    raw = (text or "").strip()
    if raw in {"0", "1", "2", "3"}:
        return int(raw)
    return None


def read_display_rotation(serial: str, adb: str | None = None) -> int | None:
    """§5.2 order: dumpsys display → dumpsys window displays → settings user_rotation."""
    exe = adb or require_adb()
    code, text = _run(exe, ["-s", serial, "shell", "dumpsys", "display"], timeout=25.0)
    if code == 0:
        found = parse_display_rotation_text(str(text))
        if found is not None:
            return found
    code, text = _run(exe, ["-s", serial, "shell", "dumpsys", "window", "displays"], timeout=25.0)
    if code == 0:
        found = parse_display_rotation_text(str(text))
        if found is not None:
            return found
    code, text = _run(exe, ["-s", serial, "shell", "settings", "get", "system", "user_rotation"])
    if code == 0:
        return parse_user_rotation(str(text))
    return None
