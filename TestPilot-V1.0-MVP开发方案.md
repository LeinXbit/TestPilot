# TestPilot V1.0 · MVP 开发方案（12 个开发日冲刺版）

- 制定日期：2026-12-23
- 输入：`D:\testpilot开发方案.txt`（6–8 周版）
- 目标：把 6–8 周压缩为 **12 个开发日（每天约 4h，共 48h）**；**D8 跑通端到端 MVP**，**D12 交付可演示、可写进简历的产品**
- 约束：个人独立开发 · Windows 本地优先 · 后端优先 · 不引入微服务/消息队列/K8s

---

## 0. 结论先行

### 0.1 排期结论

| 项目 | 原方案 | 本方案 |
| --- | --- | --- |
| 总周期 | 6–8 周（约 144–192h） | **12 个开发日（48h）**，约为原工时的 1/3 |
| 首个可用版本 | 第 5 周末（仅 CLI） | **D8 结束（CLI 端到端闭环）** |
| 可演示产品 | 第 8 周末 | **D12 结束（Streamlit + API + 报告 + 评估）** |
| 全职加速 | — | 每天 7–8h 时约 **7 个自然日**（见 11.4 映射） |

### 0.2 压缩靠什么（不是靠赶工，而是靠减法和次序）

1. **范围冻结**：只做一条垂直切片——一份需求文档 → 用例 → 审批 → 执行 → 缺陷 → 报告；SSE、Docker、单/多 Agent 对照全部后置。
2. **契约先行**：D1 冻结 Pydantic Schema、数据库表、Mock API 规则与测试夹具，之后各模块只按契约开发，减少返工。
3. **能确定性完成的不交给 LLM**：工作流路由用代码、测试执行用数据驱动的 pytest、报告用模板；LLM 只负责需求理解、用例设计、缺陷归因三件事。
4. **不重复造轮子**：Streamlit、Jinja2、pytest JUnit XML、LangGraph SqliteSaver、OpenAI 兼容 SDK 直接用。
5. **先闭环再优化**：D8 前不写前端、不做 RAG 调优、不做界面美化；D8 后再包装。
6. **主动制造失败场景**：Mock API 增加 Bug 模式，预埋 2 个缺陷，保证「缺陷分析」环节可演示、可评估，不必等真实 Bug。
7. **AI 结对编码**：每天按“读契约 → 让 AI 出骨架 → 自己读懂并改 Prompt/逻辑 → 跑当日验收”推进；卡住超过 45 分钟立即走熔断方案（见 13.2）。

### 0.3 相对原方案的关键调整

| 模块 | 原方案 | 本方案（MVP） | 原因 |
| --- | --- | --- | --- |
| 知识库 | Milvus Lite + 本地 BGE | **Embedding API + SQLite 存向量 + numpy 余弦检索**，保留 `Retriever` 接口 | Milvus Lite 在 Windows 原生支持不佳；避免下载数 GB 模型；知识库 < 200 chunk 时暴力检索 < 10ms |
| 向量增强 | Milvus + BM25 + Reranker | 向量检索为主，关键词匹配兜底；BM25/Reranker 后置 | 不拖慢主链路 |
| 测试执行 | 未明确代码来源 | **用例 JSON → 通用 pytest 夹具 + HTTPX 参数化执行 → JUnit XML 解析** | 不让 LLM 直接生成可执行代码，稳定、可复现 |
| Supervisor | 编排 + 调度 | **确定性路由 + 重试计数 + 事件记录**（不做 LLM 调度） | 路由逻辑简单，代码比 LLM 更可靠、零成本 |
| 人工审核 | 流程中的一步 | LangGraph `interrupt_before` + SQLite Checkpoint + 审批接口恢复 | 体现 HITL，且实现量可控 |
| 进度推送 | SSE | **MVP 用轮询** `GET /tasks/{id}` + 事件表；SSE 放 P1 | 减少异步复杂度 |
| 模拟 API | 只有正常逻辑 | 增加 `MOCK_BUG_MODE=1`，预埋 2 个缺陷 | 让缺陷分析 Agent 有真实输入 |
| Docker / 对照实验 | 第 8 周 / Level 3 | P1，仅在进度领先时做 | 不影响核心验收 |

---

## 1. 产品定义与范围冻结

### 1.1 一句话定位

**TestPilot：输入一份需求文档，多 Agent 自动完成需求分析、测试用例设计、人工审核、API 自动化执行、失败归因，并产出测试报告。**

### 1.2 核心用户旅程

1. 用户在 Streamlit 工作台创建测试任务：上传/粘贴需求文档，选择目标环境 `Local Mock API`。
2. 点击「运行」：Requirement Agent 抽取结构化需求 → Test Design Agent 结合知识库生成可执行用例。
3. 工作流在 `human_review` 节点暂停：用户查看用例、知识来源，可剔除部分用例后点击「批准执行」。
4. 确定性执行器调用 Mock API，汇总通过/失败结果。
5. 若有失败：Defect Analysis Agent 判定是产品缺陷、用例问题还是环境问题，给出证据与建议。
6. 生成 Markdown/HTML 测试报告，可在页面查看与下载；任务与事件全部入库，支持历史回看。

### 1.3 MVP 范围（P0，必须完成）

| 模块 | MVP 包含 | 工时 |
| --- | --- | --- |
| 工程地基 | 项目骨架、配置、SQLite 模型、Pydantic 契约、事件日志 | 4h |
| Mock 电商 API | 登录/查单/取消 3 接口、种子数据、鉴权、正常 + Bug 模式、夹具 | 4h |
| 任务与文档 API | 文档上传解析、任务 CRUD、状态机、事件查询 | 4h |
| LLM 基础 + Requirement Agent | 结构化输出封装（校验 + 修复重试 + Token 统计）、需求抽取 | 4h |
| Test Design Agent + RAG | 知识库入库、向量检索 + 兜底、用例生成与后置校验 | 4h |
| LangGraph 工作流 | State、节点、条件路由、Checkpoint、HITL、CLI 入口 | 4h |
| 执行引擎 | 变量替换、pytest 套件生成、HTTPX 调用、JUnit 解析、结果入库 | 4h |
| 缺陷分析 + 报告 | Defect Agent、模板化报告、端到端联调 | 4h |
| 后端 API 完成 | 运行/审批/结果/报告接口、后台线程执行、集成测试 | 4h |
| Streamlit 前端 | 任务列表、创建任务、进度时间线、用例审核、结果/缺陷、报告下载 | 4h |
| 加固与交付 | 异常场景、日志、README、一键脚本、（可选）Docker | 4h |
| 评估与演示 | 黄金集评估、指标记录、演示脚本、架构图、简历表述 | 4h |

### 1.4 后置增强（P1，有余力再做）

- SSE 实时事件（`GET /tasks/{id}/events/stream`）
- Dockerfile + docker-compose 一键启动
- 单 Agent（一次 Prompt 直出用例）vs Multi-Agent 对照实验
- Milvus Lite / Chroma 版本对照、BM25 + Reranker
- LangSmith 接入（先用自建 `task_events` 做 Trace）
- MCP 封装测试工具
- 用例在线编辑、报告导出 PDF、多模型路由

### 1.5 明确不做

