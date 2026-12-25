import { useEffect } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { Activity, Clock, Cpu, Database, FileTerminal, RefreshCw, ShieldAlert } from 'lucide-react';
import { api } from '../api/endpoints';
import { queryKeys } from '../api/queryKeys';
import { NODE_LABEL } from '../lib/constants';
import { fmtMs, fmtNumber, fmtTokens, shortId } from '../lib/format';
import { useDocumentTitle, useUrlParam } from '../lib/hooks';
import { TaskSelector } from '../components/TaskSelector';
import { TaskTracePanel } from '../components/TaskTracePanel';
import {
  Badge,
  Button,
  EmptyState,
  ErrorState,
  InlineNotice,
  LoadingState,
  PageHeader,
  Panel,
  StatTile,
  StatusPill,
} from '../components/ui';

export function ObservabilityPage() {
  useDocumentTitle('Observability');
  const navigate = useNavigate();
  const [taskParam, setTaskParam] = useUrlParam('task', '');

  const obsQuery = useQuery({
    queryKey: queryKeys.system.observability,
    queryFn: ({ signal }) => api.system.observability(signal),
    refetchInterval: 60_000,
  });
  const overviewQuery = useQuery({
    queryKey: queryKeys.overview,
    queryFn: ({ signal }) => api.overview(signal),
    refetchInterval: 15_000,
  });
  const tasksQuery = useQuery({
    queryKey: queryKeys.tasks.list({ limit: 100, with_stats: true }),
    queryFn: ({ signal }) => api.tasks.list({ limit: 100, with_stats: true }, signal),
    refetchInterval: 10_000,
  });

  const tasks = tasksQuery.data?.items ?? [];
  const selectedTaskId = taskParam || tasks[0]?.id || '';

  useEffect(() => {
    if (!taskParam && tasks[0]?.id) setTaskParam(tasks[0].id);
  }, [taskParam, tasks, setTaskParam]);

  const obs = obsQuery.data;
  const overview = overviewQuery.data;
  const kpis = overview?.kpis;

  const maxLatency = Math.max(1, ...(overview?.agent_stats ?? []).map((item) => item.latency_ms));

  return (
    <div className="page">
      <PageHeader
        title="Observability"
        description="Trace、Token、耗时与执行日志的统一观测面。默认启用本地 JSONL trace 作为可观测性降级路径，配置 Langfuse 后自动切换远端追踪。"
        actions={
          <Button variant="secondary" icon={<RefreshCw size={14} />} onClick={() => { obsQuery.refetch(); overviewQuery.refetch(); tasksQuery.refetch(); }}>
            Refresh
          </Button>
        }
      />

      {obsQuery.isLoading && <LoadingState label="正在加载可观测性配置…" cards={3} />}
      {obsQuery.isError && <ErrorState title="可观测性配置加载失败" error={obsQuery.error} onRetry={() => obsQuery.refetch()} />}

      {obs && (
        <>
          {obs.degraded && (
            <InlineNotice
              tone="warning"
              title="Degraded to local trace"
              action={
                <Button size="sm" variant="ghost" onClick={() => navigate('/system')}>
                  View system config
                </Button>
              }
            >
              请求模式 <span className="mono">{obs.mode}</span>，当前生效 <span className="mono">{obs.effective_mode}</span>；原因：
              <span className="mono">{obs.degraded_reason ?? 'remote backend unavailable'}</span>。本地 trace 与任务事件仍完整记录，测试链路不受影响。
            </InlineNotice>
          )}
          {!obs.degraded && (
            <InlineNotice tone="success" title="Remote observability active">
              Trace 正在写入 <span className="mono">{obs.provider}</span>（{obs.effective_mode}），本地镜像 local fallback {obs.local_mirror_enabled ? 'enabled' : 'disabled'}。
            </InlineNotice>
          )}

          <div className="stat-grid">
            <StatTile
              label="Effective provider"
              value={obs.effective_mode}
              hint={`requested ${obs.requested_mode ?? obs.mode} · provider ${obs.provider}`}
              tone={obs.degraded ? 'warning' : 'success'}
              icon={<Activity size={15} />}
            />
            <StatTile
              label="Local trace fallback"
              value={obs.local_trace_enabled ? 'enabled' : 'disabled'}
              hint={`mirror ${obs.local_mirror_enabled ? 'on' : 'off'} · fallback ${obs.local_fallback ? 'on' : 'off'}`}
              tone={obs.local_trace_enabled ? 'info' : 'neutral'}
              icon={<FileTerminal size={15} />}
            />
            <StatTile
              label="SDK / release"
              value={obs.sdk ?? '—'}
              hint={`${obs.sdk_version ? `v${obs.sdk_version}` : ''} · ${obs.release ?? '—'}`}
              tone="violet"
              icon={<Cpu size={15} />}
            />
            <StatTile
              label="Sample rate"
              value={obs.sample_rate !== undefined ? `${Math.round(obs.sample_rate * 100)}%` : '—'}
              hint={`env ${obs.environment ?? '—'}`}
              tone="neutral"
            />
            <StatTile
              label="Workspace tokens"
              value={fmtTokens(kpis?.total_tokens ?? 0)}
              hint={`${fmtNumber(kpis?.executed ?? 0)} executions · ${kpis?.total_tasks ?? 0} runs`}
              tone="info"
              icon={<Database size={15} />}
            />
            <StatTile
              label="Avg run duration"
              value={fmtMs(kpis?.avg_duration_ms ?? 0)}
              hint="completed run wall-clock average"
              tone="violet"
              icon={<Clock size={15} />}
            />
          </div>

          <div className="split-2">
            <Panel title="Global agent throughput" subtitle="按事件聚合的 Agent 调用、失败、Token 与累计延迟" flush>
              {overviewQuery.isLoading && <div style={{ padding: 12 }}><LoadingState label="正在加载 Agent 指标…" cards={1} /></div>}
              {overview?.agent_stats && (
                <div className="table-wrap">
                  <table className="data-table compact">
                    <thead>
                      <tr>
                        <th>Stage</th>
                        <th className="num">Calls</th>
                        <th className="num">Invocations</th>
                        <th className="num">Failures</th>
                        <th className="num">Tokens in / out</th>
                        <th className="num">Latency</th>
                      </tr>
                    </thead>
                    <tbody>
                      {overview.agent_stats.map((stat) => (
                        <tr key={stat.node}>
                          <td>
                            <div className="cell-main small">{NODE_LABEL[stat.node] ?? stat.node}</div>
                            <div className="cell-id">{stat.node}</div>
                          </td>
                          <td className="num">{stat.calls}</td>
                          <td className="num">{stat.invocations}</td>
                          <td className="num" style={{ color: stat.failures + stat.errors > 0 ? 'var(--red)' : undefined }}>
                            {stat.failures + stat.errors}
                          </td>
                          <td className="num">
                            {fmtNumber(stat.tokens_in)} / {fmtNumber(stat.tokens_out)}
                          </td>
                          <td className="num">
                            <span style={{ color: stat.latency_ms > maxLatency * 0.5 ? 'var(--amber)' : undefined }}>{fmtMs(stat.latency_ms)}</span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Panel>

            <Panel title="Tracer configuration" subtitle="由后端启动配置决定的只读诊断">
              <dl className="kv-list">
                <div className="kv-row">
                  <dt>Provider</dt>
                  <dd>
                    <Badge tone="info" mono>{obs.provider}</Badge>
                  </dd>
                </div>
                <div className="kv-row">
                  <dt>Mode</dt>
                  <dd className="mono small">
                    mode={obs.mode} · effective={obs.effective_mode}
                  </dd>
                </div>
                <div className="kv-row">
                  <dt>Degraded</dt>
                  <dd>
                    {obs.degraded ? (
                      <StatusPill tone="warning">yes · {obs.degraded_reason ?? 'fallback'}</StatusPill>
                    ) : (
                      <StatusPill tone="success">no</StatusPill>
                    )}
                  </dd>
                </div>
                <div className="kv-row">
                  <dt>Host</dt>
                  <dd className="mono small">{obs.host ?? '—'}</dd>
                </div>
                <div className="kv-row">
                  <dt>Local trace path</dt>
                  <dd className="mono small">{obs.local_trace ?? 'runs/{task_id}/trace.jsonl'}</dd>
                </div>
                <div className="kv-row">
                  <dt>Trace ID strategy</dt>
                  <dd className="mono small">{obs.trace_id_strategy ?? '—'}</dd>
                </div>
                <div className="kv-row">
                  <dt>Public key</dt>
                  <dd className="mono small">{obs.public_key_hint || (obs.configured ? 'configured' : 'not configured')}</dd>
                </div>
              </dl>
              {obs.mapping && (
                <div style={{ marginTop: 8 }}>
                  <div className="small dim" style={{ marginBottom: 4 }}>
                    Span mapping
                  </div>
                  <div className="row" style={{ gap: 5 }}>
                    {Object.entries(obs.mapping).map(([key, value]) => (
                      <span className="tag" key={key}>
                        {key} → {typeof value === 'string' ? value : JSON.stringify(value)}
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </Panel>
          </div>
        </>
      )}

      <Panel
        title="Task trace & execution logs"
        subtitle="选择任务查看本地 trace 时间线、任务事件日志与节点级成本"
        actions={<TaskSelector tasks={tasks} value={selectedTaskId} onChange={setTaskParam} />}
      >
        {tasksQuery.isLoading && <LoadingState label="正在加载任务列表…" cards={2} />}
        {tasksQuery.isError && <ErrorState title="任务列表加载失败" error={tasksQuery.error} onRetry={() => tasksQuery.refetch()} compact />}
        {!tasksQuery.isLoading && tasks.length === 0 && (
          <EmptyState icon={<ShieldAlert size={20} />} title="没有可观测的任务" description="运行一个测试项目后，trace 时间线与事件日志会出现在这里。" action={<Button variant="primary" onClick={() => navigate('/runs')}>Go to Test Runs</Button>} />
        )}
        {selectedTaskId && (
          <div className="stack" style={{ gap: 10 }}>
            <div className="small dim">
              task <span className="mono">{shortId(selectedTaskId, 16)}</span> · 点击任意 trace span 或事件行可查看完整 JSON
            </div>
            <TaskTracePanel taskId={selectedTaskId} />
          </div>
        )}
      </Panel>
    </div>
  );
}