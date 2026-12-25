import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Clock,
  FileCheck2,
  Gauge,
  Layers,
  PlayCircle,
  Plus,
  ShieldCheck,
  Target,
} from 'lucide-react';
import { api } from '../api/endpoints';
import { describeError } from '../api/client';
import { queryKeys } from '../api/queryKeys';
import type { RecentRun } from '../api/types';
import { TASK_STATUS_LABEL, TASK_STATUS_TONE, NODE_LABEL, SEVERITY_TONE, type Tone } from '../lib/constants';
import { fmtCompactTime, fmtMs, fmtNumber, fmtRelativeTime, fmtTokens, pct, shortId } from '../lib/format';
import { useDocumentTitle } from '../lib/hooks';
import { NewRunModal } from '../components/NewRunModal';
import {
  Badge,
  BarRow,
  Button,
  EmptyState,
  ErrorState,
  LoadingState,
  PageHeader,
  Panel,
  ProgressBar,
  StatTile,
  StatusPill,
} from '../components/ui';

function runStats(run: RecentRun) {
  const stats = run.stats ?? {};
  return {
    total: Number(stats.cases_total ?? 0),
    executed: Number(stats.executed ?? 0),
    passed: Number(stats.passed ?? 0),
    failed: Number(stats.failed ?? 0),
    defects: Number(stats.defects ?? 0),
    passRate: stats.pass_rate as number | undefined,
  };
}