用户体系与权限、多租户、Redis/Celery/Kafka、微服务、K8s、React、移动端、任意 URL 压测、复杂报表大屏。
MVP 只允许对白名单主机（`127.0.0.1`、`localhost`）发起测试请求。

### 1.6 MVP 完成定义（DoD）

在一台干净机器上，配置 `.env` 后执行 `scripts/start.ps1`（启动 Mock API、后端、前端），能够：

1. 上传示例需求 → 看到 8 条以上结构化用例及知识来源；
2. 审核时剔除 1 条用例 → 被剔除的用例不执行；
3. 正常模式执行 → 全部通过并生成报告；
4. Bug 模式执行 → 2 条失败 → 产出 2 个 `product_defect`，报告含证据与修复建议；
5. 刷新页面后历史任务、事件、报告仍可查看。

---

## 2. 系统架构

### 2.1 组件图

```mermaid
flowchart LR
    UI["Streamlit 工作台 :8501"] -->|REST + 轮询| API["FastAPI 后端 :8000"]
    API --> DB[("SQLite<br/>业务表 + LangGraph Checkpoint")]
    API --> WF["LangGraph Workflow<br/>Supervisor 路由"]
    WF --> RA["Requirement Agent"]
    WF --> TD["Test Design Agent"]
    WF --> DA["Defect Analysis Agent"]
    WF --> RG["Report Generator<br/>Jinja2 模板"]
    RA --> LLM["LLM API<br/>OpenAI 兼容"]
    TD --> LLM
    TD --> RET["Retriever"]
    RET --> KB[("kb_chunks<br/>文本 + 向量 BLOB")]
    RET --> EMB["Embedding API"]
    WF --> EXE["确定性执行器<br/>pytest + HTTPX"]
    EXE --> MOCK["Mock 电商 API :8001<br/>正常 / Bug 模式"]
    EXE --> RUNS[("runs/{task_id}/<br/>suite.json + junit.xml")]
    RG --> REPORTS[("reports/{task_id}/<br/>report.md / .html")]
```

### 2.2 组件职责

| 组件 | 进程/形态 | 职责 | 不做什么 |
| --- | --- | --- | --- |
| Streamlit | 独立进程 :8501 | 页面展示与交互，只调后端 REST | 不直接调 LLM、不读写业务库 |
| FastAPI | 单进程 :8000 | 任务/文档/审批/报告接口，后台线程驱动工作流 | 不内嵌 Agent 逻辑 |
| LangGraph Workflow | 后端进程内 | Supervisor 路由、状态流转、Checkpoint、HITL | 不执行 HTTP 测试 |
| Requirement Agent | 图节点 | PRD → 结构化需求与业务规则 | 不设计用例 |
| Test Design Agent | 图节点 | 需求 + 知识片段 + 夹具 → 可执行用例 | 不调用被测接口 |
| Defect Analysis Agent | 图节点 | 失败用例 + 预期/实际 + 规则 → 归因与建议 | 不改用例、不自动提 Bug 单 |
| Executor | 普通 Python | 用例 JSON → pytest 子进程 → 结果解析入库 | 不含任何 LLM 调用 |
| Mock 电商 API | 独立进程 :8001 | 提供真实可测的业务规则与可控缺陷 | 不感知 TestPilot |
| Report Generator | 普通 Python | 统计 + 用例结果 + 缺陷 → Markdown/HTML | 不用 LLM 改写数字 |

### 2.3 LangGraph 工作流

```mermaid
flowchart TD
    S([START]) --> L[load_context]
    L --> R[requirement_agent]
    R -->|校验通过| D[test_design_agent + RAG]
    R -->|修复重试耗尽| F([END · failed])
    D --> V{post_validate_cases}
    V -->|合法用例 > 0| H{auto_approve?}
    V -->|不合法且 repair_count < 2| D
    V -->|重试耗尽| F
    H -->|是| E[execute_tests]
    H -->|否| HR[human_review<br/>interrupt_before]
    HR -->|批准| E
    HR -->|全部驳回| X([END · failed: all_rejected])
    E --> Q{有 failed 用例?}
    Q -->|是| DA[defect_analysis_agent]
    Q -->|否| RP[report_generator]
    DA --> RP
    RP --> T([END])
```

| 节点 | 类型 | 输入 → 输出 | 失败处理 |
| --- | --- | --- | --- |
| `load_context` | 代码 | task_id → 需求文本、目标地址、知识片段（可延迟到 D 节点） | 文档为空直接 failed |
| `requirement_agent` | LLM | 需求文本 → `RequirementAnalysis` | Pydantic 修复重试 ≤ 2 次 |
| `test_design_agent` | LLM + RAG | 需求 JSON + 知识片段 + API 摘要 + 夹具 → `TestCaseList` | 修复重试 ≤ 2 次；后置校验剔除非法用例 |
| `human_review` | 中断点 | 用例列表 → 等待审批接口写入 `approved_case_ids` | 全部驳回 → failed(all_rejected) |
| `execute_tests` | 确定性 | 已批准用例 → `ExecutionResult[]` | 子进程超时 90s；环境错误标记 `error` |
| `defect_analysis_agent` | LLM | 仅失败/错误用例 → `Defect[]` | 单条失败用例独立调用；修复重试 ≤ 2 次；仍失败则记 `unknown` 缺陷 |
| `report_generator` | 确定性 | 全部状态 → `report.md/html` | 模板渲染异常则 failed |

**State（`TestState`，TypedDict）关键字段**

```text
task_id, requirement_text, target_base_url, auto_approve
requirement_analysis, retrieved_chunks, test_cases, approved_case_ids
repair_count, execution_results, defects, report_path, errors[]
```

**路由与重试由 Supervisor 函数实现**：`route_after_requirement`、`route_after_validate`、`route_after_approval`、`route_after_execute`。所有节点进入/退出都写 `task_events`（node、duration_ms、token、错误），既做进度轮询，也作为自建 Agent Trace。

### 2.4 关键工程决策

| 决策 | 理由 |
| --- | --- |
| 单体后端 + 后台线程，不用 Celery | 个人项目单任务几秒到一分钟，FastAPI `BackgroundTasks` 足够；SQLite 开 WAL + `check_same_thread=False` |
| 用例是数据，不是代码 | LLM 生成 JSON 用例，由统一 pytest 夹具解释执行；降低幻觉代码风险，也方便人工审核与编辑 |
| 路由确定性 | Supervisor 只做状态机；LLM 只承担三类开放任务，便于定位问题与评估 |
| 知识库轻量向量检索 | 规避 Windows 上 Milvus Lite 兼容问题与 torch 下载；`Retriever` 接口保留替换为 Milvus/Chroma 的能力 |
| HITL 用 `interrupt_before` + Checkpointer | `langgraph-checkpoint-sqlite` 持久化暂停状态，审批后 `invoke(None, config)` 恢复；`auto_approve=true` 用于评估脚本 |

---

## 3. 技术栈与工程约定

### 3.1 依赖清单

