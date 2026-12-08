"""The scrcpy protocol against a fake device: socket pairs instead of adb, real H.264 from libx264."""

from __future__ import annotations

import fractions
import socket
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path

import numpy as np

from app.clients.adb import parse_devices
from app.clients.controller import ControllerError
from app.clients.scrcpy_client import (
    CODEC_H264,
    CODEC_META,
    KEYCODE_EVENT,
    PACKET_FLAG_CONFIG,
    PACKET_FLAG_KEY_FRAME,
    PACKET_HEADER,
    TOUCH_EVENT,
    ScrcpyController,
    ServerJar,
    find_server_jar,
    key_message,
    read_server_version,
    touch_message,
)
from app.core import errors

try:
    import av
except ImportError:  # pragma: no cover - PyAV is in requirements.txt
    av = None

WIDTH, HEIGHT = 320, 240
COLORS = [(40, 80, 200), (200, 60, 30), (20, 180, 90)]  # BGR


def encode(colors: list[tuple[int, int, int]]) -> tuple[bytes, list[tuple[bytes, bool]]]:
    """SPS/PPS apart (as scrcpy sends them) and one packet per frame."""
    codec = av.CodecContext.create("libx264", "w")
    codec.width, codec.height, codec.pix_fmt = WIDTH, HEIGHT, "yuv420p"
    codec.time_base = fractions.Fraction(1, 30)
    codec.options = {"tune": "zerolatency", "preset": "ultrafast"}
    codec.flags = int(codec.flags) | int(av.codec.context.Flags.global_header)
    packets = []
    for index, color in enumerate(colors):
        frame = av.VideoFrame.from_ndarray(np.full((HEIGHT, WIDTH, 3), color, np.uint8), format="bgr24")
        frame = frame.reformat(format="yuv420p")
        frame.pts = index
        packets += codec.encode(frame)
    packets += codec.encode(None)
    return bytes(codec.extradata), [(bytes(packet), packet.is_keyframe) for packet in packets]


class FakeDevice:
    """What scrcpy-server would write on the video socket, and what arrives on the control socket."""

    def __init__(self, colors: list[tuple[int, int, int]], name: str = "Pixel 8") -> None:
        self.config, self.packets = encode(colors)
        self.name = name
        self.video, video_client = socket.socketpair()
        self.control, control_client = socket.socketpair()
        self.clients = [video_client, control_client]

    def stream(self) -> None:
        self.video.sendall(b"\x00" + self.name.encode().ljust(64, b"\0") + CODEC_META.pack(CODEC_H264, WIDTH, HEIGHT))
        self.video.sendall(PACKET_HEADER.pack(PACKET_FLAG_CONFIG, len(self.config)) + self.config)
        for index, (data, key) in enumerate(self.packets):
            flags = (PACKET_FLAG_KEY_FRAME if key else 0) | index * 33_333
            self.video.sendall(PACKET_HEADER.pack(flags, len(data)) + data)

    def read_control(self, size: int, timeout: float = 3.0) -> bytes:
        self.control.settimeout(timeout)
        data = b""
        while len(data) < size:
            chunk = self.control.recv(size - len(data))
            if not chunk:
                break
            data += chunk
        return data

    def close(self) -> None:
        for sock in (self.video, self.control, *self.clients):
            sock.close()


class FakeScrcpy(ScrcpyController):
    def __init__(self, device: FakeDevice) -> None:
        super().__init__(serial="fake", adb="adb", server=ServerJar(Path("scrcpy-server"), "3.3.4", "config"),
                         connect_timeout=5.0)
        self._device = device

    def _start_server(self, scid: int):
        return None

    def _open_socket(self, name: str, timeout: float) -> socket.socket:
        return self._device.clients.pop(0)


