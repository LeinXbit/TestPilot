import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { ArrowRight, Eye, FileCheck2, Play, Plus, RefreshCw } from 'lucide-react';
import { api } from '../api/endpoints';
import { describeError } from '../api/client';
import { queryKeys } from '../api/queryKeys';
import { NODE_LABEL, TASK_STATUS_LABEL, TASK_STATUS_TONE, SEVERITY_TONE, type Tone } from '../lib/constants';
import { fmtCompactTime, fmtPercentValue, fmtRelativeTime, shortId } from '../lib/format';
import { useDocumentTitle } from '../lib/hooks';
import { NewRunModal } from '../components/NewRunModal';
import {
  Badge,
  Button,
  EmptyState,
  ErrorState,
  InlineNotice,
  LoadingState,
  PageHeader,
  Panel,
  SearchInput,
  StatusPill,
  useToast,
} from '../components/ui';

export function TestRunsPage() {
  useDocumentTitle('Test Runs');
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { toast } = useToast();
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('all');
  const [newRunOpen, setNewRunOpen] = useState(false);
  const [runningId, setRunningId] = useState('');

  const tasksQuery = useQuery({
    queryKey: queryKeys.tasks.list({ limit: 100, with_stats: true }),
    queryFn: ({ signal }) => api.tasks.list({ limit: 100, with_stats: true }, signal),
    refetchInterval: (query) => (query.state.data?.items.some((task) => task.status === 'running') ? 2000 : 10_000),
  });

  const runMutation = useMutation({
    mutationFn: (taskId: string) => api.tasks.run(taskId),
    onMutate: (taskId) => setRunningId(taskId),
    onSuccess: async (_data, taskId) => {
      toast('已启动测试设计工作流', 'success');
      await queryClient.invalidateQueries({ queryKey: queryKeys.tasks.all });
      await queryClient.invalidateQueries({ queryKey: queryKeys.overview });
      await queryClient.invalidateQueries({ queryKey: queryKeys.tasks.detail(taskId) });
      navigate(`/runs/${taskId}`);
    },
    onError: (error) => toast(`启动失败：${describeError(error)}`, 'danger'),
    onSettled: () => setRunningId(''),
  });

  const tasks = tasksQuery.data?.items ?? [];

  const counts = useMemo(() => {
    const map: Record<string, number> = { all: tasks.length, created: 0, running: 0, waiting_review: 0, completed: 0, failed: 0 };
    for (const task of tasks) map[task.status] = (map[task.status] ?? 0) + 1;
    return map;
  }, [tasks]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return tasks.filter((task) => {
      if (statusFilter !== 'all' && task.status !== statusFilter) return false;
      if (q) {
        const hay = [task.id, task.title, task.target_key, task.target_name ?? '', task.model_name, task.status].join(' ').toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [tasks, search, statusFilter]);

  const waiting = tasks.filter((task) => task.status === 'waiting_review');

  return (
    <div className="page">
      <PageHeader
        title="Test Runs"
        description="所有测试项目的运行队列与阶段状态。支持从需求创建项目、启动 Agent 工作流、进入人工审批与查看执行结果。"
        actions={
          <>
            <Button variant="secondary" icon={<RefreshCw size={14} />} onClick={() => tasksQuery.refetch()}>
              Refresh
            </Button>
            <Button variant="primary" icon={<Plus size={14} />} onClick={() => setNewRunOpen(true)}>
              New test project
            </Button>
          </>
        }
      />

      {waiting.length > 0 && (
        <InlineNotice
          tone="warning"
          title={`${waiting.length} 个运行正在等待人工审批`}
          action={
            <Button size="sm" variant="primary" icon={<FileCheck2 size={13} />} onClick={() => navigate(`/cases?task=${waiting[0].id}`)}>
              Review cases
            </Button>
          }
        >
          最近等待审批：{waiting[0].title}（<span className="mono">{shortId(waiting[0].id)}</span>）。批准后将立即进入 API 执行。
        </InlineNotice>
      )}

      <Panel flush>
        <div style={{ padding: '10px 12px', borderBottom: '1px solid var(--border)' }}>
          <div className="toolbar">
            <SearchInput value={search} onChange={setSearch} placeholder="搜索标题 / ID / 目标 / 模型…" />
            {(['all', 'created', 'running', 'waiting_review', 'completed', 'failed'] as const).map((status) => (
              <button
                key={status}
                type="button"
                className={`filter-chip${statusFilter === status ? ' active' : ''}`}
                onClick={() => setStatusFilter(status)}
              >
                {status === 'all' ? 'All' : TASK_STATUS_LABEL[status]}
                <span className="count">{counts[status] ?? 0}</span>
              </button>
            ))}
            <span className="spacer" />
            <span className="small dim">auto-refresh when active</span>
          </div>
        </div>

        {tasksQuery.isLoading && <div style={{ padding: 12 }}><LoadingState label="正在加载运行队列…" cards={3} /></div>}
        {tasksQuery.isError && (
          <div style={{ padding: 12 }}>
            <ErrorState title="测试运行列表加载失败" error={tasksQuery.error} onRetry={() => tasksQuery.refetch()} />
          </div>
        )}
        {!tasksQuery.isLoading && !tasksQuery.isError && tasks.length === 0 && (
          <EmptyState
            icon={<Play size={20} />}
            title="还没有测试运行"
            description="创建一个测试项目并接入需求文档；TestPilot 会编排需求分析、知识检索、用例设计、评审、执行与缺陷分析。"
            action={
              <Button variant="primary" icon={<Plus size={13} />} onClick={() => setNewRunOpen(true)}>
                New test project
              </Button>
            }
          />
        )}

        {filtered.length > 0 && (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Run / Project</th>
                  <th>Target</th>
                  <th>Status</th>
                  <th>Current / Last stage</th>
                  <th className="num">Cases</th>
                  <th className="num">Executed</th>
                  <th className="num">Pass rate</th>
                  <th className="num">Defects</th>
                  <th>Updated</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {filtered.map((task) => {
                  const stats = task.stats ?? {};
                  const defects = Number(stats.defects ?? 0);
                  const severity = (stats.defect_severity ?? {}) as Record<string, number>;
                  const topSeverity = (['critical', 'high', 'medium', 'low'] as const).find((level) => (severity[level] ?? 0) > 0);
                  const passRate = stats.pass_rate as number | undefined;
                  return (
                    <tr key={task.id} className="clickable" onClick={() => navigate(`/runs/${task.id}`)}>
                      <td>
                        <div className="cell-main" style={{ maxWidth: 320, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {task.title}
                        </div>
                        <div className="row" style={{ gap: 6, marginTop: 2 }}>
                          <span className="cell-id">{shortId(task.id, 12)}</span>
                          <span className="cell-id">· {task.model_name || 'default model'}</span>
                        </div>
                      </td>
                      <td>
                        <div className="small">{task.target_name || task.target_key}</div>
                        <div className="cell-id">{task.target_id ? `configured` : 'builtin'}</div>
                      </td>
                      <td>
                        <StatusPill tone={TASK_STATUS_TONE[task.status] ?? 'neutral'} pulse={task.status === 'running'}>
                          {TASK_STATUS_LABEL[task.status] ?? task.status}
                        </StatusPill>
                      </td>
                      <td className="small dim">{task.current_node ? NODE_LABEL[task.current_node] ?? task.current_node : '—'}</td>
                      <td className="num">{Number(stats.cases_total ?? 0)}</td>
                      <td className="num">{Number(stats.executed ?? 0)}</td>
                      <td className="num">
                        {typeof passRate === 'number' ? fmtPercentValue(passRate * 100, 0) : stats.executed ? `${stats.passed ?? 0}/${stats.executed}` : '—'}
                      </td>
                      <td className="num">
                        {defects > 0 ? (
                          <Badge tone={SEVERITY_TONE[topSeverity ?? 'low'] as Tone} mono>
                            {defects}
                          </Badge>
                        ) : (
                          <span className="dim">0</span>
                        )}
                      </td>
                      <td className="small dim" title={fmtCompactTime(task.updated_at)}>
                        {fmtRelativeTime(task.updated_at)}
                      </td>
                      <td className="actions" onClick={(event) => event.stopPropagation()}>
                        <div className="row" style={{ gap: 4, justifyContent: 'flex-end' }}>
                          {(task.status === 'created' || task.status === 'failed') && (
                            <Button
                              size="sm"
                              variant="secondary"
                              icon={<Play size={12} />}
                              loading={runningId === task.id && runMutation.isPending}
                              onClick={() => runMutation.mutate(task.id)}
                            >
                              Run
                            </Button>
                          )}
                          {task.status === 'waiting_review' && (
                            <Button
                              size="sm"
                              variant="primary"
                              icon={<FileCheck2 size={12} />}
                              onClick={() => navigate(`/cases?task=${task.id}`)}
                            >
                              Review
                            </Button>
                          )}
                          <Button
                            size="sm"
                            variant="ghost"
                            icon={<Eye size={12} />}
                            onClick={() => navigate(`/runs/${task.id}`)}
                          >
                            Open <ArrowRight size={11} />
                          </Button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}

        {tasks.length > 0 && filtered.length === 0 && (
          <EmptyState
            title="没有匹配的运行"
            description="调整搜索或状态筛选条件。"
            action={
              <Button
                size="sm"
                onClick={() => {
                  setSearch('');
                  setStatusFilter('all');
                }}
              >
                Reset filters
              </Button>
            }
          />
        )}
      </Panel>

      <NewRunModal open={newRunOpen} onClose={() => setNewRunOpen(false)} />
    </div>
  );
}