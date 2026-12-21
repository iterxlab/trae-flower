# TRAE 小花蓝牙上位机

Web Bluetooth + Python 3.10+ + Bleak 3.1.0

index.html 供手动直连。自动联动由 TRAE CN 触发，两个入口分时使用同一块灯板。
蓝牙服务、状态字段和帧长度见 README.md。网页与 Python 共用同一协议。

- README.md 说明连接、安装、故障排查、隐私与卸载。
- index.html 用户点击后查找蓝牙服务。串行读写命令、状态和两段锁存灯帧。
- [assets/](assets/CLAUDE.md) 保存离线预览和控制界面截图。
- 安装.command 在 macOS 选择 Python 并启动安装器。
- install.cmd 在 Windows 选择 Python 并启动安装器。
- 演示.command 请求 macOS 的本机服务执行一轮演示。
- demo.cmd 请求 Windows 的本机服务执行一轮演示。
- setup_flower.py 安装独立 Python 环境，合并当前用户的全局命令，维护登录启动项。
- hook.py 解析标准输入。只向本机发送事件类别和匿名标识。
- events.py 合并并行会话并决定灯板显示优先级。
- bridge.py 连接本机事件与灯板。它控制重试、演示与空闲释放。
- lamp.py 扫描、绑定、分段发送命令并读取状态和灯珠颜色。
- test_flower.py 检查多会话、设备选择、隐私边界与蓝牙应答。
- test_setup.py 检查重复安装、配置合并、备份和卸载。
- LICENSE 为 Apache 2.0 许可原文。
- .gitignore 排除本机配置、设备标识、缓存、固件与调试输出。
- .gitattributes 区分两类启动脚本的换行格式。

[PROTOCOL]: 变更时更新此头部，然后检查 CLAUDE.md
