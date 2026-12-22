# [INPUT]: 新旧小花广播名、原有的蓝牙服务、控制命令与两段灯珠数据。
# [OUTPUT]: 区分已绑定设备重连与首次配对，核对回执并读取 240 颗灯珠的颜色。
# [POS]: 蓝牙连接只在此处创建。显示规则、TRAE 输入都留在上层。
# [PROTOCOL]: 变更时更新此头部，然后检查 CLAUDE.md
import asyncio
import json
from pathlib import Path

SERVICE, COMMAND, STATE, FRAME_A, FRAME_B = (
    f"7b8e000{n}-6b7a-4d32-a691-702496f0c240" for n in range(1, 6)
)
NAMES = {"trae 小花", "trae-s3-240", "iterxai-s3-240", "codex-s3-240"}
MODES = {"working", "approval", "paused", "success", "error", "idle"}


class Lamp:
    def __init__(self, root: Path):
        self.binding = root / "device.txt"
        self.client = None
        self.mode = None
        self.name = None

    @property
    def connected(self):
        return self.client is not None and self.client.is_connected

    @property
    def bound(self):
        return self.binding.is_file()

    async def open(self, *, bound_only=False):
        from bleak import BleakClient, BleakScanner

        if self.bound:
            address = self.binding.read_text(encoding="utf-8").strip()
            if not address:
                raise ValueError("小花绑定记录为空，请重新绑定")
            device = await BleakScanner.find_device_by_address(
                address, service_uuids=[SERVICE], timeout=4)
            if device and device.address.casefold() != address.casefold():
                raise ValueError("蓝牙设备与绑定记录不一致")
        elif bound_only:
            raise FileNotFoundError("未绑定小花，请先在控制台连接")
        else:
            found = await BleakScanner.discover(
                service_uuids=[SERVICE], return_adv=True, timeout=3.5)
            matches = [d for d, ad in found.values()
                       if (ad.local_name or d.name or "").lower() in NAMES]
            if len(matches) > 1:
                raise RuntimeError("附近有多块小花，请只给目标灯板通电后重试")
            device = matches[0] if matches else None
        if not device:
            raise ConnectionError("未发现小花，请检查电源、蓝牙和其他控制端")
        self.client = BleakClient(device, timeout=8)
        await self.client.connect()
        info = await self.status()
        self.name = info.get("device", "")
        if (self.name.lower() not in NAMES or info.get("protocol") != 1
                or info.get("led_count") != 240 or "simulation" not in info):
            raise ValueError("设备与小花 240 灯协议不匹配")
        self.mode = info["simulation"]
        if not self.bound and not bound_only:
            self.binding.write_text(device.address, encoding="utf-8")
        return info

    async def close(self):
        client, self.client = self.client, None
        self.mode = None
        if client and client.is_connected:
            await asyncio.wait_for(client.disconnect(), 4)

    async def status(self):
        return json.loads(await self.client.read_gatt_char(STATE, use_cached=False))

    async def show(self, mode):
        if mode not in MODES:
            raise ValueError("未知动画")
        if mode == self.mode:
            return
        # 板端的 applied_id 合并串口和蓝牙命令，蓝牙回执仅统计蓝牙。
        previous = (await self.status()).get("applied_id")
        data = {"action": "idle"} if mode == "idle" else {"simulation": mode}
        line = b"\n" + json.dumps(data, separators=(",", ":")).encode() + b"\n"
        # 前导换行清除上次断线时遗留的半条命令。
        for start in range(0, len(line), 20):
            await self.client.write_gatt_char(COMMAND, line[start:start+20], response=True)
        ack = json.loads(await self.client.read_gatt_char(COMMAND, use_cached=False))
        if not ack.get("accepted") or not isinstance(ack.get("id"), int):
            raise RuntimeError("灯板没有接受命令")
        for _ in range(10):
            await asyncio.sleep(.075)
            info = await self.status()
            applied = info.get("applied_id")
            progressed = (isinstance(previous, int) and applied == previous + 1
                          and 0 < ack["id"] < applied)
            if info.get("simulation") == mode and (applied == ack["id"] or progressed):
                self.mode = mode
                return
        raise TimeoutError("灯板尚未确认动画")

    async def frame(self):
        # 读取 A 时固件锁存一整帧，B 必须随后读取。
        a = await self.client.read_gatt_char(FRAME_A, use_cached=False)
        b = await self.client.read_gatt_char(FRAME_B, use_cached=False)
        if len(a) != 360 or len(b) != 360:
            raise ValueError("灯珠数据长度异常")
        return list(a + b)
