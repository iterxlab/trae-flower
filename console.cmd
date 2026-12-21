@echo off
setlocal
goto :start
@rem [INPUT]: 当前用户的 Python 和同目录脚本。
@rem [OUTPUT]: 打开本机联动控制台。
@rem [POS]: Windows 双击入口。跳过中文注释以兼容旧代码页。
@rem [PROTOCOL]: 变更时更新此头部，然后检查 CLAUDE.md
:start
chcp 65001 >nul 2>nul
set "base=%USERPROFILE%\.trae-flower"
if not exist "%base%\venv\Scripts\python.exe" (
  echo Please run install.cmd first.
  pause
  exit /b 1
)
"%base%\venv\Scripts\python.exe" -I -u -X utf8 "%base%\bridge.py" console
set "result=%errorlevel%"
if not %result%==0 pause
exit /b %result%
