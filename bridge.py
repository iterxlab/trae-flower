# [INPUT]: 本机 TRAE 状态消息、控制台操作和 lamp 蓝牙驱动。
# [OUTPUT]: 已绑定的小花通电后自动连接。TRAE 和控制台串行使用同一条蓝牙连接。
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
from console_server import ConsoleState, LABELS, serve_console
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
class Receiver(ConsoleState, asyncio.DatagramProtocol):
    def __init__(self, display):
        super().__init__(display)
        self.console = None
        self.key = secrets.token_hex(24)
        self.shutdown = asyncio.Event()
        self.transport = None

    def connection_made(self, transport):
        self.transport = transport
        port = transport.get_extra_info("sockname")[1]
        write_json(ENDPOINT, {"key": self.key, "port": port, "console": self.console})

    def datagram_received(self, data, address):
        if len(data) > 512 or address[0] != "127.0.0.1":
            return
        try:
            key, message = json.loads(data)
            if key != self.key:
                return
            if message in ("status", "stop"):
                if message == "stop":
                    self.shutdown.set()
                state = dict(self.state, target=self.mode(), console=self.console)
                self.transport.sendto(json.dumps(state).encode(), address)
                return
            if (isinstance(message, list) and len(message) == 3
                    and all(isinstance(s, str) and len(s) <= 24 for s in message)
                    and message[0] in KINDS):
                self.event(message)
        except (ValueError, TypeError):
            return


async def refresh_preview(receiver, lamp):
    # ---- 预览失败时保留命令回执。下次刷新再读灯帧，任务继续。 ----
    try:
        info = await asyncio.wait_for(lamp.status(), 2)
        receiver.info = info
        receiver.state["confirmed"] = info.get("simulation")
        # 一帧要顺序读取两段。状态变化时先让出蓝牙通道给任务。
        if receiver.mode() != lamp.mode or receiver.release:
            return
        frame = await asyncio.wait_for(lamp.frame(), 4)
    except Exception:
        if not lamp.connected:
            raise
        if receiver.frame is not None:
            receiver.log("device", "灯帧读取中断，正在重试")
        receiver.frame = None
        return
    receiver.frame = frame


