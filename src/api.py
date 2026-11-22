"""BOSS 取数层。

三类数据三个来源，都是实测结论：
1. 列表卡片（职位名/薪资/公司/城市/经验/学历/encryptJobId）——页面自己调 joblist.json，
   我们只监听回包；直接打接口会在约 7 次后返回 code=37，不可用。
2. JD 原文——详情页服务端直出，读 DOM（不调接口）。
3. 公司介绍与完整公司名——公司页服务端直出，读 DOM（列表里的品牌名会被截断成 "xxx..."）。
"""

from __future__ import annotations

import random
import time
from urllib.parse import quote

from config import settings
from src import extract

JOBLIST_API_KEY = "search/joblist.json"
CAPTURE_TIMEOUT = 45


class ApiError(RuntimeError):
    """接口被风控拦截、未登录或参数失效。"""


def search_url(query: str, city: str | None = None) -> str:
    params = [f"query={quote(query)}"]
    code = city if city is not None else settings.CITY_CODE
    if code:
        params.append(f"city={code}")
    return f"{settings.BASE_URL}{settings.SEARCH_PATH}?{'&'.join(params)}"


def job_url(job_id: str) -> str:
    return f"{settings.BASE_URL}/job_detail/{job_id}.html"


def company_url(brand_id: str) -> str:
    return f"{settings.BASE_URL}/gongsi/{brand_id}.html"


class BossApi:
    def __init__(self, page) -> None:
        self.page = page
        self._company_cache: dict[str, dict] = {}

    # ---------- 列表 ----------

    def search(
        self, query: str, page: int = 1, page_size: int = 30, city: str | None = None
    ) -> tuple[list[dict], bool]:
        url = search_url(query, city)
        if page > 1:
            url += f"&page={page}"

        collected: list = []

        def on_response(response) -> None:
            if JOBLIST_API_KEY in response.url:
                collected.append(response)

        self.page.on("response", on_response)
        try:
            self.page.goto(
                url, wait_until="domcontentloaded", timeout=settings.DEFAULT_TIMEOUT_MS
            )
            deadline = time.time() + CAPTURE_TIMEOUT
            while time.time() < deadline and not collected:
                self.page.wait_for_timeout(500)
        finally:
            self.page.remove_listener("response", on_response)

        if not collected:
            raise ApiError(f"列表接口 {CAPTURE_TIMEOUT} 秒内没有发出请求")

        data = None
        for response in reversed(collected):
            try:
                data = response.json()
                break
            except Exception:
                continue
        if not isinstance(data, dict):
            raise ApiError("列表接口响应不是 JSON")
        if data.get("code") != 0:
            raise ApiError(
                f"列表接口 code={data.get('code')} message={data.get('message')}"
            )
        zp = data.get("zpData") or {}
        return zp.get("jobList") or [], bool(zp.get("hasMore"))

    # ---------- 详情 ----------

    def job_text(self, job_id: str) -> str:
        """详情页服务端直出，JD 直接读 DOM。"""
        self.page.goto(
            job_url(job_id),
            wait_until="domcontentloaded",
            timeout=settings.DEFAULT_TIMEOUT_MS,
        )
        return extract.job_text(self.page)

    def company_profile(self, brand_id: str) -> dict:
        """公司页：完整公司名 + 简介。同一公司只取一次。"""
        if not brand_id:
            return {"full_name": "", "intro": ""}
        if brand_id in self._company_cache:
            return self._company_cache[brand_id]
        self.page.goto(
            company_url(brand_id),
            wait_until="domcontentloaded",
            timeout=settings.DEFAULT_TIMEOUT_MS,
        )
        profile = extract.company_profile(self.page)
        self._company_cache[brand_id] = profile
        return profile

    # ---------- 限速 ----------

    @staticmethod
    def polite_pause() -> None:
        low, high = settings.DETAIL_DELAY_RANGE
        time.sleep(random.uniform(low, high))
