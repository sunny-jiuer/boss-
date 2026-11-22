"""BOSS 直聘页面选择器集中定义。

改版时只改这里，节点代码不写死选择器。
依据：logs/snapshots/patchright.html（2026-11-21 实抓，搜索页含 15 个岗位卡片）。
"""

# 未登录信号：右上角"登录/注册"入口。多组备选，任一命中即判定未登录。
# 改版只在这里增删，节点代码不写死选择器。
LOGIN_BTN = ",".join([
    'a[ka="header-login"]',
    'a.header-login-btn',
    'a[href*="/web/geek/login"]',
    '.nav-login a',
])

# 已登录信号：顶部用户区出现简历/消息等入口。多组备选，任一命中即判定已登录。
USER_NAV = ".user-nav"
USER_MENU = ",".join([
    ".user-nav a[href*='/web/geek/resume']",
    ".user-nav a[href*='/chat']",
    ".user-nav a[href*='/web/geek/recommend']",
    "a[ka='header-msg']",
    "a[href*='/web/geek/resume']",
    "a[href*='/chat/index']",
])

# 搜索结果列表
JOB_CARD = ".job-card-box"
JOB_TITLE = ".job-title .job-name"
JOB_SALARY = ".job-salary"
JOB_AREA = ".job-card-footer .company-location"
JOB_TAGS = ".tag-list"
JOB_LINK = "a[href*='/job_detail/']"
BOSS_NAME = ".job-card-footer .boss-name"

# 详情页（阶段1 抓取详情时再实测校正，先按已知通用结构占位）
DETAIL_JD = ".job-detail-section .job-sec-text, .job-detail-body .job-sec-text, .job-detail-info .job-sec-text"
DETAIL_TITLE = ".job-detail-header .job-name, .job-banner .job-name"
DETAIL_SALARY = ".job-detail-header .salary, .job-banner .salary"
DETAIL_COMPANY = ".job-detail-header .company-info a, .sider-company .company-info a"
DETAIL_COMPANY_INTRO = ".job-detail-box .company-info-box .company-info-desc, .company-info-box .job-sec-text"
DETAIL_JOB_LABELS = ".job-detail-header .job-label-list span, .job-tags span"

# 页面异常信号
TRUNCATE_MARK = "仅展示至此"
