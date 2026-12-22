# [INPUT]: 本机安装命令、TRAE 事件、蓝牙驱动回读与同源页面请求。
# [OUTPUT]: 仅在本机开放控制台。返回自动连接状态、灯帧和最近 30 条记录。
# [POS]: 与 bridge 共用事件循环。控制台只提交目标，驱动独占蓝牙连接。
# [PROTOCOL]: 变更时更新此头部，然后检查 CLAUDE.md
import asyncio
import json
import time
from collections import deque
from contextlib import suppress
from http import HTTPStatus
from pathlib import Path

from events import Display
from lamp import MODES
from setup_flower import CONFIG, EVENTS, PYTHON, ROOT, WINDOWS, hook_command

PAGE = Path(__file__).with_name("console.html")
NAMES = {"start": "UserPromptSubmit", "pre": "PreToolUse", "post": "PostToolUse",
         "stop": "Stop", "failure": "PostToolUse · 工具报错", "ask": "等待回答",
         "confirm": "Notification · 等待确认", "done": "Notification · 已完成"}
LABELS = {"idle": "待机", "working": "执行中", "paused": "等待确认",
          "approval": "等待回答", "error": "出错", "success": "已完成"}


def configured():
    command = hook_command(PYTHON, ROOT / "hook.py", WINDOWS)
    try:
        hooks = json.loads(CONFIG.read_text(encoding="utf-8-sig"))["hooks"]
        return sum(any(job.get("type", "command") == "command" and job.get("command") == command
                       for group in hooks.get(event, []) for job in group["hooks"])
                   for event in EVENTS)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return 0


class ConsoleState:
    # ---- 自动任务抢占试灯。关闭控制台后释放手动占用。 ----
    def __init__(self, display):
        self.display = display
        self.demo = Display()
        self.manual = None
        self.last_event = None
        self.history = deque(maxlen=30)
        self.state = {"board": "未连接", "confirmed": None, "events": 0}
        self.connected = self.pinned = self.release = False
        self.auto_connect = False
        self.info = self.frame = None
        self.viewed = float("-inf")
        self.log("system", "本机服务已启动")

    def log(self, kind, message):
        self.history.appendleft(dict(time=time.strftime("%H:%M:%S"), kind=kind, message=message))

    def event(self, message):
        now = time.monotonic()
        kind, sid, _ = message
        if sid == "demo":
            if self.display.mode(now) != "idle" or (kind != "start" and not self.demo.sessions):
                return
            self.manual = None
            self.demo.update(message, now)
            self.log("demo", NAMES[kind])
        else:
            self.manual = None
            self.demo = Display()
            self.display.update(message, now)
            self.state["events"] += 1
            self.log("trae", NAMES[kind])
            self.last_event = dict(name=NAMES[kind], time=self.history[0]["time"])
        self.release = False

    def action(self, action):
        if not isinstance(action, str) or action not in MODES | {"connect", "release"}:
            raise ValueError("未知操作")
        if action != "connect" and self.display.mode(time.monotonic()) != "idle":
            raise ValueError("TRAE 任务正在显示，请等待任务结束。")
        self.viewed = time.monotonic()
        self.release = action == "release"
        if self.release:
            self.auto_connect = False
        self.pinned = not self.release
        if action != "connect":
            self.demo = Display()
            self.manual = None if self.release else action
        self.state.pop("reason", None)
        self.log("manual", LABELS.get(action, "释放蓝牙" if self.release else "连接小花"))

    def target(self):
        now = time.monotonic()
        if self.pinned and now - self.viewed > 20:
            self.manual = None
            self.pinned = False
            self.log("system", "控制台已停止刷新，恢复自动联动")
        mode = self.display.mode(now)
        if mode != "idle":
            return mode, "auto"
        if self.manual:
            return self.manual, "manual"
        mode = self.demo.mode(now)
        return mode, "demo" if mode != "idle" else "auto"

    def mode(self):
        return self.target()[0]

    def offline(self, board, reason=""):
        self.info = self.frame = None
        self.connected = False
        if self.state["board"] != board or self.state.get("reason", "") != reason:
            self.log("device", reason or board)
        self.state.update(board=board, confirmed=None, reason=reason)

    def snapshot(self):
        mode, source = self.target()
        return dict(self.state, target=mode, source=source, configured=configured(),
                    connected=self.connected, pinned=self.pinned, last_event=self.last_event,
                    auto_connect=self.auto_connect,
                    info=self.info, frame=self.frame, history=list(self.history))


# ---- 仅接收本机同源请求。页面与接口均不接触事件密钥。 ----
async def route(reader, host, receiver):
    raw = await reader.readuntil(b"\r\n\r\n")
    first, *lines = raw.decode("latin1").split("\r\n")[:-2]
    method, path, version = first.split()
    headers = {}
    for line in lines:
        key, value = line.split(":", 1)
        key = key.strip().lower()
        if key in headers:
            raise ValueError()
        headers[key] = value.strip()
    if (version != "HTTP/1.1" or headers.get("host") != host or "transfer-encoding" in headers
            or headers.get("origin", "http://" + host) != "http://" + host
            or headers.get("sec-fetch-site", "none") not in ("same-origin", "none")):
        return 403, {"error": "仅允许本机控制台访问"}
    if method == "GET" and path == "/":
        return 200, PAGE.read_bytes()
    if method == "GET" and path == "/api/status":
        data = receiver.snapshot()
        receiver.viewed = time.monotonic()
        return 200, data
    if method == "POST" and path == "/api/action":
        if (headers.get("origin") != "http://" + host or headers.get("x-flower") != "console"
                or headers.get("content-type") != "application/json"):
            return 403, {"error": "请从本机控制台发出指令"}
        size = int(headers.get("content-length", "0"))
        if not 0 < size <= 128:
            raise ValueError()
        body = json.loads(await reader.readexactly(size))
        if not isinstance(body, dict) or set(body) != {"action"}:
            raise ValueError()
        try:
            receiver.action(body["action"])
        except ValueError as exc:
            return 409, {"error": str(exc)}
        return 200, {"ok": True}
    return 404, {"error": "地址不存在"}


async def serve_console(receiver):
    async def handle(reader, writer):
        try:
            host = "127.0.0.1:" + str(writer.get_extra_info("sockname")[1])
            try:
                status, content = await asyncio.wait_for(route(reader, host, receiver), 4)
            except (ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError):
                status, content = 400, {"error": "无效请求"}
            mime = "text/html"
            if not isinstance(content, bytes):
                mime = "application/json"
                content = json.dumps(content, ensure_ascii=False).encode()
            writer.write((f"HTTP/1.1 {status} {HTTPStatus(status).phrase}\r\n"
                          f"Content-Type: {mime}; charset=utf-8\r\nContent-Length: {len(content)}\r\n"
                          "Content-Security-Policy: default-src 'self'; img-src data:; style-src 'unsafe-inline'; "
                          "script-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'\r\n"
                          "X-Content-Type-Options: nosniff\r\nReferrer-Policy: no-referrer\r\n"
                          "Cache-Control: no-store\r\nConnection: close\r\n\r\n").encode() + content)
            await asyncio.wait_for(writer.drain(), 4)
        except (OSError, asyncio.TimeoutError):
            pass
        finally:
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()
    return await asyncio.start_server(handle, "127.0.0.1", 0, limit=8192)
