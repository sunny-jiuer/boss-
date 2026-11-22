"""BOSS 岗位侦察台 —— 本地网页 GUI 后端。

设计原则：
- 不新增依赖，全部用 Python 标准库；
- 不重写采集逻辑，直接以子进程运行 scripts/run_daily.py，实时转发其输出；
- 单进程内维护采集进程状态、日志缓冲、登录态，供前端轮询。

启动：.venv\\Scripts\\python.exe gui\\server.py
默认地址：http://127.0.0.1:8765
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config import settings  # noqa: E402
from gui.logcore import (  # noqa: E402
    LEVEL_ORDER,
    LogStore,
    classify_child_line,
    normalize_level,
)
from src import control  # noqa: E402

GUI_DIR = ROOT / "gui"
PYTHON = sys.executable
RUN_SCRIPT = "scripts/run_daily.py"
DEFAULT_PORT = 8765
CREATE_NO_WINDOW = 0x08000000

# 历史运行记录只接受这一种文件名，既限定范围也挡住路径穿越
RUN_FILE_RE = re.compile(r"^run_\d{8}\.json$")

# 进程内唯一的结构化日志仓库：落盘 + 环形缓冲 + 控制台镜像
LOG = LogStore(settings.GUI_LOG_DIR, settings.GUI_LOG_LEVEL, settings.GUI_LOG_BUFFER)


def _parse_ts(text: str, is_end: bool = False) -> float | None:
    """解析时间参数为 Unix 时间戳；只有日期时按天/整天补全，失败返回 None。"""
    text = (text or "").strip()
    if not text:
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").timestamp()
    except ValueError:
        pass
    try:
        day = datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        return None
    if is_end:
        day = day.replace(hour=23, minute=59, second=59, microsecond=999999)
    return day.timestamp()


def _kill_tree(pid: int) -> None:
    """连同 patchright 启动的 msedge 一起结束，否则 profile 锁不会释放。"""
    subprocess.run(
        ["taskkill", "/PID", str(pid), "/T", "/F"],
        capture_output=True,
        creationflags=CREATE_NO_WINDOW,
    )


# 登录检测：打开可见窗口，未登录时保持窗口等待扫码，不再一闪而过
LOGIN_CHECK = (
    "import sys; sys.path.insert(0, '.');"
    "from src.browser import BossSession;"
    "\nwith BossSession(headless=False) as s:\n"
    "    s.open_search('AI Agent 开发')\n"
    "    ok = s.wait_for_login(timeout=180)\n"
    "    print('LOGIN_STATE=' + ('logged_in' if ok else s.login_state()), flush=True)\n"
)
LOGIN_CHECK_TIMEOUT = 240


def _child_env() -> dict:
    """干净的子进程环境：清掉可能污染 venv 的 PYTHONHOME/PYTHONPATH。"""
    env = dict(os.environ)
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


class Runner:
    """采集进程与日志的唯一持有者，所有状态经锁保护。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.proc: subprocess.Popen | None = None
        self.lines: list[str] = []
        self.login_state = "unknown"  # unknown / logged_out / logged_in / timeout
        self.exit_code: int | None = None
        self.started_at: float | None = None
        self.checking = False
        self._stopping = False
        self._check_proc: subprocess.Popen | None = None

    # ---------- 内部 ----------

    def _running_unlocked(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _update_login_unlocked(self, line: str) -> None:
        if "[需要登录]" in line:
            self.login_state = "logged_out"
        elif "[登录状态]" in line and "已登录" in line:
            self.login_state = "logged_in"
        elif "[登录超时]" in line:
            self.login_state = "timeout"
        elif "登录态：logged_in" in line:
            self.login_state = "logged_in"

    def _pump(self, proc: subprocess.Popen) -> None:
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = raw.rstrip("\n")
            accepted = LOG.record(classify_child_line(line), line, "child")
            with self._lock:
                # 登录态解析必须跑在所有原始行上，不能被级别过滤影响
                self._update_login_unlocked(line)
                if accepted:
                    self.lines.append(line)
        proc.wait()
        with self._lock:
            self.exit_code = proc.returncode
        level = "INFO" if proc.returncode == 0 else "WARN"
        LOG.record(level, f"[采集] 子进程退出，返回码 {proc.returncode}")

    # ---------- 对外 ----------

    def is_running(self) -> bool:
        with self._lock:
            return self._running_unlocked()

    def start(self) -> bool:
        with self._lock:
            # 检测登录也会拉起 Edge 并占用 data/profile，必须一起互斥
            if self._running_unlocked() or self.checking or self._stopping:
                return False
            control.clear_stop()
            self.lines = []
            self.exit_code = None
            self.login_state = "unknown"
            self.started_at = time.time()
            self.proc = subprocess.Popen(
                [PYTHON, "-u", RUN_SCRIPT],
                cwd=str(ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=_child_env(),
            )
            threading.Thread(target=self._pump, args=(self.proc,), daemon=True).start()
        LOG.record("INFO", "[控制] 启动采集")
        return True

    def stop(self) -> bool:
        """两级停止：先协作退出保住登录态，30 秒内没退再结束整棵进程树。"""
        with self._lock:
            proc = self.proc
            if proc is not None and proc.poll() is not None:
                proc = None
            if proc is None:
                proc = self._check_proc
            if proc is None or proc.poll() is not None:
                return False
            self._stopping = True
        control.request_stop()
        threading.Thread(target=self._finish_stop, args=(proc,), daemon=True).start()
        LOG.record("INFO", "[控制] 请求停止采集")
        return True

    def _finish_stop(self, proc: subprocess.Popen) -> None:
        # 协作停止要等在途 LLM 批次收尾，30 秒没退才强杀；强杀会丢未刷盘的 cookie
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            LOG.record("WARN", "[停止] 协作停止超时，强制结束进程树")
            _kill_tree(proc.pid)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        finally:
            with self._lock:
                self._stopping = False

    def shutdown(self) -> None:
        """服务退出时清理仍在跑的采集进程树，避免留下孤儿 Edge。"""
        with self._lock:
            proc = self.proc
        if proc is not None and proc.poll() is None:
            _kill_tree(proc.pid)

    def check_login(self) -> bool:
        """打开可见的 Edge 等扫码：已登录立即返回，未登录则窗口保持到登录或取消。"""
        with self._lock:
            if self._running_unlocked() or self.checking or self._stopping:
                return False
            self.checking = True
            self.login_state = "unknown"
            self.lines = []
            control.clear_stop()
            proc = subprocess.Popen(
                [PYTHON, "-u", "-c", LOGIN_CHECK],
                cwd=str(ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=_child_env(),
            )
            self._check_proc = proc
        # 兜底：页面加载卡死等极端情况下也要按时收尾
        threading.Timer(
            LOGIN_CHECK_TIMEOUT,
            lambda: _kill_tree(proc.pid) if proc.poll() is None else None,
        ).start()
        threading.Thread(target=self._pump_check, args=(proc,), daemon=True).start()
        LOG.record("INFO", "[控制] 打开浏览器检测登录")
        return True

    def _pump_check(self, proc: subprocess.Popen) -> None:
        state = "unknown"
        assert proc.stdout is not None
        try:
            for raw in proc.stdout:
                line = raw.rstrip("\n")
                accepted = LOG.record(classify_child_line(line), line, "child")
                with self._lock:
                    self._update_login_unlocked(line)
                    if accepted:
                        self.lines.append(line)
                    if line.startswith("LOGIN_STATE="):
                        state = line.split("=", 1)[1].strip() or "unknown"
        finally:
            with self._lock:
                if state != "unknown":
                    self.login_state = state
                self.checking = False
                self._check_proc = None

    def snapshot(self) -> dict:
        with self._lock:
            running = self._running_unlocked()
            elapsed = (
                round(time.time() - self.started_at, 1)
                if self.started_at and running
                else None
            )
            return {
                "running": running,
                "stopping": self._stopping,
                "login_state": self.login_state,
                "checking": self.checking,
                "exit_code": self.exit_code,
                "started_at": self.started_at,
                "elapsed": elapsed,
                "lines_count": len(self.lines),
            }

    def logs(self, since: int) -> dict:
        with self._lock:
            total = len(self.lines)
            if since < 0 or since > total:
                since = 0  # 服务端重置过日志缓冲，从头给
            return {"lines": self.lines[since:], "next": total}


def load_history(limit: int = 30) -> list[dict]:
    """读取 logs/run_*.json，倒序返回历次运行汇总。"""
    out: list[dict] = []
    for path in sorted((ROOT / "logs").glob("run_*.json"), reverse=True)[:limit]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        out.append(
            {
                "file": path.name,
                "started": data.get("started", ""),
                "finished": data.get("finished", ""),
                "elapsed_seconds": data.get("elapsed_seconds", 0),
                "total_accepted": data.get("total_accepted", 0),
                "directions": [
                    {
                        "direction": d.get("direction", ""),
                        "quota": d.get("quota", 0),
                        "accepted": d.get("counters", {}).get("accepted", 0),
                    }
                    for d in data.get("directions", [])
                ],
            }
        )
    return out


RUNNER = Runner()


def delete_history(files: list) -> dict:
    """删除 logs 下指定的运行记录文件，逐项返回结果。

    只接受 run_YYYYMMDD.json 这一种命名，且解析后的父目录必须就是 logs 根目录，
    防止通过构造路径删除 logs 之外的文件。不触碰 data/jobs.db 去重库。
    """
    log_root = settings.LOG_DIR.resolve()
    deleted: list[str] = []
    missing: list[str] = []
    failed: list[dict] = []
    for name in files:
        if not isinstance(name, str) or not RUN_FILE_RE.match(name):
            failed.append({"file": str(name), "reason": "文件名不符合 run_YYYYMMDD.json"})
            continue
        try:
            datetime.strptime(name[4:12], "%Y%m%d")
        except ValueError:
            failed.append({"file": name, "reason": "日期不合法"})
            continue
        path = (log_root / name).resolve()
        if path.parent != log_root:
            failed.append({"file": name, "reason": "路径越界"})
            continue
        if not path.exists():
            missing.append(name)
            continue
        try:
            path.unlink()
        except OSError as exc:
            failed.append({"file": name, "reason": str(exc)})
            continue
        deleted.append(name)
    return {"ok": not failed, "deleted": deleted, "missing": missing, "failed": failed}


class Handler(BaseHTTPRequestHandler):
    server_version = "BossRecon/1.0"

    # ---------- 工具 ----------

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj: dict | list, status: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def log_message(self, fmt: str, *args) -> None:  # 静默默认访问日志
        pass

    # ---------- 路由 ----------

    def do_GET(self) -> None:
        try:
            self._handle_get()
        except Exception as exc:
            LOG.record(
                "ERROR",
                "[HTTP] {} {} 处理失败：{}\n{}".format(
                    self.command, self.path, exc, traceback.format_exc()
                ),
            )
            self._json({"error": "internal error"}, 500)

    def do_POST(self) -> None:
        try:
            self._handle_post()
        except Exception as exc:
            LOG.record(
                "ERROR",
                "[HTTP] {} {} 处理失败：{}\n{}".format(
                    self.command, self.path, exc, traceback.format_exc()
                ),
            )
            self._json({"error": "internal error"}, 500)

    def _handle_get(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        if path in ("/", "/index.html"):
            html = (GUI_DIR / "index.html").read_bytes()
            self._send(200, html, "text/html; charset=utf-8")
        elif path == "/api/state":
            self._json(RUNNER.snapshot())
        elif path == "/api/logs":
            qs = parse_qs(parsed.query)
            since = int(qs.get("since", ["0"])[0] or 0)
            self._json(RUNNER.logs(since))
        elif path == "/api/logs/query":
            self._handle_logs_query(parse_qs(parsed.query))
        elif path == "/api/log-level":
            self._json({"level": LOG.level, "levels": list(LEVEL_ORDER)})
        elif path == "/api/history":
            self._json(load_history())
        else:
            LOG.record("WARN", f"[HTTP] 404 {self.command} {self.path}")
            self._json({"error": "not found"}, 404)

    def _handle_logs_query(self, qs: dict) -> None:
        """按 spec 过滤日志；任一参数非法直接 400。"""
        level: str | None = None
        level_raw = qs.get("level", [None])[0]
        if level_raw is not None:
            level = normalize_level(level_raw)
            if level is None:
                self._json({"error": f"非法级别：{level_raw}"}, 400)
                return

        date_raw = qs.get("date", [None])[0]
        if date_raw is not None:
            try:
                datetime.strptime(date_raw.strip(), "%Y-%m-%d")
            except (AttributeError, ValueError):
                self._json({"error": "date 必须为 YYYY-MM-DD"}, 400)
                return

        try:
            limit = int(qs.get("limit", ["200"])[0])
            since = int(qs.get("since", ["0"])[0])
        except (TypeError, ValueError):
            self._json({"error": "limit/since 必须是整数"}, 400)
            return
        limit = max(1, min(2000, limit))

        start: float | None = None
        start_raw = qs.get("start", [None])[0]
        if start_raw is not None:
            start = _parse_ts(start_raw)
            if start is None:
                self._json({"error": "start 时间格式非法"}, 400)
                return

        end: float | None = None
        end_raw = qs.get("end", [None])[0]
        if end_raw is not None:
            end = _parse_ts(end_raw, is_end=True)
            if end is None:
                self._json({"error": "end 时间格式非法"}, 400)
                return

        keyword = qs.get("keyword", [""])[0]
        if date_raw is not None:
            items = LOG.query_file(
                date_raw.strip(),
                level=level,
                keyword=keyword,
                start=start,
                end=end,
                limit=limit,
            )
            self._json({"items": items, "next": 0})
        else:
            items = LOG.query(
                level=level,
                keyword=keyword,
                start=start,
                end=end,
                since=since,
                limit=limit,
            )
            self._json({"items": items, "next": LOG.next_seq()})

    def _read_json_body(self) -> dict | None:
        """读取并解析请求体，非法 JSON 返回 None。"""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            return None
        raw = self.rfile.read(length) if length > 0 else b""
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except (UnicodeDecodeError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def _handle_log_level(self) -> None:
        data = self._read_json_body()
        if data is None:
            self._json({"ok": False, "reason": "请求体不是合法 JSON"}, 400)
            return
        level = data.get("level")
        if not isinstance(level, str) or not LOG.set_level(level):
            self._json({"ok": False, "reason": "非法级别"}, 400)
            return
        self._json({"ok": True, "level": LOG.level})

    def _handle_history_delete(self) -> None:
        """批量删除历史运行记录；单条删除就是 files 只有一个元素。"""
        data = self._read_json_body()
        if data is None or not isinstance(data.get("files"), list):
            self._json({"ok": False, "reason": "请求体需为 {\"files\": [...]}"}, 400)
            return
        files = data["files"]
        if not files:
            self._json({"ok": False, "reason": "未指定要删除的记录"}, 400)
            return
        if len(files) > 100:
            self._json({"ok": False, "reason": "单次最多删除 100 条"}, 400)
            return
        result = delete_history(files)
        LOG.record(
            "WARN" if result["deleted"] else "INFO",
            "[历史] 删除请求 {} 条，成功 {} 条，失败 {} 条".format(
                len(files), len(result["deleted"]), len(result["failed"])
            ),
        )
        self._json(result)

    def _handle_post(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/start":
            ok = RUNNER.start()
            self._json({"ok": ok, "reason": "" if ok else "已在运行中"})
        elif path == "/api/stop":
            ok = RUNNER.stop()
            self._json({"ok": ok, "reason": "" if ok else "当前没有运行中的任务"})
        elif path == "/api/check-login":
            ok = RUNNER.check_login()
            self._json({"ok": ok, "reason": "" if ok else "任务运行中或正在检测"})
        elif path == "/api/log-level":
            self._handle_log_level()
        elif path == "/api/history/delete":
            self._handle_history_delete()
        else:
            LOG.record("WARN", f"[HTTP] 404 {self.command} {self.path}")
            self._json({"error": "not found"}, 404)


def main() -> int:
    port = DEFAULT_PORT
    for candidate in range(DEFAULT_PORT, DEFAULT_PORT + 10):
        try:
            httpd = ThreadingHTTPServer(("127.0.0.1", candidate), Handler)
            port = candidate
            break
        except OSError:
            continue
    else:
        LOG.record("ERROR", "[服务] 8765-8774 端口都被占用，无法启动")
        return 1

    url = f"http://127.0.0.1:{port}"
    LOG.record("INFO", f"[服务] 已启动：{url}")
    LOG.record("INFO", "关闭此窗口即退出服务。")
    threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        LOG.record("INFO", "[退出] 收到中断信号")
    finally:
        RUNNER.shutdown()
        httpd.server_close()
        LOG.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
