# [INPUT]: TRAE IDE 的事件名、通知类别、工具名和两个标识符。
# [OUTPUT]: 匿名任务状态和会话优先级，记录完成动画是否已在灯板显示。
# [POS]: Hook 与蓝牙进程共用的事件规则。这里只决定显示内容。
# [PROTOCOL]: 变更时更新此头部，然后检查 CLAUDE.md
from dataclasses import dataclass, field
from hashlib import sha256

# --- 只提取状态。提示词、工作目录、命令、回答都留在输入进程。 ---
NOTICES = {
    "ask_user_question": "ask",
    "permission_prompt": "confirm",
    "browser_interaction": "confirm",
    "document_review": "confirm",
    "idle_prompt": "done",
}
KINDS = {"start", "pre", "post", "failure", "stop", *NOTICES.values()}
DISPLAY = {"ask": "approval", "confirm": "paused"}


def fingerprint(value):
    return sha256(value.encode()).hexdigest()[:24] if isinstance(value, str) and value else ""


def extract(data):
    if not isinstance(data, dict):
        return None
    event = data.get("hook_event_name")
    if event == "UserPromptSubmit":
        kind = "start"
    elif event == "PreToolUse":
        kind = "ask" if data.get("tool_name") == "AskUserQuestion" else "pre"
    elif event == "PostToolUse":
        result = data.get("tool_response")
        error = isinstance(result, dict) and result.get("is_error") is True
        kind = "failure" if error else "post"
    elif event == "Notification":
        kind = NOTICES.get(data.get("notification_type"))
    elif event == "Stop":
        kind = "stop"
    else:
        return None
    if not kind:
        return None
    return [kind, fingerprint(data.get("session_id")), fingerprint(data.get("tool_use_id"))]


@dataclass
class Session:
    last: float
    waiting: dict = field(default_factory=dict)
    returned: dict = field(default_factory=dict)
    error_until: float = 0


class Display:
    # 缺少结束通知时自动待机。长任务的每次工具活动都会续期。
    TIMEOUT = 30 * 60
    SUCCESS = 4.0
    STOP_GRACE = 0.45

    def __init__(self):
        self.sessions = {}
        self.ended = {}
        self.success_at = float("-inf")
        self.success_shown = False
        self.error_until = 0

    def connected(self, now):
        # 首次扫描会耗时数秒。短任务在连接期间结束时，补足一次完成动画。
        if self.success_shown:
            self.success_at = float("-inf")
        elif not self.sessions and 0 <= now - self.success_at < 15:
            self.success_at = now

    def update(self, message, now):
        kind, sid, tool = message
        self.expire(now)
        # Stop 与异步完成通知属于同一轮。新一轮优先于上一轮迟到的通知。
        if kind in ("done", "stop"):
            previous = self.ended.get(sid)
            if previous and (sid not in self.sessions or
                             (kind == "done" and previous[1] == "stop" and now - previous[0] < 2)):
                return
            self.ended[sid] = (now, kind)
            previous_session = self.sessions.pop(sid, None)
            if not self.sessions:
                self.success_shown = False
                self.success_at = now + (self.STOP_GRACE if kind == "stop" else 0)
                if previous_session and previous_session.error_until > now:
                    self.success_at = float("-inf")
                    self.error_until = previous_session.error_until
            return
        if kind in ("confirm", "ask", "post", "failure") and sid in self.ended and sid not in self.sessions:
            return

        self.success_at = float("-inf")
        self.error_until = 0
        if kind == "start":
            self.sessions[sid] = Session(now)
            return
        session = self.sessions.setdefault(sid, Session(now))
        session.last = now
        if kind in DISPLAY:
            if tool and tool in session.returned:
                return
            if session.waiting.get(tool) != "ask":
                session.waiting[tool] = kind
        elif kind in ("post", "failure"):
            if tool:
                session.returned[tool] = now
                session.waiting.pop(tool, None)
                session.waiting.pop("", None)
            else:
                session.waiting.clear()
            session.error_until = now + 2.5 if kind == "failure" else 0
        elif kind == "pre":
            session.error_until = 0
            session.waiting.pop("", None)

    def expire(self, now):
        self.ended = {k: v for k, v in self.ended.items() if now - v[0] < 60}
        self.sessions = {k: s for k, s in self.sessions.items() if now - s.last < self.TIMEOUT}
        for s in self.sessions.values():
            s.returned = {k: v for k, v in s.returned.items() if now - v < 60}

    def mode(self, now):
        self.expire(now)
        needs = {kind for s in self.sessions.values() for kind in s.waiting.values()}
        for kind, mode in DISPLAY.items():
            if kind in needs:
                return mode
        if any(s.error_until > now for s in self.sessions.values()) or self.error_until > now:
            return "error"
        if self.sessions or now < self.success_at:
            return "working"
        if now < self.success_at + self.SUCCESS:
            return "success"
        return "idle"
