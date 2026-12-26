import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate, useParams } from 'react-router-dom';
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Clock,
  Download,
  FileCheck2,
  FileText,
  Play,
  RefreshCw,
  RotateCw,
  ShieldCheck,
  Workflow,
  X,
} from 'lucide-react';
import { api } from '../api/endpoints';
import { describeError } from '../api/client';
import { queryKeys } from '../api/queryKeys';
import type { Execution, TaskStatus } from '../api/types';
import {
  DEFECT_CATEGORY_LABEL,
  EXEC_STATUS_TONE,
  JOB_KIND_LABEL,
  JOB_STATUS_LABEL,
  NODE_LABEL,
  SEVERITY_TONE,
  TASK_STATUS_LABEL,
  TASK_STATUS_TONE,
  type Tone,
} from '../lib/constants';
import { fmtCompactTime, fmtMs, fmtNumber, fmtTime, pct, shortId } from '../lib/format';
import { taskRefetchInterval, useDocumentTitle, useUrlParam } from '../lib/hooks';
import { DefectCard } from '../components/DefectCard';
import { TaskTracePanel } from '../components/TaskTracePanel';
import { WorkflowBoard } from '../components/WorkflowGraph';
import {
  Badge,
  Button,
  EmptyState,
  ErrorState,
  InlineNotice,
  JsonBlock,
  LoadingState,
  Modal,
  PageHeader,
  Panel,
  ProgressBar,
  StatTile,
  StatusPill,
  Tabs,
  useToast,
} from '../components/ui';

function canRun(status?: TaskStatus): boolean {
  return status === 'created';
}


