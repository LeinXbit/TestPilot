# TestPilot

**基于 Multi-Agent 的智能 API 测试与质量分析平台**

输入一份需求文档，TestPilot 会自动完成：**需求分析 → 测试用例设计（RAG）→ 人工审核 → 确定性 API 执行 → 缺陷归因 → 测试报告**。

> 个人独立项目 · Python · LangGraph · FastAPI · Pydantic v2 · pytest + HTTPX · SQLite · Streamlit
>
> 完整设计与 12 天冲刺排期见：[TestPilot-V1.0-MVP开发方案.md](./TestPilot-V1.0-MVP开发方案.md)

---

## ✨ 功能特性

| 能力 | 说明 |
| --- | --- |
| Multi-Agent 工作流 | LangGraph `StateGraph` 编排 Requirement / Test Design / Defect Analysis 三个专业 Agent，Supervisor 负责确定性路由、有限重试与状态追踪 |
| Human-in-the-loop | `interrupt_before=["human_review"]` + SQLite Checkpointer；用例生成后暂停，用户可剔除用例，再恢复执行 |
| 结构化输出可靠性 | JSON Mode + Pydantic 校验 + 校验错误回灌修复（最多 2 次）+ Token 统计 + 原始响应落盘 |
| RAG 知识增强 | 知识库按标题切块 → Embedding API（可选）→ SQLite 向量 + numpy 余弦检索；无 Key 自动降级为关键词检索；用例回填知识来源并在报告中引用 |
| 确定性测试执行 | LLM 只产出 JSON 用例，由通用 pytest 夹具 + HTTPX 子进程执行，JUnit XML 回收结果；占位符夹具、断言算子白名单、目标主机白名单、超时隔离 |
| 缺陷归因 | 仅对失败用例逐条分析：`product_defect` / `test_case_issue` / `env_issue` / `unknown`，给出证据、规则引用、根因与修复建议 |
| 可控的 Mock 被测系统 | 电商登录 / 查单 / 取消 3 个接口 + 种子数据；`MOCK_BUG_MODE=1` 预埋 2 个缺陷（越权查单、已发货订单可取消），用于演示与评估缺陷闭环 |
| 测试报告 | 确定性 Jinja2 模板生成 Markdown / HTML 报告：概览、需求覆盖、用例结果、缺陷详情、知识引用、工作流时间线 |
| 工作台 | Streamlit 单页应用：任务列表、新建任务（上传或粘贴）、Agent 运行时间线、用例勾选审批、结果与缺陷、报告预览下载 |
| 离线演示模式 | `LLM_MODE=offline` 使用确定性测试桩，不配置任何 API Key 也能跑通全链路与全部测试；真实模式 `LLM_MODE=api` 调用 OpenAI 兼容模型 |

---

## 🏗 架构

```mermaid
flowchart LR
    UI["Streamlit 工作台 :8501"] -->|REST + 轮询| API["FastAPI 后端 :8000"]
    API --> DB[("SQLite<br/>业务表 + LangGraph Checkpoint")]
    API --> WF["LangGraph Workflow<br/>Supervisor 路由"]
    WF --> RA["Requirement Agent"]
    WF --> TD["Test Design Agent"]
    WF --> DA["Defect Analysis Agent"]
    WF --> RG["Report Generator"]
    RA --> LLM["LLM API<br/>OpenAI 兼容"]
    TD --> LLM
    DA --> LLM
    TD --> RET["Retriever"]
    RET --> KB[("kb_chunks<br/>文本 + 向量 BLOB")]
    WF --> EXE["确定性执行器<br/>pytest + HTTPX"]
    EXE --> MOCK["Mock 电商 API :8001<br/>正常 / Bug 模式"]
    RG --> REPORTS[("reports/{task_id}/<br/>report.md / .html")]
```

```mermaid
flowchart TD
    S([START]) --> L[load_context]
    L --> R[requirement_agent]
    R -->|校验通过| D[test_design_agent + RAG]
    R -->|重试耗尽| F([END · failed])
    D --> V{post_validate}
    V -->|合法用例 > 0| H{auto_approve?}
    V -->|不合法且 repair < 2| D
    V -->|重试耗尽| F
    H -->|是| E[execute_tests]
    H -->|否| HR[human_review · interrupt_before]
    HR -->|批准| E
    HR -->|全部驳回| F
    E --> Q{有 failed / error 用例?}
    Q -->|是| DA[defect_analysis_agent]
    Q -->|否| RP[report_generator]
    DA --> RP
    RP --> T([END])
```

---

## 🚀 快速开始（Windows / PowerShell）

