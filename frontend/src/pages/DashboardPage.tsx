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
  useDocumentTitle('Dashboard');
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
        title="Operations Dashboard"
        description="测试编排、质量门禁与执行结果的统一运营视图。数据直接来自 TestPilot 后端和当前本地工作区。"
        actions={
          <>
            <Button variant="secondary" icon={<PlayCircle size={14} />} onClick={() => navigate('/runs')}>
              All runs
            </Button>
            <Button variant="primary" icon={<Plus size={14} />} onClick={() => setNewRunOpen(true)}>
              New test project
            </Button>
          </>
        }
      />

      {overview.isLoading && <LoadingState label="正在加载运营指标…" cards={4} />}
      {overview.isError && <ErrorState title="无法加载运营指标" error={overview.error} onRetry={() => overview.refetch()} />}

      {data && kpis && (
        <>
          <div className="stat-grid">
            <StatTile
              label="Active runs"
              value={activeRuns}
              hint={`${kpis.running_tasks} running · ${kpis.waiting_review} waiting review`}
              tone={activeRuns > 0 ? 'info' : 'neutral'}
              icon={<Activity size={15} />}
            />
            <StatTile
              label="Test runs"
              value={fmtNumber(kpis.total_tasks)}
              hint={`${kpis.completed_tasks} completed · ${kpis.failed_tasks} failed`}
              tone="neutral"
              icon={<Layers size={15} />}
            />
            <StatTile
              label="Pass rate"
              value={pct(kpis.pass_rate, 1)}
              hint={`${kpis.passed} passed / ${kpis.executed} executed`}
              tone={kpis.pass_rate >= 0.9 ? 'success' : kpis.executed > 0 ? 'warning' : 'neutral'}
              icon={<CheckCircle2 size={15} />}
            />
            <StatTile
              label="Requirement coverage"
              value={pct(kpis.requirement_coverage, 0)}
              hint={`${kpis.requirement_covered}/${kpis.requirement_total} requirements covered`}
              tone={kpis.requirement_coverage >= 0.9 ? 'success' : kpis.requirement_total > 0 ? 'warning' : 'neutral'}
              icon={<Target size={15} />}
            />
            <StatTile
              label="Open defects"
              value={fmtNumber(kpis.defects)}
              hint={`${data.severity_distribution.critical} critical · ${data.severity_distribution.high} high`}
              tone={data.severity_distribution.critical > 0 ? 'danger' : kpis.defects > 0 ? 'warning' : 'neutral'}
              icon={<AlertTriangle size={15} />}
            />
            <StatTile
              label="Avg duration"
              value={fmtMs(kpis.avg_duration_ms)}
              hint={`${fmtTokens(kpis.total_tokens)} tokens · ${kpis.total_cases} cases`}
              tone="violet"
              icon={<Clock size={15} />}
            />
          </div>

          <div className="grid grid-2">
            <Panel
              title="Execution trend · last 7 days"
              subtitle="按天统计的执行结果与任务创建量"
              actions={
                <div className="legend">
                  <span>
                    <span className="legend-dot bg-success" />
                    Passed
                  </span>
                  <span>
                    <span className="legend-dot bg-danger" />
                    Failed
                  </span>
                  <span>
                    <span className="legend-dot bg-warning" />
                    Error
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
                <span className="small dim">Auto-refresh 15s</span>
              </div>
            </Panel>

            <Panel title="Quality posture" subtitle="用例执行结果与缺陷等级分布">
              <div className="donut-wrap">
                <div className="donut" style={donutStyle}>
                  <div className="donut-center">
                    <strong>{pct(kpis.pass_rate, 0)}</strong>
                    <span>pass rate</span>
                  </div>
                </div>
                <div className="donut-legend">
                  <div className="donut-legend-row">
                    <span>
                      <span className="legend-dot bg-success" />
                      Passed
                    </span>
                    <strong>{data.status_distribution.passed}</strong>
                  </div>
                  <div className="donut-legend-row">
                    <span>
                      <span className="legend-dot bg-danger" />
                      Failed
                    </span>
                    <strong>{data.status_distribution.failed}</strong>
                  </div>
                  <div className="donut-legend-row">
                    <span>
                      <span className="legend-dot bg-warning" />
                      Error
                    </span>
                    <strong>{data.status_distribution.error}</strong>
                  </div>
                  <div className="donut-legend-row">
                    <span>
                      <span className="legend-dot bg-neutral" />
                      Pending
                    </span>
                    <strong>{data.status_distribution.pending}</strong>
                  </div>
                </div>
              </div>
              <div style={{ marginTop: 10, paddingTop: 9, borderTop: '1px solid var(--border)' }}>
                <div className="row-between" style={{ marginBottom: 4 }}>
                  <span className="small dim">Defect severity</span>
                  <span className="small mono">{kpis.defects} total</span>
                </div>
                {(['critical', 'high', 'medium', 'low'] as const).map((severity) => (
                  <BarRow
                    key={severity}
                    label={severity}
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
              title="Recent test runs"
              subtitle="最近创建的项目与执行批次"
              flush
              actions={
                <Button size="sm" variant="ghost" onClick={() => navigate('/runs')}>
                  View all <ArrowRight size={12} />
                </Button>
              }
            >
              {data.recent_runs.length === 0 ? (
                <EmptyState
                  title="还没有测试项目"
                  description="接入一个目标并提交需求文档，TestPilot 将自动完成需求分析、用例设计、审批与执行。"
                  action={
                    <Button variant="primary" icon={<Plus size={13} />} onClick={() => setNewRunOpen(true)}>
                      New test project
                    </Button>
                  }
                />
              ) : (
                <div className="table-wrap">
                  <table className="data-table compact">
                    <thead>
                      <tr>
                        <th>Project / Run</th>
                        <th>Target</th>
                        <th>Status</th>
                        <th>Stage</th>
                        <th className="num">Cases</th>
                        <th className="num">Pass</th>
                        <th className="num">Defects</th>
                        <th>Created</th>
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
                title="Runtime & environment"
                subtitle="当前工作区生效的模型与依赖状态"
                actions={
                  <Button size="sm" variant="ghost" onClick={() => navigate('/system')}>
                    System <ArrowRight size={12} />
                  </Button>
                }
              >
                <dl className="kv-list">
                  <div className="kv-row">
                    <dt>LLM provider</dt>
                    <dd>
                      <Badge tone={data.runtime.llm_provider === 'stub' ? 'warning' : 'info'} mono>
                        {data.runtime.llm_provider}
                      </Badge>{' '}
                      <span className="mono small">{data.runtime.model}</span>
                    </dd>
                  </div>
                  <div className="kv-row">
                    <dt>Embedding / vector</dt>
                    <dd>
                      <span className="mono small">
                        {data.runtime.embedding_provider} · {data.runtime.embedding_dim}d · {data.runtime.vector_backend}
                      </span>
                    </dd>
                  </div>
                  <div className="kv-row">
                    <dt>Knowledge base</dt>
                    <dd className="small">
                      {data.runtime.knowledge_documents} docs · {data.runtime.knowledge_chunks} chunks
                    </dd>
                  </div>
                  <div className="kv-row">
                    <dt>Target readiness</dt>
                    <dd>
                      <div className="row" style={{ gap: 5 }}>
                        {(status.data?.targets ?? []).map((target) => (
                          <StatusPill key={target.key} tone={target.reachable ? 'success' : 'danger'}>
                            {target.name} {target.reachable ? 'up' : 'down'}
                          </StatusPill>
                        ))}
                        {!status.data && <span className="dim small">loading…</span>}
                      </div>
                    </dd>
                  </div>
                  <div className="kv-row">
                    <dt>Repair budget</dt>
                    <dd className="mono small">max_repair = {data.runtime.max_repair}</dd>
                  </div>
                </dl>
              </Panel>

              <Panel title="Quick actions" subtitle="常用工作流入口">
                <div className="quick-actions">
                  <Button icon={<Plus size={13} />} variant="primary" size="sm" onClick={() => setNewRunOpen(true)}>
                    New test project
                  </Button>
                  <Button icon={<Target size={13} />} size="sm" onClick={() => navigate('/projects')}>
                    Projects & targets
                  </Button>
                  <Button icon={<FileCheck2 size={13} />} size="sm" onClick={() => navigate('/cases')}>
                    Review cases
                  </Button>
                  <Button icon={<ShieldCheck size={13} />} size="sm" onClick={() => navigate('/workflow')}>
                    Agent workflow
                  </Button>
                  <Button icon={<Gauge size={13} />} size="sm" onClick={() => navigate('/observability')}>
                    Observability
                  </Button>
                </div>
              </Panel>
            </div>
          </div>

          <Panel
            title="Agent throughput"
            subtitle="按事件聚合的各 Agent 调用、Token 与延迟（全局）"
            flush
            actions={
              <Button size="sm" variant="ghost" onClick={() => navigate('/workflow')}>
                Workflow catalog <ArrowRight size={12} />
              </Button>
            }
          >
            <div className="table-wrap">
              <table className="data-table compact">
                <thead>
                  <tr>
                    <th>Agent stage</th>
                    <th className="num">LLM calls</th>
                    <th className="num">Invocations</th>
                    <th className="num">Failures</th>
                    <th className="num">Tokens in</th>
                    <th className="num">Tokens out</th>
                    <th className="num">Latency</th>
                    <th>Share</th>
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

      {overview.isError && <div className="small dim">Error detail: {describeError(overview.error)}</div>}
      <NewRunModal open={newRunOpen} onClose={() => setNewRunOpen(false)} />
    </div>
  );
}