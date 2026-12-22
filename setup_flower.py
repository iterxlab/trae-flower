"""[INPUT]: 同目录联动源码、当前用户的 Trae CN 配置和登录启动项。
[OUTPUT]: 安装本机控制台或卸载全局小花联动，改写配置前保留原件。
[POS]: 仅负责本机部署。事件过滤和蓝牙连接由独立进程承担。
[PROTOCOL]: 变更时更新此头部，然后检查 CLAUDE.md
"""
import argparse
import json
import os
from pathlib import Path
import plistlib
import shlex
import subprocess
import sys
import tempfile
import time

ROOT = Path.home() / ".trae-flower"
CONFIG = Path.home() / ".trae-cn" / "hooks.json"
LABEL = "ai.iterx.trae-flower"
WINDOWS = sys.platform == "win32"
PYTHON = ROOT / "venv" / ("Scripts/python.exe" if WINDOWS else "bin/python")
EVENTS = ("UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop", "Notification")
SOURCES = ("hook.py", "bridge.py", "lamp.py", "events.py", "setup_flower.py", "console_server.py", "console.html")


# ---- Trae 全局配置。只认本工具的完整命令，保留同组其他命令。 ----
def hook_command(python, script, windows):
    if windows:
        # Trae CN 在 Windows 默认用 PowerShell。单引号内不展开变量。
        def quote(value):
            return "'" + str(value).replace("'", "''") + "'"
        return f"& {quote(python)} -I -S {quote(script)}"
    return shlex.join([str(python), "-I", "-S", str(script)])


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("全局配置含重复字段，请先检查 hooks.json。")
    return fields


