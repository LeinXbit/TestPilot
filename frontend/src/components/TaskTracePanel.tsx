import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Activity, Clock, FileJson, Search, Wrench } from 'lucide-react';
import { api } from '../api/endpoints';
import { queryKeys } from '../api/queryKeys';
import type { LocalTraceEvent, TaskEvent, TaskGraph, TraceInfo } from '../api/types';
import { fmtCompactTime, fmtMs, fmtNumber, fmtTokens, safeJson } from '../lib/format';
import {
  Badge,
  Button,
  EmptyState,
  ErrorState,
  InlineNotice,
  JsonBlock,
  Modal,
  Panel,
  SearchInput,
  Select,
  StatusPill,
  Tabs,
} from './ui';

function traceType(event: LocalTraceEvent): string {
  return String(event.type ?? event.event_type ?? 'event').toLowerCase();
}

function traceName(event: LocalTraceEvent): string {
  const name = event.name;
  if (typeof name === 'string' && name) return name;
  const node = event.node;
  if (typeof node === 'string' && node) return node;
  const metadata = event.metadata;
  if (metadata && typeof metadata === 'object' && typeof metadata.node === 'string') return metadata.node;
  return '—';
}

function traceTokens(event: LocalTraceEvent): { input: number; output: number } {
  const usage = (event.usage ?? {}) as Record<string, unknown>;
  const metadata = (event.metadata ?? {}) as Record<string, unknown>;
  const input = usage.input ?? usage.input_tokens ?? usage.prompt_tokens ?? metadata.tokens_in ?? metadata.input_tokens ?? 0;
  const output = usage.output ?? usage.output_tokens ?? usage.completion_tokens ?? metadata.tokens_out ?? metadata.output_tokens ?? 0;
  return { input: Number(input) || 0, output: Number(output) || 0 };
}

function durationOf(event: LocalTraceEvent): number | null {
  if (typeof event.duration_ms === 'number') return event.duration_ms;
  if (event.started_at && event.ended_at) {
    const diff = new Date(event.ended_at).getTime() - new Date(event.started_at).getTime();
    return Number.isFinite(diff) ? diff : null;
  }
  return null;
}

