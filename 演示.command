#!/bin/zsh
# [INPUT]: 当前用户安装的小花服务。
# [OUTPUT]: 启动一轮本机演示，逐项打印灯板确认的状态。
# [POS]: macOS 双击入口，动画顺序由 bridge.py 维护。
# [PROTOCOL]: 变更时更新此头部，然后检查 CLAUDE.md
base="$HOME/.trae-flower"
if [[ ! -x "$base/venv/bin/python" || ! -f "$base/bridge.py" ]]; then
  echo '请先运行同目录的安装.command。'
  exit 1
fi
exec "$base/venv/bin/python" -I -u "$base/bridge.py" demo
