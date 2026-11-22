"""结构化日志核心。

只依赖标准库，提供：
- 日志级别常量与级别名规范化；
- 子进程无级别文本行的级别判定；
- LogStore：级别过滤 + 内存环形缓冲 + 按日期切割落盘 + 结构化查询 + 控制台镜像。

文件名刻意不叫 logging.py，避免遮蔽标准库 logging。
"""

from __future__ import annotations

import re
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path

LEVEL_ORDER = ("DEBUG", "INFO", "WARN", "ERROR")
LEVEL_VALUE = {"DEBUG": 10, "INFO": 20, "WARN": 30, "ERROR": 40}

# 子进程行级别判定的关键词（ERROR 优先于 WARN）
_ERROR_MARKS = ("traceback", "[错误]", "失败", "error")
_WARN_MARKS = ("[停止]", "[超时]", "[警告]", "异常")

# 落盘行格式的解析正则
_LINE_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3}) (\w+)\s+\[([^\]]*)\] (.*)$"
)


def normalize_level(name: str) -> str | None:
    """把级别名规范成大写并校验，非法返回 None。"""
    if not isinstance(name, str):
        return None
    level = name.strip().upper()
    return level if level in LEVEL_VALUE else None


def classify_child_line(line: str) -> str:
    """把子进程无级别纯文本行判定为 INFO/WARN/ERROR。"""
    text = (line or "").lower()
    if any(mark in text for mark in _ERROR_MARKS):
        return "ERROR"
    if any(mark in text for mark in _WARN_MARKS):
        return "WARN"
    return "INFO"


def _format_time(ts: float) -> str:
    """把 Unix 时间戳格式化为 YYYY-MM-DD HH:MM:SS.mmm。"""
    dt = datetime.fromtimestamp(ts)
    return dt.strftime("%Y-%m-%d %H:%M:%S") + ".{:03d}".format(dt.microsecond // 1000)


def _format_line(rec: dict) -> str:
    """按固定格式拼一行日志文本。"""
    return "{} {:<5} [{}] {}".format(
        rec["time"], rec["level"], rec["source"], rec["msg"]
    )


def _parse_time(text: str) -> float:
    """把行内时间字段解析回 Unix 时间戳。"""
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S.%f").timestamp()


class LogStore:
    """线程安全的结构化日志存储。"""

    def __init__(
        self,
        log_dir: Path,
        level: str = "INFO",
        buffer_size: int = 5000,
        console: bool = True,
    ) -> None:
        self._dir = Path(log_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._level = normalize_level(level) or "INFO"
        self._buffer = deque(maxlen=buffer_size)
        self._lock = threading.Lock()
        self._console = console
        self._seq = 0
        self._fh = None
        self._fh_date = ""

    @property
    def level(self) -> str:
        """当前记录级别。"""
        with self._lock:
            return self._level

    def allow(self, level: str) -> bool:
        """判断该级别是否达到当前阈值。"""
        normalized = normalize_level(level) or "INFO"
        with self._lock:
            return LEVEL_VALUE[normalized] >= LEVEL_VALUE[self._level]

    def record(
        self, level: str, msg: str, source: str = "gui", ts: float | None = None
    ) -> bool:
        """记录一条日志，返回是否被接受。"""
        normalized = normalize_level(level) or "INFO"
        when = time.time() if ts is None else ts
        text = str(msg).replace("\r", " ").replace("\n", " ")
        time_text = _format_time(when)

        with self._lock:
            if LEVEL_VALUE[normalized] < LEVEL_VALUE[self._level]:
                return False
            self._seq += 1
            rec = {
                "seq": self._seq,
                "ts": when,
                "time": time_text,
                "level": normalized,
                "source": source,
                "msg": text,
            }
            self._buffer.append(rec)
            line = _format_line(rec)
            self._write_locked(when, line)
            if self._console:
                print(line, flush=True)
        return True

    def _write_locked(self, ts: float, line: str) -> None:
        """按记录日期写入对应文件，日期变化时切换句柄。"""
        date_text = datetime.fromtimestamp(ts).strftime("%Y%m%d")
        if self._fh is None or date_text != self._fh_date:
            if self._fh is not None:
                self._fh.close()
                self._fh = None
            self._fh = open(
                self._dir / "boss_gui_{}.log".format(date_text),
                "a",
                encoding="utf-8",
            )
            self._fh_date = date_text
        self._fh.write(line + "\n")
        self._fh.flush()

    def query(
        self,
        level: str | None = None,
        keyword: str = "",
        start: float | None = None,
        end: float | None = None,
        since: int = 0,
        limit: int = 200,
    ) -> list[dict]:
        """查询内存缓冲，按 seq 升序取前 limit 条。"""
        min_value = 0
        if level is not None:
            normalized = normalize_level(level)
            if normalized is not None:
                min_value = LEVEL_VALUE[normalized]
        key = (keyword or "").lower()

        with self._lock:
            items = [dict(rec) for rec in self._buffer]
        result = []
        for rec in items:
            if rec["seq"] <= since:
                continue
            if LEVEL_VALUE[rec["level"]] < min_value:
                continue
            if key and key not in rec["msg"].lower():
                continue
            if start is not None and rec["ts"] < start:
                continue
            if end is not None and rec["ts"] > end:
                continue
            result.append(rec)
        result.sort(key=lambda rec: rec["seq"])
        return result[:limit]

    def query_file(
        self,
        date: str,
        level: str | None = None,
        keyword: str = "",
        start: float | None = None,
        end: float | None = None,
        limit: int = 200,
    ) -> list[dict]:
        """从指定日期的落盘文件回读，取最后 limit 条。"""
        path = self._dir / "boss_gui_{}.log".format(date.replace("-", ""))
        if not path.exists():
            return []

        min_value = 0
        if level is not None:
            normalized = normalize_level(level)
            if normalized is not None:
                min_value = LEVEL_VALUE[normalized]
        key = (keyword or "").lower()

        result = []
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for lineno, raw in enumerate(fh, start=1):
                match = _LINE_RE.match(raw.rstrip("\n"))
                if not match:
                    continue
                time_text, level_text, source, msg = match.groups()
                if LEVEL_VALUE.get(level_text, 0) < min_value:
                    continue
                if key and key not in msg.lower():
                    continue
                ts = _parse_time(time_text)
                if start is not None and ts < start:
                    continue
                if end is not None and ts > end:
                    continue
                result.append(
                    {
                        "seq": lineno,
                        "ts": ts,
                        "time": time_text,
                        "level": level_text,
                        "source": source,
                        "msg": msg,
                    }
                )
        return result[-limit:]

    def next_seq(self) -> int:
        """返回下一个将要分配的序号。"""
        with self._lock:
            return self._seq + 1

    def set_level(self, level: str) -> bool:
        """调整记录级别，非法级别返回 False 且保持不变。"""
        normalized = normalize_level(level)
        if normalized is None:
            return False
        with self._lock:
            self._level = normalized
        return True

    def close(self) -> None:
        """关闭文件句柄；之后再次记录会按需重新打开。"""
        with self._lock:
            if self._fh is not None:
                self._fh.close()
                self._fh = None
                self._fh_date = ""
