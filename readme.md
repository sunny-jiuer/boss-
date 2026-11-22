# BOSS直聘 AI 岗位采集 Agent

本地控制台 + 真实 Edge 采集 BOSS 直聘 AI 方向岗位，按配额去重、评分后写入 Excel。

## 能力概览

- 四个方向与配额：AI Agent开发 6、大模型应用开发 5、智能体开发 5、技术栈与相邻岗位 4（合计 20，可在 `config/directions.yaml` 调整）。
- 采集：监听列表接口取岗位卡片，详情页/公司页取 JD 与公司介绍原文。
- 评估：硬门槛（职位名/经验/学历/公司满 3 年）+ 模型打分；置信度低于 80 不入表，可疑岗位不入表。
- 去重：job_id 跨天、company_id 当日、公司名+岗位名对历史表，共三层。
- 写表：先备份，再向当日 sheet 追加；按"公司名+岗位名"幂等，写临时文件后原子替换。
- 可中断：界面"停止"走协作退出，尽量保住登录态。

## 快速开始

1. 在项目根目录建虚拟环境并安装依赖（Python 3.13）：

```
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

2. 设置 AGICTO API Key：

```
setx AGICTO_API_KEY "你的key"
```

执行后需要重开终端，双击 `gui.bat` 才会继承该变量；如果只想临时生效，可在设置了 `$env:AGICTO_API_KEY` 的同一个终端里执行 `.\gui.bat`。

3. 双击 `gui.bat`，浏览器会自动打开 `http://127.0.0.1:8765`。
4. 首次点「检测登录」，在弹出的 Edge 窗口用 BOSS 直聘 App 扫码；确认状态变为已登录后，回到控制台点「启动采集」。
5. 点「启动采集」，面板实时显示进度，完成后写入 Excel。

浏览器使用本机 Edge，不需要额外下载 Chromium。

## 目录结构

| 目录 | 内容 |
| --- | --- |
| `config/` | `settings.py`、`directions.yaml`、`scoring.yaml` |
| `src/` | 采集、评估、写表、去重等核心代码 |
| `scripts/` | `run_daily.py` 等运行脚本 |
| `gui/` | 本地控制台后端、页面、日志核心 |
| `docs/` | 说明文档 |
| `tests/` | 单元测试 |
| `data/` | 登录态、去重库、表格备份 |
| `logs/` | 运行摘要、GUI 日志、快照 |

## 配置入口

- `config/settings.py`：目标 Excel 路径（`TARGET_XLSX`）、模型、限速、超时、候选余量、GUI 日志参数。
- `config/directions.yaml`：四个方向的查询词、配额、包含词/排除词、去重开关。
- `config/scoring.yaml`：硬门槛、技术栈权重、真实性信号、置信度阈值。

## 两种运行方式

- GUI（推荐）：双击 `gui.bat`；8765 被占用时自动顺延到 8766-8774。
- 命令行：

```
.venv\Scripts\python.exe scripts\run_daily.py
```

命令行同样会打开可见 Edge；未登录时按提示扫码。

## 停止方式

界面「停止」是协作退出：写 `data/stop.flag`，采集进程在安全点退出并刷盘登录态。最多等 30 秒仍未退出才强制结束进程树；强杀可能丢失未刷盘的登录态，下次需要重新扫码。

## 输出与数据

- Excel：`C:\Users\rose\Desktop\职位记录.xlsx`，每日一个 sheet（形如 `11月22`）。
- 运行摘要：`logs/run_YYYYMMDD.json`，同一天多次运行会覆盖当天文件。
- GUI 日志：`logs/gui/boss_gui_YYYYMMDD.log`。
- 去重库：`data/jobs.db`。
- 登录态：`data/profile/`，含 cookie，勿外传、勿提交版本库。

## 常见问题

- 提示未登录：点「检测登录」，在 Edge 窗口扫码；登录成功后脚本会自动继续。
- 列表接口 `code=37`：触发风控，降低频率或次日再跑，不要连续重试。
- 端口被占用：服务会自动顺延端口，以终端打印的地址为准。
- 同一天多次运行：Excel 会追加新岗位，不会产生重复行；当天的运行摘要会被最后一次覆盖。
- 删除历史记录只删 `logs/run_*.json`，不会删除 `data/jobs.db`。

## 文档索引

- `PRD-boss直聘岗位采集Agent.md`：产品定义、评估口径、架构与接口清单。
- `docs/日志管理.md`：日志级别、落盘格式与查询接口。