@unittest.skipIf(av is None, "PyAV is not installed")
class ScrcpyCase(unittest.TestCase):
    def setUp(self) -> None:
        self.device = FakeDevice(COLORS)
        self.addCleanup(self.device.close)
        self.device.stream()
        self.controller = FakeScrcpy(self.device)
        self.controller.open()
        self.addCleanup(self.controller.close)

    def wait_frames(self, count: int) -> None:
        deadline = time.perf_counter() + 5
        while self.controller.frames < count and time.perf_counter() < deadline:
            time.sleep(0.01)
        self.assertGreaterEqual(self.controller.frames, count)

    def test_frames_are_decoded_newest_first(self) -> None:
        self.wait_frames(len(COLORS))
        frame = self.controller.grab(0, timeout=1.0)
        self.assertEqual((frame.width, frame.height), (WIDTH, HEIGHT))
        self.assertEqual(frame.image.shape, (HEIGHT, WIDTH, 3))
        self.assertTrue(np.allclose(frame.image.reshape(-1, 3).mean(axis=0), COLORS[-1], atol=12))
        self.assertEqual(frame.seq, len(COLORS))  # older ones were never converted, only counted
        self.assertIsNone(self.controller.grab(frame.seq, timeout=0.05))

    def test_device_and_stream_info(self) -> None:
        self.wait_frames(1)
        info = self.controller.info()
        self.assertEqual((info["name"], info["width"], info["height"]), ("Pixel 8", WIDTH, HEIGHT))
        self.assertEqual(info["decode_errors"], 0)
        self.assertTrue(self.controller.alive)

    def test_tap_is_a_finger_down_then_up(self) -> None:
        timing = self.controller.tap(100.4, 50.6, width=WIDTH, height=HEIGHT, press_s=0.02)
        self.assertGreaterEqual(timing.t_up - timing.t_down, 0.015)
        down, up = (TOUCH_EVENT.unpack(part) for part in (self.device.read_control(32), self.device.read_control(32)))
        self.assertEqual(down, (2, 0, -2, 100, 51, WIDTH, HEIGHT, 0xFFFF, 0, 0))
        self.assertEqual(up, (2, 1, -2, 100, 51, WIDTH, HEIGHT, 0, 0, 0))

    def test_taps_stay_on_the_screen(self) -> None:
        self.controller.tap(-20, 999, width=WIDTH, height=HEIGHT, press_s=0)
        down = TOUCH_EVENT.unpack(self.device.read_control(32))
        self.assertEqual(down[3:5], (0, HEIGHT - 1))

    def test_abort_lifts_the_finger_at_once(self) -> None:
        abort = threading.Event()
        threading.Timer(0.05, abort.set).start()
        started = time.perf_counter()
        self.controller.tap(10, 10, width=WIDTH, height=HEIGHT, press_s=5.0, abort=abort)
        self.assertLess(time.perf_counter() - started, 1.0)
        self.device.read_control(32)
        self.assertEqual(TOUCH_EVENT.unpack(self.device.read_control(32))[1], 1)

    def test_a_swipe_is_a_finger_down_moving_then_up(self) -> None:
        timing = self.controller.swipe(10, 200, 300, 20, width=WIDTH, height=HEIGHT, duration_s=0.06)
        self.assertGreaterEqual(timing.t_up - timing.t_down, 0.05)
        events = [TOUCH_EVENT.unpack(self.device.read_control(32))]
        while events[-1][1] != 1:
            events.append(TOUCH_EVENT.unpack(self.device.read_control(32)))
        down, *moves, up = events
        self.assertEqual(down, (2, 0, -2, 10, 200, WIDTH, HEIGHT, 0xFFFF, 0, 0))
        self.assertGreaterEqual(len(moves), 2)
        self.assertTrue(all(move[1] == 2 and move[7] == 0xFFFF for move in moves))  # moves, pressed
        self.assertEqual(sorted(move[3] for move in moves), [move[3] for move in moves])  # on the way
        self.assertEqual((moves[-1][3:5], up[3:5], up[7]), ((300, 20), (300, 20), 0))

    def test_a_swipe_stopped_lifts_the_finger_where_it_is(self) -> None:
        abort = threading.Event()
        threading.Timer(0.05, abort.set).start()
        started = time.perf_counter()
        self.controller.swipe(0, 0, WIDTH, HEIGHT, width=WIDTH, height=HEIGHT, duration_s=5.0, abort=abort)
        self.assertLess(time.perf_counter() - started, 1.0)
        events = [TOUCH_EVENT.unpack(self.device.read_control(32))]
        while events[-1][1] != 1:
            events.append(TOUCH_EVENT.unpack(self.device.read_control(32)))
        self.assertLess(events[-1][3], WIDTH // 2)

    def test_the_back_key(self) -> None:
        self.controller.back()
        down, up = (KEYCODE_EVENT.unpack(self.device.read_control(14)) for _ in range(2))
        self.assertEqual((down, up), ((0, 0, 4, 0, 0), (0, 1, 4, 0, 0)))

    def test_a_closed_stream_is_noticed(self) -> None:
        self.wait_frames(len(COLORS))
        self.device.video.close()
        deadline = time.perf_counter() + 3
        while self.controller.alive and time.perf_counter() < deadline:
            time.sleep(0.02)
        self.assertFalse(self.controller.alive)
        self.assertIn("画面连接断开", self.controller.error)
        self.assertIsNone(self.controller.grab(10**6, timeout=0.1))
        with self.assertRaises(ControllerError):
            self.controller.tap(1, 1, width=WIDTH, height=HEIGHT, press_s=0)
        with self.assertRaises(ControllerError):
            self.controller.swipe(1, 1, 2, 2, width=WIDTH, height=HEIGHT, duration_s=0)
        with self.assertRaises(ControllerError):
            self.controller.back()

    def test_close(self) -> None:
        self.controller.close()
        self.assertFalse(self.controller.alive)
        self.assertIsNone(self.controller.error)
        with self.assertRaises(ControllerError):
            self.controller.tap(1, 1, width=WIDTH, height=HEIGHT, press_s=0)


class ServerJarCase(unittest.TestCase):
    def jar(self, version: str) -> Path:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "scrcpy-server"
        with zipfile.ZipFile(path, "w") as jar:
            jar.writestr("classes.dex", b"\x00dex\x00 The server version (" + version.encode()
                         + b") does not match the client (%s)\x00")
        return path

    def test_version_from_the_jar(self) -> None:
        path = self.jar("3.3.4")
        self.assertEqual(read_server_version(path), "3.3.4")
        found = find_server_jar(path)
        self.assertEqual((found.version, found.source), ("3.3.4", "config"))

    def test_old_servers_are_refused(self) -> None:
        with self.assertRaises(errors.AppError) as caught:
            find_server_jar(self.jar("2.7"))
        self.assertEqual(caught.exception.code, "SCRCPY_SERVER_NOT_FOUND")
        self.assertIn("2.7", caught.exception.detail)

    def test_a_missing_file(self) -> None:
        with self.assertRaises(errors.AppError) as caught:
            find_server_jar(Path(tempfile.gettempdir()) / "no such scrcpy-server")
        self.assertEqual(caught.exception.code, "SCRCPY_SERVER_NOT_FOUND")

    def test_not_a_jar(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "scrcpy-server"
        path.write_bytes(b"not a zip")
        self.assertIsNone(read_server_version(path))


class WireCase(unittest.TestCase):
    def test_touch_message(self) -> None:
        message = touch_message(0, 12, 34, 1280, 592, 1.0)
        self.assertEqual(len(message), 32)
        self.assertEqual(message[:2], b"\x02\x00")
        self.assertEqual(message[2:10], b"\xff" * 7 + b"\xfe")  # pointer id -2: a finger, not a mouse

    def test_key_message(self) -> None:
        self.assertEqual(key_message(1, 4), b"\x00\x01" + b"\x00\x00\x00\x04" + b"\x00" * 8)

    def test_devices(self) -> None:
        devices = parse_devices(
            "List of devices attached\n"
            "R58M123ABC  device usb:1-1 product:beyond1 model:SM_G973F device:beyond1 transport_id:1\n"
            "192.168.1.20:5555 unauthorized transport_id:2\n"
            "* daemon started successfully\n\n"
        )
        self.assertEqual([(d.serial, d.state, d.transport, d.model) for d in devices], [
            ("R58M123ABC", "device", "usb", "SM G973F"),
            ("192.168.1.20:5555", "unauthorized", "tcp", None),
        ])


if __name__ == "__main__":
    unittest.main()