export function DashboardPage() {
  useDocumentTitle('总览');
  const navigate = useNavigate();
  const [newRunOpen, setNewRunOpen] = useState(false);

  const overview = useQuery({
    queryKey: queryKeys.overview,
    queryFn: ({ signal }) => api.overview(signal),
    refetchInterval: 15_000,
  });
  const status = useQuery({
    queryKey: queryKeys.system.status,
    queryFn: ({ signal }) => api.system.status(signal),
    refetchInterval: 60_000,
    retry: false,
  });
  const agents = useQuery({
    queryKey: queryKeys.system.agents,
    queryFn: ({ signal }) => api.system.agents(signal),
    staleTime: 120_000,
  });

  const data = overview.data;
  const kpis = data?.kpis;

  const donutStyle = useMemo(() => {
    if (!data) return { background: 'var(--bg-3)' };
    const dist = data.status_distribution;
    const total = dist.passed + dist.failed + dist.error + dist.pending;
    if (!total) return { background: 'var(--bg-3)' };
    const p1 = (dist.passed / total) * 100;
    const p2 = p1 + (dist.failed / total) * 100;
    const p3 = p2 + (dist.error / total) * 100;
    return {
      background: `conic-gradient(var(--green) 0 ${p1}%, var(--red) ${p1}% ${p2}%, var(--amber) ${p2}% ${p3}%, var(--bg-4) ${p3}% 100%)`,
    };
  }, [data]);

  const trendMax = useMemo(() => {
    if (!data) return 1;
    return Math.max(1, ...data.trend.map((point) => point.passed + point.failed + point.error));
  }, [data]);

  const agentName = useMemo(() => {
    const map = new Map<string, string>();
    for (const agent of agents.data?.agents ?? []) map.set(agent.id, agent.name);
    for (const [id, name] of Object.entries(NODE_LABEL)) map.set(id, name);
    return map;
  }, [agents.data]);

  const activeRuns = (kpis?.running_tasks ?? 0) + (kpis?.waiting_review ?? 0);

  return (
    <div className="page">
      <PageHeader
        title="运营总览"
        description="测试编排、质量门禁与执行结果的统一运营视图。数据直接来自 TestPilot Core Service 与当前工作区。"
        actions={
          <>
            <Button variant="secondary" icon={<PlayCircle size={14} />} onClick={() => navigate('/runs')}>
              全部运行
            </Button>
            <Button variant="primary" icon={<Plus size={14} />} onClick={() => setNewRunOpen(true)}>
              新建测试项目
            </Button>
          </>
        }
      />

      {overview.isLoading && <LoadingState label="正在加载运营指标…" cards={4} />}
      {overview.isError && <ErrorState title="无法加载运营指标" error={overview.error} onRetry={() => overview.refetch()} />}

      {data && kpis && (
        <>
          {(() => {
            const steps = [
              {
                title: '配置模型 Provider',
                detail: status.data?.llm.configured ? `已就绪：${status.data.llm.provider} / ${status.data.llm.model}` : '推荐云端 OpenAI-compatible API，也可选本地 Ollama',
                done: Boolean(status.data?.llm.configured),
                action: () => navigate('/runtimes'),
                actionLabel: status.data?.llm.configured ? '查看模型' : '配置模型',
              },
              {
                title: '接入测试目标',
                detail: (status.data?.targets?.length ?? 0) > 0 ? `已接入 ${status.data!.targets.length} 个目标` : '接入 OpenAPI、Base URL 或手动 HTTP 端点',
                done: (status.data?.targets?.length ?? 0) > 0,
                action: () => navigate('/projects?tab=targets'),
                actionLabel: '管理目标',
              },
              {
                title: '创建测试项目',
                detail: kpis.total_tasks > 0 ? `已有 ${kpis.total_tasks} 个项目` : '描述需求并显式选择测试目标',
                done: kpis.total_tasks > 0,
                action: () => setNewRunOpen(true),
                actionLabel: '新建项目',
              },
              {
                title: '审核并执行',
                detail: kpis.completed_tasks > 0 ? `已有 ${kpis.completed_tasks} 个完成运行` : '生成用例后人工审批，再执行并查看报告',
                done: kpis.completed_tasks > 0,
                action: () => navigate('/runs'),
                actionLabel: '查看运行',
              },
            ];
            if (steps.every((step) => step.done)) return null;
            return (
              <Panel
                title="开始使用"
                subtitle="按真实工作流完成首次配置；已完成的步骤会自动打勾，不需要额外长向导"
              >
                <div className="onboarding-grid">
                  {steps.map((step, index) => (
                    <div className={`onboarding-step ${step.done ? 'done' : ''}`} key={step.title}>
                      <div className="onboarding-step-head">
                        <span className="onboarding-num">{step.done ? <CheckCircle2 size={14} /> : index + 1}</span>
                        <strong>{step.title}</strong>
                      </div>
                      <p>{step.detail}</p>
                      <Button size="sm" variant={step.done ? 'ghost' : 'secondary'} onClick={step.action}>
                        {step.actionLabel} <ArrowRight size={11} />
                      </Button>
                    </div>
                  ))}
                </div>
              </Panel>
            );
          })()}

          <div className="stat-grid">
            <StatTile
              label="活跃运行"
              value={activeRuns}
              hint={`${kpis.running_tasks} 个运行中 · ${kpis.waiting_review} 个待审批`}
              tone={activeRuns > 0 ? 'info' : 'neutral'}
              icon={<Activity size={15} />}
            />
            <StatTile
              label="测试运行"
              value={fmtNumber(kpis.total_tasks)}
              hint={`${kpis.completed_tasks} 完成 · ${kpis.failed_tasks} 失败`}
              tone="neutral"
              icon={<Layers size={15} />}
            />
            <StatTile
              label="用例通过率"
              value={pct(kpis.pass_rate, 1)}
              hint={`${kpis.passed} 通过 / ${kpis.executed} 已执行`}
              tone={kpis.pass_rate >= 0.9 ? 'success' : kpis.executed > 0 ? 'warning' : 'neutral'}
              icon={<CheckCircle2 size={15} />}
            />
            <StatTile
              label="需求覆盖率"
              value={pct(kpis.requirement_coverage, 0)}
              hint={`已覆盖 ${kpis.requirement_covered}/${kpis.requirement_total} 条需求`}
              tone={kpis.requirement_coverage >= 0.9 ? 'success' : kpis.requirement_total > 0 ? 'warning' : 'neutral'}
              icon={<Target size={15} />}
            />
            <StatTile
              label="待处理缺陷"
              value={fmtNumber(kpis.defects)}
              hint={`${data.severity_distribution.critical} 严重 · ${data.severity_distribution.high} 高`}
              tone={data.severity_distribution.critical > 0 ? 'danger' : kpis.defects > 0 ? 'warning' : 'neutral'}
              icon={<AlertTriangle size={15} />}
            />
            <StatTile
              label="平均耗时"
              value={fmtMs(kpis.avg_duration_ms)}
              hint={`${fmtTokens(kpis.total_tokens)} Token · ${kpis.total_cases} 条用例`}
              tone="violet"
              icon={<Clock size={15} />}
            />
          </div>

          <div className="grid grid-2">
            <Panel
              title="执行趋势 · 最近 7 天"
              subtitle="按天统计的执行结果与任务创建量"
              actions={
                <div className="legend">
                  <span>
                    <span className="legend-dot bg-success" />
                    通过
                  </span>
                  <span>
                    <span className="legend-dot bg-danger" />
                    失败
                  </span>
                  <span>
                    <span className="legend-dot bg-warning" />
                    异常
                  </span>
                </div>
              }
            >
              <div className="trend" aria-label="7 day execution trend">
                {data.trend.map((point) => {
                  const total = point.passed + point.failed + point.error;
                  const h = (value: number) => `${Math.max(value > 0 ? 5 : 0, (value / trendMax) * 86)}px`;
                  return (
                    <div className="trend-col" key={point.date} title={`${point.date}: ${point.passed} passed, ${point.failed} failed, ${point.error} error, ${point.tasks} tasks`}>
                      <div className="trend-stack">
                        {point.error > 0 && <div className="trend-seg bg-warning" style={{ height: h(point.error) }} />}
                        {point.failed > 0 && <div className="trend-seg bg-danger" style={{ height: h(point.failed) }} />}
                        {point.passed > 0 && <div className="trend-seg bg-success" style={{ height: h(point.passed) }} />}
                        {total === 0 && <div className="trend-seg" style={{ height: 3, background: 'var(--bg-4)' }} />}
                      </div>
                      <span className="trend-label">{point.date}</span>
                    </div>
                  );
                })}
              </div>
              <div className="row-between" style={{ marginTop: 8, paddingTop: 8, borderTop: '1px solid var(--border)' }}>
                <span className="small dim">今日：{data.trend[data.trend.length - 1]?.tasks ?? 0} 个任务，{data.trend[data.trend.length - 1]?.passed ?? 0} 通过</span>
                <span className="small dim">每 15 秒自动刷新</span>
              </div>
            </Panel>

            <Panel title="质量态势" subtitle="用例执行结果与缺陷等级分布">
              <div className="donut-wrap">
                <div className="donut" style={donutStyle}>
                  <div className="donut-center">
                    <strong>{pct(kpis.pass_rate, 0)}</strong>
                    <span>通过率</span>
                  </div>
                </div>
                <div className="donut-legend">
                  <div className="donut-legend-row">
                    <span>
                      <span className="legend-dot bg-success" />
                      通过
                    </span>
                    <strong>{data.status_distribution.passed}</strong>
                  </div>
                  <div className="donut-legend-row">
                    <span>
                      <span className="legend-dot bg-danger" />
                      失败
                    </span>
                    <strong>{data.status_distribution.failed}</strong>
                  </div>
                  <div className="donut-legend-row">
                    <span>
                      <span className="legend-dot bg-warning" />
                      异常
                    </span>
                    <strong>{data.status_distribution.error}</strong>
                  </div>
                  <div className="donut-legend-row">
                    <span>
                      <span className="legend-dot bg-neutral" />
                      待执行
                    </span>
                    <strong>{data.status_distribution.pending}</strong>
                  </div>
                </div>
              </div>
              <div style={{ marginTop: 10, paddingTop: 9, borderTop: '1px solid var(--border)' }}>
                <div className="row-between" style={{ marginBottom: 4 }}>
                  <span className="small dim">缺陷等级</span>
                  <span className="small mono">{kpis.defects} total</span>
                </div>
                {(['critical', 'high', 'medium', 'low'] as const).map((severity) => (
                  <BarRow
                    key={severity}
                    label={({ critical: '严重', high: '高危', medium: '中危', low: '低危' } as Record<string, string>)[severity] ?? severity}
                    value={data.severity_distribution[severity]}
                    max={Math.max(1, kpis.defects)}
                    tone={SEVERITY_TONE[severity] as Tone}
                  />
                ))}
              </div>
            </Panel>
          </div>

          <div className="split-2">
            <Panel
              title="最近测试运行"
              subtitle="最近创建的项目与执行批次"
              flush
              actions={
                <Button size="sm" variant="ghost" onClick={() => navigate('/runs')}>
                  查看全部 <ArrowRight size={12} />
                </Button>
              }
            >
              {data.recent_runs.length === 0 ? (
                <EmptyState
                  title="还没有测试项目"
                  description="接入一个目标并提交需求文档，TestPilot 将自动完成需求分析、用例设计、审批与执行。"
                  action={
                    <Button variant="primary" icon={<Plus size={13} />} onClick={() => setNewRunOpen(true)}>
                      新建测试项目
                    </Button>
                  }
                />
              ) : (
                <div className="table-wrap">
                  <table className="data-table compact">
                    <thead>
                      <tr>
                        <th>项目 / 批次</th>
                        <th>测试目标</th>
                        <th>状态</th>
                        <th>阶段</th>
                        <th className="num">用例</th>
                        <th className="num">通过</th>
                        <th className="num">缺陷</th>
                        <th>创建时间</th>
                      </tr>
                    </thead>
                    <tbody>
                      {data.recent_runs.map((run) => {
                        const stats = runStats(run);
                        return (
                          <tr key={run.id} className="clickable" onClick={() => navigate(`/runs/${run.id}`)}>
                            <td>
                              <div className="cell-main truncate" style={{ maxWidth: 240 }}>
                                {run.title}
                              </div>
                              <div className="cell-id">{shortId(run.id)}</div>
                            </td>
                            <td>
                              <span className="small">{run.target_name || run.target_key}</span>
                            </td>
                            <td>
                              <StatusPill tone={TASK_STATUS_TONE[run.status] ?? 'neutral'} pulse={run.status === 'running'}>
                                {TASK_STATUS_LABEL[run.status] ?? run.status}
                              </StatusPill>
                            </td>
                            <td>
                              <span className="small dim">{run.current_node ? agentName.get(run.current_node) ?? run.current_node : '—'}</span>
                            </td>
                            <td className="num">{stats.total}</td>
                            <td className="num">{stats.executed > 0 ? pct(stats.passRate ?? stats.passed / Math.max(1, stats.executed), 0) : '—'}</td>
                            <td className="num" style={{ color: stats.defects > 0 ? 'var(--red)' : undefined }}>
                              {stats.defects}
                            </td>
                            <td className="small dim" title={fmtCompactTime(run.created_at)}>
                              {fmtRelativeTime(run.created_at)}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </Panel>

            <div className="stack">
              <Panel
                title="运行时与环境"
                subtitle="当前工作区生效的模型与依赖状态"
                actions={
                  <Button size="sm" variant="ghost" onClick={() => navigate('/system')}>
                    系统设置 <ArrowRight size={12} />
                  </Button>
                }
              >
                <dl className="kv-list">
                  <div className="kv-row">
                    <dt>模型 Provider</dt>
                    <dd>
                      <Badge tone={data.runtime.llm_provider === 'stub' ? 'warning' : 'info'} mono>
                        {data.runtime.llm_provider}
                      </Badge>{' '}
                      <span className="mono small">{data.runtime.model}</span>
                    </dd>
                  </div>
                  <div className="kv-row">
                    <dt>嵌入 / 向量</dt>
                    <dd>
                      <span className="mono small">
                        {data.runtime.embedding_provider} · {data.runtime.embedding_dim}d · {data.runtime.vector_backend}
                      </span>
                    </dd>
                  </div>
                  <div className="kv-row">
                    <dt>知识库</dt>
                    <dd className="small">
                      {data.runtime.knowledge_documents} 篇文档 · {data.runtime.knowledge_chunks} 个分块
                    </dd>
                  </div>
                  <div className="kv-row">
                    <dt>测试目标可达性</dt>
                    <dd>
                      <div className="row" style={{ gap: 5 }}>
                        {(status.data?.targets ?? []).map((target) => (
                          <StatusPill key={target.key} tone={target.reachable ? 'success' : 'danger'}>
                            {target.name} {target.reachable ? '可达' : '不可达'}
                          </StatusPill>
                        ))}
                        {!status.data && <span className="dim small">加载中…</span>}
                        {(status.data?.targets?.length ?? 0) === 0 && status.data && <span className="dim small">尚未接入测试目标</span>}
                      </div>
                    </dd>
                  </div>
                  <div className="kv-row">
                    <dt>修复预算</dt>
                    <dd className="mono small">max_repair = {data.runtime.max_repair}</dd>
                  </div>
                </dl>
              </Panel>

              <Panel title="常用入口" subtitle="常用工作流入口">
                <div className="quick-actions">
                  <Button icon={<Plus size={13} />} variant="primary" size="sm" onClick={() => setNewRunOpen(true)}>
                    新建测试项目
                  </Button>
                  <Button icon={<Target size={13} />} size="sm" onClick={() => navigate('/projects')}>
                    项目与目标
                  </Button>
                  <Button icon={<FileCheck2 size={13} />} size="sm" onClick={() => navigate('/cases')}>
                    审核用例
                  </Button>
                  <Button icon={<ShieldCheck size={13} />} size="sm" onClick={() => navigate('/workflow')}>
                    Agent 工作流
                  </Button>
                  <Button icon={<Gauge size={13} />} size="sm" onClick={() => navigate('/observability')}>
                    可观测性
                  </Button>
                </div>
              </Panel>
            </div>
          </div>

          <Panel
            title="Agent 吞吐统计"
            subtitle="按事件聚合的各 Agent 调用、Token 与延迟（全局）"
            flush
            actions={
              <Button size="sm" variant="ghost" onClick={() => navigate('/workflow')}>
                工作流目录 <ArrowRight size={12} />
              </Button>
            }
          >
            <div className="table-wrap">
              <table className="data-table compact">
                <thead>
                  <tr>
                    <th>Agent 阶段</th>
                    <th className="num">模型调用</th>
                    <th className="num">执行次数</th>
                    <th className="num">失败</th>
                    <th className="num">输入 Token</th>
                    <th className="num">输出 Token</th>
                    <th className="num">耗时</th>
                    <th>占比</th>
                  </tr>
                </thead>
                <tbody>
                  {data.agent_stats.map((agent) => {
                    const maxLatency = Math.max(1, ...data.agent_stats.map((item) => item.latency_ms));
                    return (
                      <tr key={agent.node}>
                        <td>
                          <span className="cell-main small">{agentName.get(agent.node) ?? agent.node}</span>
                          <span className="cell-id" style={{ marginLeft: 6 }}>
                            {agent.node}
                          </span>
                        </td>
                        <td className="num">{agent.calls}</td>
                        <td className="num">{agent.invocations}</td>
                        <td className="num" style={{ color: agent.failures + agent.errors > 0 ? 'var(--red)' : undefined }}>
                          {agent.failures + agent.errors}
                        </td>
                        <td className="num">{fmtNumber(agent.tokens_in)}</td>
                        <td className="num">{fmtNumber(agent.tokens_out)}</td>
                        <td className="num">{fmtMs(agent.latency_ms)}</td>
                        <td style={{ width: 100 }}>
                          <ProgressBar value={(agent.latency_ms / maxLatency) * 100} tone={agent.latency_ms > maxLatency * 0.5 ? 'warning' : 'info'} />
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </Panel>
        </>
      )}

      {overview.isError && <div className="small dim">错误详情：{describeError(overview.error)}</div>}
      <NewRunModal open={newRunOpen} onClose={() => setNewRunOpen(false)} />
    </div>
  );
}