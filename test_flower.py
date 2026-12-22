# [INPUT]: 合成的 TRAE 生命周期事件、本机回环端口与小花蓝牙替身。
# [OUTPUT]: 验证中文广播、旧设备发现、多灯防误连、并行工程、提问、滞后通知、回执、超时和隐私边界。
# [POS]: 独立于用户配置和真实设备的联动回归测试。
# [PROTOCOL]: 变更时更新此头部，然后检查 CLAUDE.md
import asyncio
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bridge import Receiver, drive
from events import Display, extract
from lamp import COMMAND, FRAME_A, FRAME_B, Lamp, STATE


class EventsTest(unittest.TestCase):
    def setUp(self):
        self.display = Display()

    def event(self, when, event, sid="session", tool="", **fields):
        data = dict(hook_event_name=event, session_id=sid, tool_use_id=tool, **fields)
        self.display.update(extract(data), when)
        return self.display.mode(when)

    def test_round(self):
        self.assertEqual(self.event(0, "UserPromptSubmit"), "working")
        self.assertEqual(self.event(1, "PreToolUse", tool="x", tool_name="AskUserQuestion"), "approval")
        self.assertEqual(self.event(2, "Notification", tool="x", notification_type="ask_user_question"), "approval")
        self.assertEqual(self.event(3, "PostToolUse", tool="x"), "working")
        self.assertEqual(self.event(4, "Stop"), "working")
        self.assertEqual(self.display.mode(5), "success")
        self.assertEqual(self.event(7, "Notification", notification_type="idle_prompt"), "success")
        self.assertEqual(self.display.mode(8.5), "idle")

    def test_parallel(self):
        self.event(0, "UserPromptSubmit", "a")
        self.event(1, "UserPromptSubmit", "b")
        self.assertEqual(self.event(2, "Notification", "b", "y", notification_type="permission_prompt"), "paused")
        self.assertEqual(self.event(3, "Notification", "a", "z", notification_type="ask_user_question"), "approval")
        self.assertEqual(self.event(4, "PostToolUse", "a", "other"), "approval")
        self.assertEqual(self.event(5, "PostToolUse", "a", "z"), "paused")
        self.assertEqual(self.event(6, "Stop", "a"), "paused")
        self.assertEqual(self.event(7, "PostToolUse", "b", "y"), "working")
        self.assertEqual(self.event(8, "Notification", "b", notification_type="idle_prompt"), "success")
        self.event(9, "Stop", "b")
        self.assertEqual(self.display.mode(12), "idle")

    def test_late_notification(self):
        self.event(0, "UserPromptSubmit")
        self.event(1, "PostToolUse", tool="returned")
        self.assertEqual(self.event(2, "Notification", tool="returned", notification_type="document_review"), "working")
        self.event(3, "Stop")
        self.assertEqual(self.event(3.2, "UserPromptSubmit"), "working")
        self.assertEqual(self.event(3.3, "Notification", notification_type="idle_prompt"), "working")
        self.assertEqual(self.display.mode(8), "working")
        self.assertEqual(self.event(10, "Stop"), "working")
        self.assertEqual(self.display.mode(11), "success")

    def test_lost_stop(self):
        self.assertEqual(self.event(0, "Notification", notification_type="browser_interaction"), "paused")
        self.assertEqual(self.display.mode(1801), "idle")
        self.assertEqual(self.event(2000, "Notification", notification_type="idle_prompt"), "success")
        self.assertEqual(self.display.mode(2004), "idle")

    def test_failure_is_explicit(self):
        self.assertEqual(self.event(0, "PostToolUse", tool_response={"output": "error"}), "working")
        self.assertEqual(self.event(1, "PostToolUse", tool_response={"is_error": True}), "error")
        self.assertEqual(self.event(1.5, "Stop"), "error")
        self.assertEqual(self.display.mode(4), "idle")

    def test_privacy(self):
        self.assertIsNone(extract({"hook_event_name": "NotSupported"}))
        self.assertIsNone(extract({"hook_event_name": "Notification", "notification_type": "raw"}))
        self.assertIsNone(extract([]))
        event = extract(dict(hook_event_name="PreToolUse", tool_name="RunCommand",
                             session_id="secret", tool_use_id="secret", tool_input="secret", cwd="secret"))
        self.assertNotIn("secret", json.dumps(event))
        self.assertEqual(event[0], "pre")


class HookTest(unittest.TestCase):
    def test_real_hook_subprocess(self):
        with tempfile.TemporaryDirectory() as temp, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            path = Path(temp)
            for src in ("hook.py", "events.py"):
                shutil.copy(Path(__file__).with_name(src), path)
            sock.bind(("127.0.0.1", 0))
            sock.settimeout(3)
            args = [sys.executable, "-I", "-S", str(path / "hook.py")]
            event = b'{"hook_event_name":"UserPromptSubmit","prompt":"confidential"}'
            for data in (event, b"", b"bad", b"[]"):
                result = subprocess.run(args, input=data, capture_output=True, check=True)
                self.assertEqual(result.stdout + result.stderr, b"")
            (path / "endpoint.json").write_text(json.dumps({"key": "test", "port": sock.getsockname()[1]}))
            result = subprocess.run(args, input=event, check=True, capture_output=True)
            self.assertEqual(result.stdout + result.stderr, b"")
            self.assertEqual(json.loads(sock.recv(512)), ["test", ["start", "", ""]])

    def test_wrong_key(self):
        rx = Receiver(Display())
        rx.datagram_received(b'["invalid",["start","a","b"]]', ("127.0.0.1", 1))
        self.assertEqual(rx.state["events"], 0)


