"""阶段0 验证脚本：打开搜索页 -> 判登录态 -> 未登录则等待人工登录 -> 复检 -> 抽取列表卡片。

用法：
    .venv/Scripts/python.exe scripts/login_and_check.py
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import settings  # noqa: E402
from src import selectors  # noqa: E402
from src.browser import BossSession  # noqa: E402

QUERY = "大模型算法"
WAIT_SECONDS = 300


def main() -> int:
    with BossSession(headless=False) as s:
        print(f"[1/4] 打开搜索页：{QUERY}")
        s.open_search(QUERY)
        time.sleep(3)

        print(f"[2/4] 登录态检测：{s.login_state()}")
        if not s.wait_for_login(timeout=WAIT_SECONDS):
            return 1

        # 登录后重新进搜索页，确保拿到的是登录态下的结果
        print("[3/4] 复检：重新打开搜索页确认结果")
        s.open_search(QUERY)
        time.sleep(3)
        state = s.login_state()
        print(f"      登录态：{state}")
        if state != "logged_in":
            print("      仍未登录，停止")
            return 1

        cards = s.page.locator(selectors.JOB_CARD)
        n = cards.count()
        print(f"[4/4] 列表卡片数：{n}")
        print(f"      页面标题：{s.page.title()}")
        print(f"      当前地址：{s.page.url[:120]}")

        for i in range(min(3, n)):
            card = cards.nth(i)
            title = card.locator(selectors.JOB_TITLE).first.inner_text()
            salary = card.locator(selectors.JOB_SALARY).first.inner_text()
            area = card.locator(selectors.JOB_AREA).first.inner_text()
            link = card.locator(selectors.JOB_LINK).first.get_attribute("href")
            print(f"      #{i + 1} {title} | {salary} | {area} | {link}")

        path = s.snapshot("search_logged_in")
        print(f"      快照：{path}")
        return 0 if n > 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