def merge_hooks(raw, command, install):
    if raw is None:
        if not install:
            return None
        original = {"version": 1, "hooks": {}}
    else:
        original = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_fields)
    if not isinstance(original, dict) or original.get("version", 1) != 1 or not isinstance(original.get("hooks"), dict):
        raise ValueError("全局配置格式不符，请检查 hooks.json。")
    hooks = original["hooks"].copy()
    for event in EVENTS:
        groups = hooks.get(event, [])
        if not isinstance(groups, list):
            raise ValueError(f"{event} 的命令组格式不符。")
        keep = []
        for group in groups:
            if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
                raise ValueError(f"{event} 的 hooks 格式不符。")
            jobs = []
            for job in group["hooks"]:
                if not isinstance(job, dict):
                    raise ValueError(f"{event} 的命令格式不符。")
                if job.get("type", "command") != "command" or job.get("command") != command:
                    jobs.append(job)
            if jobs or not group["hooks"]:
                keep.append({**group, "hooks": jobs})
        if install:
            keep.append({"hooks": [{"type": "command", "command": command, "timeout": 2}]})
        if keep:
            hooks[event] = keep
        elif groups:
            del hooks[event]
    if hooks == original["hooks"]:
        return raw
    return (json.dumps({**original, "hooks": hooks}, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode()


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    f = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    temp = Path(f.name)
    try:
        with f:
            f.write(data)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def save_config(path, original, updated):
    if original == updated:
        return
    if path.is_symlink() or (path.read_bytes() if path.exists() else None) != original:
        raise RuntimeError("全局配置是软链接或已被其他程序修改，保留原件。")
    if original is not None:
        backup = path.with_name(f"hooks.json.trae-flower-{time.time_ns()}.bak")
        atomic_write(backup, original)
        print(f"已备份到 {backup}")
    atomic_write(path, updated)


# ---- 私有 Python 环境。只安装预编译依赖。 ----
def prepare():
    source = Path(__file__).resolve().parent
    files = {name: (source / name).read_bytes() for name in SOURCES}
    ROOT.mkdir(mode=0o700, exist_ok=True)
    if not PYTHON.is_file():
        subprocess.run([sys.executable, "-I", "-m", "venv", ROOT / "venv"], check=True)
    check = "import sys, bleak, importlib.metadata as m; sys.exit(m.version('bleak') != '3.1.0')"
    if subprocess.run([PYTHON, "-I", "-c", check], stderr=subprocess.DEVNULL).returncode:
        subprocess.run([PYTHON, "-I", "-m", "pip", "install", "--only-binary=:all:", "bleak==3.1.0"], check=True)
    for name, data in files.items():
        atomic_write(ROOT / name, data)


def control(action):
    # Windows 重定向输出时可能使用系统代码页，固定 UTF-8 读取中文状态。
    return subprocess.run([PYTHON, "-I", "-X", "utf8", ROOT / "bridge.py", action],
                          timeout=8, capture_output=True)


def running():
    if not PYTHON.is_file() or not (ROOT / "bridge.py").is_file():
        return False
    return control("status").returncode == 0


def wait_service(expected):
    deadline = time.monotonic() + 10
    while running() != expected:
        if time.monotonic() >= deadline:
            raise RuntimeError("请检查小花服务的启动或停止状态。")
        time.sleep(0.25)


def mac_service(install):
    plist = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
    domain = f"gui/{os.getuid()}"
    args = [str(PYTHON), "-I", "-u", str(ROOT / "bridge.py")]
    loaded = subprocess.run(["launchctl", "print", f"{domain}/{LABEL}"], capture_output=True).returncode == 0
    if plist.exists():
        previous = plistlib.loads(plist.read_bytes())
        if previous.get("Label") != LABEL or previous.get("ProgramArguments") != args:
            raise RuntimeError("同名启动项指向其他程序，保留原件。")
    elif loaded:
        raise RuntimeError("同名服务已加载，无法确认来源。")
    if loaded:
        subprocess.run(["launchctl", "bootout", f"{domain}/{LABEL}"], check=True)
        wait_service(False)
    if install:
        settings = {"Label": LABEL, "ProgramArguments": args, "RunAtLoad": True,
                    "KeepAlive": {"SuccessfulExit": False}, "WorkingDirectory": str(ROOT)}
        atomic_write(plist, plistlib.dumps(settings))
        subprocess.run(["launchctl", "bootstrap", domain, plist], check=True)
    else:
        plist.unlink(missing_ok=True)


def windows_service(install):
    import winreg
    args = [str(PYTHON.with_name("pythonw.exe")), "-I", "-u", str(ROOT / "bridge.py")]
    command = subprocess.list2cmdline(args)
    key = r"Software\Microsoft\Windows\CurrentVersion\Run"
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as run:
        try:
            existing, _ = winreg.QueryValueEx(run, LABEL)
        except FileNotFoundError:
            existing = None
        if existing is not None and existing != command:
            raise RuntimeError("同名启动项指向其他程序，保留原件。")
        if running():
            control("stop").check_returncode()
            wait_service(False)
        if install:
            winreg.SetValueEx(run, LABEL, 0, winreg.REG_SZ, command)
            subprocess.Popen(args, cwd=ROOT, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif existing is not None:
            winreg.DeleteValue(run, LABEL)


def main():
    parser = argparse.ArgumentParser(description="在当前用户的全部 Trae CN 工程中启用小花联动")
    parser.add_argument("action", choices=("install", "uninstall"), nargs="?", default="install")
    install = parser.parse_args().action == "install"
    if sys.version_info < (3, 10) or sys.platform not in ("darwin", "win32"):
        raise RuntimeError("请在 macOS 或 Windows 上使用 Python 3.10 或更新版本。")
    if CONFIG.is_symlink() or ROOT.is_symlink():
        raise RuntimeError("安装目录或全局配置是软链接，保留原件。")
    raw = CONFIG.read_bytes() if CONFIG.exists() else None
    command = hook_command(PYTHON, ROOT / "hook.py", WINDOWS)
    updated = merge_hooks(raw, command, install)
    if install:
        prepare()
    service = windows_service if WINDOWS else mac_service
    service(install)
    wait_service(install)
    save_config(CONFIG, raw, updated)
    if install:
        print("小花服务已启动。TRAE CN 的开关需单独启用。")
        print("打开 TRAE CN 设置 → Hooks → 全局，核对并打开「已配置的 Hooks」。")
        launcher = "console.cmd" if WINDOWS else "控制台.command"
        print(f"双击 {launcher}，首次使用时点「连接小花」。下次通电会自动连接这块灯板。")
        print("在 TRAE 中发起新任务，检查事件数和灯板回执。")
    else:
        print(f"已移除小花启动项和全局命令。保留本机文件 {ROOT}。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        sys.exit(f"操作未完成，请检查提示。{error}")
