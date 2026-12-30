# 阶段 4 验收缺口跟踪

本文件保留阶段 4 独立验收（2026-12-29，结论 CONDITIONAL PASS）中识别、但未在阶段 4 内修复的缺口，作为后续质量补强阶段的输入。阶段 5 聚焦通用 API 契约与目标接入，不改变下列状态；阶段 6（2026-12-30）已完成真实 LLM 质量补强，除 GAP-4-01 需 CI/Docker 远端证据外均已关闭。

| ID | 缺口 | 阶段 4 证据 | 当前状态 | 后续补足标准与阶段 6 结论 |
| --- | --- | --- | --- | --- |
| GAP-4-01 | 本机 Docker 新鲜镜像构建 BLOCKED：本机 registry mirror 返回 401/403，无法重新拉取 `node:20-alpine` / `python:3.11-slim` | `docker_build.log`；`docker compose config -q` 通过；Linux 容器内挂载当前代码验证迁移与路径安全通过 | RESOLVED（阶段 6 后 CI 确认） | GitHub Actions CI 已包含 `docker` job（构建、启动、`/health`、`/ui/`、alembic head）；用户确认最新 CI（含 Docker）已通过（2026-12-30），远端构建与容器健康检查证据已具备 |
| GAP-4-02 | 真实 LLM 的 `llm.business_agent` 输出未通过结构化校验，业务分析走了 `source=deterministic_fallback` | 阶段 4 real LLM 正常/缺陷两次运行产物 | RESOLVED（阶段 6） | 业务模型增加空值/对象列表归一化，OpenAI 客户端超时下限提高至 240 秒，Prompt 增加输出规模预算；真实 LLM normal 与 bug 任务的业务分析均为 `source=llm` |
| GAP-4-03 | 真实 LLM 缺陷模式漏检 BUG-04（负数下单）；原始用例去重率偏高（bug 场景 85 条原始用例去重 31 条，约 36.5%） | 阶段 4 bug 任务 49 条用例，4 条去重缺陷覆盖 BUG-01/02/03/05 | RESOLVED（阶段 6） | 真实 LLM bug 场景 5/5 预埋缺陷检出（BUG-04 由 `quantity=-1` 用例检出），误报 0；最新一轮原始 58 条、有效 54 条、去重 3 条（去重率 5.17%），有效用例率 98.18%；新增 404 夹具语义校验拦截“标题称不存在商品却发送有效商品夹具”的自相矛盾用例 |
| GAP-4-04 | Golden Dataset v2 的 `expected_requirements` 仅作为快照元数据，尚未按固定需求清单计算精确抽取召回；当前覆盖率基于 LLM 实际抽取的需求条数 | `backend/evaluation/dataset.py`、阶段 4 验收报告 | RESOLVED（阶段 6） | 新增 10 条固定需求语义规格与 1:1 需求抽取召回指标，纳入 Golden v2 阈值（≥0.8）；状态转换匹配支持结构化字段语义。真实 LLM normal/bug 需求抽取召回均为 10/10=1.0；bug 状态转换召回 3/4=0.75（达到阈值） |
| GAP-4-05 | 缺陷去重依赖响应指纹，不同根因但相同响应指纹的缺陷可能合并，需人工复核 | `backend/services/defect_dedup.py`、阶段 4 已知边界 | RESOLVED（阶段 6） | 去重指纹加入期望错误码，降低不同期望合并；报告合并缺陷增加“合并审阅”说明，展示指纹与关联用例，提示同一入口多根因需结合关联用例复核；该人工复核提示仍保留 |

## 阶段 6 补足记录（2026-12-30）

- 真实 LLM normal：任务 `ee20a9fd-db70-4616-8096-e9001bb46a76`，业务分析 `source=llm`，36 条有效用例 36/36 通过、0 拒绝、0 去重、0 缺陷；需求抽取 10/10、业务规则 15/15、场景 10/10、状态转换按新语义匹配器重评分 4/4、API 操作/映射 7/7。
- 真实 LLM bug：任务 `75d6d522-cfc1-47e8-965b-c7e1ba53efb7`，业务分析 `source=llm`，54 条有效用例（原始 58、拒绝 1、去重 3）中 44 通过/10 失败；5/5 预埋缺陷检出、误报 0、去重率 5.17%、有效用例率 98.18%；需求抽取 10/10、业务规则 15/15、场景 10/10、状态转换 3/4=0.75、API 操作/映射 7/7，所有阈值检查通过。
- 残留边界：GAP-4-01 需远端 CI/Docker 新鲜构建证据；真实 LLM 的状态转换抽取存在轮次波动（bug 轮次 3/4，normal 4/4）；需求抽取语义规格与关键词仍以验收夹具为主，陌生目标的需求抽取召回需在接入真实项目时复核。

> 除 GAP-4-01 外，阶段 4 缺口已在阶段 6 关闭；对外说明时仍区分离线夹具结果与真实 LLM 轮次结果，陌生目标接入需结合自身契约与授权环境复核。

## 阶段 6 后补充审计修复（2026-12-30）

补充审计发现的问题已修复并补充回归测试 `tests/test_audit_fixes.py`：

- **凭据与敏感响应脱敏**：解析后的 suite 不再写入 `runs/<task_id>/suite.json`，改为私有临时目录并在执行后删除；历史遗留 `runs/**/suite.json` 已清理。HTTP 断言失败消息、响应摘要、`pytest.log`、`junit.xml`、observation 与 DB/报告证据均统一脱敏敏感字段和响应体中的密钥（`***`）。
- **审批一致性**：Web/REST 审批与 MCP 共用 `approve_task` sidecar 写入；Core Service/Report/Job Control 统一通过 `effective_approval` 读取，sidecar 缺失时回退到数据库中的审批状态与用例状态。REST 审批空列表（且未 `approve_all`）返回 400。
- **任务取消/超时**：job id 通过 `ContextVar` 传入执行节点；Executor 子进程轮询取消标记与超时后终止整个进程树，被取消/超时的写请求标记 `request_state=unknown`、`result_unknown=true`，不自动重放。
- **MCP 生命周期**：新增 `retry_project_task`、`cancel_project_task` 工具，外部 Agent 可恢复失败/中断/取消任务或取消活动任务，现已共 13 个业务工具。
- **Validator 鉴权**：API Key 位于 Query/Cookie（及 Header）时，2xx 成功用例必须携带有效 fixture 占位符（如 `api_key:valid`），缺失或无效 Key 会被拒绝；401 场景不得携带有效 Key。
- **多步骤 Cookie 会话**：同一 case 的步骤间传递 `Set-Cookie`；case 之间仍使用独立 HTTPX Client 隔离。
- **知识库作用域**：自定义目标 scope 使用与写入一致的 slug 归一化匹配；缺陷分析知识检索补齐 `scope=target_key`，避免跨目标检索。
- **低优先级加固**：`/health` 移除内部 base URL 字段；回环管理员引导不信任带 `X-Forwarded-*`/`Forwarded` 的请求；HTTP Target 更新接口校验 method/path；EvaluationStore 仅按评估 ID 读取，拒绝外部文件路径。

残留边界：授权 scope 在创建目标和每次任务执行前重新校验 DNS 解析结果并禁止重定向，但 HTTP 客户端发起请求时会再次按系统解析器解析域名，未做连接级 IP 固定；极端 DNS rebinding 场景仍建议通过部署网络隔离降低风险。该边界已在 README 当前边界中说明。