export function RunDetailPage() {
  const { runId = '' } = useParams<{ runId: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { toast } = useToast();
  const [tab, setTab] = useUrlParam('tab', 'overview');
  const [executionDetail, setExecutionDetail] = useState<Execution | null>(null);
  const [confirmCancel, setConfirmCancel] = useState(false);

  useDocumentTitle(`运行 ${shortId(runId)}`);

  const taskQuery = useQuery({
    queryKey: queryKeys.tasks.detail(runId),
    queryFn: ({ signal }) => api.tasks.get(runId, signal),
    enabled: Boolean(runId),
    refetchInterval: (query) => taskRefetchInterval(query.state.data?.status),
  });
  const graphQuery = useQuery({
    queryKey: queryKeys.tasks.graph(runId),
    queryFn: ({ signal }) => api.tasks.graph(runId, signal),
    enabled: Boolean(runId),
    refetchInterval: () => (taskQuery.data?.status === 'running' ? 2500 : false),
  });
  const resultsQuery = useQuery({
    queryKey: queryKeys.tasks.results(runId),
    queryFn: ({ signal }) => api.tasks.results(runId, signal),
    enabled: Boolean(runId),
    refetchInterval: taskQuery.data?.status === 'running' ? 2500 : false,
  });
  const casesQuery = useQuery({
    queryKey: queryKeys.tasks.cases(runId),
    queryFn: ({ signal }) => api.tasks.cases(runId, signal),
    enabled: Boolean(runId) && taskQuery.data?.status !== 'created',
  });
  const jobsQuery = useQuery({
    queryKey: queryKeys.tasks.jobs(runId),
    queryFn: ({ signal }) => api.tasks.jobs(runId, signal),
    enabled: Boolean(runId),
    refetchInterval: taskQuery.data?.status === 'running' ? 2500 : false,
  });

  const invalidateRun = async () => {
    await queryClient.invalidateQueries({ queryKey: queryKeys.tasks.all });
    await queryClient.invalidateQueries({ queryKey: queryKeys.overview });
    await queryClient.invalidateQueries({ queryKey: queryKeys.tasks.detail(runId) });
    await queryClient.invalidateQueries({ queryKey: queryKeys.tasks.jobs(runId) });
  };

  const runMutation = useMutation({
    mutationFn: () => api.tasks.run(runId),
    onSuccess: async () => {
      toast('已启动 Agent 工作流', 'success');
      await invalidateRun();
    },
    onError: (error) => toast(`启动失败：${describeError(error)}`, 'danger'),
  });

  const retryMutation = useMutation({
    mutationFn: () => api.tasks.retry(runId),
    onSuccess: async (result) => {
      toast(result.status === 'waiting_review' ? '已恢复到待审批状态' : '任务已重新启动', 'success');
      await invalidateRun();
    },
    onError: (error) => toast(`重试失败：${describeError(error)}`, 'danger'),
  });

  const cancelMutation = useMutation({
    mutationFn: () => api.tasks.cancel(runId),
    onSuccess: async (result) => {
      setConfirmCancel(false);
      toast(result.status === 'cancelled' ? '任务已取消' : '已请求取消，当前节点结束后停止', 'info');
      await invalidateRun();
    },
    onError: (error) => toast(`取消失败：${describeError(error)}`, 'danger'),
  });

  const task = taskQuery.data;
  const graph = graphQuery.data;
  const results = resultsQuery.data;
  const latestJob = jobsQuery.data?.jobs?.[0] ?? jobsQuery.data?.active_job ?? null;
  const executions = results?.executions ?? [];
  const defects = results?.defects ?? [];

  const stats = task?.stats ?? {};
  const nodes = graph?.nodes ?? [];
  const doneNodes = nodes.filter((node) => node.status === 'done').length;
  const activeNode = nodes.find((node) => node.status === 'running' || node.status === 'waiting');
  const waitingCases = casesQuery.data?.cases.filter((item) => item.status === 'proposed').length ?? 0;
  const executionCounts = useMemo(() => {
    const map: Record<string, number> = {};
    for (const execution of executions) map[execution.status] = (map[execution.status] ?? 0) + 1;
    return map;
  }, [executions]);

  const progressValue = nodes.length > 0 ? (doneNodes / nodes.length) * 100 : 0;

  if (taskQuery.isLoading) {
    return (
      <div className="page">
        <LoadingState label="正在加载测试运行详情…" cards={3} />
      </div>
    );
  }

  if (taskQuery.isError || !task) {
    return (
      <div className="page">
        <PageHeader title="测试运行" description="无法读取该测试运行" />
        <ErrorState title="测试运行加载失败" error={taskQuery.error ?? new Error('任务不存在')} onRetry={() => taskQuery.refetch()} />
        <div>
          <Button icon={<ArrowLeft size={14} />} onClick={() => navigate('/runs')}>
            返回测试运行
          </Button>
        </div>
      </div>
    );
  }

  const statusAction = (() => {
    if (task.status === 'waiting_review') {
      return (
        <InlineNotice
          tone="warning"
          title="等待人工审批"
          action={
            <Button size="sm" variant="primary" icon={<FileCheck2 size={13} />} onClick={() => navigate(`/cases?task=${task.id}`)}>
              审阅 {waitingCases > 0 ? `${waitingCases} 条待审批用例` : '用例'}
            </Button>
          }
        >
          用例设计与评审已完成，流程暂停在人工审批环节。前往「需求与测试用例」审阅并批准后将自动继续执行。
        </InlineNotice>
      );
    }
    if (task.status === 'running') {
      return (
        <InlineNotice tone="info" title="工作流运行中">
          当前执行阶段：<strong>{task.current_node ? NODE_LABEL[task.current_node] ?? task.current_node : '启动中'}</strong>。页面每 1.5 秒自动刷新任务、工作流与结果，无需手动干预。
        </InlineNotice>
      );
    }
    if (task.status === 'failed' || task.status === 'interrupted') {
      return (
        <InlineNotice
          tone={task.status === 'interrupted' ? 'warning' : 'danger'}
          title={task.status === 'interrupted' ? '任务已中断' : '运行失败'}
          action={
            <Button size="sm" variant="secondary" icon={<RotateCw size={13} />} loading={retryMutation.isPending} onClick={() => retryMutation.mutate()}>
              重试任务
            </Button>
          }
        >
          {task.error || (task.status === 'interrupted' ? '后台执行租约已过期或服务重启，任务未自动重跑；请确认后手动重试。' : '任务执行失败，请在「工作流」或「Trace 与日志」中定位失败节点。')}
        </InlineNotice>
      );
    }
    if (task.status === 'cancelled') {
      return (
        <InlineNotice
          tone="neutral"
          title="任务已取消"
          action={
            <Button size="sm" variant="secondary" icon={<RotateCw size={13} />} loading={retryMutation.isPending} onClick={() => retryMutation.mutate()}>
              重试任务
            </Button>
          }
        >
          任务已取消；LangGraph 检查点会保留已完成的节点，重试时将尽量从断点恢复，若尚未进入执行阶段则重新开始设计。
        </InlineNotice>
      );
    }
    if (task.status === 'completed') {
      return (
        <InlineNotice
          tone="success"
          title="运行已完成"
          action={
            <div className="row" style={{ gap: 6 }}>
              <Button size="sm" variant="secondary" icon={<AlertTriangle size={13} />} onClick={() => navigate(`/defects?task=${task.id}&tab=defects`)}>
                缺陷（{defects.length || Number(stats.defects ?? 0)}）
              </Button>
              <Button size="sm" variant="primary" icon={<Download size={13} />} onClick={() => navigate(`/defects?task=${task.id}&tab=report`)}>
                打开报告
              </Button>
            </div>
          }
        >
          全部阶段已完成：用例执行、缺陷归因与质量报告均已生成，可前往「缺陷与报告」查看完整报告。
        </InlineNotice>
      );
    }
    return (
      <InlineNotice
        tone="neutral"
        title="运行尚未启动"
        action={
          <Button size="sm" variant="primary" icon={<Play size={13} />} loading={runMutation.isPending} onClick={() => runMutation.mutate()}>
            启动工作流
          </Button>
        }
      >
        该项目已创建但尚未运行。启动后 Agent 将分析需求、检索知识库并生成测试用例，然后进入人工审批。
      </InlineNotice>
    );
  })();

  return (
    <div className="page">
      <PageHeader
        title="运行详情"
        description={
          <span className="row" style={{ gap: 6 }}>
            <Link to="/runs" onClick={(event) => { event.preventDefault(); navigate('/runs'); }}>
              ← 测试运行
            </Link>
            <span className="dim">/</span>
            <span className="mono">{task.id}</span>
          </span>
        }
        actions={
          <>
            <Button variant="secondary" icon={<RefreshCw size={14} />} onClick={() => { taskQuery.refetch(); graphQuery.refetch(); resultsQuery.refetch(); }}>
              刷新
            </Button>
            {canRun(task.status) && (
              <Button variant="primary" icon={<Play size={14} />} loading={runMutation.isPending} onClick={() => runMutation.mutate()}>
                启动运行
              </Button>
            )}
            {(task.status === 'failed' || task.status === 'cancelled' || task.status === 'interrupted') && (
              <Button variant="primary" icon={<RotateCw size={14} />} loading={retryMutation.isPending} onClick={() => retryMutation.mutate()}>
                重试任务
              </Button>
            )}
            {task.status === 'running' && (
              <Button variant="danger" icon={<X size={14} />} loading={cancelMutation.isPending} onClick={() => setConfirmCancel(true)}>
                取消任务
              </Button>
            )}
            {task.status === 'waiting_review' && (
              <Button variant="primary" icon={<FileCheck2 size={14} />} onClick={() => navigate(`/cases?task=${task.id}`)}>
                审阅用例
              </Button>
            )}
            {task.status === 'completed' && (
              <Button variant="secondary" icon={<FileText size={14} />} onClick={() => navigate(`/defects?task=${task.id}&tab=report`)}>
                查看报告
              </Button>
            )}
          </>
        }
      />

      <Panel>
        <div className="run-header">
          <div className="run-title-block">
            <h2 className="run-title">{task.title}</h2>
            <div className="run-subline">
              <StatusPill tone={TASK_STATUS_TONE[task.status] ?? 'neutral'} pulse={task.status === 'running'}>
                {TASK_STATUS_LABEL[task.status] ?? task.status}
              </StatusPill>
              <span className="mono-chip">{shortId(task.id, 12)}</span>
              <span>测试目标：{task.target_name || task.target_key}</span>
              <span className="mono small">{task.target_base_url}</span>
              <span>模型：<span className="mono small">{task.model_name || '默认'}</span></span>
              {task.auto_approve && <Badge tone="warning">已自动批准</Badge>}
            </div>
            <div className="run-subline" style={{ marginTop: 4 }}>
              <span>创建于 {fmtTime(task.created_at)}</span>
              {task.finished_at && <span>· 完成于 {fmtTime(task.finished_at)}</span>}
              {task.current_node && <span>· 当前节点 <span className="mono">{NODE_LABEL[task.current_node] ?? task.current_node}</span></span>}
            </div>
          </div>
          <div className="run-actions">
            <Button size="sm" variant="ghost" icon={<Workflow size={13} />} onClick={() => setTab('workflow')}>
              工作流
            </Button>
            <Button size="sm" variant="ghost" icon={<FileText size={13} />} onClick={() => setTab('requirement')}>
              需求文档
            </Button>
          </div>
        </div>
      </Panel>

      {statusAction}

      <div className="stat-grid">
        <StatTile
          label="测试用例"
          value={fmtNumber(Number(stats.cases_total ?? casesQuery.data?.cases.length ?? 0))}
          hint={`${Number(stats.cases_approved ?? 0)} 条已批准`}
          tone="neutral"
          icon={<FileCheck2 size={15} />}
        />
        <StatTile
          label="已执行"
          value={fmtNumber(Number(stats.executed ?? executions.length))}
          hint={`${executionCounts.passed ?? Number(stats.passed ?? 0)} 通过 · ${executionCounts.failed ?? Number(stats.failed ?? 0)} 失败`}
          tone="info"
          icon={<Play size={15} />}
        />
        <StatTile
          label="通过率"
          value={stats.pass_rate !== undefined ? pct(Number(stats.pass_rate), 1) : '—'}
          hint={`${Number(stats.error ?? 0)} 次执行异常`}
          tone={Number(stats.pass_rate ?? 0) >= 0.9 ? 'success' : stats.executed ? 'warning' : 'neutral'}
          icon={<CheckCircle2 size={15} />}
        />
        <StatTile
          label="需求覆盖率"
          value={stats.requirement_coverage !== undefined ? pct(Number(stats.requirement_coverage), 0) : '—'}
          hint={`${Number(stats.requirements_covered ?? 0)}/${Number(stats.requirements_total ?? 0)} 条需求`}
          tone={Number(stats.requirement_coverage ?? 0) >= 0.9 ? 'success' : stats.requirements_total ? 'warning' : 'neutral'}
          icon={<ShieldCheck size={15} />}
        />
        <StatTile
          label="缺陷数"
          value={fmtNumber(defects.length || Number(stats.defects ?? 0))}
          hint={
            stats.defect_severity
              ? Object.entries(stats.defect_severity as Record<string, number>)
                  .filter(([, count]) => count > 0)
                  .map(([sev, count]) => `${count} ${({ critical: '严重', high: '高危', medium: '中危', low: '低危' } as Record<string, string>)[sev] ?? sev}`)
                  .join(' · ') || '无缺陷'
              : '尚未分析'
          }
          tone={defects.length > 0 ? 'danger' : 'neutral'}
          icon={<AlertTriangle size={15} />}
        />
        <StatTile
          label="Token 消耗"
          value={fmtNumber(task.token_in + task.token_out)}
          hint={`输入 ${fmtNumber(task.token_in)} · 输出 ${fmtNumber(task.token_out)}`}
          tone="violet"
          icon={<Clock size={15} />}
        />
      </div>

      <Tabs
        value={tab}
        onChange={setTab}
        tabs={[
          { value: 'overview', label: '概览' },
          { value: 'workflow', label: '工作流', count: nodes.length || undefined },
          { value: 'results', label: '结果与缺陷', count: executions.length || undefined },
          { value: 'trace', label: 'Trace 与日志' },
          { value: 'requirement', label: '需求文档' },
        ]}
      />

      {tab === 'overview' && (
        <div className="split-2">
          <div className="stack">
            <Panel title="工作流进度" subtitle={`已完成 ${doneNodes}/${nodes.length || 12} 个阶段`} actions={(
              <Button size="sm" variant="ghost" icon={<Workflow size={13} />} onClick={() => setTab('workflow')}>
                查看执行图
              </Button>
            )}>
              <div className="stack" style={{ gap: 9 }}>
                <ProgressBar value={progressValue} tone={task.status === 'failed' ? 'danger' : task.status === 'completed' ? 'success' : 'info'} height={7} />
                <div className="mini-metrics">
                  <div className="mini-metric">
                    <span>已完成</span>
                    <strong>{doneNodes}</strong>
                  </div>
                  <div className="mini-metric">
                    <span>执行中</span>
                    <strong>{nodes.filter((node) => node.status === 'running').length}</strong>
                  </div>
                  <div className="mini-metric">
                    <span>等待中</span>
                    <strong>{nodes.filter((node) => node.status === 'waiting').length}</strong>
                  </div>
                  <div className="mini-metric">
                    <span>异常</span>
                    <strong>{nodes.filter((node) => node.status === 'error').length}</strong>
                  </div>
                </div>
                {activeNode && (
                  <div className="status-banner">
                    <div className="row" style={{ gap: 7 }}>
                      <StatusPill tone={activeNode.status === 'waiting' ? 'warning' : 'info'} pulse={activeNode.status === 'running'}>
                        {activeNode.status}
                      </StatusPill>
                      <span className="small">
                        {activeNode.name} <span className="dim">· {activeNode.role}</span>
                      </span>
                    </div>
                    <span className="small dim">{activeNode.description}</span>
                  </div>
                )}
                {graph?.review?.verdict && (
                  <div className="row" style={{ gap: 8 }}>
                    <span className="small dim">评审结论</span>
                    <Badge tone={graph.review.verdict === 'approve' ? 'success' : 'warning'}>{graph.review.verdict === 'approve' ? '通过' : graph.review.verdict}</Badge>
                    <span className="mono small">评分 {String(graph.review.score ?? '—')}</span>
                  </div>
                )}
              </div>
            </Panel>

            <Panel title="最近事件" subtitle="最新任务事件（按时间倒序）" flush>
              {task.recent_events.length === 0 ? (
                <EmptyState title="暂无事件" description="任务启动后事件将在此出现。" />
              ) : (
                <div className="table-wrap">
                  <table className="data-table compact">
                    <thead>
                      <tr>
                        <th className="num">序号</th>
                        <th>节点</th>
                        <th>事件</th>
                        <th className="num">耗时</th>
                        <th>时间</th>
                      </tr>
                    </thead>
                    <tbody>
                      {[...task.recent_events].reverse().map((event) => (
                        <tr key={event.id ?? event.seq}>
                          <td className="num">{event.seq}</td>
                          <td className="event-node">{event.node}</td>
                          <td className="event-type">{event.event_type}</td>
                          <td className="num">{event.duration_ms !== null && event.duration_ms !== undefined ? fmtMs(event.duration_ms) : '—'}</td>
                          <td className="small dim">{fmtCompactTime(event.created_at)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Panel>
          </div>

          <div className="stack">
            <Panel title="运行元数据">
              <dl className="kv-list">
                <div className="kv-row">
                  <dt>运行编号</dt>
                  <dd className="mono">{task.id}</dd>
                </div>
                <div className="kv-row">
                  <dt>测试目标</dt>
                  <dd>
                    {task.target_name || task.target_key}
                    <div className="mono small dim">{task.target_base_url}</div>
                  </dd>
                </div>
                <div className="kv-row">
                  <dt>目标适配器</dt>
                  <dd className="mono small">{task.target_key}{task.target_id ? ` · ${shortId(task.target_id)}` : ''}</dd>
                </div>
                <div className="kv-row">
                  <dt>模型</dt>
                  <dd className="mono small">{task.model_name}{task.model_override ? `（覆盖：${task.model_override}）` : ''}</dd>
                </div>
                <div className="kv-row">
                  <dt>审批策略</dt>
                  <dd className="small">{task.auto_approve ? '自动批准（跳过人工门）' : '需要人工审批'}</dd>
                </div>
                <div className="kv-row">
                  <dt>Trace</dt>
                  <dd>
                    <Badge tone={task.trace_provider === 'local' ? 'warning' : 'success'} mono>
                      {task.trace_provider === 'local' ? '本地' : task.trace_provider || '未知'}
                    </Badge>{' '}
                    <span className="mono small dim">{task.trace_id ?? '—'}</span>
                  </dd>
                </div>
                <div className="kv-row">
                  <dt>报告状态</dt>
                  <dd className="mono small">{task.report_path ? '已生成' : '未生成'}</dd>
                </div>
                {latestJob && (
              <>
                <div className="kv-row">
                  <dt>后台任务</dt>
                  <dd className="small">
                    <span className="mono">{shortId(latestJob.id, 8)}</span> · 第 {latestJob.attempt ?? 1} 次 · {JOB_STATUS_LABEL[latestJob.status] ?? latestJob.status}
                    <div className="dim">
                      {JOB_KIND_LABEL[latestJob.kind] ?? latestJob.kind} · 超时上限 {Math.round(Number(latestJob.timeout_s ?? 0) / 60)} 分钟
                      {latestJob.cancel_requested ? ' · 已请求取消' : ''}
                    </div>
                  </dd>
                </div>
                <div className="kv-row">
                  <dt>创建 / 更新</dt>
                  <dd className="small">
                    {fmtCompactTime(task.created_at)} / {fmtCompactTime(task.updated_at)}
                  </dd>
                </div>
              </>
            )}
            {!latestJob && (
              <div className="kv-row">
                <dt>创建 / 更新</dt>
                <dd className="small">
                  {fmtCompactTime(task.created_at)} / {fmtCompactTime(task.updated_at)}
                </dd>
              </div>
            )}
          </dl>
        </Panel>

            <Panel title="后台任务记录" subtitle="持久化记录，服务重启后自动恢复中断状态" flush>
              {(jobsQuery.data?.jobs?.length ?? 0) === 0 ? (
                <EmptyState title="暂无后台任务" description="启动工作流或生成用例后会在此记录。" />
              ) : (
                <div className="table-wrap">
                  <table className="data-table compact">
                    <thead>
                      <tr>
                        <th>类型</th>
                        <th>状态</th>
                        <th className="num">次数</th>
                        <th>开始</th>
                      </tr>
                    </thead>
                    <tbody>
                      {jobsQuery.data?.jobs.slice(0, 6).map((job) => (
                        <tr key={job.id}>
                          <td>{JOB_KIND_LABEL[job.kind] ?? job.kind}</td>
                          <td>
                            <Badge tone={job.status === 'completed' ? 'success' : job.status === 'failed' ? 'danger' : job.status === 'cancelled' || job.status === 'interrupted' ? 'muted' : 'info'}>
                              {JOB_STATUS_LABEL[job.status] ?? job.status}
                            </Badge>
                          </td>
                          <td className="num">{job.attempt ?? 1}</td>
                          <td className="small dim">{fmtCompactTime(job.started_at || job.created_at)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Panel>

            <Panel title="交付物与快捷入口">
              <div className="quick-actions">
                <Button size="sm" icon={<FileCheck2 size={13} />} onClick={() => navigate(`/cases?task=${task.id}`)}>
                  需求与测试用例
                </Button>
                <Button size="sm" icon={<Workflow size={13} />} onClick={() => setTab('workflow')}>
                  Agent 工作流
                </Button>
                <Button size="sm" icon={<ShieldCheck size={13} />} onClick={() => setTab('trace')}>
                  Trace 与日志
                </Button>
                {task.status === 'completed' && (
                  <>
                    <a className="btn btn-sm btn-secondary" href={api.tasks.reportUrl(task.id, 'md')} target="_blank" rel="noreferrer">
                      <Download size={13} />
                      <span>Markdown 报告</span>
                    </a>
                    <a className="btn btn-sm btn-secondary" href={api.tasks.reportUrl(task.id, 'html')} target="_blank" rel="noreferrer">
                      <Download size={13} />
                      <span>HTML 报告</span>
                    </a>
                  </>
                )}
              </div>
            </Panel>

            {task.error && (
              <InlineNotice tone="danger" title="最近一次错误">
                {task.error}
              </InlineNotice>
            )}
          </div>
        </div>
      )}

      {tab === 'workflow' && (
        <>
          {graphQuery.isLoading && <LoadingState label="正在加载工作流执行图…" cards={3} />}
          {graphQuery.isError && <ErrorState title="工作流图加载失败" error={graphQuery.error} onRetry={() => graphQuery.refetch()} />}
          {graph && <WorkflowBoard graph={graph} />}
        </>
      )}

      {tab === 'results' && (
        <>
          {resultsQuery.isError && <ErrorState title="执行结果加载失败" error={resultsQuery.error} onRetry={() => resultsQuery.refetch()} compact />}
          {task.status === 'waiting_review' && (
            <InlineNotice tone="warning" title="执行尚未开始">
              流程仍在等待人工审批，尚未向目标环境发送请求。
            </InlineNotice>
          )}
          {(task.status === 'created' || task.status === 'running') && executions.length === 0 && !resultsQuery.isError && (
            <InlineNotice tone="info" title={task.status === 'running' ? '正在执行测试…' : '运行尚未启动'}>
              {task.status === 'running' ? 'API 执行结果将在用例执行完成后出现，页面会自动刷新。' : '启动工作流后才能产生执行结果。'}
            </InlineNotice>
          )}
          {defects.length > 0 && (
            <Panel
              title={`缺陷（${defects.length}）`}
              subtitle="基于预期 / 实际响应与规则证据自动分类定级"
              actions={
                <Button size="sm" variant="ghost" onClick={() => navigate(`/defects?task=${task.id}&tab=defects`)}>
                  打开完整报告视图
                </Button>
              }
            >
              <div className="stack">
                {defects.map((defect) => (
                  <DefectCard defect={defect} key={defect.id} />
                ))}
              </div>
            </Panel>
          )}

          {executions.length > 0 && (
            <Panel
              flush
              title={`执行记录（${executions.length}）`}
              subtitle={`${executionCounts.passed ?? 0} 通过 · ${executionCounts.failed ?? 0} 失败 · ${executionCounts.error ?? 0} 异常`}
            >
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>用例</th>
                      <th>状态</th>
                      <th className="num">HTTP</th>
                      <th className="num">耗时</th>
                      <th>请求</th>
                      <th>断言 / 响应</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {executions.map((execution) => (
                      <tr key={execution.id} className="clickable" onClick={() => setExecutionDetail(execution)}>
                        <td className="mono" style={{ color: 'var(--cyan)', fontSize: 10.5 }}>
                          {execution.case_key}
                        </td>
                        <td>
                          <Badge tone={EXEC_STATUS_TONE[execution.status] ?? 'neutral'}>{execution.status}</Badge>
                        </td>
                        <td className="num">
                          <span style={{ color: execution.http_status && execution.http_status >= 400 ? 'var(--amber)' : undefined }}>
                            {execution.http_status ?? '—'}
                          </span>
                        </td>
                        <td className="num">{fmtMs(execution.duration_ms)}</td>
                        <td>
                          <div className="event-payload" style={{ maxWidth: 260 }}>
                            {execution.request_excerpt ?? '—'}
                          </div>
                        </td>
                        <td>
                          <div className="small" style={{ color: execution.status === 'passed' ? 'var(--text-2)' : 'var(--amber)', maxWidth: 300, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                            {execution.assertion_message || execution.response_excerpt || '—'}
                          </div>
                        </td>
                        <td className="actions">
                          <Button size="sm" variant="ghost" onClick={(event) => { event.stopPropagation(); setExecutionDetail(execution); }}>
                            查看证据
                          </Button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Panel>
          )}

          {task.status === 'completed' && executions.length === 0 && defects.length === 0 && !resultsQuery.isLoading && (
            <EmptyState icon={<CheckCircle2 size={20} />} title="没有执行记录" description="该任务已完成，但结果中没有任何用例执行记录，请检查审批的用例集是否为空。" />
          )}
        </>
      )}

      {tab === 'trace' && <TaskTracePanel taskId={task.id} graph={graph} />}

      {tab === 'requirement' && (
        <Panel
          title="需求文档"
          subtitle={`${task.requirement_text.length.toLocaleString()} characters · 来源 ${task.document_id ? `文档 #${task.document_id}` : '内联文本'}`}
        >
          <pre className="req-doc" style={{ maxHeight: 620 }}>
            {task.requirement_text || '（需求文本文档内容未内联）'}
          </pre>
        </Panel>
      )}

      <Modal
        open={executionDetail !== null}
        onClose={() => setExecutionDetail(null)}
        title={executionDetail ? `执行详情 · ${executionDetail.case_key}` : ''}
        subtitle={executionDetail ? `${executionDetail.status} · HTTP ${executionDetail.http_status ?? '—'} · ${fmtMs(executionDetail.duration_ms)}` : undefined}
        size="lg"
      >
        {executionDetail && (
          <div className="stack">
            {executionDetail.assertion_message && (
              <InlineNotice tone={executionDetail.status === 'passed' ? 'success' : 'warning'} title="断言结果">
                {executionDetail.assertion_message}
              </InlineNotice>
            )}
            <div className="case-detail-section" style={{ marginBottom: 0 }}>
              <h5>请求摘要</h5>
              <JsonBlock value={executionDetail.request_excerpt ?? '—'} maxHeight={220} />
            </div>
            <div className="case-detail-section" style={{ marginBottom: 0 }}>
              <h5>响应摘要</h5>
              <JsonBlock value={executionDetail.response_excerpt ?? '—'} maxHeight={260} />
            </div>
          </div>
        )}
      </Modal>
      <Modal
        open={confirmCancel}
        onClose={() => setConfirmCancel(false)}
        title="取消当前后台任务？"
        subtitle={latestJob ? `任务 ${shortId(latestJob.id, 8)} · ${JOB_KIND_LABEL[latestJob.kind] ?? latestJob.kind}` : undefined}
        size="md"
      >
        <div className="stack">
          <p className="small">
            取消后流程会在当前节点完成后停止，已有检查点和历史证据会保留；可稍后点击「重试任务」继续。正在进行的审批或已生成的报告不会受影响。
          </p>
          <div className="row" style={{ justifyContent: 'flex-end', gap: 8 }}>
            <Button variant="secondary" onClick={() => setConfirmCancel(false)}>继续运行</Button>
            <Button variant="danger" loading={cancelMutation.isPending} onClick={() => cancelMutation.mutate()}>确认取消</Button>
          </div>
        </div>
      </Modal>

      {executionDetail && executionDetail.http_status === 0 && <div className="small dim">{executionDetail.assertion_message}</div>}
      {task.status === 'completed' && defects.length > 0 && (
        <div className="small dim">
          <AlertTriangle size={12} style={{ verticalAlign: -2, marginRight: 4 }} />
          共 {defects.length} 个缺陷，涉及 {Array.from(new Set(defects.map((defect) => defect.category))).map((category) => DEFECT_CATEGORY_LABEL[category] ?? category).join(' / ')} · 最高级别：{defects[0] ? <Badge tone={SEVERITY_TONE[defects[0].severity] as Tone}>{({ critical: '严重', high: '高危', medium: '中危', low: '低危' } as Record<string, string>)[defects[0].severity] ?? defects[0].severity}</Badge> : null}
        </div>
      )}
      {task.finished_at && <div className="small dim">完成于 {fmtTime(task.finished_at)}</div>}
    </div>
  );
}