| 模块 | 选型 | 说明 |
| --- | --- | --- |
| 语言 | Python 3.11+ | 类型注解、`tomllib`、性能稳定 |
| 包管理 | uv（回退 venv + pip） | 锁定 `uv.lock`，避免 LangGraph 版本漂移 |
| Web/API | FastAPI + Uvicorn + python-multipart | 自动 OpenAPI 文档 `/docs` |
| Agent 编排 | LangGraph + langgraph-checkpoint-sqlite | `StateGraph`、条件边、Checkpoint、interrupt |
| 数据校验/配置 | Pydantic v2 + pydantic-settings | 所有 LLM 输出必须过 Schema |
| LLM / Embedding | `openai` SDK（兼容 DeepSeek、硅基流动、通义等） | 通过 `.env` 切换厂商；JSON Mode |
| 持久化 | SQLAlchemy 2.x + SQLite | 同步 Session，WAL 模式 |
| 测试执行 | pytest + HTTPX | 子进程执行，`--junitxml` 输出结构化结果 |
| 文档/报告 | pypdf、python-docx（可选）、Jinja2 | MVP 支持 `.md/.txt/.pdf`，DOCX 有余力再加 |
| 检索 | numpy + SQLite BLOB | 余弦相似度；关键词兜底 |
| 前端 | Streamlit + httpx | 只调用后端 API |
| 可观测 | 自建 `task_events` + 文件日志 | LangSmith 为 P1，可通过环境变量开启 |

### 3.2 环境变量（`.env.example`）

```dotenv
LLM_BASE_URL=https://api.deepseek.com
LLM_API_KEY=sk-xxx
LLM_MODEL=deepseek-chat

# 向量：可单独用硅基流动 BGE-M3；未配置时自动退化为关键词检索
EMBEDDING_BASE_URL=https://api.siliconflow.cn/v1
EMBEDDING_API_KEY=sk-xxx
EMBEDDING_MODEL=BAAI/bge-m3

DATABASE_URL=sqlite:///./data/testpilot.db
KNOWLEDGE_DIR=./knowledge_base
REPORTS_DIR=./reports
RUNS_DIR=./runs

MOCK_API_BASE_URL=http://127.0.0.1:8001
ALLOWED_TARGET_HOSTS=127.0.0.1,localhost
MOCK_BUG_MODE=0

LLM_TEMPERATURE=0.1
MAX_REPAIR=2
RAG_TOP_K=3
RAG_MIN_SCORE=0.35
REQUEST_TIMEOUT_S=5
SUITE_TIMEOUT_S=90
```

### 3.3 工程约定

- `.gitignore`：`.env`、`.venv`、`data/`、`runs/`、`reports/`、`__pycache__`；API Key 永不入库。
- 每个 LLM 节点原始响应落盘 `runs/{task_id}/raw/`，出问题可复现，不靠重跑碰运气。
- Prompt 单独放 `backend/agents/prompts/*.md`，文件头记录 `version`，便于迭代对比。
- 不建空目录：目录随功能生长；服务层可先合并，避免过度分层。
- 全部同步实现（LLM SDK、SQLAlchemy、httpx）；FastAPI 用 `def` 路由交给线程池，降低异步复杂度。

---

## 4. 数据模型与契约（D1 冻结）

### 4.1 SQLite 表

| 表 | 关键字段 | 说明 |
| --- | --- | --- |
| `documents` | id, filename, content_type, text, created_at | 上传的需求文档解析文本 |
| `tasks` | id(uuid), title, document_id, requirement_text, target_base_url, auto_approve, status, current_node, error, token_in, token_out, created_at, updated_at, finished_at | 任务主表 |
| `requirements` | id, task_id, req_key, title, description, priority, rules_json, acceptance_json | Requirement Agent 产物，供覆盖率统计 |
| `test_cases` | id, task_id, case_key, requirement_ids_json, title, category, priority, request_json, expected_json, rationale, knowledge_refs_json, status, created_at | status: proposed / approved / rejected |
| `executions` | id, task_id, case_id, status, http_status, duration_ms, response_excerpt, assertion_message, created_at | status: passed / failed / error；响应截断 ≤ 1000 字符 |
| `defects` | id, task_id, case_id, category, severity, title, evidence_json, root_cause, suggestion, confidence, created_at | category: product_defect / test_case_issue / env_issue / unknown |
| `task_events` | id, task_id, seq, node, event_type, payload_json, duration_ms, created_at | 进度轮询与 Trace；event_type: node_start / node_end / llm_call / error |
| `kb_documents` | id, name, source_path, sha256, created_at | 知识库文档 |
| `kb_chunks` | id, doc_id, chunk_index, heading, content, embedding(BLOB float32), dim, created_at | 检索最小单元，`id` 即引用来源编号 |

**任务状态机（5 个状态）**：`created → running → waiting_review → running → completed`；任意阶段异常 → `failed`。具体走到哪一步看 `current_node` 与事件流，避免状态爆炸。

### 4.2 Pydantic 契约示例

**RequirementAnalysis**

```json
{
  "summary": "订单服务的登录、查询与取消规则",
  "requirements": [
    {
      "id": "REQ-003",
      "title": "已发货订单不可取消",
      "description": "用户尝试取消状态为 SHIPPED 的订单时，系统必须拒绝且订单状态不变",
      "priority": "P0",
      "rules": [{ "id": "BR-003", "text": "已发货（SHIPPED）订单不允许取消，返回 409" }],
      "acceptance_criteria": ["POST /api/orders/{id}/cancel 返回 409 且 error_code=ORDER_NOT_CANCELABLE"],
      "ambiguities": []
    }
  ]
}
```

**Test Case（注意：全部使用夹具占位符，不写死数据）**

```json
{
  "case_key": "TC-006",
  "requirement_ids": ["REQ-003"],
  "title": "取消已发货订单被拒绝",
  "category": "negative",
  "priority": "P0",
  "request": {
    "method": "POST",
    "path": "/api/orders/{{order:alice_shipped}}/cancel",
    "headers": { "Authorization": "Bearer {{token:alice}}" }
  },
  "expected": {
    "status_code": 409,
    "json_assertions": [
      { "path": "$.error_code", "op": "eq", "value": "ORDER_NOT_CANCELABLE" }
    ]
  },
  "rationale": "验证业务规则 BR-003",
  "knowledge_refs": ["order_business_rules#chunk-2"]
}
```

**Defect**

```json
{
  "case_key": "TC-006",
  "category": "product_defect",
  "severity": "high",
  "title": "已发货订单仍可被取消",
  "evidence": {
    "expected": "409 ORDER_NOT_CANCELABLE",
    "actual": "200 {\"order_id\":1002,\"status\":\"CANCELLED\"}",
    "rule_ref": "BR-003"
  },
  "root_cause": "取消接口未校验订单状态 SHIPPED",
  "suggestion": "在取消逻辑中增加状态判断，SHIPPED 时返回 409",
  "confidence": 0.92
}
```

**断言算子白名单**：`eq`、`ne`、`in`、`contains`、`exists`、`not_exists`、`gte`、`lte`（路径用简化 JSONPath，如 `$.error_code`、`$.items[0].status`）。后置校验发现未知算子或未知占位符 → 该用例判为非法。

### 4.3 测试夹具（`mock_api/fixtures.json`，前后端共用）

