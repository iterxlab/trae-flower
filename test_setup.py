"""[INPUT]: 临时 hooks.json 与虚构的安装路径。
[OUTPUT]: 验证重复安装、精确卸载、保留外部命令和原件。
[POS]: 仅测试配置合并，不启动蓝牙、登录服务或 Trae。
[PROTOCOL]: 变更时更新此头部，然后检查 CLAUDE.md
"""
import json
from pathlib import Path
import shlex
import tempfile
import unittest

from setup_flower import EVENTS, hook_command, merge_hooks, save_config


class SetupTests(unittest.TestCase):
    command = "/private/venv/python -I -S /private/hook.py"

    def test_fresh_home(self):
        self.assertIsNone(merge_hooks(None, self.command, False))
        config = json.loads(merge_hooks(None, self.command, True))
        self.assertEqual(config["version"], 1)
        self.assertEqual(set(config["hooks"]), set(EVENTS))

    def test_round_trip(self):
        existing = {"version": 1, "other": 1, "hooks": {
            "Stop": [{"hooks": [{"type": "command", "command": "/different/hook.py"}]}],
            "SessionStart": [{"hooks": [{"command": "echo OK"}]}],
        }}
        raw = json.dumps(existing).encode()
        first = merge_hooks(raw, self.command, True)
        self.assertEqual(merge_hooks(first, self.command, True), first)
        hooks = json.loads(first)["hooks"]
        for event in EVENTS:
            self.assertEqual(hooks[event][-1]["hooks"][0]["command"], self.command)
        removed = merge_hooks(first, self.command, False)
        self.assertEqual(json.loads(removed), existing)
        self.assertEqual(merge_hooks(raw, self.command, False), raw)

    def test_keep_foreign_jobs(self):
        other = {"type": "command", "command": self.command + " --log"}
        group = {"matcher": "*", "hooks": [other, {"command": self.command}]}
        raw = json.dumps({"hooks": {"Stop": [group]}}).encode()
        result = json.loads(merge_hooks(raw, self.command, False))
        self.assertEqual(result["hooks"]["Stop"], [{"matcher": "*", "hooks": [other]}])

    def test_bad_input(self):
        for raw in (b"", b"{", b'{"version":2,"hooks":{}}', b'{"hooks":{"Stop":{}}}',
                    b'{"hooks":{"Notification":[{"hooks":[123]}]}}', b'{"hooks":{},"hooks":{}}'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                merge_hooks(raw, self.command, True)

    def test_backup_exact_bytes_and_no_clobber(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "hooks.json"
            original = b'\xef\xbb\xbf{"hooks": {}}\r\n'
            path.write_bytes(original)
            ready = merge_hooks(original, self.command, True)
            save_config(path, original, ready)
            save_config(path, ready, ready)
            self.assertEqual([p.read_bytes() for p in path.parent.glob("*.bak")], [original])
            path.write_bytes(b"edited")
            with self.assertRaises(RuntimeError):
                save_config(path, ready, original)
            self.assertEqual(path.read_bytes(), b"edited")

    def test_path_quoting(self):
        python = "/Users/O'Neil $X/bin/python"
        script = "/Users/O'Neil $X/hook.py"
        self.assertEqual(shlex.split(hook_command(python, script, False)), [python, "-I", "-S", script])
        self.assertEqual(hook_command(r"C:\O'Neil\python.exe", r"C:\$X Y\hook.py", True),
                         r"& 'C:\O''Neil\python.exe' -I -S 'C:\$X Y\hook.py'")


if __name__ == "__main__":
    unittest.main()
