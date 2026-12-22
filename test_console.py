# [INPUT]: 本机事件转发器、独立虚构任务和不含用户内容的灯板状态。
# [OUTPUT]: 确认控制台区分演示、手动、真实输入及设备应答。
# [POS]: 自动联动与控制台回归。禁止使用实际灯板或用户配置。
# [PROTOCOL]: 变更时更新此头部，然后检查 CLAUDE.md
import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, patch

import setup_flower
from bridge import Receiver, drive, refresh_preview
from console_server import serve_console
from events import Display


class ConsoleTests(unittest.TestCase):
    def setUp(self):
        config = patch("console_server.CONFIG")
        config.start().read_text.return_value = "{}"
        self.addCleanup(config.stop)
        self.rx = Receiver(Display())

    def packet(self, event):
        data = json.dumps([self.rx.key, event]).encode()
        self.rx.datagram_received(data, ("127.0.0.1", 42000))

    def test_writes_config_without_claiming_enabled(self):
        command = setup_flower.hook_command(setup_flower.PYTHON, setup_flower.ROOT / "hook.py", setup_flower.WINDOWS)
        data = setup_flower.merge_hooks(None, command, True)
        with patch("console_server.CONFIG") as cfg:
            cfg.read_text.return_value = data.decode()
            result = self.rx.snapshot()
            self.assertEqual(result["configured"], 5)
            self.assertEqual(result["events"], 0)
            cfg.read_text.return_value = data.decode().replace("hook.py", "other.py", 1)
            self.assertEqual(self.rx.snapshot()["configured"], 4)

    def test_demo_cannot_prove_trae_signal(self):
        self.packet(["start", "demo", ""])
        self.assertEqual(self.rx.state["events"], 0)
        self.assertEqual(self.rx.mode(), "working")
        self.assertEqual(self.rx.snapshot()["source"], "demo")

    def test_manual_not_a_trae_event(self):
        self.rx.action("approval")
        self.assertEqual(self.rx.mode(), "approval")
        self.assertEqual(self.rx.state["events"], 0)
        self.assertIsNone(self.rx.snapshot()["last_event"])
        self.packet(["start", "real", ""])
        self.assertEqual(self.rx.mode(), "working")
        self.assertEqual(self.rx.snapshot()["source"], "auto")
        self.assertEqual(self.rx.state["events"], 1)
        self.assertEqual(self.rx.snapshot()["last_event"]["name"], "UserPromptSubmit")
        with self.assertRaises(ValueError):
            self.rx.action("idle")

    def test_real_task_preempts_demo(self):
        self.packet(["start", "demo", ""])
        self.packet(["start", "real", ""])
        self.packet(["ask", "demo", "question"])
        self.assertEqual(self.rx.mode(), "working")
        self.assertEqual(self.rx.state["events"], 1)

    def test_pin_and_release(self):
        self.rx.action("connect")
        self.assertTrue(self.rx.snapshot()["pinned"])
        self.rx.action("release")
        self.assertFalse(self.rx.snapshot()["pinned"])
        self.assertIsNone(self.rx.snapshot()["confirmed"])

    def test_private_data_never_echoed(self):
        self.packet(["start", "private_id", "private_tool"])
        self.packet(["ask", "private_id", "private_tool"])
        summary = self.rx.snapshot()
        self.assertEqual(summary["target"], "approval")
        self.assertNotIn("private", json.dumps(summary))
        self.assertNotIn(self.rx.key, json.dumps(summary))


    def test_abandoned_page_releases_manual_control(self):
        self.rx.action("working")
        self.rx.viewed = time.monotonic() - 21
        self.assertEqual(self.rx.mode(), "idle")
        self.assertFalse(self.rx.pinned)

    def test_offline_clears_old_frame(self):
        self.rx.connected = True
        self.rx.info, self.rx.frame = {}, [1] * 720
        self.rx.state["confirmed"] = "working"
        self.rx.offline("断开")
        data = self.rx.snapshot()
        self.assertFalse(data["connected"])
        for key in ("confirmed", "info", "frame"):
            self.assertIsNone(data[key])


class LocalHTTPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        config = patch("console_server.CONFIG")
        config.start().read_text.return_value = "{}"
        self.addCleanup(config.stop)
        self.rx = Receiver(Display())
        self.server = await serve_console(self.rx)
        self.port = self.server.sockets[0].getsockname()[1]
        self.host = f"127.0.0.1:{self.port}"

    async def asyncTearDown(self):
        self.server.close()
        await self.server.wait_closed()

    async def call(self, path, body=b"", host=None, origin=None, marker="console"):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        headers = [("POST" if body else "GET") + f" {path} HTTP/1.1",
                   "Host: " + (host or self.host)]
        if body:
            headers.extend(["Content-Type: application/json", "X-Flower: " + marker,
                            "Content-Length: " + str(len(body))])
        if origin:
            headers.append("Origin: " + origin)
        writer.write(("\r\n".join(headers) + "\r\n\r\n").encode() + body)
        await writer.drain()
        data = await reader.read()
        writer.close()
        await writer.wait_closed()
        self.assertNotIn(self.rx.key.encode(), data)
        head, body = data.split(b"\r\n\r\n")
        return int(head.split()[1]), body

    async def test_two_valid_frame_reads_can_take_over_two_seconds(self):
        # 两次顺序读取各自未超时，完整的一帧仍可用。
        async def two_reads():
            await asyncio.sleep(1.1)
            await asyncio.sleep(1.1)
            return [7] * 720
        lamp = AsyncMock(connected=True, mode="idle")
        lamp.status.return_value = {"simulation": "idle"}
        lamp.frame.side_effect = two_reads
        await refresh_preview(self.rx, lamp)
        self.assertEqual(len(self.rx.frame or []), 720)

    async def test_task_preempts_pending_frame(self):
        lamp = AsyncMock(connected=True, mode="idle")
        async def read_status():
            self.rx.event(["start", "new", ""])
            return {"simulation": "idle"}
        lamp.status.side_effect = read_status
        await refresh_preview(self.rx, lamp)
        self.assertEqual(self.rx.mode(), "working")
        lamp.frame.assert_not_awaited()

    async def test_bad_frame_does_not_interrupt_task(self):
        self.rx.event(["start", "a", ""])
        self.rx.viewed = time.monotonic()
        self.rx.connected = True
        self.rx.state.update(board="灯板", confirmed="working")
        lamp = AsyncMock(connected=True, mode="working")
        lamp.status.return_value = {"simulation": "working"}
        def broken_read():
            self.rx.shutdown.set()
            raise ValueError("设备没有返回完整灯帧")
        lamp.frame.side_effect = broken_read
        await asyncio.wait_for(drive(self.rx, lamp), 2)
        lamp.close.assert_not_awaited()
        self.assertEqual(self.rx.state["confirmed"], "working")
        self.assertIsNone(self.rx.frame)

    async def test_real_http(self):
        self.assertIn(b"/api/status", (await self.call("/"))[1])
        status, data = await self.call("/api/status")
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(data)["connected"])
        status, data = await self.call("/api/action", b'{"action":"error"}', origin="http://" + self.host)
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(data)["ok"])
        self.assertEqual(self.rx.mode(), "error")
        self.assertEqual(self.rx.state["events"], 0)

    async def test_local_only(self):
        origin = "http://" + self.host
        for kwargs in [{}, dict(host="site.invalid", origin=origin),
                       dict(origin="https://site.invalid"), dict(origin=origin, marker="")]:
            status, _ = await self.call("/api/action", b'{"action":"connect"}', **kwargs)
            self.assertEqual(status, 403)
        self.assertEqual((await self.call("/endpoint.json"))[0], 404)
        self.assertEqual((await self.call("/api/action", b"a"*129, origin=origin))[0], 400)
        self.assertEqual((await self.call("/api/action", b'{"action":"stop"}', origin=origin))[0], 409)
        self.assertFalse(self.rx.pinned)
        self.assertFalse(self.rx.shutdown.is_set())


if __name__ == "__main__":
    unittest.main()