| 占位符 | 值 | 说明 |
| --- | --- | --- |
| `{{token:alice}}` / `{{token:bob}}` | 执行器预先登录获得 | 不在用例里写死明文 token |
| `{{token:invalid}}` | `invalid-token` | 无效令牌 |
| `{{username:alice}}` / `{{password:alice}}` | `alice` / `alice123` | 登录用例 |
| `{{username:bob}}` / `{{password:bob}}` | `bob` / `bob123` | 登录用例 |
| `{{password:wrong}}` | `wrong-pass` | 错误密码 |
| `{{order:alice_paid}}` | `1001` | alice 所有，PAID，可取消 |
| `{{order:alice_shipped}}` | `1002` | alice 所有，SHIPPED，不可取消 |
| `{{order:alice_cancelled}}` | `1004` | alice 所有，CANCELLED，不可重复取消 |
| `{{order:bob_paid}}` | `1003` | bob 所有，PAID；alice 访问应 403 |
| `{{order:not_exist}}` | `9999` | 不存在订单 |

### 4.4 Mock 电商 API 契约

用户：`alice/alice123`（user_id=1）、`bob/bob123`（user_id=2）。
订单字段：`order_id, user_id, status(PAID|SHIPPED|CANCELLED), amount`。
错误响应统一：`{"error_code": "...", "message": "..."}`。

| 接口 | 鉴权 | 正常行为 | 异常行为 |
| --- | --- | --- | --- |
| `POST /api/login` | 无 | 用户名密码正确 → 200 `{token, user_id}`（token 可用确定性值 `token-alice`） | 密码错误 → 401 `INVALID_CREDENTIALS` |
| `GET /api/orders/{order_id}` | `Authorization: Bearer <token>` | 本人订单 → 200 订单对象 | 未带/无效 token → 401 `UNAUTHORIZED`；订单不存在 → 404 `ORDER_NOT_FOUND`；他人订单 → 403 `FORBIDDEN` |
| `POST /api/orders/{order_id}/cancel` | 同上 | 本人 PAID → 200 `{order_id, status:"CANCELLED"}` | 未认证 401；不存在 404；他人订单 403；本人 SHIPPED → 409 `ORDER_NOT_CANCELABLE`；本人 CANCELLED → 409 `ORDER_ALREADY_CANCELLED` |

**Bug 模式（`MOCK_BUG_MODE=1`）只注入两个缺陷，其余行为不变：**

| 编号 | 缺陷 | 代码改动 |
| --- | --- | --- |
| BUG-01 | 越权查看：alice 查询 bob 的订单返回 200 及订单内容（应 403） | 查询接口跳过归属校验 |
| BUG-02 | 已发货订单可被取消：返回 200 且状态改为 CANCELLED（应 409） | 取消接口放宽状态判断 |

正常模式用于验证“用例全部通过”；Bug 模式用于验证“失败 → 缺陷归因 → 报告”闭环。两种模式各写一组 API 单元测试。

### 4.5 示例需求与知识库文件

- `sample_docs/order_requirement.md`：约 1 页，覆盖登录、查单、取消 4 条业务规则与异常码约定。
- `knowledge_base/order_api_spec.md`：接口路径、字段、鉴权、错误码。
- `knowledge_base/order_business_rules.md`：订单状态机与取消规则。
- `knowledge_base/test_standard.md`：等价类、边界值、权限/未认证、一用例一断言点等测试设计规范。

示例需求里写清「已发货不可取消」「只能查自己的订单」，Bug 模式下的 2 条失败即直接对应这两条规则，Defect Agent 有据可依。

---

## 5. Agent 与 Prompt 设计

### 5.1 结构化输出公共封装（`backend/agents/llm.py`）

```text
call_structured(task_id, node, system_prompt, user_payload, schema_cls, max_repair=2):
  1. 以 response_format={"type":"json_object"} 调用 LLM，temperature=0.1
  2. 去除 ```json 围栏，json.loads → schema_cls.model_validate
  3. 若失败：把「原始输出 + 校验错误列表 + 仅返回修正后的 JSON」追加为对话，重试
  4. 成功后写 task_events(llm_call: tokens, duration, attempt)；原始响应落盘
  5. 超过 max_repair 抛 StructuredOutputError，节点置任务 failed
```

所有 Agent 都接收**结构化上下文**而非完整对话历史；Prompt 里只放当前需要的字段，控制 Token。

### 5.2 Requirement Agent

**System Prompt（`prompts/requirement_v1.md`）**

```text
你是资深测试分析师。请把用户提供的需求文档解析为结构化需求，不设计具体测试用例。

规则：
1. 只抽取文档明确陈述或可直接推导的需求，不臆造接口、字段、状态码。
2. 每条需求独立编号 REQ-001、REQ-002……；规则编号 BR-001……。
3. 每条 rule 用「主体 + 条件 + 动作 + 结果」描述，可验证。
4. 验收标准尽量落到接口与方法、状态码、错误码；文档未说明时写入 ambiguities，不要自行补全。
5. 标注 priority：核心正常流程 P0，异常/权限 P1，其他 P2。
6. 仅输出符合给定 JSON Schema 的 JSON，不要 Markdown、不要解释文字。

输出结构：
{"summary": string, "requirements": [{"id","title","description","priority","rules":[{"id","text"}],"acceptance_criteria":[string],"ambiguities":[string]}]}
```

### 5.3 Test Design Agent（RAG 注入）

输入包含四块：① RequirementAnalysis JSON；② 检索到的知识片段 `[chunk_id, content]`；③ Mock API 摘要（仅路径/方法/错误码，不含实现代码）；④ 夹具键列表（仅键名，不含实现）。

**System Prompt（`prompts/test_design_v1.md`）**

```text
你是资深 API 测试设计工程师。请基于结构化需求和给定知识，为每条可测规则设计最小而充分的 API 测试用例。
用例将被确定性执行器自动执行，因此必须严格可执行。

硬约束：
1. 只能使用给定 API 列表中的 method 与 path；不得编造新接口。
2. 请求中的用户、密码、token、订单号必须使用给定夹具占位符（如 {{token:alice}}、{{order:alice_shipped}}），不得写死具体值；没有合适夹具的场景不要生成。
3. 每条用例只验证一个核心断言点；覆盖正常（positive）、异常（negative）、边界（boundary）、鉴权（auth）、越权（security）。
4. expected.status_code 必填；json_assertions 只允许算子 eq/ne/in/contains/exists/not_exists/gte/lte，path 形如 $.error_code。
5. 每条用例必须关联 requirement_ids；引用知识时填写 knowledge_refs 中的 chunk_id，未引用则为空数组。
6. 不要生成依赖前一条用例执行结果的串联用例（假设每条用例独立执行）。
7. 仅输出符合给定 JSON Schema 的 JSON，不要解释文字。

输出结构：
{"test_cases": [{"case_key":"TC-001","requirement_ids":[],"title":"","category":"positive|negative|boundary|auth|security","priority":"P0|P1|P2","request":{"method":"","path":"","headers":{},"params":null,"json":null},"expected":{"status_code":200,"json_assertions":[{"path":"$","op":"eq","value":null}]},"rationale":"","knowledge_refs":[]}]}
```

**后置校验（`post_validate_cases`，代码）**：丢弃 method+path 不在 API 列表、占位符未知、算子不在白名单、`status_code` 缺失的用例；对 `knowledge_refs` 做存在性校验；合法用例为 0 且 `repair_count < 2` 时回退重试，把丢弃原因反馈给模型；`case_key` 重复自动重排。合格标准：示例需求至少产出 8 条合法用例。

### 5.4 Defect Analysis Agent

仅对 `failed` / `error` 的用例逐条调用（不把全部结果灌进上下文）。

**System Prompt（`prompts/defect_v1.md`）**

```text
你是测试结果分析师。请根据失败用例的定义、预期、实际响应、关联需求规则与知识片段，判断失败原因。

