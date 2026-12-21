#!/bin/zsh
# [INPUT]: macOS 上的 Python 3.10+ 与同目录安装脚本。
# [OUTPUT]: 安装或移除当前用户的 Trae 小花联动。
# [POS]: Finder 双击入口，配置写入由 setup_flower.py 统一完成。
# [PROTOCOL]: 变更时更新此头部，然后检查 CLAUDE.md
cd -- "${0:A:h}" || exit 1
for py in /opt/homebrew/bin/python3 /usr/local/bin/python3 "$HOME/.local/bin/python3" python3; do
  if "$py" -I -c 'import sys; sys.exit(sys.version_info < (3,10))' 2>/dev/null; then
    exec "$py" -I setup_flower.py "$@"
  fi
done
echo '请先从 https://www.python.org/downloads/ 安装 Python 3.10 或更新版本。'
exit 1
