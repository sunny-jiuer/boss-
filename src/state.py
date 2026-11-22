"""图的状态定义。

字段命名与最终表格保持可追溯关系：JobRecord 里的每个键都能映射到某一列。
"""

from typing import TypedDict


class JobCard(TypedDict, total=False):
    """列表接口返回的岗位卡片，字段直接来自 joblist.json。"""

    job_id: str  # encryptJobId，岗位唯一键，也是去重主键
    security_id: str  # 详情数据所需的 securityId
    title: str  # jobName
    salary: str  # salaryDesc，明文，如 "10-11K"
    company: str  # brandName（长公司名会被截断成 "xxx..."）
    company_id: str  # encryptBrandId，公司唯一键，比公司名可靠
    city: str
    area: str
    exp: str
    degree: str
    skills: list[str]
    labels: list[str]
    brand_industry: str
    brand_scale: str
    brand_stage: str
    direction: str


class JobRecord(TypedDict, total=False):
    """一条完整岗位记录，对应表格一行。"""

    job_id: str
    title: str
    salary: str
    jd: str  # 职位描述原文，不做任何改写
    company: str
    company_id: str
    company_intro: str  # 公司页公司简介原文
    founded: str  # 公司成立时间，来自工商信息
    company_age_years: float  # 运营年限，由成立时间算出
    city: str
    area: str
    exp: str
    degree: str
    skills: list[str]
    labels: list[str]
    brand_industry: str
    brand_scale: str
    brand_stage: str
    job_url: str
    company_url: str
    direction: str
    first_seen: str
    jd_truncated: bool
    # 评估与关键词
    quality: int  # 置信度 0-100
    authenticity: str  # 真实性：可信 / 待核验 / 可疑
    reasons: list[str]
    keywords: list[str]
    eligible: bool  # 硬门槛全过且置信度达标才为 True
    gate_failed: list[str]  # 未通过的硬门槛名称


class AgentState(TypedDict, total=False):
    run_date: str
    direction: str
    quota: int
    target_xlsx: str  # 允许指向副本做测试，默认写正式表
    deadline: float  # time.monotonic() 绝对时刻，节点内部据此提前收尾
    candidates: list[JobCard]
    records: list[JobRecord]
    accepted: list[JobRecord]
    rejected: list[dict]
    counters: dict[str, int]
    errors: list[dict]