async def open_lamp(receiver, lamp, bound_only):
    # ---- 扫描和连接期间可取消。停服或用户让出蓝牙时，不继续等待设备。 ----
    opening = lamp.open(bound_only=True) if bound_only else lamp.open()
    task = asyncio.create_task(asyncio.wait_for(opening, 15))
    try:
        while not task.done():
            await asyncio.wait((task,), timeout=.2)
            if receiver.release or (receiver.shutdown.is_set() and not task.done()):
                return None
        return task.result()
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def drive(receiver, lamp, capture=None):
    frames = {}
    next_read = retry_at = 0
    receiver.auto_connect = lamp.bound
    while not receiver.shutdown.is_set():
        now = time.monotonic()
        mode = receiver.mode()
        try:
            if receiver.connected and not lamp.connected:
                receiver.offline("蓝牙已断开，正在重连")
                await lamp.close()
            # 只有已绑定的设备可以在空闲时连接。后台绝不按名称另选一块。
            foreground = receiver.pinned or mode != "idle"
            wanted = foreground or receiver.auto_connect
            if not lamp.connected and not wanted:
                if receiver.release or receiver.state.get("reason"):
                    receiver.offline("待机，已释放蓝牙")
                receiver.release = False
                retry_at = 0
            if not lamp.connected and wanted and now >= retry_at:
                background = not foreground
                if receiver.state["board"] not in ("等待重连", "等待小花通电"):
                    receiver.state.update(board="正在连接小花")
                info = await open_lamp(receiver, lamp, background)
                if info is None:
                    await lamp.close()
                    continue
                receiver.state.pop("reason", None)
                receiver.connected = True
                receiver.auto_connect = lamp.bound
                receiver.info = info
                receiver.state.update(board=lamp.name, confirmed=lamp.mode)
                receiver.log("device", ("蓝牙自动连接 " if background else "已连接 ") + lamp.name)
                receiver.display.connected(time.monotonic())
                receiver.demo.connected(time.monotonic())
                next_read = retry_at = 0
                print("已连接", lamp.name, "亮度", info["brightness"], "方向", info["rotation"])
            if lamp.connected:
                # 插电后固件自动解除蓝牙图标。仅在目标变化时才写入，避免重复鸣响。
                now = time.monotonic()
                mode, source = receiver.target()
                if lamp.mode != mode:
                    await asyncio.wait_for(lamp.show(mode), 4)
                    receiver.state["confirmed"] = lamp.mode
                    receiver.frame = receiver.info = None
                    receiver.log("device", "灯板已确认" + LABELS[mode])
                    next_read = 0
                    print(time.strftime("%H:%M:%S"), "设备已确认", lamp.mode, flush=True)
                if mode == "success":
                    display = receiver.demo if source == "demo" else receiver.display
                    display.success_shown = True
                if now >= next_read and now - receiver.viewed < 4 and not receiver.release:
                    await refresh_preview(receiver, lamp)
                    next_read = time.monotonic() + .45
                if capture and len(frames.get(mode, [])) < 18:
                    frame = await asyncio.wait_for(lamp.frame(), 3)
                    frames.setdefault(mode, []).append(frame)
                    write_json(capture, frames)
                if receiver.release and receiver.mode() == mode == "idle":
                    receiver.release = False
                    await lamp.close()
                    receiver.offline("待机，已释放蓝牙")
        except Exception as exc:
            dropped = receiver.connected and not lamp.connected
            with suppress(Exception):
                await lamp.close()
            if dropped:
                receiver.offline("蓝牙已断开，正在重连")
            elif isinstance(exc, FileNotFoundError) and not lamp.bound:
                receiver.auto_connect = False
                receiver.offline("请重新绑定小花")
            elif isinstance(exc, ConnectionError) and not receiver.pinned and receiver.mode() == "idle":
                receiver.offline("等待小花通电")
            else:
                reason = f"{type(exc).__name__} {str(exc)[:160]}"
                if isinstance(exc, asyncio.TimeoutError) and not str(exc):
                    reason = "连接超时。请检查蓝牙权限，并确认其他电脑已经断开。"
                receiver.offline("等待重连", reason)
                print("蓝牙连接异常", reason, flush=True)
            retry_at = time.monotonic() + 2
        try:
            await asyncio.wait_for(receiver.shutdown.wait(), .10 if lamp.connected else .25)
        except asyncio.TimeoutError:
            pass
    if lamp.connected and lamp.mode == "idle":
        await lamp.close()


async def serve(capture=None):
    with suppress(OSError, ValueError, KeyError):
        if request("status"):
            print("小花服务已在运行")
            return
    loop = asyncio.get_running_loop()
    receiver = Receiver(Display())
    lamp = Lamp(ROOT)
    console = await serve_console(receiver)
    receiver.console = console.sockets[0].getsockname()[1]
    transport, _ = await loop.create_datagram_endpoint(
        lambda: receiver, local_addr=("127.0.0.1", 0))
    if os.name == "posix":
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, receiver.shutdown.set)
    try:
        await drive(receiver, lamp, capture)
    finally:
        console.close()
        await console.wait_closed()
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
    elif action == "console":
        import webbrowser
        port = request("status").get("console")
        if not isinstance(port, int) or not 1 <= port <= 65535:
            sys.exit("请先用新版安装脚本更新小花服务。")
        url = f"http://127.0.0.1:{port}/"
        print(url, flush=True)
        webbrowser.open(url)
    elif action == "demo":
        demo()
    else:
        sys.exit("用法：bridge.py [status | stop | console | demo | capture 文件路径]")


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, ValueError) as error:
        sys.exit("无法联系小花服务，请重新安装或启动。 " + str(error))