```powershell
cd D:\TestPilot

# 1. 虚拟环境与依赖
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"

# 2. 配置环境变量
Copy-Item .env.example .env
#   无 API Key 想先跑通：把 .env 中 LLM_MODE 改为 offline
#   使用真实模型：LLM_MODE=api，并填入 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL

# 3. 一键端到端演示（正常模式 + Bug 模式 + 人工审核，无需先启动服务）
.\.venv\Scripts\python.exe scripts\demo.py --hitl

# 4. 启动三个服务（Mock API :8001 / FastAPI :8000 / Streamlit :8501）
.\scripts\start.ps1
#    停止：.\scripts\stop.ps1

# 5. 运行测试
.\.venv\Scripts\python.exe -m pytest -q
```

启动后访问：

- Streamlit 工作台：http://127.0.0.1:8501
- FastAPI Swagger：http://127.0.0.1:8000/docs
- Mock API Swagger：http://127.0.0.1:8001/docs

> 当前本地 `.env` 默认是 `LLM_MODE=offline` 便于立即演示；拿到 Key 后在 `.env` 里改成 `LLM_MODE=api` 并填 `LLM_API_KEY` 即可切换为真实模型。可先运行 `python scripts/check_llm.py` 检查连通性。

### 命令行用法

```powershell
# 自动批准并执行完整流程
.\.venv\Scripts\python.exe -m backend.cli run --doc sample_docs\order_requirement.md --auto-approve

# 人工审核模式：先运行到 waiting_review，再批准
.\.venv\Scripts\python.exe -m backend.cli run --doc sample_docs\order_requirement.md
.\.venv\Scripts\python.exe -m backend.cli approve --task-id <task_id> --all
.\.venv\Scripts\python.exe -m backend.cli approve --task-id <task_id> --cases TC-001,TC-003
.\.venv\Scripts\python.exe -m backend.cli status --task-id <task_id>
```

### 演示 Bug 模式

1. 在 `.env` 中设置 `MOCK_BUG_MODE=1`（或在启动 Mock API 的终端里设置环境变量）。
2. 新建任务并运行（`scripts/demo.py` 会自动切换并演示）。
3. 预期 11 条用例中 **TC-004（越权查单，返回 200 而非 403）** 与 **TC-006（已发货订单可取消，返回 200 而非 409）** 失败，Defect Agent 输出 2 个 `product_defect` 并生成报告。

---

## 🔌 主要 API

| Method & Path | 说明 |
| --- | --- |
| `GET /health` | 健康检查、当前模型模式与配置状态 |
| `POST /api/documents` | 上传需求文档（`.md` / `.txt` / `.pdf`，multipart） |
| `POST /api/tasks` | 创建任务 `{title, document_id?, requirement_text?, target_base_url?, auto_approve?}` |
| `GET /api/tasks` | 任务列表 |
| `GET /api/tasks/{id}` | 任务详情、统计与最近事件（前端轮询） |
| `POST /api/tasks/{id}/run` | 后台线程启动工作流 |
| `GET /api/tasks/{id}/events` | 事件 Trace（`?after_seq=` 增量） |
| `GET /api/tasks/{id}/cases` | 生成用例及知识引用 |
| `POST /api/tasks/{id}/approve` | 审批并恢复：`{approved_case_ids?: [...], approve_all?: true}` |
| `GET /api/tasks/{id}/results` | 执行结果与缺陷列表 |
| `GET /api/tasks/{id}/report` | 报告：`?format=json|md|html` |

任务状态：`created → running → waiting_review → running → completed`，任意阶段异常 → `failed`。

---

## ⚙️ 配置项（`.env`）

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `LLM_MODE` | `api` | `api` 调用真实模型；`offline` 使用确定性离线桩（测试/无 Key 演示） |
| `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` | DeepSeek | 任意 OpenAI 兼容 Chat Completions 服务（需支持 JSON Mode） |
| `EMBEDDING_BASE_URL` / `EMBEDDING_API_KEY` / `EMBEDDING_MODEL` | 硅基流动 BGE-M3 | 留空则自动使用关键词检索 |
| `DATABASE_URL` | `sqlite:///./data/testpilot.db` | SQLite 数据库（同时存放 LangGraph Checkpoint） |
| `MOCK_API_BASE_URL` | `http://127.0.0.1:8001` | 被测 Mock 服务地址 |
| `ALLOWED_TARGET_HOSTS` | `127.0.0.1,localhost` | 执行器目标主机白名单（防 SSRF） |
| `MOCK_BUG_MODE` | `0` | `1` 开启两个预埋缺陷 |
| `MAX_REPAIR` | `2` | 结构化输出校验失败后的最大修复次数 |
| `RAG_TOP_K` / `RAG_MIN_SCORE` | `3` / `0.35` | 检索条数与向量相似度阈值 |
| `REQUEST_TIMEOUT_S` / `SUITE_TIMEOUT_S` | `5` / `90` | 单请求超时 / 套件子进程超时 |

---

## 🧠 关键设计

