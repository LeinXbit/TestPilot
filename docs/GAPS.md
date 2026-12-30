# 阶段 4 验收缺口跟踪

本文件保留阶段 4 独立验收（2026-12-29，结论 CONDITIONAL PASS）中识别、但未在阶段 4 内修复的缺口，作为后续质量补强阶段的输入。阶段 5 聚焦通用 API 契约与目标接入，不改变下列状态；完成阶段 5 后再按优先级回归补足。

| ID | 缺口 | 阶段 4 证据 | 当前状态 | 后续补足标准 |
| --- | --- | --- | --- | --- |
| GAP-4-01 | 本机 Docker 新鲜镜像构建 BLOCKED：本机 registry mirror 返回 401/403，无法重新拉取 `node:20-alpine` / `python:3.11-slim` | `docker_build.log`；`docker compose config -q` 通过；Linux 容器内挂载当前代码验证迁移与路径安全通过 | OPEN | GitHub Actions 或可访问 Docker Hub 的环境完成 `docker build` 与容器 `/health` 验证，并保留日志 |
| GAP-4-02 | 真实 LLM 的 `llm.business_agent` 输出未通过结构化校验，业务分析走了 `source=deterministic_fallback` | 阶段 4 real LLM 正常/缺陷两次运行产物 | OPEN | 修复业务分析 Prompt/结构校验/修复重试；真实 LLM 运行产出 `source=llm` 且业务模型通过校验 |
| GAP-4-03 | 真实 LLM 缺陷模式漏检 BUG-04（负数下单）；原始用例去重率偏高（bug 场景 85 条原始用例去重 31 条，约 36.5%） | 阶段 4 bug 任务 49 条用例，4 条去重缺陷覆盖 BUG-01/02/03/05 | OPEN | Golden v2 bug 场景达到 5/5 预埋缺陷检出，且生成提示/设计策略降低重复用例比例 |
| GAP-4-04 | Golden Dataset v2 的 `expected_requirements` 仅作为快照元数据，尚未按固定需求清单计算精确抽取召回；当前覆盖率基于 LLM 实际抽取的需求条数 | `backend/evaluation/dataset.py`、阶段 4 验收报告 | OPEN | 评估定义需求抽取召回指标（分子/分母/样本量明确），并纳入 Golden v2 阈值与报告 |
| GAP-4-05 | 缺陷去重依赖响应指纹，不同根因但相同响应指纹的缺陷可能合并，需人工复核 | `backend/services/defect_dedup.py`、阶段 4 已知边界 | OPEN | 评审去重键或补充根因字段，并在报告中给出合并审阅入口/说明 |

## 补足顺序建议

1. GAP-4-02（业务分析 LLM 主路径）与 GAP-4-03（BUG-04 检出与重复率）；
2. GAP-4-04（需求抽取召回指标）；
3. GAP-4-01（CI/Docker 新鲜构建验证）；
4. GAP-4-05（去重策略复核）。

> 缺口未关闭前，对外说明继续遵循阶段 4 验收结论：真实 LLM 生成质量与缺陷检出存在波动，不将离线夹具结果等同于真实模型能力。