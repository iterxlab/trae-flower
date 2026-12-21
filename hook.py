# [INPUT]: TRAE 传入的标准输入与本机联动服务的通信地址。
# [OUTPUT]: 一个发往本机的状态消息。标准输出保持为空，灯板离线也正常退出。
# [POS]: 全局 Hook 入口，不加载蓝牙库，不等设备应答。
# [PROTOCOL]: 变更时更新此头部，然后检查 CLAUDE.md
import json
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from events import extract


def send(message, root=ROOT):
    endpoint = json.loads((root / "endpoint.json").read_text(encoding="utf-8"))
    packet = json.dumps([endpoint["key"], message]).encode()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
        client.setblocking(False)
        client.sendto(packet, ("127.0.0.1", endpoint["port"]))


if __name__ == "__main__":
    try:
        # 大段工具输出没有显示价值，限制单次解析的内存开销。
        event = extract(json.loads(sys.stdin.buffer.read(8 * 1024 * 1024)))
        if event:
            send(event)
    except (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError):
        pass