export function TaskTracePanel({ taskId, graph }: { taskId: string; graph?: TaskGraph }) {
  const [tab, setTab] = useState('trace');
  const [typeFilter, setTypeFilter] = useState('all');
  const [nodeFilter, setNodeFilter] = useState('all');
  const [search, setSearch] = useState('');
  const [inspectTrace, setInspectTrace] = useState<LocalTraceEvent | null>(null);
  const [inspectEvent, setInspectEvent] = useState<TaskEvent | null>(null);

  const traceQuery = useQuery({
    queryKey: queryKeys.tasks.trace(taskId),
    queryFn: ({ signal }) => api.tasks.trace(taskId, signal),
    enabled: Boolean(taskId),
  });
  const traceInfo: TraceInfo | undefined = traceQuery.data;
  const localQuery = useQuery({
    queryKey: queryKeys.tasks.localTrace(taskId),
    queryFn: ({ signal }) => api.tasks.localTrace(taskId, signal),
    enabled: Boolean(taskId) && Boolean(traceInfo?.local_trace_available),
    retry: false,
  });
  const eventsQuery = useQuery({
    queryKey: queryKeys.tasks.events(taskId),
    queryFn: ({ signal }) => api.tasks.events(taskId, 0, signal),
    enabled: Boolean(taskId),
  });
  const graphQuery = useQuery({
    queryKey: queryKeys.tasks.graph(taskId),
    queryFn: ({ signal }) => api.tasks.graph(taskId, signal),
    enabled: Boolean(taskId) && !graph,
    initialData: graph,
  });
  const effectiveGraph = graph ?? graphQuery.data;

  const traceEvents = useMemo(() => localQuery.data?.events ?? [], [localQuery.data]);
  const events = useMemo(() => eventsQuery.data?.events ?? [], [eventsQuery.data]);
  const nodesInEvents = useMemo(() => Array.from(new Set(events.map((event) => event.node))).sort(), [events]);
  const traceTypes = useMemo(() => Array.from(new Set(traceEvents.map(traceType))).sort(), [traceEvents]);

  const filteredTrace = useMemo(() => {
    const q = search.trim().toLowerCase();
    return traceEvents.filter((event) => {
      if (typeFilter !== 'all' && traceType(event) !== typeFilter) return false;
      if (q && !`${traceType(event)} ${traceName(event)} ${safeJson(event.metadata ?? {})}`.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [traceEvents, typeFilter, search]);

  const filteredEvents = useMemo(() => {
    const q = search.trim().toLowerCase();
    return events.filter((event) => {
      if (nodeFilter !== 'all' && event.node !== nodeFilter) return false;
      if (q && !`${event.seq} ${event.node} ${event.event_type} ${safeJson(event.payload)}`.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [events, nodeFilter, search]);

  const counts = useMemo(() => {
    const map: Record<string, number> = {};
    for (const event of traceEvents) map[traceType(event)] = (map[traceType(event)] ?? 0) + 1;
    return map;
  }, [traceEvents]);

  const usageSummary = useMemo(() => {
    let input = 0;
    let output = 0;
    for (const event of traceEvents) {
      const tokens = traceTokens(event);
      input += tokens.input;
      output += tokens.output;
    }
    return { input, output };
  }, [traceEvents]);

  const graphTokens = useMemo(() => {
    if (!effectiveGraph) return { input: 0, output: 0, duration: 0 };
    return effectiveGraph.nodes.reduce(
      (acc, node) => ({ input: acc.input + node.tokens_in, output: acc.output + node.tokens_out, duration: acc.duration + node.duration_ms }),
      { input: 0, output: 0, duration: 0 },
    );
  }, [effectiveGraph]);

  return (
    <div className="stack">
      {traceQuery.isError && <ErrorState title="Trace 信息加载失败" error={traceQuery.error} onRetry={() => traceQuery.refetch()} compact />}
      {traceInfo && (
        <>
          {traceInfo.degraded && (
            <InlineNotice tone="warning" title="Observability degraded mode">
              Provider <span className="mono">{traceInfo.provider}</span> 处于降级模式（
              <span className="mono">{traceInfo.degraded_reason ?? 'fallback'}</span>）。任务仍写入本地 JSONL trace，不影响测试流程；配置 Langfuse 后会自动切换为远端 Trace。
            </InlineNotice>
          )}
          <div className="metric-grid">
            <div className="metric-box">
              <span>Trace provider</span>
              <div className="row" style={{ gap: 6, marginTop: 4 }}>
                <Badge tone={traceInfo.degraded ? 'warning' : 'success'} mono>
                  {traceInfo.effective_mode ?? traceInfo.provider}
                </Badge>
                <span className="small dim">{traceInfo.mode}</span>
              </div>
            </div>
            <div className="metric-box">
              <span>Local trace events</span>
              <strong>{traceEvents.length}</strong>
            </div>
            <div className="metric-box">
              <span>Task events</span>
              <strong>{events.length}</strong>
            </div>
            <div className="metric-box">
              <span>Trace tokens (in / out)</span>
              <strong>
                {fmtTokens(usageSummary.input || graphTokens.input)} / {fmtTokens(usageSummary.output || graphTokens.output)}
              </strong>
            </div>
            <div className="metric-box">
              <span>Summed node time</span>
              <strong>{fmtMs(graphTokens.duration)}</strong>
            </div>
          </div>
          <div className="row small dim" style={{ gap: 12 }}>
            <span>
              trace_id <span className="mono">{traceInfo.trace_id ?? '—'}</span>
            </span>
            <span>
              local trace <span className="mono">{traceInfo.local_trace_available ? 'available' : 'unavailable'}</span>
            </span>
            {traceInfo.trace_url && (
              <a href={traceInfo.trace_url} target="_blank" rel="noreferrer">
                Open remote trace ↗
              </a>
            )}
          </div>
        </>
      )}

      <Tabs
        value={tab}
        onChange={(next) => {
          setTab(next);
          setSearch('');
        }}
        tabs={[
          { value: 'trace', label: 'Trace timeline', count: traceEvents.length },
          { value: 'events', label: 'Task events log', count: events.length },
          { value: 'agents', label: 'Per-agent cost', count: effectiveGraph?.nodes.length ?? 0 },
        ]}
      />

      {tab === 'trace' && (
        <Panel
          flush
          title="Local trace timeline"
          subtitle="JSONL span 记录（agent / generation / tool / task），用于观测延迟、模型参数与 token 消耗"
          actions={<SearchInput value={search} onChange={setSearch} placeholder="搜索 span 名称 / metadata…" />}
        >
          <div style={{ padding: '8px 12px', borderBottom: '1px solid var(--border)' }}>
            <div className="toolbar">
              <button type="button" className={`filter-chip${typeFilter === 'all' ? ' active' : ''}`} onClick={() => setTypeFilter('all')}>
                All <span className="count">{traceEvents.length}</span>
              </button>
              {traceTypes.map((type) => (
                <button key={type} type="button" className={`filter-chip${typeFilter === type ? ' active' : ''}`} onClick={() => setTypeFilter(type)}>
                  {type} <span className="count">{counts[type]}</span>
                </button>
              ))}
              <span className="spacer" />
              <Button
                size="sm"
                variant="ghost"
                icon={<FileIcon />}
                onClick={() => localQuery.refetch()}
                disabled={!traceInfo?.local_trace_available}
              >
                Reload trace
              </Button>
            </div>
          </div>
          {localQuery.isLoading && <div style={{ padding: 16 }} className="small dim">正在加载 local trace…</div>}
          {!traceInfo?.local_trace_available && !localQuery.isLoading && (
            <EmptyState
              icon={<FileJson size={20} />}
              title="没有可用的 local trace"
              description={traceInfo?.degraded ? `远端 trace 已降级：${traceInfo.degraded_reason ?? 'fallback'}` : '该任务尚未产生 span 记录，请确认执行是否已启动。'}
            />
          )}
          {localQuery.isError && traceInfo?.local_trace_available && (
            <div style={{ padding: 12 }}>
              <ErrorState title="Local trace 加载失败" error={localQuery.error} onRetry={() => localQuery.refetch()} compact />
            </div>
          )}
          {filteredTrace.length > 0 && (
            <div className="table-wrap">
              <table className="data-table compact timeline-table">
                <thead>
                  <tr>
                    <th>#</th>
                    <th>Type</th>
                    <th>Name</th>
                    <th>Status</th>
                    <th className="num">Duration</th>
                    <th>Model</th>
                    <th className="num">Tokens in / out</th>
                    <th>Started</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {filteredTrace.map((event, index) => {
                    const type = traceType(event);
                    const tokens = traceTokens(event);
                    const status = String(event.status ?? event.status_message ?? 'ok');
                    return (
                      <tr key={`${event.span_id ?? index}`} className="clickable" onClick={() => setInspectTrace(event)}>
                        <td className="cell-id">{index + 1}</td>
                        <td>
                          <span className={`trace-badge trace-${type}`}>{type}</span>
                        </td>
                        <td className="mono" style={{ color: 'var(--text-0)' }}>
                          {traceName(event)}
                        </td>
                        <td>
                          <Badge tone={/error|fail/i.test(status) ? 'danger' : 'success'}>{status}</Badge>
                        </td>
                        <td className="num">{fmtMs(durationOf(event))}</td>
                        <td className="mono small" style={{ color: 'var(--text-2)' }}>
                          {typeof event.model === 'string' ? event.model : '—'}
                        </td>
                        <td className="num">
                          {tokens.input + tokens.output > 0 ? `${fmtNumber(tokens.input)} / ${fmtNumber(tokens.output)}` : '—'}
                        </td>
                        <td className="small dim">{fmtCompactTime(event.started_at as string | undefined)}</td>
                        <td className="actions">
                          <Button size="sm" variant="ghost" onClick={(event_) => { event_.stopPropagation(); setInspectTrace(event); }}>
                            Inspect
                          </Button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
          {traceInfo?.local_trace_available && !localQuery.isLoading && !localQuery.isError && traceEvents.length === 0 && (
            <EmptyState icon={<Activity size={20} />} title="Trace 文件为空" description="该任务尚未记录 span，可能仍在启动或本次运行未启用 trace。" />
          )}
          {traceEvents.length > 0 && filteredTrace.length === 0 && (
            <EmptyState title="没有匹配的 trace span" description="调整类型筛选或搜索关键字。" />
          )}
        </Panel>
      )}

      {tab === 'events' && (
        <Panel
          flush
          title="Task event log"
          subtitle="状态机事件流：每个节点、工具调用、LLM 调用与 supervisor 决策都会落入事件日志"
          actions={
            <>
              <Select
                value={nodeFilter}
                onChange={setNodeFilter}
                ariaLabel="Filter by node"
                options={[{ value: 'all', label: 'All nodes' }, ...nodesInEvents.map((node) => ({ value: node, label: node }))]}
              />
              <SearchInput value={search} onChange={setSearch} placeholder="搜索 event / payload…" />
            </>
          }
        >
          {eventsQuery.isLoading && <div style={{ padding: 16 }} className="small dim">正在加载事件日志…</div>}
          {eventsQuery.isError && (
            <div style={{ padding: 12 }}>
              <ErrorState title="事件日志加载失败" error={eventsQuery.error} onRetry={() => eventsQuery.refetch()} compact />
            </div>
          )}
          {eventsQuery.isSuccess && filteredEvents.length === 0 && (
            <EmptyState icon={<Search size={20} />} title="没有匹配的事件" description="调整节点筛选或搜索关键字。" />
          )}
          {filteredEvents.length > 0 && (
            <div className="table-wrap">
              <div style={{ maxHeight: 520, overflowY: 'auto' }}>
                <table className="data-table compact">
                  <thead>
                    <tr>
                      <th className="num">Seq</th>
                      <th>Node</th>
                      <th>Event</th>
                      <th className="num">Duration</th>
                      <th>Payload</th>
                      <th>Time</th>
                    </tr>
                  </thead>
                  <tbody>
                    {filteredEvents.map((event) => (
                      <tr key={event.id ?? event.seq} className="clickable" onClick={() => setInspectEvent(event)}>
                        <td className="num">{event.seq}</td>
                        <td className="event-node">{event.node}</td>
                        <td className="event-type">{event.event_type}</td>
                        <td className="num">{event.duration_ms !== null && event.duration_ms !== undefined ? fmtMs(event.duration_ms) : '—'}</td>
                        <td>
                          <div className="event-payload">{Object.keys(event.payload ?? {}).length ? safeJson(event.payload) : '{}'}</div>
                        </td>
                        <td className="small dim">{fmtCompactTime(event.created_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </Panel>
      )}

      {tab === 'agents' && (
        <Panel flush title="Per-agent cost & latency" subtitle="来自当前任务 graph 的节点级统计">
          {!effectiveGraph && <div style={{ padding: 12 }} className="small dim">正在加载 graph 统计…</div>}
          {effectiveGraph && (
            <div className="table-wrap">
              <table className="data-table compact">
                <thead>
                  <tr>
                    <th>Stage</th>
                    <th>Status</th>
                    <th className="num">Duration</th>
                    <th className="num">LLM calls</th>
                    <th className="num">Tool calls</th>
                    <th className="num">Attempts</th>
                    <th className="num">Tokens in</th>
                    <th className="num">Tokens out</th>
                  </tr>
                </thead>
                <tbody>
                  {effectiveGraph.nodes.map((node) => (
                    <tr key={node.id}>
                      <td>
                        <div className="cell-main small">{node.name}</div>
                        <div className="cell-id">{node.role}</div>
                      </td>
                      <td>
                        <StatusPill tone={node.status === 'done' ? 'success' : node.status === 'running' ? 'info' : node.status === 'error' ? 'danger' : node.status === 'waiting' ? 'warning' : 'muted'}>
                          {node.status}
                        </StatusPill>
                      </td>
                      <td className="num">{fmtMs(node.duration_ms)}</td>
                      <td className="num">{node.calls}</td>
                      <td className="num">{node.tool_calls}</td>
                      <td className="num">{node.attempts}</td>
                      <td className="num">{fmtNumber(node.tokens_in)}</td>
                      <td className="num">{fmtNumber(node.tokens_out)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Panel>
      )}

      <Modal open={inspectTrace !== null} onClose={() => setInspectTrace(null)} title="Trace span" subtitle={inspectTrace ? `${traceType(inspectTrace)} · ${traceName(inspectTrace)}` : ''} size="lg">
        {inspectTrace && (
          <div className="stack">
            <div className="metric-grid">
              <div className="metric-box">
                <span>Duration</span>
                <strong>{fmtMs(durationOf(inspectTrace))}</strong>
              </div>
              <div className="metric-box">
                <span>Status</span>
                <strong>{String(inspectTrace.status ?? inspectTrace.status_message ?? 'ok')}</strong>
              </div>
              <div className="metric-box">
                <span>Tokens in</span>
                <strong>{fmtNumber(traceTokens(inspectTrace).input)}</strong>
              </div>
              <div className="metric-box">
                <span>Tokens out</span>
                <strong>{fmtNumber(traceTokens(inspectTrace).output)}</strong>
              </div>
            </div>
            <JsonBlock value={inspectTrace} maxHeight={480} />
          </div>
        )}
      </Modal>

      <Modal open={inspectEvent !== null} onClose={() => setInspectEvent(null)} title="Task event" subtitle={inspectEvent ? `#${inspectEvent.seq} · ${inspectEvent.node} · ${inspectEvent.event_type}` : ''} size="lg">
        {inspectEvent && (
          <div className="stack">
            <div className="row small dim" style={{ gap: 12 }}>
              <span>
                <Clock size={12} style={{ verticalAlign: -2, marginRight: 4 }} />
                {fmtCompactTime(inspectEvent.created_at)}
              </span>
              <span>duration: {inspectEvent.duration_ms !== null && inspectEvent.duration_ms !== undefined ? fmtMs(inspectEvent.duration_ms) : '—'}</span>
              <span>
                <Wrench size={12} style={{ verticalAlign: -2, marginRight: 4 }} />
                node: {inspectEvent.node}
              </span>
            </div>
            <JsonBlock value={inspectEvent.payload} maxHeight={460} />
          </div>
        )}
      </Modal>
    </div>
  );
}

function FileIcon() {
  return <FileJson size={13} />;
}