- **Supervisor 是确定性的**：路由基于状态与重试计数，不用 LLM 调度；LLM 只负责三类开放任务（需求理解、用例设计、缺陷归因）。
- **用例是数据不是代码**：LLM 输出受 Pydantic 约束的 JSON 用例 → 后置校验（接口白名单、夹具占位符白名单、断言路径）→ 执行器解析夹具并生成 pytest 套件。
- **夹具与独立性**：`{{token:alice}}`、`{{order:alice_shipped}}` 等占位符由执行器预登录/查表替换；写操作使用不同订单夹具，每次套件执行前重置 Mock 种子数据。
- **执行确定性**：pytest 子进程 + `--junitxml`，结合 harness 观测 JSONL 回收 HTTP 状态、耗时、响应摘要；网络异常/超时归为 `error(env)`，不误报为产品缺陷。
- **知识库轻量向量检索**：`Retriever` 接口隔离存储；当前规模（<200 chunks）用 SQLite 存 float32 向量 + numpy 余弦即可，规避 Windows 上 Milvus Lite 的兼容与部署成本，后续可无缝替换 Milvus / Chroma。
- **HITL 持久化**：`thread_id = task_id` 的 SQLite Checkpoint；审批时 `update_state(..., as_node="post_validate")` 写入 `approved_case_ids`，随后 `invoke(None)` 恢复。

---

## 🧪 测试

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

当前包含 27 个测试，覆盖：

- Mock API 正常模式全部规则 + Bug 模式 2 个缺陷 + 状态重置
- 文档切块、关键词检索、用例后置校验、断言算子、主机白名单
- 执行器：正常模式全通过 / Bug 模式恰好 2 条失败 / 非白名单目标 / 目标不可达
- LLM 客户端：Markdown 围栏剥离、JSON 修复重试、重试耗尽、缺少 Key 的明确报错
- LangGraph 端到端：人工审核暂停 → 剔除 1 条 → 恢复 → 报告；自动 Bug 模式 → 2 个 `product_defect`；全部驳回 → failed；事件 Trace
- FastAPI 全流程：文档上传 → 创建 → 运行 → 审批 → 结果 → 报告下载 → 冲突校验

> 默认测试不访问外网：使用 `LLM_MODE=offline` 与本地 Mock 服务。真实模型调用请先在 `.env` 配置 Key 后运行 `scripts/check_llm.py`。

---

## 📁 项目结构

```text
TestPilot/
├── backend/
│   ├── main.py                    # FastAPI 实例 / lifespan / CORS
│   ├── config.py                  # pydantic-settings
│   ├── api/{documents.py,tasks.py}
│   ├── agents/                    # llm.py / offline.py / validation.py / 3 个 Agent + prompts/
│   ├── graph/                     # state.py / nodes.py / workflow.py / runner.py
│   ├── rag/                       # loader.py / embedding.py / retriever.py / ingest.py
│   ├── executor/                  # fixtures.py / assertions.py / suite_builder.py / pytest_harness.py / runner.py / api_catalog.py
│   ├── reporting/                 # generator.py + Jinja2 模板 (md/html)
│   ├── schemas/                   # Pydantic v2 契约
│   ├── database/                  # SQLAlchemy 模型与会话
│   ├── services/                  # 任务/事件服务
│   └── cli.py
├── mock_api/                      # 被测电商 API（main.py / seed.py / bug_mode.py / fixtures.json）
├── frontend/app.py                # Streamlit 工作台
├── knowledge_base/                # 业务规则 / API 说明 / 测试规范
├── sample_docs/order_requirement.md
├── scripts/                       # demo.py / check_llm.py / seed_kb.py / start.ps1 / stop.ps1
├── tests/                         # 单元 / 集成 / 端到端
├── data/ runs/ reports/           # 运行时生成（gitignore）
├── .env.example
├── pyproject.toml
└── README.md
```

---

## 📌 已知限制与 Roadmap

**已知限制**

- `LLM_MODE=offline` 是确定性测试桩（固定规则），只用于无 Key 演示与测试管线，不代表真实模型效果；真实效果请切换 `LLM_MODE=api` 后评估。
- 单进程部署、单 worker；SQLite + 后台线程，未引入任务队列，不支持高并发任务。
- 仅支持本地白名单目标（默认 `127.0.0.1,localhost`），定位是个人项目/演示，不做任意地址压测。
- 上传文档暂不支持 `.docx`；PDF 仅支持文本型 PDF。

**P1 计划**

- SSE 实时事件（`GET /tasks/{id}/events/stream`）
- Dockerfile + docker-compose 一键部署
- 单 Agent（一次 Prompt 直出用例）vs Multi-Agent 对照评估脚本与指标记录
- Milvus Lite / Chroma 检索后端对照、BM25 + Reranker
- 用例在线编辑、报告导出 PDF、LangSmith Trace 接入、MCP 封装测试工具