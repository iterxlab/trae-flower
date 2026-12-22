# [INPUT]: 已绑定的虚拟蓝牙灯板，空闲的上位机，未打开的控制台。
# [OUTPUT]: 验证通电自动连接、待机静音、断电重连、手动让出和任务抢占。
# [POS]: 插电后蓝牙提示不消失的独立复测。使用虚构的硬件标识。
# [PROTOCOL]: 变更时更新此头部，然后检查 CLAUDE.md
import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bridge import Receiver, drive
from events import Display
from lamp import Lamp


class BootTest(unittest.IsolatedAsyncioTestCase):
    async def test_idle_bound_board(self):
        rx = Receiver(Display())
        device = SimpleNamespace(address="unit-A")
        scanner = AsyncMock()
        scanner.find_device_by_address.return_value = device
        client = AsyncMock()
        client.is_connected = True
        client.read_gatt_char.return_value = json.dumps(dict(
            device="TRAE-S3-240", protocol=1, led_count=240, simulation="idle", brightness=48, rotation=90)).encode()
        bleak = SimpleNamespace(BleakScanner=scanner, BleakClient=lambda *a, **k: client)
        with tempfile.TemporaryDirectory() as folder, patch.dict(sys.modules, bleak=bleak):
            lamp = Lamp(Path(folder))
            lamp.binding.write_text(device.address)
            asyncio.get_running_loop().call_later(1, rx.shutdown.set)
            await asyncio.wait_for(drive(rx, lamp), 2)
        self.assertEqual(client.connect.await_count, 1, "已绑定灯板出现在附近，服务空闲时没有连接")
        client.disconnect.assert_awaited_once()
        client.write_gatt_char.assert_not_awaited()
        self.assertEqual(rx.state["events"], 0)

    async def test_unbound_and_deleted_binding_do_not_choose_another_lamp(self):
        rx = Receiver(Display())
        scanner = AsyncMock()
        with tempfile.TemporaryDirectory() as folder, patch.dict(
                sys.modules, bleak=SimpleNamespace(BleakScanner=scanner, BleakClient=AsyncMock())):
            lamp = Lamp(Path(folder))
            asyncio.get_running_loop().call_later(.1, rx.shutdown.set)
            await asyncio.wait_for(drive(rx, lamp), 1)
            self.assertFalse(rx.auto_connect)
            with self.assertRaises(FileNotFoundError):
                await lamp.open(bound_only=True)
            scanner.find_device_by_address.assert_not_awaited()
            scanner.discover.assert_not_awaited()

    async def test_ignore_wrong_device(self):
        scanner = AsyncMock()
        scanner.find_device_by_address.return_value = SimpleNamespace(address="unit-B")
        fake = SimpleNamespace(BleakScanner=scanner, BleakClient=AsyncMock())
        with tempfile.TemporaryDirectory() as folder, patch.dict(sys.modules, bleak=fake):
            lamp = Lamp(Path(folder))
            lamp.binding.write_text("unit-A")
            with self.assertRaises(ValueError):
                await lamp.open(bound_only=True)
            fake.BleakClient.assert_not_called()
            self.assertEqual(lamp.binding.read_text(), "unit-A")

    async def test_plug_after_service_is_already_running(self):
        rx = Receiver(Display())
        attempts = 0

        async def scan(*, bound_only):
            nonlocal attempts
            self.assertTrue(bound_only)
            attempts += 1
            if attempts == 1:
                raise ConnectionError("还没通电")
            lamp.connected = True
            rx.shutdown.set()
            return dict(brightness=48, rotation=90)

        lamp = SimpleNamespace(bound=True, connected=False, mode="idle", name="test",
                               open=scan, close=AsyncMock(), show=AsyncMock())
        await asyncio.wait_for(drive(rx, lamp), 4)
        self.assertEqual(attempts, 2)
        self.assertEqual(rx.state["confirmed"], "idle")
        self.assertTrue(any("等待小花通电" in row["message"] for row in rx.history))
        lamp.show.assert_not_awaited()

    async def test_cancel_scan(self):
        for action in ("release", "shutdown"):
            with self.subTest(action=action):
                rx = Receiver(Display())
                started = asyncio.Event()
                cancelled = asyncio.Event()

                async def scan(**kwargs):
                    started.set()
                    try:
                        await asyncio.sleep(20)
                    finally:
                        cancelled.set()

                lamp = SimpleNamespace(bound=True, connected=False, open=scan, close=AsyncMock())
                task = asyncio.create_task(drive(rx, lamp))
                await asyncio.wait_for(started.wait(), 1)
                if action == "release":
                    rx.action(action)
                else:
                    rx.shutdown.set()
                await asyncio.wait_for(cancelled.wait(), 1)
                rx.shutdown.set()
                await asyncio.wait_for(task, 1)

    def test_completed_cue_not_repeated_on_reconnect(self):
        display = Display()
        display.update(["stop", "a", ""], 0)
        self.assertEqual(display.mode(1), "success")
        display.success_shown = True
        display.connected(7)
        self.assertEqual(display.mode(7), "idle")
        display.update(["start", "a", ""], 8)
        display.update(["stop", "a", ""], 9)
        display.connected(15)
        self.assertEqual(display.mode(15), "success")


class ReconnectTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.rx = Receiver(Display())
        self.lamp = SimpleNamespace(bound=True, connected=False, mode="idle", name="test",
                                    close=AsyncMock(side_effect=self.disconnect),
                                    open=AsyncMock(side_effect=self.connect),
                                    show=AsyncMock(side_effect=self.show))
        self.task = asyncio.create_task(drive(self.rx, self.lamp))
        await self.until(lambda: self.rx.connected)

    async def asyncTearDown(self):
        self.rx.shutdown.set()
        await asyncio.wait_for(self.task, 2)

    async def until(self, predicate):
        async def wait():
            while not predicate():
                await asyncio.sleep(.01)
        await asyncio.wait_for(wait(), 2)

    def connect(self, **kwargs):
        self.lamp.connected = True
        self.lamp.mode = "idle"
        return dict(brightness=48, rotation=90)

    def disconnect(self):
        self.lamp.connected = False

    def show(self, mode):
        self.lamp.mode = mode

    async def test_replug_then_follow_trae(self):
        self.lamp.open.assert_awaited_once_with(bound_only=True)
        self.disconnect()
        await self.until(lambda: self.lamp.open.await_count == 2 and self.rx.connected)
        self.lamp.show.assert_not_awaited()
        self.assertEqual(self.rx.state["events"], 0)
        self.rx.event(["start", "a", ""])
        await self.until(lambda: self.rx.state["confirmed"] == "working")
        self.rx.event(["ask", "a", "tool"])
        await self.until(lambda: self.rx.state["confirmed"] == "approval")
        self.rx.event(["stop", "a", ""])
        await self.until(lambda: self.rx.state["confirmed"] == "success")
        self.assertEqual(self.rx.state["events"], 3)

    async def test_release_stays_off_until_requested(self):
        self.rx.action("release")
        await self.until(lambda: not self.rx.connected)
        await asyncio.sleep(.6)
        self.assertFalse(self.rx.auto_connect)
        self.assertEqual(self.lamp.open.await_count, 1)
        self.rx.action("connect")
        await self.until(lambda: self.rx.connected)
        self.assertTrue(self.rx.auto_connect)

    async def test_idle_link_survives_closed_page(self):
        self.rx.action("connect")
        self.rx.viewed -= 21
        await self.until(lambda: not self.rx.pinned)
        await asyncio.sleep(5.2)
        self.assertTrue(self.rx.connected)
        self.lamp.close.assert_not_awaited()
        self.assertEqual(self.lamp.open.await_count, 1)
