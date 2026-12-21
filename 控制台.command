#!/bin/zsh
# [INPUT]: 当前用户安装的小花服务。
# [OUTPUT]: 打开本机联动控制台。
# [POS]: macOS 双击入口，端口由运行中的小花服务提供。
# [PROTOCOL]: 变更时更新此头部，然后检查 CLAUDE.md
base="$HOME/.trae-flower"
if [[ ! -x "$base/venv/bin/python" || ! -f "$base/bridge.py" ]]; then
  echo '请先运行同目录的安装.command。'
  exit 1
fi
exec "$base/venv/bin/python" -I -u "$base/bridge.py" console
