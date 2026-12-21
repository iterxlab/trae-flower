@echo off
setlocal
goto :start
@rem [INPUT]: 当前用户的 Python 和同目录脚本。
@rem [OUTPUT]: 为当前用户安装或移除小花联动。
@rem [POS]: Windows 双击入口。跳过中文注释以兼容旧代码页。
@rem [PROTOCOL]: 变更时更新此头部，然后检查 CLAUDE.md
:start
chcp 65001 >nul 2>nul
where py >nul 2>nul
if errorlevel 1 (
    python -I -X utf8 "%~dp0setup_flower.py" %*
) else (
    py -3 -I -X utf8 "%~dp0setup_flower.py" %*
)
set "result=%errorlevel%"
if "%~1"=="" pause
exit /b %result%
