"""项目全局配置。

只放稳定不变的参数；随运行变化的内容（方向、配额、关键词）在 directions.yaml。
路径全部用绝对路径，避免任务计划程序的工作目录差异导致找不到文件。
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 目录
DATA_DIR = ROOT / "data"
PROFILE_DIR = DATA_DIR / "profile"  # 浏览器登录态（含 cookie，禁止提交版本库）
BACKUP_DIR = DATA_DIR / "backups"  # 写表前的 xlsx 备份
LOG_DIR = ROOT / "logs"
SNAPSHOT_DIR = LOG_DIR / "snapshots"

# 存储
DB_PATH = DATA_DIR / "jobs.db"
CHECKPOINT_PATH = DATA_DIR / "checkpoint.db"

# 目标表格（用户指定）
TARGET_XLSX = Path(r"C:\Users\rose\Desktop\职位记录.xlsx")

# AGICTO（OpenAI 兼容端点）
AGICTO_BASE_URL = "https://api.agicto.cn/v1"
AGICTO_API_KEY_ENV = "AGICTO_API_KEY"
MODEL_JUDGE = "deepseek-v4-pro"  # 评估：判断力优先
MODEL_KEYWORDS = "deepseek-flash"  # 关键词：速度优先
LLM_MAX_TOKENS_JUDGE = 2000
LLM_MAX_TOKENS_KEYWORDS = 1500
LLM_TIMEOUT_SECONDS = 90
LLM_RETRY = 1
LLM_WORKERS = 6  # 评估与关键词并发数（纯 HTTP，不涉及页面操作）

# 浏览器（patchright + 本机 Edge）
BROWSER_CHANNEL = "msedge"
DEFAULT_TIMEOUT_MS = 45000

# 站点
BASE_URL = "https://www.zhipin.com"
SEARCH_PATH = "/web/geek/jobs"
# 实测：100010000 对应「全国」；留空则由站点按 IP 自动定位（会落到焦作）
CITY_CODE = "100010000"

# 限速与容错
DETAIL_DELAY_RANGE = (1.5, 2.8)
DETAIL_RETRY = 1
CONSECUTIVE_FAIL_LIMIT = 3
CANDIDATE_BUFFER = 3  # 为达成配额多抓几条详情（配额 10 实际抓 13）
SEARCH_MAX_PAGES = 3  # 列表最多翻几页补候选；单页 30 条，翻太多反而放大风控
RUN_TIMEOUT_MINUTES = 25

# GUI 日志
GUI_LOG_DIR = LOG_DIR / "gui"  # GUI 服务日志目录，按日期切割存放
GUI_LOG_LEVEL = "INFO"  # 默认记录级别：DEBUG / INFO / WARN / ERROR
GUI_LOG_BUFFER = 5000  # 内存环形缓冲条数上限


def ensure_dirs() -> None:
    """一次性创建运行所需目录。"""
    for p in (DATA_DIR, PROFILE_DIR, BACKUP_DIR, LOG_DIR, SNAPSHOT_DIR):
        p.mkdir(parents=True, exist_ok=True)