class FakeBLE:
    def __init__(self):
        self.chunks = []
        self.current = "idle"

    async def write_gatt_char(self, uuid, data, response):
        assert uuid == COMMAND and response and len(data) <= 20
        self.chunks.append(data)
        if data.endswith(b"\n"):
            cmd = json.loads(b"".join(self.chunks))
            self.current = cmd.get("simulation", cmd.get("action"))

    async def read_gatt_char(self, uuid, **options):
        if uuid in (FRAME_A, FRAME_B):
            return bytes([1 if uuid == FRAME_A else 2]) * 360
        if uuid == COMMAND:
            return b'{"accepted": true,"id":2}'
        assert uuid == STATE
        return json.dumps({"simulation": self.current, "applied_id": 2})


class LampTest(unittest.IsolatedAsyncioTestCase):
    async def test_discover_flower_names(self):
        # 广播名可随产品更新。板端协议标识保持不变。
        client = AsyncMock()
        scan = AsyncMock()
        bleak = SimpleNamespace(BleakScanner=scan, BleakClient=lambda *a, **k: client)
        info = dict(device="TRAE-S3-240", protocol=1, led_count=240, simulation="idle")
        client.read_gatt_char.return_value = json.dumps(info).encode()
        with tempfile.TemporaryDirectory() as folder, patch.dict(sys.modules, bleak=bleak):
            lamp = Lamp(Path(folder))
            def device(name, address="A"):
                return (SimpleNamespace(name=None, address=address), SimpleNamespace(local_name=name))
            for name in ("Trae 小花", "TRAE-S3-240", "codex-s3-240", "iterxai-s3-240"):
                with self.subTest(name=name):
                    scan.discover.return_value = {"A": device(name)}
                    self.assertEqual(await lamp.open(), info)
                    self.assertEqual(lamp.binding.read_text(), "A")
                    await lamp.close()
                    lamp.binding.unlink()
            scan.discover.return_value = {"A": device("Trae 小花"), "B": device("TRAE-S3-240", "B")}
            with self.assertRaisesRegex(RuntimeError, "多块"):
                await lamp.open()
            self.assertFalse(lamp.binding.exists())
            scan.discover.return_value = {"A": device("Trae 小花")}
            client.read_gatt_char.return_value = json.dumps(dict(info, led_count=16)).encode()
            with self.assertRaises(ValueError):
                await lamp.open()
            self.assertFalse(lamp.binding.exists())
            await lamp.close()

    async def test_describe_connection_failure(self):
        rx = Receiver(Display())
        rx.display.update(["start", "a", ""], asyncio.get_running_loop().time())
        lamp = Lamp(Path("."))
        with patch.object(lamp, "open", side_effect=ConnectionError("未发现小花")):
            asyncio.get_running_loop().call_later(.1, rx.shutdown.set)
            await drive(rx, lamp)
        self.assertIn("未发现小花", rx.state["reason"])

    async def test_short_task_while_scanning(self):
        rx = Receiver(Display())
        now = asyncio.get_running_loop().time()
        rx.display.update(["stop", "a", ""], now - 2)
        class FakeLamp:
            bound = False
            connected = False
            mode = "idle"
            name = "test"

            async def open(self):
                rx.display.success_at -= 3
                self.connected = True
                rx.shutdown.set()
                return dict(brightness=48, rotation=90)

            async def show(self, mode):
                self.mode = mode

        lamp = FakeLamp()
        await drive(rx, lamp)
        self.assertEqual(lamp.mode, "success")

    async def test_serial_command_before_ble(self):
        lamp = Lamp(Path("."))
        lamp.client = FakeBLE()
        with patch.object(lamp, "status", side_effect=[
                {"simulation":"idle", "applied_id":2},
                {"simulation":"working", "applied_id":3}]):
            await lamp.show("working")
        self.assertEqual(lamp.mode, "working")

    async def test_protocol(self):
        lamp = Lamp(Path("."))
        lamp.client = FakeBLE()
        await lamp.show("approval")
        count = len(lamp.client.chunks)
        self.assertEqual(lamp.mode, "approval")
        self.assertEqual(count, 2)
        await lamp.show("approval")
        self.assertEqual(len(lamp.client.chunks), count)
        lamp.client.chunks.clear()
        await lamp.show("idle")
        self.assertEqual(lamp.mode, "idle")
        self.assertEqual(await lamp.frame(), [1] * 360 + [2] * 360)
        with self.assertRaises(ValueError):
            await lamp.show("reset")

    async def test_wrong_ack(self):
        lamp = Lamp(Path("."))
        lamp.client = FakeBLE()
        with patch.object(lamp, "status", return_value={"simulation": "working", "applied_id": 1}):
            with self.assertRaises(TimeoutError):
                await lamp.show("working")
        self.assertIsNone(lamp.mode)

    async def test_change_during_connect(self):
        rx = Receiver(Display())
        now = asyncio.get_running_loop().time()
        rx.display.update(["start", "a", ""], now)
        calls = []

        class FakeLamp:
            bound = False
            connected = False
            mode = "idle"
            name = "test"

            async def open(self):
                rx.display.update(["ask", "a", "tool"], now)
                self.connected = True
                return dict(brightness=48, rotation=90)

            async def show(self, mode):
                calls.append(mode)
                self.mode = mode
                rx.shutdown.set()

        await asyncio.wait_for(drive(rx, FakeLamp()), 2)
        self.assertEqual(calls, ["approval"])


if __name__ == "__main__":
    unittest.main()