分类标准：
- product_defect：被测系统实际行为明确违反需求或业务规则（如应 409 却返回 200、越权返回数据）。
- test_case_issue：用例预期写错、断言路径错、使用了不合适的数据。
- env_issue：连接失败、超时、5xx、服务不可用等环境或执行问题。
- unknown：证据不足，不能确定。

规则：
1. 只有预期与实际存在明确冲突且能引用具体规则时才判 product_defect；引用 rule id 与原文。
2. 证据必须引用实际 status_code 和响应体中的关键字段，不得编造未观察到的内容。
3. severity：越权/数据泄露 critical；核心业务规则被破坏 high；提示信息或非核心逻辑 medium；其余 low。
4. suggestion 给出面向开发的修复方向（1–2 句），不写大段代码。
5. 仅输出符合 Schema 的 JSON：{"case_key","category","severity","title","evidence":{"expected","actual","rule_ref"},"root_cause","suggestion","confidence"}
```

若结构化输出最终失败：代码兜底生成 `category=unknown, confidence=0` 的缺陷记录，不让整个任务挂掉。

### 5.5 Report Generator

确定性 Jinja2 渲染，不经 LLM：① 概览（任务、时间、目标环境、通过/失败/错误数、通过率、耗时、Token 消耗）；② 需求覆盖表（每条需求关联的用例数、通过数）；③ 用例结果明细（请求、预期、实际、耗时）；④ 缺陷清单（分类、严重级、证据、根因、建议、置信度）；⑤ 知识引用来源；⑥ 事件时间线附录。输出 `report.md` 与 `report.html`。

---

## 6. RAG 知识库

| 环节 | 方案 |
| --- | --- |
| 加载 | 读取 `knowledge_base/*.md`，按二级/三级标题切节；单节超过 400 字再滑窗切分（chunk 400 字，重叠 80 字） |
| 向量化 | `scripts/seed_kb.py` 调用 Embedding API（bge-m3，1024 维），float32 存入 `kb_chunks.embedding`；文档 `sha256` 未变则跳过重算 |
| 检索 | 问题由需求标题+规则拼成 → 向量化 → numpy 余弦相似度取 Top-3，过滤 `score < RAG_MIN_SCORE` |
| 兜底 | Embedding 未配置或调用失败：按关键词命中数 + 字面重合度排序，保证主链路不断 |
| 注入 | 以 `[chunk_id] 内容` 列表放入 Test Design Prompt；用例 `knowledge_refs` 回填；报告展示来源文档与节标题 |
| 可替换 | `Retriever.search(query, top_k) -> list[Chunk]` 接口隔离；P1 可换 Milvus Lite/Chroma，不影响上层 |

预期效果：生成「取消已发货订单」用例时能检索到 `order_business_rules#chunk-2`（已发货不可取消），并在报告中给出引用。

---

## 7. 确定性测试执行引擎

```text
已批准用例列表
  → SuiteBuilder：解析占位符（预登录拿 token；订单号查夹具表）
  → runs/{task_id}/suite.json
  → 子进程：pytest backend/executor/pytest_harness.py
       环境变量 TESTPILOT_SUITE=runs/{task_id}/suite.json
       参数 --junitxml=runs/{task_id}/junit.xml -q
  → 解析 JUnit XML：每条 testcase 对应 case_key，取 pass/fail、失败消息、耗时
  → 结果写 executions 表
```

| 要点 | 设计 |
| --- | --- |
| 夹具解析 | suite 构建前用 `MOCK_API_BASE_URL` 预热：alice、bob 登录换 token；解析不到 token → 整个套件标 `error(env)`，不误报缺陷 |
| 参数化 | `pytest.mark.parametrize` 读取 suite；每个 case 一个 pytest item；用例名绑定 `case_key` |
| 断言器 | `AssertionEvaluator` 实现 8 个白名单算子；状态码不匹配或断言失败 → `failed` 并记录断言消息；连接异常/超时/5xx → `error` 并记录异常类型 |
| 请求细节 | 每请求超时 5s；`follow_redirects=False`；目标 host 必须在 `ALLOWED_TARGET_HOSTS`；响应体入库截断 1000 字符 |
| 隔离与超时 | 每个任务独立 `runs/{task_id}/`；子进程超时 90s 强制结束并标 `error` |
| 独立性 | 用例之间不共享可变状态（Bug 模式会改订单状态，因此不同用例必须用不同夹具订单，如取消成功用 `alice_paid`、不可取消用 `alice_shipped`、重复取消用 `alice_cancelled`） |
| 失败分类 | 执行结果只有 passed/failed/error；是否产品缺陷交给 Defect Agent 判断 |

> 说明：Bug 模式会真实修改内存/DB 状态，因此每次执行前由 `reset_seed()` 重置 Mock API 数据（或 Mock API 使用内存态，启动即种子），防止用例间互相污染。

---

## 8. 后端 API 与任务状态机

| Method & Path | 说明 | 关键参数 / 返回 |
| --- | --- | --- |
| `GET /health` | 健康检查 | `{status, llm_configured}` |
| `POST /api/documents` | 上传需求文档（multipart）或粘贴文本 | 返回 `{document_id, chars}`；支持 .md/.txt/.pdf |
| `POST /api/tasks` | 创建任务 | `{title, document_id?, requirement_text?, target_base_url?, auto_approve?}` → 201 任务对象 |
| `GET /api/tasks` | 任务列表（分页） | `?limit=20&offset=0` → `{items, total}` |
| `GET /api/tasks/{id}` | 任务详情 + 进度 | 含 status、current_node、统计、最近事件；前端轮询此接口 |
| `POST /api/tasks/{id}/run` | 启动工作流（后台线程） | 202；仅 created/failed 可启动 |
| `GET /api/tasks/{id}/events` | 事件列表 / 增量轮询 | `?after_seq=12` → 事件数组；P1 加 `/events/stream` SSE |
| `GET /api/tasks/{id}/cases` | 查看生成用例与知识引用 | 按 requirement/category 分组 |
| `POST /api/tasks/{id}/approve` | 审批并恢复工作流 | `{approved_case_ids?: [...], approve_all?: true}`；202；仅 waiting_review 可调用 |
| `GET /api/tasks/{id}/results` | 执行结果 + 缺陷 | `{executions, defects}` |
| `GET /api/tasks/{id}/report` | 获取/下载报告 | `?format=md|html`；默认返回 JSON 摘要 + 文件 URL |

**运行机制**：`run` 接口用 FastAPI `BackgroundTasks` 启动同步函数 `run_workflow(task_id)`；`config = {"configurable": {"thread_id": task_id}}`；到 `human_review` 前中断时把任务置 `waiting_review`。`approve` 接口先把用例状态写入 DB，再 `graph.update_state(config, {"approved_case_ids": ids})` 并 `graph.invoke(None, config)` 恢复执行。每个节点通过事件回调更新 `tasks.status/current_node`。单进程 Uvicorn、SQLite WAL、写事务短小。

**错误约定**：业务错误统一 `{detail: {code, message}}`；LLM/执行失败在任务上体现为 `status=failed` + `error` 文本，不让接口 500 裸奔。

---

## 9. Streamlit 前端（单文件优先）

| 区域 | 内容与交互 |
| --- | --- |
| 侧边栏 | 产品名 + 导航：新建任务 / 任务列表；后端地址配置 |
| 新建任务 | 标题、上传文档或粘贴需求、目标环境（默认 Local Mock API）、`自动跳过审核` 勾选、创建并运行按钮 |
| 任务列表 | 表格：标题、状态、通过/失败数、创建时间；点击进入详情 |
| 任务详情-进度 | 节点时间线（Requirement → Test Design → 审核 → 执行 → 缺陷分析 → 报告），显示耗时与 Token；`st.fragment(run_every=2)` 或刷新按钮轮询 `GET /tasks/{id}` |
| 任务详情-用例审核 | 仅 `waiting_review` 显示：用例卡片/表格（标题、类别、预期、知识来源），勾选保留哪些，点击「批准并执行」→ `POST /approve` |
| 任务详情-结果 | 执行结果表（通过/失败/error、HTTP 状态、耗时、断言信息）；缺陷卡片（分类徽章、严重级、证据、建议） |
| 任务详情-报告 | Markdown 渲染预览 + 下载 `.md` / `.html` 按钮 |
| 异常提示 | 任务 failed 时展示 error；LLM 未配置时引导检查 `.env` |

原则：前端不直接访问数据库、不调用 LLM；所有状态来自后端接口，确保将来换 React 时后端不动。

---

## 10. 项目结构

```text
TestPilot/
├── backend/
│   ├── main.py                    # FastAPI 实例、路由挂载、启动初始化
│   ├── config.py                  # pydantic-settings 读取 .env
│   ├── api/
│   │   ├── documents.py
│   │   ├── tasks.py
│   │   └── deps.py
│   ├── agents/
│   │   ├── llm.py                 # 结构化输出 + 修复重试 + token 统计
│   │   ├── requirement.py
│   │   ├── test_design.py
│   │   ├── defect_analysis.py
│   │   └── prompts/{requirement_v1.md, test_design_v1.md, defect_v1.md}
│   ├── graph/
│   │   ├── state.py               # TestState
│   │   ├── nodes.py               # 节点函数 + Supervisor 路由
│   │   ├── workflow.py            # build_graph() + SqliteSaver
│   │   └── runner.py              # start / resume / 事件回调
│   ├── rag/
│   │   ├── loader.py              # 解析 + 切块
│   │   ├── embedding.py           # Embedding 客户端 + 兜底
│   │   ├── retriever.py           # search 接口 + numpy 余弦
│   │   └── ingest.py              # 入库脚本
│   ├── executor/
│   │   ├── fixtures.py            # 占位符解析 + 预登录
│   │   ├── suite_builder.py
│   │   ├── pytest_harness.py      # 通用 pytest 执行夹具
│   │   ├── assertions.py
│   │   └── runner.py              # 子进程 + JUnit XML 解析
│   ├── reporting/
│   │   ├── generator.py
│   │   └── templates/report.md.j2
│   ├── schemas/{requirement.py,test_case.py,result.py,defect.py,task.py}
│   ├── database/{models.py,session.py,init_db.py}
│   ├── services/{task_service.py,event_service.py}
│   └── cli.py                     # python -m backend.cli run --doc ...
├── mock_api/
│   ├── main.py                    # 3 个接口 + 鉴权 + 错误码
│   ├── seed.py                    # 用户/订单种子 + reset
│   ├── bug_mode.py                # BUG-01 / BUG-02 开关
│   └── fixtures.json              # 与执行器共用
├── frontend/app.py
├── knowledge_base/{order_api_spec.md,order_business_rules.md,test_standard.md}
├── sample_docs/order_requirement.md
├── scripts/{seed_kb.py,check_llm.py,demo.py,evaluate.py,start.ps1}
├── tests/{unit,integration,evaluation}
├── data/ runs/ reports/           # 运行时生成，gitignore
├── .env.example
├── pyproject.toml
├── uv.lock
└── README.md
```

---

## 11. 12 天冲刺排期

> 每个开发日按 4h 设计。节奏：前 10 分钟读昨日代码与今日验收标准 → 3h 编码 → 最后 30–40 分钟跑验收、`git commit`、记录阻塞。**当日未过验收不带入次日**，除非触发熔断。

### 11.1 总览与里程碑

| 里程碑 | 时点 | 判定标准 |
| --- | --- | --- |
| G1 地基可用 | D3 结束 | 三个进程中的两个（Mock API、后端）可启动；任务/文档 CRUD 与事件可查；Mock API 正常与 Bug 模式行为符合契约 |
| G2 工作流可暂停恢复 | D6 结束 | CLI 输入需求 → 生成合法用例 → 停在 waiting_review → 恢复后进入执行 |
| **G3 MVP 闭环** | **D8 结束** | `python -m backend.cli run` 正常模式全通过、Bug 模式产出 2 个 product_defect 与报告 |
| G4 产品验收 | D12 结束 | Streamlit 全流程可演示；README、评估指标、演示脚本、简历表述齐全；打 tag `v0.1.0` |

### 11.2 逐日任务

| 天 | 开发任务（约 4h） | 交付物与当日验收 |
| --- | --- | --- |
| **D1** | 初始化 Git、uv、依赖、目录骨架、`.env.example`、config；写 Pydantic 契约（需求/用例/结果/缺陷/任务）；SQLAlchemy 模型与建表；`/health`；pytest 冒烟。冻结 DB 表与 JSON 字段。 | `uvicorn backend.main:app` 启动，`/health` 返回 200；`pytest` 冒烟通过；首次 commit。 |
| **D2** | 实现 Mock 电商 API：种子数据、登录、查单、取消、Bearer 鉴权、统一错误码、`reset_seed`、`MOCK_BUG_MODE`；写 `fixtures.json`；为正常/Bug 模式写 API 测试。 | 正常模式：契约 4.4 每条规则用 HTTPX 测试通过；Bug 模式：仅 BUG-01、BUG-02 对应测试失败，其余通过；`/docs` 可见 3 个接口。 |
| **D3** | 文档上传（md/txt/pdf）与解析；任务 CRUD；状态字段与事件服务；`GET /tasks/{id}`、`/events`；把 Mock API、后端启动写成脚本。 | 用 HTTPX 调用：创建任务 → 查详情 → 事件表有记录；上传示例需求返回 `document_id`；**G1 通过**。 |
| **D4** | `agents/llm.py`：LLM/Embedding 客户端、JSON Mode、剥离围栏、Pydantic 校验、修复重试、token 统计、原始响应落盘；`scripts/check_llm.py`；Requirement Agent + Prompt；离线样例测试（用固定响应单测解析逻辑 + 1 次真实调用验证）。 | 示例需求 → 输出通过 `RequirementAnalysis` 校验，含 ≥4 条需求；故意给坏 JSON 时能自动修复或明确报错；token 记录正确。 |
| **D5** | RAG：loader/chunker、`seed_kb.py` 入库、numpy 余弦检索、关键词兜底、`Retriever.search`；Test Design Agent + Prompt；`post_validate_cases` 后置校验。 | 查询「已发货订单可以取消吗」能召回对应规则 chunk；示例需求生成 ≥8 条合法用例、每条带 requirement_ids 与知识引用；占位符全部在夹具白名单内。 |
| **D6** | LangGraph：`TestState`、节点封装、Supervisor 路由函数、条件边、重试计数、SqliteSaver、`interrupt_before=["human_review"]`、`runner.py`（start/resume）、`backend/cli.py`；事件写库。 | CLI 运行到 waiting_review 后退出并保存 Checkpoint；再次执行 resume 能继续到执行阶段；`auto_approve=true` 时直接穿过；**G2 通过**。 |
| **D7** | 执行引擎：fixtures 解析与预登录、SuiteBuilder、`pytest_harness.py`、8 个断言算子、子进程调用、JUnit XML 解析、executions 入库、超时与 host 白名单；用 D5 固定用例先测执行器。 | 正常 Mock 下固定套件全部通过；Bug 模式下对应 2 条失败、其它通过；断言失败消息准确；超时场景标 error；结果入库可查。 |
| **D8** | Defect Analysis Agent + Prompt；把「执行 → 缺陷」接入图；报告生成器（md/html）；CLI 全链路；`scripts/demo.py` 一键跑正常 + Bug 两轮。 | **MVP 闭环**：正常模式报告 100% 通过；Bug 模式报告含 2 个 `product_defect`，证据引用实际状态码/响应与规则编号；报告文件生成。**G3 通过**。 |
| **D9** | 补全 API：`POST /tasks/{id}/run` 后台线程、`/approve`（写用例状态 + update_state + invoke(None)）、`/cases`、`/results`、`/report`；在用例剔除场景下验证被剔除用例不执行；ASGI 集成测试（mock LLM 可选，真实调用标记 `llm`）。 | 不用 CLI，仅通过 `/docs` 或 HTTPX 脚本即可完成：创建 → 运行 → 停等 → 审批（剔除 1 条）→ 完成 → 拿报告；数据库无 locked 错误。 |
| **D10** | Streamlit 单文件：新建任务、任务列表、详情时间线轮询、用例勾选审批、结果/缺陷展示、报告预览与下载；错误提示。 | 浏览器完成完整流程；剔除的用例未出现在执行结果；刷新后历史任务可回看；截图/录屏留档。 |
| **D11** | 加固：LLM 未配置/超时/非法 JSON、文档为空、重复点击审批、任务失败提示；日志；`README`（架构、快速开始、截图）；`start.ps1` 一键启动；仅当进度领先再做 Dockerfile + compose。 | 删除 `data/ runs/ reports/` 后按 README 三步启动成功；人为断网/填错 Key 时任务 failed 且有可读错误，不崩溃。 |
| **D12** | 评估：`tests/evaluation/` 黄金集（3 份需求 × 固定样例）跑 3 次，记录指标；修复暴露问题；写 `docs/evaluation.md`、5 分钟演示脚本、架构图；按真实数据更新简历表述；打 tag。 | 指标表产出（见 12.2）；5 分钟演示一次通过；README 含指标与演示路径；**G4 通过**。 |

### 11.3 进度落后时的取舍顺序（从先砍到最后守）

1. Docker、SSE、图表美化、单/多 Agent 对照 → 直接砍到 P1。
2. 用例在线编辑、PDF 报告导出 → 砍。
3. Streamlit 页面精简为「列表 + 详情 + 审批 + 报告」四块，保留最关键演示路径。
4. RAG 退化为关键词检索（接口不变、引用保留）。
5. 最后守住：**结构化校验、3 个 Agent 工作流、真实执行、缺陷归因、报告、可重复演示**。这五项缺一不可。

### 11.4 全职加速映射（每天 7–8h 时约 7 天）

| 自然日 | 对应开发日 |
| --- | --- |
| 第 1 天 | D1 + D2 |
| 第 2 天 | D3 + D4 |
| 第 3 天 | D5 + D6 |
| 第 4 天 | D7 + D8（当天拿到 MVP） |
| 第 5 天 | D9 + D10（前后端联调） |
| 第 6 天 | D11 |
| 第 7 天 | D12（评估与交付，留半天缓冲） |

> 仅压缩自然日，不降低验收门：G3 仍要求端到端闭环可复现。

---

## 12. 测试、评估与验收

### 12.1 测试分层

| 层级 | 内容 | 是否依赖 LLM |
| --- | --- | --- |
| 单元测试 | 占位符解析、断言算子、后置校验、chunker、JUnit 解析、报告渲染、状态机路由（注入假输出） | 否 |
| Mock API 测试 | 正常模式全部规则 + Bug 模式 2 个缺陷 + 鉴权/错误码 | 否 |
| 集成测试 | FastAPI 全流程（LLM 用 stub 或真实 Key，标 `@pytest.mark.llm` 可按需跳过） | 部分 |
| 端到端评估 | 黄金集真实调用 LLM，记录质量、时延、Token | 是 |

### 12.2 评估指标（D12 填真实数据，不预先编造）

| 指标 | 目标值 | 测量方式 |
| --- | --- | --- |
| 结构化输出一次通过率 | ≥ 85%，修复后 100% | 统计各节点 `llm_call.attempt==1` 成功占比 |
| 生成用例可执行率 | ≥ 90% | 合法用例 / 原始生成用例 |
| 需求规则覆盖 | 示例需求 4 条规则全部有对应用例 | 人工核对 requirement_ids |
| 预埋缺陷召回率 | ≥ 80%（3 次运行命中 2 个缺陷的次数占比） | Bug 模式下 `product_defect` 且 case 对应正确 |
| 缺陷归因质量 | 正常模式失败为 0 时无误报 product_defect；Bug 模式证据引用正确 | 人工抽查报告 |
| 端到端时延 | 单任务 ≤ 90s | `tasks.finished_at - created_at` |
| 单任务成本 | 约 ¥0.05–0.2（随厂商价格） | token_in/out × 单价 |
| HITL 正确性 | 剔除用例 100% 不执行 | 集成测试断言 |

评估脚本把每次运行的结构化指标追加写入 `docs/evaluation.md`，便于和后续单 Agent 基线对比。

### 12.3 5 分钟演示脚本

1. **30s 开场**：展示架构图，一句话说明「3 个专业 Agent + 确定性执行引擎 + 报告」。
2. **正常模式（2 分钟）**：创建任务并上传示例需求 → 展示节点时间线 → 停在审核 → 查看用例及知识来源，剔除一条 → 批准 → 结果全部通过 → 打开报告。
3. **Bug 模式（2 分钟）**：切换 `MOCK_BUG_MODE=1` 重启 Mock API → 新建任务 → 2 条失败 → Defect Agent 输出 2 个缺陷及证据/建议 → 报告。
4. **20s 收尾**：展示事件 Trace、Token 消耗、评估指标与已知限制（RAG 轻量、单模型、单机）。

---

## 13. 成本与时间控制

### 13.1 LLM 成本估算（单任务）

| 节点 | 输入（约） | 输出（约） |
| --- | --- | --- |
| Requirement | 1.5k tokens | 0.8k |
| Test Design（含 Top-3 知识） | 3k | 2k |
| Defect（每条失败 1 次） | 1.5k × 失败数 | 0.8k × 失败数 |
| Embedding（查询 + 入库一次性） | 可忽略 | — |

单任务约 8k–15k tokens；加修复重试约上浮 50%。开发期固定 1–2 份需求文档 + 约 20 次联调调用，总成本通常不到一杯奶茶钱。控制手段：知识只算一次并按 `sha256` 缓存、节点只传结构化字段、`RAG_TOP_K=3`、输出长度限制、修复最多 2 次、开发期单测用 stub 不烧 Token。

### 13.2 熔断规则（避免卡死在单点）

| 触发条件 | 立即执行的降级方案 |
| --- | --- |
| Embedding 接口不可用或配置麻烦 | 关闭向量，仅保留关键词检索；`Retriever` 接口不变 |
| LangGraph `interrupt_before` / Checkpoint 恢复卡住超过 2h | 拆成 `graph_pre`（load→req→design）与 `graph_post`（execute→defect→report）两张图，审批状态存 DB、`/approve` 调用 `graph_post`；仍是 LangGraph 编排，Checkpoint 统一恢复放 P1 |
| 某节点 LLM 输出连续 2 次修复失败 | 记录原始响应，Requirement 失败则任务 failed 并提示；Defect 失败落 `unknown` 兜底 |
| 生成用例可执行率低于 70% | 收窄生成范围：只允许 API 摘要中的 3 个接口与给定夹具；Prompt 加 1 个正例；仍不达标则人工固定几条模板用例兜底演示 |
| D7 执行器子进程问题超过 2h | 退化为进程内 HTTPX 直接执行 + 自写结果列表（保留 `pytest_harness.py` 为可选项），但报告需注明；次日优先补回 |
| 某天进度落后 ≥ 1 天 | 按 11.3 顺序砍功能，不砍验收门；D11 只保留 README + 一键脚本 |

---

## 14. 风险清单

| 风险 | 可能性 | 影响 | 预防 / 应对 |
| --- | --- | --- | --- |
| LLM 返回非法 JSON 或夹带解释 | 高 | 中 | JSON Mode + 去围栏 + Pydantic 校验 + 错误回灌修复 2 次 + 原始响应落盘 |
| 用例编造订单号/接口导致不可执行 | 高 | 高 | Prompt 硬约束 + 后置代码校验剔除 + 夹具白名单 + 收窄 API 摘要 |
| Mock 数据被前一条用例修改导致误报 | 中 | 高 | 每次执行前重置种子；不同用例使用不同夹具订单 |
| LangGraph 版本/接口变化 | 中 | 中 | 锁 `uv.lock`；只用 StateGraph/条件边/SqliteSaver/interrupt 最小特性集；熔断拆分两图 |
| SQLite 并发写锁 | 中 | 中 | WAL、单进程单 worker、短事务；不并行跑多个任务 |
| 子进程 pytest 挂死 | 中 | 中 | 每请求 5s、套件 90s 超时；子进程 kill；错误标 error |
| 单任务断网/Key 错误导致任务卡 running | 中 | 中 | 顶层 try/except 统一置 failed + error；启动时检查 Key |
| 范围蔓延（想加 React/SSE/MCP） | 高 | 中 | 按 1.3/1.4 清单执行，P1 只能在 G4 通过后做 |
| API Key 泄露 | 低 | 高 | `.env` 入 gitignore；README 只放 `.env.example`；日志脱敏 |
| 测试请求打到外部地址 | 低 | 中 | `ALLOWED_TARGET_HOSTS` 白名单，默认仅本地 |
| 过度依赖 AI 生成代码导致讲不清 | 中 | 中 | 每日验收必须自己跑通并口述当日数据流；README 写决策理由；面试前过一遍 15 节问题 |

---

## 15. 简历与面试表达（完成后用真实数据替换占位符）

**TestPilot —— 基于 LangGraph 的多 Agent 智能 API 测试与质量分析平台**

技术栈：Python、LangGraph、FastAPI、LLM API、Pydantic v2、pytest、HTTPX、SQLite、Streamlit

1. 基于 LangGraph 构建 Supervisor–Worker 多 Agent 工作流，编排需求分析、测试设计、缺陷分析 3 个专业 Agent，通过共享状态、条件路由、有限修复重试与 SQLite Checkpoint 实现协同，并使用 `interrupt_before` 支持人工审核后恢复执行。
2. 设计数据驱动的 API 测试执行引擎：将 LLM 生成的结构化用例经夹具占位符解析后交由 pytest + HTTPX 子进程执行，解析 JUnit XML 回收结果；实现断言算子白名单、目标主机白名单、超时与环境错误隔离，保证执行确定性。
3. 构建本地测试知识库：文档切分后经 Embedding API 向量化存入 SQLite，检索 Top-K 业务规则与测试规范注入测试设计 Prompt，用例回填知识来源并在报告中引用；提供关键词兜底与可替换 Retriever 接口。
4. 通过 JSON Mode + Pydantic 校验 + 校验错误回灌重试提升结构化输出可靠性，一次通过率 `<实测>`%，修复后 `<实测>`%；自建事件表记录节点耗时、Token 与调用 Trace。
5. 基于 FastAPI + Streamlit 实现任务管理、审批、进度展示与 Markdown/HTML 报告生成；在预埋 2 类缺陷的 Mock 服务上，缺陷归因召回率 `<实测>`%。

**面试可讲清的 5 个问题**

- 为什么不让 LLM 直接生成 pytest 代码？→ 可执行性、可审核性、安全性；数据驱动的用例 + 通用夹具。
- Supervisor 为什么不用 LLM？→ 路由是确定规则，代码更可靠且可测试；LLM 用在开放任务上。
- 如何防止用例幻觉？→ API 摘要 + 夹具白名单 + 后置校验 + 回退修复；知识引用可追溯。
- HITL 具体如何暂停与恢复？→ `interrupt_before` + `thread_id=task_id` 的 SQLite Checkpoint + `update_state` + `invoke(None)`。
- 为什么不用 Milvus？→ 当前数据规模下暴力向量检索足够，规避 Windows 兼容与部署成本；接口预留替换路径。

---

## 16. 立刻开始：Day 1 清单

1. 在 `D:\TestPilot` 初始化仓库与忽略文件（`.env`、`.venv`、`data/`、`runs/`、`reports/`、`__pycache__`）。
2. 建虚拟环境并装依赖（uv 或 `python -m venv .venv`）：
   `fastapi`、`uvicorn[standard]`、`sqlalchemy`、`pydantic`、`pydantic-settings`、`langgraph`、`langgraph-checkpoint-sqlite`、`openai`、`httpx`、`pytest`、`python-multipart`、`jinja2`、`pypdf`、`numpy`、`streamlit`。
3. 复制 `.env.example` 为 `.env`，填入 LLM 与 Embedding 的 Key；先写 `scripts/check_llm.py` 各发一次最小请求确认通路。
4. 先把 4.2 的 Pydantic 契约与 4.1 的表结构写成代码并跑通建表——**今天之后不再随意改字段名**。
5. 当日只保留一个验收命令：启动后端 + `/health` 200 + `pytest` 冒烟通过 + `git commit`。

> 下一步若需要，我可以直接按本方案生成 D1–D2 的可运行项目骨架（契约、数据库模型、Mock API、夹具与冒烟测试）。