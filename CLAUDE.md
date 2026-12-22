# TRAE 小花蓝牙上位机

Web Bluetooth + Python 3.10+ + Bleak 3.1.0

TRAE CN 全局命令和本机控制台共用一条蓝牙连接。index.html 供浏览器单独直连，需先释放蓝牙。
蓝牙服务、状态字段和帧长度见 README.md。网页与 Python 共用同一协议。

- README.md 说明连接、安装、故障排查、隐私与卸载。
- index.html 用户点击后查找蓝牙服务。串行读写命令、状态和两段锁存灯帧。
- [assets/](assets/CLAUDE.md) 保存离线预览、全局开关和实机控制台截图。
- 控制台.command 和 console.cmd 向当前用户的小花服务查询本机页面地址。
- console.html 显示蓝牙回读和等待通电状态，提供暂停重连与释放蓝牙入口。
- console_server.py 用本机 HTTP 接口接收操作，核对全局命令，区分手动试灯和后台连接，保留最近 30 条记录。
- 安装.command 在 macOS 选择 Python 并启动安装器。
- install.cmd 在 Windows 选择 Python 并启动安装器。
- 演示.command 请求 macOS 的本机服务执行一轮演示。
- demo.cmd 请求 Windows 的本机服务执行一轮演示。
- setup_flower.py 安装独立 Python 环境，合并当前用户的全局命令，维护登录启动项。
- hook.py 解析标准输入。只向本机发送事件类别和匿名标识。
- events.py 合并并行会话并决定显示优先级，防止重连重复播放完成提示。
- bridge.py 连接本机事件与灯板。它在待机时保持连接，处理断电重连、主动释放和停服取消。先响应任务，再读取两段灯帧。预览帧缺失时仍保留有效连接。
- lamp.py 区分首次选择和已绑定设备重连，分段发送命令并读取状态和灯珠颜色。
- test_startup.py 检查未绑定保护、待机连接、重新通电、释放与取消扫描。
- test_console.py 检查事件计数、任务抢占、断线清理与本机访问限制。
- test_flower.py 检查多会话、设备选择、隐私边界与蓝牙应答。
- test_setup.py 检查重复安装、配置合并、备份和卸载。
- LICENSE 为 Apache 2.0 许可原文。
- .gitignore 排除本机配置、设备标识、缓存、固件与调试输出。
- .gitattributes 区分两类启动脚本的换行格式。

[PROTOCOL]: 变更时更新此头部，然后检查 CLAUDE.md
