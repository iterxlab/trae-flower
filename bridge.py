# [INPUT]: 仅从本机接收精简的 TRAE 状态消息，调用 lamp 驱动。
# [OUTPUT]: 多个工程共用一块小花，空闲释放蓝牙，可自检或导出回读帧。
# [POS]: 用户级服务。启动项负责拉起，Hook 无须访问蓝牙设备。
# [PROTOCOL]: 变更时更新此头部，然后检查 CLAUDE.md
import asyncio
import json
import os
import secrets
import signal
import socket
import sys
import time
from contextlib import suppress
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from events import Display, KINDS
from hook import send
from lamp import Lamp

ENDPOINT = ROOT / "endpoint.json"
DEMO = [
    ("start", "working", "执行中", 2.5), ("ask", "approval", "等你回答", 3),
    ("post", "working", "继续执行", 1), ("confirm", "paused", "等待确认", 3),
    ("post", "working", "继续执行", 1), ("stop", "success", "已完成", 0),
    (None, "idle", "已回到待机", 0),
]


def write_json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def request(action):
    endpoint = json.loads(ENDPOINT.read_text(encoding="utf-8"))
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(1)
        sock.connect(("127.0.0.1", endpoint["port"]))
        sock.send(json.dumps([endpoint["key"], action]).encode())
        return json.loads(sock.recv(2048))


# --- 在同一个事件循环内接收消息和操作灯板，蓝牙扫描不阻塞新任务。 ---
class Receiver(asyncio.DatagramProtocol):
    def __init__(self, display):
        self.display = display
        self.key = secrets.token_hex(24)
        self.shutdown = asyncio.Event()
        self.state = {"board": "未连接", "confirmed": None, "events": 0}
        self.transport = None

    def connection_made(self, transport):
        self.transport = transport
        port = transport.get_extra_info("sockname")[1]
        write_json(ENDPOINT, {"key": self.key, "port": port})

    def datagram_received(self, data, address):
        if len(data) > 512 or address[0] != "127.0.0.1":
            return
        try:
            key, message = json.loads(data)
            if key != self.key:
                return
            now = time.monotonic()
            if message in ("status", "stop"):
                if message == "stop":
                    self.shutdown.set()
                state = dict(self.state, target=self.display.mode(now))
                self.transport.sendto(json.dumps(state).encode(), address)
                return
            if (isinstance(message, list) and len(message) == 3
                    and all(isinstance(s, str) and len(s) <= 24 for s in message)
                    and message[0] in KINDS):
                self.display.update(message, now)
                self.state["events"] += 1
        except (ValueError, TypeError):
            return


async def drive(receiver, lamp, capture=None):
    display = receiver.display
    frames = {}
    idle_since = None
    retry_at = 0
    # 中途断开后，即使任务已经完成，也要向曾经点亮的板补发待机。
    reset_needed = False
    while not receiver.shutdown.is_set():
        now = time.monotonic()
        mode = display.mode(now)
        if mode != "idle":
            idle_since = None
        elif idle_since is None:
            idle_since = now
        try:
            if not lamp.connected and now >= retry_at and (
                    mode != "idle" or (reset_needed and now - idle_since < 60)):
                info = await asyncio.wait_for(lamp.open(), 15)
                receiver.state.pop("reason", None)
                receiver.state.update(board=lamp.name, confirmed=lamp.mode)
                display.connected(time.monotonic())
                print("已连接", lamp.name, "亮度", info["brightness"], "方向", info["rotation"])
            if lamp.connected:
                # 连接建立期间可能已经收到下一次提问，始终取最新状态。
                now = time.monotonic()
                mode = display.mode(now)
                if lamp.mode != mode:
                    reset_needed = True
                    await asyncio.wait_for(lamp.show(mode), 4)
                    receiver.state["confirmed"] = lamp.mode
                    print(time.strftime("%H:%M:%S"), "设备已确认", lamp.mode, flush=True)
                reset_needed = mode != "idle"
                if capture and len(frames.get(mode, [])) < 18:
                    frame = await asyncio.wait_for(lamp.frame(), 3)
                    frames.setdefault(mode, []).append(frame)
                    write_json(capture, frames)
                if mode == "idle" and idle_since and now - idle_since >= 5:
                    await lamp.close()
                    receiver.state["board"] = "待机，已释放蓝牙"
        except Exception as exc:
            with suppress(Exception):
                await lamp.close()
            reason = f"{type(exc).__name__} {str(exc)[:160]}"
            if isinstance(exc, asyncio.TimeoutError) and not str(exc):
                reason = "连接超时。请检查蓝牙权限，并确认其他电脑已经断开。"
            receiver.state.update(board="等待重连", confirmed=None, reason=reason)
            print("蓝牙连接异常", type(exc).__name__, str(exc)[:160], flush=True)
            retry_at = time.monotonic() + 2
        try:
            await asyncio.wait_for(receiver.shutdown.wait(), .10 if lamp.connected else .25)
        except asyncio.TimeoutError:
            pass


async def serve(capture=None):
    with suppress(OSError, ValueError, KeyError):
        if request("status"):
            print("小花服务已在运行")
            return
    loop = asyncio.get_running_loop()
    receiver = Receiver(Display())
    lamp = Lamp(ROOT)
    transport, _ = await loop.create_datagram_endpoint(
        lambda: receiver, local_addr=("127.0.0.1", 0))
    if os.name == "posix":
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, receiver.shutdown.set)
    try:
        await drive(receiver, lamp, capture)
    finally:
        transport.close()
        ENDPOINT.unlink(missing_ok=True)
        if lamp.connected and lamp.mode and lamp.mode != "idle":
            with suppress(Exception):
                await asyncio.wait_for(lamp.show("idle"), 3)
        await lamp.close()


def demo():
    if request("status")["target"] != "idle":
        sys.exit("小花正在显示任务。等任务结束后再演示。")
    print("请给小花通电，并在系统提示时允许 Python 使用蓝牙。", flush=True)
    try:
        for kind, expected, label, seconds in DEMO:
            if kind:
                send([kind, "demo", "question" if kind == "ask" else ""])
            deadline = time.monotonic() + (40 if kind == "start" else 10)
            state = {}
            while time.monotonic() < deadline:
                time.sleep(.2)
                try:
                    state = request("status")
                except socket.timeout:
                    continue
                if state["confirmed"] == expected == state["target"]:
                    print("灯板已确认", label, flush=True)
                    break
            else:
                sys.exit(state.get("reason") or "未收到灯板确认。请检查蓝牙和灯板电源。")
            time.sleep(seconds)
    finally:
        send(["stop", "demo", ""])


def main():
    if os.name == "posix":
        os.umask(0o077)
    action = sys.argv[1] if len(sys.argv) > 1 else "serve"
    if action in ("serve", "capture"):
        asyncio.run(serve(Path(sys.argv[2]) if action == "capture" else None))
    elif action in ("stop", "status"):
        print(json.dumps(request(action), ensure_ascii=False))
    elif action == "demo":
        demo()
    else:
        sys.exit("用法：bridge.py [status | stop | demo | capture 文件路径]")


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, ValueError) as error:
        sys.exit("无法联系小花服务，请重新安装或启动。 " + str(error))
