"""浏览器会话管理：patchright + 本机 Edge。

为什么用 patchright 而不是 playwright：
    原生 Playwright 启动的 Edge 访问 BOSS 搜索页，页面加载完成后会被站点清空成 about:blank；
    换成"原生启动 Edge + CDP 接管"同样被清空。patchright 修补了 CDP 指纹泄漏，
    页面可正常渲染，所以全部页面操作由它承担，不再回退到另一个库。

为什么登录态看页面而不是看 cookie：
    cookie 字段随站点版本变化，靠不住。页面右上角是否渲染"登录/注册"是站点自己的判断结果，
    与后续能否看到完整 JD 属于同一套逻辑。

登录流程（用户要求）：
    检测到未登录 -> 明确提示 -> 等待人工登录（不自行跳过、不静默降级）-> 复检 -> 通过后才继续。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Literal

from patchright.sync_api import BrowserContext, Page, sync_playwright

from config import settings
from src import control, selectors

LoginState = Literal["logged_in", "logged_out", "unknown"]


class BossSession:
    """一个运行期内的浏览器会话，负责导航、登录态判定与快照。"""

    def __init__(self, headless: bool = False) -> None:
        self.headless = headless
        self._pw = None
        self.ctx: BrowserContext | None = None
        self.page: Page | None = None

    # ---------- 生命周期 ----------

    def __enter__(self) -> "BossSession":
        settings.ensure_dirs()
        self._pw = sync_playwright().start()
        self.ctx = self._pw.chromium.launch_persistent_context(
            user_data_dir=str(settings.PROFILE_DIR),
            channel=settings.BROWSER_CHANNEL,
            headless=self.headless,
            viewport={"width": 1440, "height": 900},
            # 默认会带 --no-sandbox，Edge 顶部因此常驻「不受支持的命令行标志」
            chromium_sandbox=True,
        )
        self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
        self.page.set_default_timeout(settings.DEFAULT_TIMEOUT_MS)
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        try:
            if self.ctx:
                self.ctx.close()
        finally:
            if self._pw:
                self._pw.stop()

    # ---------- 导航 ----------

    def search_url(self, query: str, city: str | None = None) -> str:
        from urllib.parse import quote

        params = [f"query={quote(query)}"]
        code = city if city is not None else settings.CITY_CODE
        if code:
            params.append(f"city={code}")
        return f"{settings.BASE_URL}{settings.SEARCH_PATH}?{'&'.join(params)}"

    def open_search(self, query: str, city: str | None = None) -> None:
        assert self.page is not None
        self.page.goto(
            self.search_url(query, city),
            wait_until="load",
            timeout=settings.DEFAULT_TIMEOUT_MS,
        )

    def open(self, url: str) -> None:
        assert self.page is not None
        self.page.goto(url, wait_until="load", timeout=settings.DEFAULT_TIMEOUT_MS)

    # ---------- 登录态 ----------

    def login_state(self) -> LoginState:
        """三态判定：有登录入口=未登录；有用户菜单=已登录；页面没渲染好=未知。

        判定前先等头部信号渲染一小段时间，避免页面还在加载时误判 unknown。
        """
        assert self.page is not None
        # 登录/未登录任一信号出现即可继续；3 秒还没出现不代表未登录，按文本兜底
        try:
            self.page.wait_for_selector(
                f"{selectors.LOGIN_BTN}, {selectors.USER_MENU}", timeout=3000
            )
        except Exception:
            pass
        try:
            body_len = len(self.page.inner_text("body"))
        except Exception:
            return "unknown"

        if body_len < 200:
            # 页面还没渲染出来（或被风控清空成 about:blank），不能据此判断登录状态
            return "unknown"

        if self.page.locator(selectors.LOGIN_BTN).count() > 0:
            return "logged_out"
        if self.page.locator(selectors.USER_MENU).count() > 0:
            return "logged_in"
        return "unknown"

    def wait_for_login(self, timeout: int = 300, poll: int = 5) -> bool:
        """提示用户登录并等待，直到检测到已登录或超时。

        返回 True 表示确认已登录；False 表示超时仍未登录（调用方应停止，不得继续抓取）。
        """
        assert self.page is not None

        state = self.login_state()
        if state == "logged_in":
            print("[登录状态] 已登录，无需人工处理")
            return True

        print("\n" + "=" * 60)
        print("[需要登录] 当前 BOSS 直聘未登录，无法获取完整 JD。")
        print("请在已打开的 Edge 窗口里完成扫码登录：")
        print("  1. 点右上角「登录/注册」")
        print("  2. 用 BOSS 直聘 App 扫码")
        print(f"登录完成后无需操作，脚本每 {poll} 秒自动复检，最长等 {timeout} 秒。")
        print("=" * 60 + "\n")
        self._write_login_prompt()

        # 记录主页面（搜索页）URL，登录成功后重开它确认登录态
        main_url = self.page.url

        deadline = time.time() + timeout
        last_note = 0
        unknown_streak = 0
        no_page_streak = 0
        while time.time() < deadline:
            if control.should_stop():
                print("[停止] 收到停止信号，放弃登录等待")
                return False
            time.sleep(poll)
            # Edge 被用户关掉后继续等没有任何意义，直接终止
            if self._all_pages_closed():
                print("[停止] Edge 窗口已被关闭，本次运行终止")
                return False
            # 只在业务页判态，避开登录页本身；没有业务页则保持当前页
            bp = self._pick_business_page()
            if bp is None:
                # 所有标签都停留在登录页时永远判不出结果，连续几轮后终止
                no_page_streak += 1
                if no_page_streak >= 3:
                    print("[停止] 连续 3 次找不到业务页（可能停留在登录页），本次运行终止")
                    return False
            else:
                no_page_streak = 0
                self.page = bp
                self.page.set_default_timeout(settings.DEFAULT_TIMEOUT_MS)
            state = self.login_state()
            if state == "logged_in":
                print("[登录状态] 检测到已登录，继续后续流程")
                return True
            if state == "unknown":
                unknown_streak += 1
                # 持续 unknown：登录成功后业务页可能没自动刷新，主动重开搜索页确认
                # （cookie 已写入，重开即渲染为登录态）；只在有业务页时操作，不抢扫码页
                if unknown_streak % 3 == 0 and bp is not None:
                    print("[探测] 未识别到登录态，重新打开搜索页确认...")
                    try:
                        self.page.goto(
                            main_url,
                            wait_until="load",
                            timeout=settings.DEFAULT_TIMEOUT_MS,
                        )
                    except Exception:
                        pass
                    state = self.login_state()
                    if state == "logged_in":
                        print("[登录状态] 检测到已登录，继续后续流程")
                        return True
                if unknown_streak == 3:
                    snap = self.snapshot("login_unknown")
                    print(
                        f"[异常] 连续 {unknown_streak} 次判定为 unknown，"
                        f"可能是页面改版导致选择器失效，或被风控清空。快照：{snap}"
                    )
            else:
                unknown_streak = 0
            # 业务页顶部浮层提示，让用户在浏览器里也能看到脚本在等
            self._show_waiting_banner()
            remaining = int(deadline - time.time())
            if remaining // 15 != last_note:
                last_note = remaining // 15
                print(
                    f"[等待中] 仍未检测到登录，剩余约 {max(remaining, 0)} 秒（当前状态：{state}）"
                )

        print("[登录超时] 未检测到登录，本次运行停止，不做任何抓取与写表")
        return False

    @staticmethod
    def _is_login_page(page: Page) -> bool:
        """该页是否是登录页本身——登录页不反映最终登录态，不能在其上判态。"""
        try:
            return "/login" in page.url or "注册登录" in page.title()
        except Exception:
            return False

    def _all_pages_closed(self) -> bool:
        """浏览器已无可用标签页，说明窗口被关掉了。"""
        if self.ctx is None:
            return True
        return not [p for p in self.ctx.pages if not p.is_closed()]

    def _pick_business_page(self) -> Page | None:
        """取一个未关闭的业务页（排除登录页）；没有业务页返回 None。

        为什么不跟随最后一个标签页：BOSS 点「登录/注册」会新开登录页标签，
        取 pages[-1] 会切到登录页，而登录页既无登录按钮也无用户菜单，会误判 unknown。
        """
        assert self.ctx is not None
        pages = [
            p for p in self.ctx.pages if not p.is_closed() and not self._is_login_page(p)
        ]
        return pages[-1] if pages else None

    def _show_waiting_banner(self) -> None:
        """在业务页顶部注入浮层，让用户在浏览器里也能看到脚本正在等待登录。"""
        if self.page is None or self.page.is_closed() or self._is_login_page(self.page):
            return
        try:
            self.page.evaluate(
                """() => {
                    let el = document.getElementById('__boss_wait_login__');
                    if (!el) {
                        el = document.createElement('div');
                        el.id = '__boss_wait_login__';
                        el.textContent = '脚本等待登录中：请在「登录页」扫码，完成后自动继续';
                        el.style.cssText = 'position:fixed;top:0;left:0;right:0;z-index:2147483647;background:#e8532e;color:#fff;font-size:16px;font-weight:bold;padding:12px;text-align:center;font-family:sans-serif;';
                        (document.documentElement || document.body).appendChild(el);
                    }
                }"""
            )
        except Exception:
            pass

    def _write_login_prompt(self) -> None:
        path = settings.LOG_DIR / "login_prompt.json"
        path.write_text(
            json.dumps(
                {
                    "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "action": "请在弹出的 Edge 窗口中扫码登录 BOSS 直聘",
                    "profile": str(settings.PROFILE_DIR),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    # ---------- 观察 ----------

    def snapshot(self, tag: str) -> Path:
        """保存 HTML 与截图，解析失败时用于定位改版。"""
        assert self.page is not None
        settings.ensure_dirs()
        html_path = settings.SNAPSHOT_DIR / f"{tag}.html"
        png_path = settings.SNAPSHOT_DIR / f"{tag}.png"
        html_path.write_text(self.page.content(), encoding="utf-8")
        try:
            self.page.screenshot(path=str(png_path))
        except Exception as exc:
            print(f"[warn] 截图失败：{exc}")
        return html_path
