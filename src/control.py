"""运行期停止信号。

GUI 点「停止」时先写标记文件，采集进程在安全点自行退出：
这样 BossSession.__exit__ 能正常执行、把登录态刷盘；
只有协作停止超时后，GUI 才升级为结束整棵进程树。
"""

from config import settings

STOP_FILE = settings.DATA_DIR / "stop.flag"


def request_stop() -> None:
    """请求停止：下一次检查点生效。"""
    settings.ensure_dirs()
    STOP_FILE.write_text("1", encoding="utf-8")


def clear_stop() -> None:
    """每次新任务开始前清除旧标记，避免上次停止影响本次。"""
    STOP_FILE.unlink(missing_ok=True)


def should_stop() -> bool:
    return STOP_FILE.exists()
