import { useEffect, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import {
  ArrowRight,
  CheckCircle2,
  FileSearch,
  Filter,
  Play,
  Plus,
  SquareCheck,
} from 'lucide-react';
import { api } from '../api/endpoints';
import { describeError } from '../api/client';
import { queryKeys } from '../api/queryKeys';
import {
  CASE_CATEGORY_LABEL,
  CASE_STATUS_TONE,
  NODE_LABEL,
  TASK_STATUS_LABEL,
  TASK_STATUS_TONE,
} from '../lib/constants';
import { fmtNumber, fmtPercentValue, safeJson, shortId } from '../lib/format';
import { taskRefetchInterval, useDocumentTitle, useUrlParam } from '../lib/hooks';
import { NewRunModal } from '../components/NewRunModal';
import { BusinessUnderstandingPanel } from '../components/BusinessUnderstandingPanel';
import { TaskSelector } from '../components/TaskSelector';
import {
  Badge,
  Button,
  ConfirmDialog,
  EmptyState,
  ErrorState,
  InlineNotice,
  JsonBlock,
  LoadingState,
  Modal,
  PageHeader,
  Panel,
  ProgressBar,
  SearchInput,
  Select,
  StatusPill,
  useToast,
} from '../components/ui';

export function RequirementsCasesPage() {
  useDocumentTitle('需求与测试用例');
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { toast } = useToast();
  const [taskParam, setTaskParam] = useUrlParam('task', '');
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('all');
  const [categoryFilter, setCategoryFilter] = useState('all');
  const [requirementFilter, setRequirementFilter] = useState('all');
  const [selectedKeys, setSelectedKeys] = useState<Set<string>>(new Set());
  const [activeCaseKey, setActiveCaseKey] = useState('');
  const [confirmState, setConfirmState] = useState<{ approveAll: boolean; ids: string[] } | null>(null);
  const [newRunOpen, setNewRunOpen] = useState(false);

  const tasksQuery = useQuery({
    queryKey: queryKeys.tasks.list({ limit: 100, with_stats: true }),
    queryFn: ({ signal }) => api.tasks.list({ limit: 100, with_stats: true }, signal),
    refetchInterval: (query) => (query.state.data?.items.some((task) => task.status === 'running') ? 3000 : false),
  });

  const tasks = tasksQuery.data?.items ?? [];
  const selectedTaskId = taskParam || tasks[0]?.id || '';

  useEffect(() => {
    if (!taskParam && tasks[0]?.id) setTaskParam(tasks[0].id);
  }, [taskParam, tasks, setTaskParam]);

  useEffect(() => {
    setSelectedKeys(new Set());
    setActiveCaseKey('');
    setSearch('');
    setStatusFilter('all');
    setCategoryFilter('all');
    setRequirementFilter('all');
  }, [selectedTaskId]);

  const taskQuery = useQuery({
    queryKey: queryKeys.tasks.detail(selectedTaskId),
    queryFn: ({ signal }) => api.tasks.get(selectedTaskId, signal),
    enabled: Boolean(selectedTaskId),
    refetchInterval: (query) => taskRefetchInterval(query.state.data?.status),
  });

  const casesQuery = useQuery({
    queryKey: queryKeys.tasks.cases(selectedTaskId),
    queryFn: ({ signal }) => api.tasks.cases(selectedTaskId, signal),
    enabled: Boolean(selectedTaskId),
    refetchInterval: taskQuery.data?.status === 'running' ? 4000 : false,
  });

  const task = taskQuery.data;
  const cases = casesQuery.data?.cases ?? [];

  const runMutation = useMutation({
    mutationFn: () => api.tasks.run(selectedTaskId),
    onSuccess: async () => {
      toast('已启动需求分析与用例设计工作流', 'success');
      await queryClient.invalidateQueries({ queryKey: queryKeys.tasks.all });
      await queryClient.invalidateQueries({ queryKey: queryKeys.overview });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: queryKeys.tasks.detail(selectedTaskId) }),
        queryClient.invalidateQueries({ queryKey: queryKeys.tasks.cases(selectedTaskId) }),
      ]);
    },
    onError: (error) => toast(`启动失败：${describeError(error)}`, 'danger'),
  });

  const approveMutation = useMutation({
    mutationFn: (input: { approveAll: boolean; ids: string[] }) =>
      api.tasks.approve(selectedTaskId, input.approveAll ? { approve_all: true } : { approved_case_ids: input.ids }),
    onSuccess: async (response) => {
      toast(`已批准 ${response.approved_case_ids.length} 条用例，开始执行`, 'success');
      setConfirmState(null);
      setSelectedKeys(new Set());
      await queryClient.invalidateQueries({ queryKey: queryKeys.tasks.all });
      await queryClient.invalidateQueries({ queryKey: queryKeys.overview });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: queryKeys.tasks.detail(selectedTaskId) }),
        queryClient.invalidateQueries({ queryKey: queryKeys.tasks.cases(selectedTaskId) }),
        queryClient.invalidateQueries({ queryKey: queryKeys.tasks.graph(selectedTaskId) }),
      ]);
      navigate(`/runs/${selectedTaskId}`);
    },
    onError: (error) => {
      setConfirmState(null);
      toast(`审批失败：${describeError(error)}`, 'danger');
    },
  });

  useEffect(() => {
    const proposedKeys = new Set(cases.filter((item) => item.status === 'proposed').map((item) => item.case_key));
    setSelectedKeys((prev) => {
      const next = new Set([...prev].filter((key) => proposedKeys.has(key)));
      return next.size === prev.size ? prev : next;
    });
  }, [cases]);

  const categories = useMemo(() => Array.from(new Set(cases.map((item) => item.category))).sort(), [cases]);
  const requirementIds = useMemo(() => {
    const map = new Map<string, { total: number; proposed: number; approved: number; rejected: number }>();
    for (const item of cases) {
      for (const req of item.requirement_ids ?? []) {
        const entry = map.get(req) ?? { total: 0, proposed: 0, approved: 0, rejected: 0 };
        entry.total += 1;
        if (item.status === 'proposed' || item.status === 'approved' || item.status === 'rejected') entry[item.status] += 1;
        map.set(req, entry);
      }
    }
    return Array.from(map.entries()).sort(([a], [b]) => a.localeCompare(b));
  }, [cases]);

  const filteredCases = useMemo(() => {
    const q = search.trim().toLowerCase();
    return cases.filter((item) => {
      if (statusFilter !== 'all' && item.status !== statusFilter) return false;
      if (categoryFilter !== 'all' && item.category !== categoryFilter) return false;
      if (requirementFilter !== 'all' && !(item.requirement_ids ?? []).includes(requirementFilter)) return false;
      if (q) {
        const haystack = [item.case_key, item.title, item.rationale, item.request?.method, item.request?.path, ...(item.requirement_ids ?? [])]
          .filter(Boolean)
          .join(' ')
          .toLowerCase();
        if (!haystack.includes(q)) return false;
      }
      return true;
    });
  }, [cases, search, statusFilter, categoryFilter, requirementFilter]);

  const proposedCases = useMemo(() => cases.filter((item) => item.status === 'proposed'), [cases]);
  const selectedCount = selectedKeys.size;
  const allProposedSelected = proposedCases.length > 0 && proposedCases.every((item) => selectedKeys.has(item.case_key));
  const activeCase = cases.find((item) => item.case_key === activeCaseKey) ?? null;

  const toggleCase = (caseKey: string) => {
    setSelectedKeys((prev) => {
      const next = new Set(prev);
      if (next.has(caseKey)) next.delete(caseKey);
      else next.add(caseKey);
      return next;
    });
  };

  const toggleAllProposed = () => {
    setSelectedKeys(allProposedSelected ? new Set() : new Set(proposedCases.map((item) => item.case_key)));
  };

  const stats = task?.stats ?? {};
  const totalReqs = Number(stats.requirements_total ?? requirementIds.length);
  const coveredReqs = Number(stats.requirements_covered ?? requirementIds.length);
  const coverage = stats.requirement_coverage !== undefined ? Number(stats.requirement_coverage) : totalReqs > 0 ? coveredReqs / totalReqs : 0;

  const statusSummary = (() => {
    if (!task) return null;
    if (task.status === 'waiting_review') {
      return (
        <InlineNotice
          tone="warning"
          title="需要人工审批"
          action={
            <div className="row" style={{ gap: 6 }}>
              <Button size="sm" variant="secondary" onClick={() => setConfirmState({ approveAll: false, ids: [...selectedKeys] })} disabled={selectedCount === 0}>
                批准已选（{selectedCount}）
              </Button>
              <Button size="sm" variant="primary" icon={<Play size={13} />} onClick={() => setConfirmState({ approveAll: true, ids: [] })}>
                全部批准并执行（{proposedCases.length}）
              </Button>
            </div>
          }
        >
          用例设计已完成并进入人工审批门。审批后将立即启动 API 执行与缺陷分析；你也可以逐条查看请求、断言与证据后再决定。
        </InlineNotice>
      );
    }
    if (task.status === 'running') {
      return (
        <InlineNotice tone="info" title="Agent 工作流运行中">
          当前阶段：{task.current_node ? NODE_LABEL[task.current_node] ?? task.current_node : '—'}。视图将自动刷新，无需手动干预。
        </InlineNotice>
      );
    }
    if (task.status === 'completed') {
      return (
        <InlineNotice
          tone="success"
          title="执行已完成"
          action={
            <div className="row" style={{ gap: 6 }}>
              <Button size="sm" variant="secondary" onClick={() => navigate(`/runs/${task.id}`)}>
                运行详情
              </Button>
              <Button size="sm" variant="secondary" onClick={() => navigate('/defects')}>
                缺陷与报告
              </Button>
            </div>
          }
        >
          用例已审批并执行完成，可前往运行详情查看执行结果、缺陷分类与质量报告。
        </InlineNotice>
      );
    }
    if (task.status === 'failed' || task.status === 'interrupted') {
      return (
        <InlineNotice
          tone={task.status === 'interrupted' ? 'warning' : 'danger'}
          title={task.status === 'interrupted' ? '任务已中断' : '运行失败'}
          action={
            <Button size="sm" variant="secondary" icon={<Play size={13} />} loading={runMutation.isPending} onClick={() => runMutation.mutate()}>
              重试用例设计
            </Button>
          }
        >
          {task.error || '任务执行失败，请查看事件日志定位原因。'}
        </InlineNotice>
      );
    }
    return (
      <InlineNotice
        tone="neutral"
        title="项目已创建"
        action={
          <Button size="sm" variant="primary" icon={<Play size={13} />} loading={runMutation.isPending} onClick={() => runMutation.mutate()}>
            启动需求分析与用例设计
          </Button>
        }
      >
        该项目尚未运行。启动后 Agent 将分析需求、检索知识库、生成可执行 API 用例并提交人工审批。
      </InlineNotice>
    );
  })();

  return (
    <div className="page">
      <PageHeader
        title="需求与测试用例"
        description="在同一个工作区检查需求覆盖、逐条审阅 Agent 生成的 API 用例（请求、断言、证据引用），并通过审批门触发真实执行。"
        actions={
          <>
            <Button variant="secondary" icon={<Plus size={14} />} onClick={() => setNewRunOpen(true)}>
              新建测试项目
            </Button>
            {task && (
              <Button variant="secondary" icon={<ArrowRight size={14} />} onClick={() => navigate(`/runs/${task.id}`)}>
                打开运行
              </Button>
            )}
          </>
        }
      />

      <Panel>
        <div className="row-between">
          <div className="row" style={{ gap: 8, flex: 1 }}>
            <span className="small dim">项目</span>
            <TaskSelector tasks={tasks} value={selectedTaskId} onChange={setTaskParam} />
            {task && (
              <StatusPill tone={TASK_STATUS_TONE[task.status] ?? 'neutral'} pulse={task.status === 'running'}>
                {TASK_STATUS_LABEL[task.status] ?? task.status}
              </StatusPill>
            )}
          </div>
          {task && (
            <div className="row small dim" style={{ gap: 10 }}>
              <span>测试目标：{task.target_name || task.target_key}</span>
              <span>模型：{task.model_name || '默认'}</span>
              <span>编号：<span className="mono">{shortId(task.id)}</span></span>
            </div>
          )}
        </div>
      </Panel>

      {tasksQuery.isLoading && <LoadingState label="正在加载项目列表…" cards={2} />}
      {tasksQuery.isError && <ErrorState title="项目列表加载失败" error={tasksQuery.error} onRetry={() => tasksQuery.refetch()} />}
      {!tasksQuery.isLoading && tasks.length === 0 && (
        <Panel>
          <EmptyState
            icon={<FileSearch size={20} />}
            title="还没有可用于审阅的需求与用例"
            description="先创建一个测试项目并接入需求文档，系统会自动生成需求分析与 API 测试用例。"
            action={
              <Button variant="primary" icon={<Plus size={13} />} onClick={() => setNewRunOpen(true)}>
                新建测试项目
              </Button>
            }
          />
        </Panel>
      )}

      {selectedTaskId && taskQuery.isLoading && <LoadingState label="正在加载项目需求与用例…" cards={3} />}
      {taskQuery.isError && <ErrorState title="项目详情加载失败" error={taskQuery.error} onRetry={() => taskQuery.refetch()} />}

      {task && (
        <>
          {statusSummary}

          <BusinessUnderstandingPanel taskId={selectedTaskId} running={task.status === 'running'} />

          <div className="split-cases">
            <Panel
              title="需求与覆盖"
              subtitle={`${coveredReqs}/${totalReqs} 条需求已映射用例`}
              actions={<Badge tone={coverage >= 0.9 ? 'success' : coverage > 0 ? 'warning' : 'neutral'} mono>{fmtPercentValue(coverage * 100, 0)}</Badge>}
            >
              <div className="stack" style={{ gap: 10 }}>
                <ProgressBar value={coverage * 100} tone={coverage >= 0.9 ? 'success' : 'warning'} height={7} />
                <div className="mini-metrics" style={{ gridTemplateColumns: 'repeat(4, 1fr)' }}>
                  <div className="mini-metric">
                    <span>需求数</span>
                    <strong>{totalReqs}</strong>
                  </div>
                  <div className="mini-metric">
                    <span>已覆盖</span>
                    <strong>{coveredReqs}</strong>
                  </div>
                  <div className="mini-metric">
                    <span>非功能需求</span>
                    <strong>{Number(stats.nfr_requirements_covered ?? 0)}/{Number(stats.nfr_requirements_total ?? 0)}</strong>
                  </div>
                  <div className="mini-metric">
                    <span>用例数</span>
                    <strong>{cases.length}</strong>
                  </div>
                </div>

                {requirementIds.length > 0 && (
                  <div>
                    <div className="row-between" style={{ marginBottom: 5 }}>
                      <span className="small dim">用例引用的需求编号</span>
                      {requirementFilter !== 'all' && (
                        <Button size="sm" variant="ghost" onClick={() => setRequirementFilter('all')}>
                          清除筛选
                        </Button>
                      )}
                    </div>
                    <div className="coverage-list">
                      {requirementIds.map(([reqId, counts]) => (
                        <button
                          type="button"
                          key={reqId}
                          className="coverage-row"
                          style={{
                            cursor: 'pointer',
                            borderColor: requirementFilter === reqId ? 'var(--cyan)' : undefined,
                            textAlign: 'left',
                          }}
                          onClick={() => setRequirementFilter(requirementFilter === reqId ? 'all' : reqId)}
                        >
                          <span>{reqId}</span>
                          <span className="row" style={{ gap: 4 }}>
                            <span className="dim">{counts.total} 条用例</span>
                            {counts.approved > 0 && <Badge tone="success">{counts.approved} 已批准</Badge>}
                            {counts.proposed > 0 && <Badge tone="warning">{counts.proposed} 待审批</Badge>}
                          </span>
                        </button>
                      ))}
                    </div>
                  </div>
                )}

                <div>
                  <div className="row-between" style={{ marginBottom: 5 }}>
                    <span className="small dim">需求文档</span>
                    <span className="small dim">{task.requirement_text.length.toLocaleString()} 字符</span>
                  </div>
                  <pre className="req-doc">{task.requirement_text || '（需求来自上传文档，原文未内联）'}</pre>
                </div>

                <dl className="kv-list">
                  <div className="kv-row">
                    <dt>评审结论</dt>
                    <dd className="small">
                      {(() => {
                        const review = cases.find((item) => item.review?.verdict)?.review;
                        if (!review) return <span className="dim">尚未评审</span>;
                        return (
                          <>
                            <Badge tone={review.verdict === 'approve' ? 'success' : 'warning'}>{review.verdict === 'approve' ? '通过' : review.verdict}</Badge>{' '}
                            <span className="mono small">评分 {review.score ?? '—'}</span>
                          </>
                        );
                      })()}
                    </dd>
                  </div>
                  <div className="kv-row">
                    <dt>Token 消耗</dt>
                    <dd className="mono small">{fmtNumber(task.token_in + task.token_out)}</dd>
                  </div>
                  <div className="kv-row">
                    <dt>创建时间</dt>
                    <dd className="small">{new Date(task.created_at).toLocaleString('zh-CN', { hour12: false })}</dd>
                  </div>
                  <div className="kv-row">
                    <dt>Base URL</dt>
                    <dd className="mono small">{task.target_base_url}</dd>
                  </div>
                </dl>
              </div>
            </Panel>

            <Panel
              flush
              title="生成的测试用例"
              subtitle={`共 ${cases.length} 条 · ${proposedCases.length} 条待审批 · ${cases.filter((item) => item.status === 'approved').length} 条已批准`}
              actions={
                <>
                  <SearchInput value={search} onChange={setSearch} placeholder="搜索用例 / 接口 / 需求…" />
                  <Button size="sm" variant="ghost" onClick={() => casesQuery.refetch()}>
                    刷新
                  </Button>
                </>
              }
            >
              <div style={{ padding: '9px 12px', borderBottom: '1px solid var(--border)' }}>
                <div className="row" style={{ gap: 6 }}>
                  <Filter size={13} className="dim" />
                  {[
                    { value: 'all', label: '全部', count: cases.length },
                    { value: 'proposed', label: '待审批', count: cases.filter((item) => item.status === 'proposed').length },
                    { value: 'approved', label: '已批准', count: cases.filter((item) => item.status === 'approved').length },
                    { value: 'rejected', label: '已拒绝', count: cases.filter((item) => item.status === 'rejected').length },
                  ].map((option) => (
                    <button
                      key={option.value}
                      type="button"
                      className={`filter-chip${statusFilter === option.value ? ' active' : ''}`}
                      onClick={() => setStatusFilter(option.value)}
                    >
                      {option.label}
                      <span className="count">{option.count}</span>
                    </button>
                  ))}
                  <span className="spacer" style={{ flex: 1 }} />
                  {categories.length > 0 && (
                    <Select
                      value={categoryFilter}
                      onChange={setCategoryFilter}
                      ariaLabel="按类别筛选"
                      options={[
                        { value: 'all', label: '全部类别' },
                        ...categories.map((category) => ({ value: category, label: CASE_CATEGORY_LABEL[category] ?? category })),
                      ]}
                    />
                  )}
                  {requirementFilter !== 'all' && <Badge tone="info">{requirementFilter}</Badge>}
                </div>
              </div>

              {casesQuery.isLoading && <div style={{ padding: 12 }}><LoadingState label="正在加载用例…" cards={2} /></div>}
              {casesQuery.isError && (
                <div style={{ padding: 12 }}>
                  <ErrorState title="用例加载失败" error={casesQuery.error} onRetry={() => casesQuery.refetch()} />
                </div>
              )}

              {!casesQuery.isLoading && !casesQuery.isError && cases.length === 0 && (
                <EmptyState
                  icon={<FileSearch size={20} />}
                  title={task.status === 'created' ? '用例尚未生成' : task.status === 'waiting_review' ? '正在整理生成的用例…' : '暂无测试用例'}
                  description={
                    task.status === 'created'
                      ? '启动需求分析与用例设计工作流，Agent 将按需求生成可执行 API 用例。'
                      : '请确认任务是否已运行至用例设计阶段，或查看运行详情的事件日志。'
                  }
                  action={
                    task.status === 'created' ? (
                      <Button variant="primary" icon={<Play size={13} />} loading={runMutation.isPending} onClick={() => runMutation.mutate()}>
                        启动需求分析与用例设计
                      </Button>
                    ) : undefined
                  }
                />
              )}

              {filteredCases.length > 0 && (
                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th className="case-check-col">
                          <input
                            type="checkbox"
                            aria-label="选择全部待审批用例"
                            checked={allProposedSelected}
                            onChange={toggleAllProposed}
                            disabled={proposedCases.length === 0}
                          />
                        </th>
                        <th>用例</th>
                        <th>请求</th>
                        <th>关联需求</th>
                        <th>类别</th>
                        <th className="num">评审</th>
                        <th>状态</th>
                        <th />
                      </tr>
                    </thead>
                    <tbody>
                      {filteredCases.map((item) => (
                        <tr key={item.case_key} className={`clickable${activeCaseKey === item.case_key ? ' selected' : ''}`} onClick={() => setActiveCaseKey(item.case_key)}>
                          <td onClick={(event) => event.stopPropagation()}>
                            <input
                              type="checkbox"
                              aria-label={`选择 ${item.case_key}`}
                              checked={selectedKeys.has(item.case_key)}
                              disabled={item.status !== 'proposed'}
                              onChange={() => toggleCase(item.case_key)}
                            />
                          </td>
                          <td>
                            <div className="row" style={{ gap: 5 }}>
                              <span className="mono" style={{ color: 'var(--cyan)', fontSize: 10.5 }}>
                                {item.case_key}
                              </span>
                              <Badge tone="neutral" mono>
                                {item.priority}
                              </Badge>
                            </div>
                            <div className="cell-main case-title-cell" style={{ marginTop: 2 }}>
                              {item.title}
                            </div>
                          </td>
                          <td>
                            <div className="mono small">
                              <span style={{ color: methodColor(item.request?.method) }}>{item.request?.method}</span> {item.request?.path}
                            </div>
                            <div className="cell-sub">期望状态码 {item.expected?.status_code ?? '—'}</div>
                          </td>
                          <td>
                            <div className="row" style={{ gap: 3 }}>
                              {(item.requirement_ids ?? []).map((req) => (
                                <span className="tag" key={req}>
                                  {req}
                                </span>
                              ))}
                            </div>
                          </td>
                          <td>
                            <span className="tag">{CASE_CATEGORY_LABEL[item.category] ?? item.category}</span>
                          </td>
                          <td className="num">
                            {item.review?.score !== undefined ? (
                              <Badge tone={(item.review.score ?? 0) >= 75 ? 'success' : 'warning'} mono>
                                {item.review.score}
                              </Badge>
                            ) : (
                              <span className="dim">—</span>
                            )}
                          </td>
                          <td>
                            <Badge tone={CASE_STATUS_TONE[item.status] ?? 'neutral'}>{CASE_STATUS_LABEL_FALLBACK[item.status] ?? item.status}</Badge>
                          </td>
                          <td className="actions">
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={(event) => {
                                event.stopPropagation();
                                setActiveCaseKey(item.case_key);
                              }}
                            >
                              详情
                            </Button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              {cases.length > 0 && filteredCases.length === 0 && (
                <EmptyState title="没有符合筛选条件的用例" description="调整状态、类别、需求或搜索条件后重试。" action={<Button size="sm" onClick={() => { setSearch(''); setStatusFilter('all'); setCategoryFilter('all'); setRequirementFilter('all'); }}>重置筛选</Button>} />
              )}

              {task.status === 'waiting_review' && proposedCases.length > 0 && (
                <div className="status-banner" style={{ margin: 12, borderRadius: 6 }}>
                  <div className="row" style={{ gap: 8 }}>
                    <SquareCheck size={16} style={{ color: 'var(--amber)' }} />
                    <span className="small">
                      {selectedCount > 0 ? `已选择 ${selectedCount} 条待审批用例` : '勾选要批准的用例，或一次性批准全部 proposed 用例'}
                    </span>
                  </div>
                  <div className="row" style={{ gap: 6 }}>
                    <Button
                      size="sm"
                      variant="secondary"
                      disabled={selectedCount === 0 || approveMutation.isPending}
                      loading={approveMutation.isPending && confirmState?.approveAll === false}
                      onClick={() => setConfirmState({ approveAll: false, ids: [...selectedKeys] })}
                    >
                      批准已选（{selectedCount}）
                    </Button>
                    <Button
                      size="sm"
                      variant="primary"
                      icon={<Play size={13} />}
                      loading={approveMutation.isPending && confirmState?.approveAll === true}
                      onClick={() => setConfirmState({ approveAll: true, ids: [] })}
                    >
                      全部批准并执行
                    </Button>
                  </div>
                </div>
              )}
            </Panel>
          </div>
        </>
      )}

      <Modal
        open={activeCase !== null}
        onClose={() => setActiveCaseKey('')}
        title={activeCase ? `${activeCase.case_key} · ${activeCase.title}` : ''}
        subtitle={activeCase ? `${CASE_CATEGORY_LABEL[activeCase.category] ?? activeCase.category} · 优先级 ${activeCase.priority}` : undefined}
        size="lg"
        variant="drawer"
        footer={
          activeCase ? (
            <>
              {activeCase.status === 'proposed' && task?.status === 'waiting_review' && (
                <Button
                  variant="primary"
                  icon={<CheckCircle2 size={14} />}
                  loading={approveMutation.isPending}
                  onClick={() => setConfirmState({ approveAll: false, ids: [activeCase.case_key] })}
                >
                  批准该用例并执行
                </Button>
              )}
              <Button variant="ghost" onClick={() => setActiveCaseKey('')}>
                关闭
              </Button>
            </>
          ) : undefined
        }
      >
        {activeCase && (
          <>
            <div className="row" style={{ gap: 6, marginBottom: 12 }}>
              <Badge tone={CASE_STATUS_TONE[activeCase.status] ?? 'neutral'}>{CASE_STATUS_LABEL_FALLBACK[activeCase.status] ?? activeCase.status}</Badge>
              {(activeCase.requirement_ids ?? []).map((req) => (
                <Badge key={req} tone="info" mono>
                  {req}
                </Badge>
              ))}
              {(activeCase.business_scenario_ids ?? []).map((sid) => (
                <Badge key={sid} tone="neutral" mono>
                  {sid}
                </Badge>
              ))}
              {activeCase.review?.verdict && (
                <Badge tone={activeCase.review.verdict === 'approve' ? 'success' : 'warning'}>
                  评审：{activeCase.review.verdict === 'approve' ? '通过' : activeCase.review.verdict} {activeCase.review.score !== undefined ? `(${activeCase.review.score})` : ''}
                </Badge>
              )}
            </div>

            <div className="case-detail-section">
              <h5>设计依据</h5>
              <div className="small" style={{ color: 'var(--text-1)', lineHeight: 1.65 }}>
                {activeCase.rationale || '—'}
              </div>
            </div>

            <div className="case-detail-section">
              <h5>前置条件（{activeCase.preconditions?.length ?? 0}）</h5>
              {(activeCase.preconditions ?? []).length > 0 ? (
                <ul className="small" style={{ margin: 0, paddingLeft: 18, color: 'var(--text-1)', lineHeight: 1.65 }}>
                  {(activeCase.preconditions ?? []).map((item, index) => (
                    <li key={`${item}-${index}`}>{item}</li>
                  ))}
                </ul>
              ) : (
                <span className="small dim">未声明前置条件</span>
              )}
            </div>

            {activeCase.steps?.length ? (
              <div className="case-detail-section">
                <h5>多步骤链路（{activeCase.steps.length} 步）</h5>
                {activeCase.steps.map((step, index) => (
                  <div key={step.step_id} className="panel" style={{ padding: 12, marginBottom: 8 }}>
                    <div className="row" style={{ gap: 7, marginBottom: 6, flexWrap: 'wrap' }}>
                      <Badge tone="info" mono>{index + 1}. {step.step_id}</Badge>
                      <span className="small" style={{ color: 'var(--text-0)' }}>{step.title || step.step_id}</span>
                      {(step.depends_on ?? []).length > 0 && <span className="small dim">依赖：{(step.depends_on ?? []).join(', ')}</span>}
                      <span className={`method-badge method-${(step.request?.method ?? '').toLowerCase()}`}>{step.request?.method}</span>
                      <span className="mono small" style={{ color: 'var(--text-0)' }}>{step.request?.path}</span>
                    </div>
                    <JsonBlock
                      value={{
                        headers: step.request?.headers ?? {},
                        path_params: step.request?.path_params ?? undefined,
                        params: step.request?.params ?? undefined,
                        body: step.request?.json ?? step.request?.body ?? undefined,
                      }}
                      maxHeight={150}
                    />
                    {(step.extract ?? []).length > 0 && (
                      <div className="row" style={{ gap: 5, marginTop: 6, flexWrap: 'wrap' }}>
                        <span className="small dim">提取变量</span>
                        {(step.extract ?? []).map((item) => (
                          <Badge key={item.name} tone="neutral" mono>{item.name} = {item.path}</Badge>
                        ))}
                      </div>
                    )}
                    <div className="row" style={{ gap: 7, marginTop: 6, flexWrap: 'wrap' }}>
                      <span className="small dim">期望 HTTP {String(step.expected?.status_code ?? '—')}</span>
                      {(step.expected?.json_assertions ?? []).map((assertion, ai) => (
                        <span key={`${step.step_id}-${assertion.path}-${ai}`} className="tag mono">
                          {assertion.path} {assertion.op} {assertion.value !== undefined && assertion.value !== null ? safeJson(assertion.value) : ''}
                        </span>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            ) : (
            <>
            <div className="case-detail-section">
              <h5>请求定义</h5>
              <div className="row" style={{ gap: 7, marginBottom: 5 }}>
                <span className={`method-badge method-${(activeCase.request?.method ?? '').toLowerCase()}`}>{activeCase.request?.method}</span>
                <span className="mono" style={{ color: 'var(--text-0)' }}>
                  {activeCase.request?.path}
                </span>
              </div>
              <JsonBlock
                value={{
                  headers: activeCase.request?.headers ?? {},
                  path_params: activeCase.request?.path_params ?? undefined,
                  params: activeCase.request?.params ?? undefined,
                  body: activeCase.request?.json ?? activeCase.request?.body ?? undefined,
                }}
                maxHeight={210}
              />
            </div>

            <div className="case-detail-section">
              <h5>期望响应</h5>
              <div className="row" style={{ gap: 7 }}>
                <span className="small dim">状态码</span>
                <Badge tone="success" mono>
                  {String(activeCase.expected?.status_code ?? '—')}
                </Badge>
              </div>
              <div className="assertion-list" style={{ marginTop: 6 }}>
                {(activeCase.expected?.json_assertions ?? []).map((assertion, index) => (
                  <div className="assertion-row" key={`${assertion.path}-${index}`}>
                    <span className="assertion-path">{assertion.path}</span>
                    <span className="assertion-op">{assertion.op}</span>
                    {assertion.value !== undefined && assertion.value !== null && (
                      <span className="mono" style={{ color: 'var(--text-1)' }}>
                        {safeJson(assertion.value)}
                      </span>
                    )}
                  </div>
                ))}
                {(activeCase.expected?.json_assertions ?? []).length === 0 && <span className="small dim">未声明 JSON 断言</span>}
              </div>
              {Object.keys(activeCase.expected ?? {}).some((key) => key !== 'status_code' && key !== 'json_assertions') && (
                <JsonBlock
                  value={Object.fromEntries(
                    Object.entries(activeCase.expected ?? {}).filter(([key]) => key !== 'status_code' && key !== 'json_assertions'),
                  )}
                  maxHeight={160}
                />
              )}
            </div>
            </>
            )}

            <div className="case-detail-section">
              <h5>证据引用（{activeCase.knowledge_refs?.length ?? 0}）</h5>
              <div className="row" style={{ gap: 5 }}>
                {(activeCase.knowledge_refs ?? []).map((ref) => (
                  <span className="tag" key={ref}>
                    {ref}
                  </span>
                ))}
                {(activeCase.knowledge_refs ?? []).length === 0 && <span className="small dim">未引用知识库分块</span>}
              </div>
            </div>

            {activeCase.review && Object.keys(activeCase.review).length > 2 && (
              <div className="case-detail-section" style={{ marginBottom: 0 }}>
                <h5>评审详情</h5>
                <JsonBlock value={activeCase.review} maxHeight={180} />
              </div>
            )}
          </>
        )}
      </Modal>

      <ConfirmDialog
        open={confirmState !== null}
        title={confirmState?.approveAll ? '批准全部待审批用例并执行' : '批准所选用例并执行'}
        message={confirmState?.approveAll ? `将批准全部 ${proposedCases.length} 条待审批用例并立即进入 API 执行阶段。` : `将批准 ${confirmState?.ids.length ?? 0} 条已选用例并立即进入 API 执行阶段。`}
        tone="primary"
        confirmLabel={confirmState?.approveAll ? `全部批准（${proposedCases.length}）并执行` : `批准 ${confirmState?.ids.length ?? 0} 条并执行`}
        loading={approveMutation.isPending}
        onClose={() => setConfirmState(null)}
        onConfirm={() => confirmState && approveMutation.mutate(confirmState)}
      >
        <div className="confirm-copy">
          {confirmState?.approveAll ? (
            <>
              将批准该项目下全部 <strong>{proposedCases.length}</strong> 条待审批用例。
            </>
          ) : (
            <>
              将批准 <strong>{confirmState?.ids.length ?? 0}</strong> 条用例：
              <div className="row" style={{ gap: 4, marginTop: 6 }}>
                {confirmState?.ids.map((id) => (
                  <span className="tag" key={id}>
                    {id}
                  </span>
                ))}
              </div>
            </>
          )}
          <div style={{ marginTop: 8 }}>
            批准后后端将立即调度 <strong>API 执行 → 缺陷分析 → 报告生成</strong>。这些用例会向目标环境发送真实 HTTP 请求，请确认目标地址与写操作范围已被授权。
          </div>
        </div>
      </ConfirmDialog>

      <NewRunModal open={newRunOpen} onClose={() => setNewRunOpen(false)} />
    </div>
  );
}

function methodColor(method?: string): string {
  switch ((method ?? '').toUpperCase()) {
    case 'GET':
      return 'var(--green)';
    case 'POST':
      return 'var(--blue)';
    case 'PUT':
    case 'PATCH':
      return 'var(--amber)';
    case 'DELETE':
      return 'var(--red)';
    default:
      return 'var(--text-1)';
  }
}
const CASE_STATUS_LABEL_FALLBACK: Record<string, string> = {
  proposed: '待审批',
  approved: '已批准',
  rejected: '已拒绝',
  executed: '已执行',
};
