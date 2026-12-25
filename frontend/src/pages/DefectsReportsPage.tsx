import { useEffect, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { AlertTriangle, ArrowRight, Code2, Download, Eye, FileText, RefreshCw } from 'lucide-react';
import { api } from '../api/endpoints';
import { describeError } from '../api/client';
import { queryKeys } from '../api/queryKeys';
import { DEFECT_CATEGORY_LABEL, TASK_STATUS_LABEL, TASK_STATUS_TONE } from '../lib/constants';
import { fmtCompactTime, fmtNumber, pct, shortId } from '../lib/format';
import { useDocumentTitle, useUrlParam } from '../lib/hooks';
import { DefectCard } from '../components/DefectCard';
import { TaskSelector } from '../components/TaskSelector';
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
  Tabs,
} from '../components/ui';

export function DefectsReportsPage() {
  useDocumentTitle('Defects & Reports');
  const navigate = useNavigate();
  const [taskParam, setTaskParam] = useUrlParam('task', '');
  const [tab, setTab] = useUrlParam('tab', 'defects');
  const [severityFilter, setSeverityFilter] = useState('all');
  const [categoryFilter, setCategoryFilter] = useState('all');
  const [reportMode, setReportMode] = useState<'rendered' | 'markdown'>('rendered');

  const tasksQuery = useQuery({
    queryKey: queryKeys.tasks.list({ limit: 100, with_stats: true }),
    queryFn: ({ signal }) => api.tasks.list({ limit: 100, with_stats: true }, signal),
  });
  const tasks = tasksQuery.data?.items ?? [];

  const preferredTask = useMemo(() => {
    const withDefects = tasks.find((task) => Number(task.stats?.defects ?? 0) > 0);
    return withDefects?.id ?? tasks.find((task) => task.status === 'completed')?.id ?? tasks[0]?.id ?? '';
  }, [tasks]);

  useEffect(() => {
    if (!taskParam && preferredTask) setTaskParam(preferredTask);
  }, [taskParam, preferredTask, setTaskParam]);

  const selectedTaskId = taskParam || preferredTask;
  const taskQuery = useQuery({
    queryKey: queryKeys.tasks.detail(selectedTaskId),
    queryFn: ({ signal }) => api.tasks.get(selectedTaskId, signal),
    enabled: Boolean(selectedTaskId),
  });
  const resultsQuery = useQuery({
    queryKey: queryKeys.tasks.results(selectedTaskId),
    queryFn: ({ signal }) => api.tasks.results(selectedTaskId, signal),
    enabled: Boolean(selectedTaskId),
  });
  const reportQuery = useQuery({
    queryKey: queryKeys.tasks.report(selectedTaskId),
    queryFn: ({ signal }) => api.tasks.reportJson(selectedTaskId, signal),
    enabled: Boolean(selectedTaskId) && taskQuery.data?.status === 'completed',
    retry: false,
  });

  const task = taskQuery.data;
  const results = resultsQuery.data;
  const defects = results?.defects ?? [];
  const executions = results?.executions ?? [];

  const defectCategories = useMemo(() => Array.from(new Set(defects.map((defect) => defect.category))), [defects]);
  const filteredDefects = useMemo(
    () =>
      defects.filter((defect) => {
        if (severityFilter !== 'all' && defect.severity !== severityFilter) return false;
        if (categoryFilter !== 'all' && defect.category !== categoryFilter) return false;
        return true;
      }),
    [defects, severityFilter, categoryFilter],
  );

  const severityCounts = useMemo(() => {
    const map: Record<string, number> = { critical: 0, high: 0, medium: 0, low: 0 };
    for (const defect of defects) map[defect.severity] = (map[defect.severity] ?? 0) + 1;
    return map;
  }, [defects]);

  const executionPassed = executions.filter((item) => item.status === 'passed').length;
  const executionFailed = executions.filter((item) => item.status === 'failed').length;

  return (
    <div className="page">
      <PageHeader
        title="Defects & Reports"
        description="按项目聚合执行缺陷、证据链与质量报告。缺陷分类区分目标缺陷、产品缺陷、用例问题与环境问题，报告由确定性模板生成。"
        actions={
          <>
            <Button variant="secondary" icon={<RefreshCw size={14} />} onClick={() => { resultsQuery.refetch(); reportQuery.refetch(); }}>
              Refresh
            </Button>
            {task && (
              <Button variant="secondary" icon={<Eye size={14} />} onClick={() => navigate(`/runs/${task.id}`)}>
                Open run
              </Button>
            )}
          </>
        }
      />

      <Panel>
        <div className="row-between">
          <div className="row" style={{ gap: 8, flex: 1 }}>
            <span className="small dim">Project</span>
            <TaskSelector tasks={tasks} value={selectedTaskId} onChange={(value) => { setTaskParam(value); setSeverityFilter('all'); setCategoryFilter('all'); }} />
            {task && (
              <StatusPill tone={TASK_STATUS_TONE[task.status] ?? 'neutral'}>{TASK_STATUS_LABEL[task.status] ?? task.status}</StatusPill>
            )}
          </div>
          {task && (
            <div className="row" style={{ gap: 8 }}>
              <span className="small dim">{task.target_name || task.target_key}</span>
              <span className="cell-id">{shortId(task.id)}</span>
              {task.status === 'completed' && (
                <>
                  <a className="btn btn-sm btn-secondary" href={api.tasks.reportUrl(task.id, 'md')} target="_blank" rel="noreferrer">
                    <Download size={13} />
                    <span>Markdown</span>
                  </a>
                  <a className="btn btn-sm btn-secondary" href={api.tasks.reportUrl(task.id, 'html')} target="_blank" rel="noreferrer">
                    <Download size={13} />
                    <span>HTML</span>
                  </a>
                </>
              )}
            </div>
          )}
        </div>
      </Panel>

      {tasksQuery.isLoading && <LoadingState label="正在加载项目…" cards={2} />}
      {tasksQuery.isError && <ErrorState title="项目列表加载失败" error={tasksQuery.error} onRetry={() => tasksQuery.refetch()} />}
      {!tasksQuery.isLoading && tasks.length === 0 && (
        <Panel>
          <EmptyState icon={<FileText size={20} />} title="没有可查看的项目" description="完成一次测试执行后，缺陷与报告会出现在这里。" action={<Button variant="primary" onClick={() => navigate('/runs')}>Go to Test Runs</Button>} />
        </Panel>
      )}

      {task && (
        <>
          <div className="stat-grid">
            <StatTile label="Executions" value={executions.length} hint={`${executionPassed} passed · ${executionFailed} failed`} tone="info" icon={<AlertTriangle size={15} />} />
            <StatTile label="Pass rate" value={executions.length ? pct(executionPassed / executions.length, 1) : '—'} hint="基于执行记录" tone={executionFailed > 0 ? 'warning' : 'success'} />
            <StatTile label="Reported defects" value={defects.length} hint={`${defectCategories.length} categories`} tone={defects.length > 0 ? 'danger' : 'neutral'} />
            <StatTile label="Critical / high" value={`${severityCounts.critical ?? 0} / ${severityCounts.high ?? 0}`} hint="需优先处理的严重级别" tone={(severityCounts.critical ?? 0) > 0 ? 'danger' : (severityCounts.high ?? 0) > 0 ? 'warning' : 'neutral'} />
            <StatTile label="Requirement coverage" value={task.stats?.requirement_coverage !== undefined ? pct(Number(task.stats.requirement_coverage), 0) : '—'} hint={`${Number(task.stats?.requirements_covered ?? 0)}/${Number(task.stats?.requirements_total ?? 0)}`} tone="success" />
            <StatTile label="Tokens" value={fmtNumber(task.token_in + task.token_out)} hint={`${fmtCompactTime(task.finished_at ?? task.updated_at)}`} tone="violet" />
          </div>

          <Tabs
            value={tab}
            onChange={setTab}
            tabs={[
              { value: 'defects', label: 'Defects', count: defects.length },
              { value: 'report', label: 'Quality Report' },
              { value: 'executions', label: 'Executions', count: executions.length },
            ]}
          />

          {tab === 'defects' && (
            <>
              {resultsQuery.isLoading && <LoadingState label="正在加载缺陷分析结果…" cards={2} />}
              {resultsQuery.isError && <ErrorState title="执行结果加载失败" error={resultsQuery.error} onRetry={() => resultsQuery.refetch()} />}
              {(task.status === 'waiting_review' || task.status === 'created' || task.status === 'running') && (
                <InlineNotice tone="info" title="Defect analysis not ready">
                  {task.status === 'waiting_review'
                    ? '用例正在等待人工审批，审批并执行完成后才会生成缺陷分析。'
                    : task.status === 'running'
                      ? '工作流正在运行，缺陷分析完成后页面会自动更新。'
                      : '任务尚未启动，暂无缺陷分析结果。'}
                </InlineNotice>
              )}
              {!resultsQuery.isLoading && !resultsQuery.isError && defects.length === 0 && task.status === 'completed' && (
                <Panel>
                  <EmptyState icon={<FileText size={20} />} title="没有发现缺陷" description="本次执行中所有已审批用例均通过断言，或未产生被分类为缺陷的记录。" />
                </Panel>
              )}
              {defects.length > 0 && (
                <>
                  <Panel>
                    <div className="toolbar">
                      <span className="small dim">Severity</span>
                      {(['all', 'critical', 'high', 'medium', 'low'] as const).map((severity) => (
                        <button key={severity} type="button" className={`filter-chip${severityFilter === severity ? ' active' : ''}`} onClick={() => setSeverityFilter(severity)}>
                          {severity === 'all' ? 'All' : severity}
                          <span className="count">{severity === 'all' ? defects.length : severityCounts[severity] ?? 0}</span>
                        </button>
                      ))}
                      <span className="spacer" style={{ flex: 1 }} />
                      <span className="small dim">Category</span>
                      <button type="button" className={`filter-chip${categoryFilter === 'all' ? ' active' : ''}`} onClick={() => setCategoryFilter('all')}>
                        All
                      </button>
                      {defectCategories.map((category) => (
                        <button key={category} type="button" className={`filter-chip${categoryFilter === category ? ' active' : ''}`} onClick={() => setCategoryFilter(category)}>
                          {DEFECT_CATEGORY_LABEL[category] ?? category}
                        </button>
                      ))}
                    </div>
                  </Panel>
                  <div className="stack">
                    {filteredDefects.map((defect) => (
                      <DefectCard key={defect.id} defect={defect} />
                    ))}
                  </div>
                  {filteredDefects.length === 0 && (
                    <Panel>
                      <EmptyState title="没有匹配的缺陷" description="调整严重级别或分类筛选。" />
                    </Panel>
                  )}
                </>
              )}
            </>
          )}

          {tab === 'report' && (
            <>
              {task.status !== 'completed' && (
                <Panel>
                  <EmptyState
                    icon={<FileText size={20} />}
                    title="报告尚未生成"
                    description={`当前运行状态为 ${task.status}。只有完成执行的测试项目才会产出质量报告；等待审批时请先在 Requirements & Test Cases 中审批用例。`}
                    action={
                      task.status === 'waiting_review' ? (
                        <Button variant="primary" onClick={() => navigate(`/cases?task=${task.id}`)}>
                          Review cases <ArrowRight size={13} />
                        </Button>
                      ) : undefined
                    }
                  />
                </Panel>
              )}
              {task.status === 'completed' && reportQuery.isLoading && <LoadingState label="正在加载质量报告…" cards={2} />}
              {task.status === 'completed' && reportQuery.isError && (
                <Panel>
                  <EmptyState
                    icon={<FileText size={20} />}
                    title="报告不可用"
                    description={describeError(reportQuery.error)}
                    action={<Button size="sm" onClick={() => reportQuery.refetch()}>Retry</Button>}
                  />
                </Panel>
              )}
              {task.status === 'completed' && reportQuery.data && (
                <Panel
                  title="Quality Report"
                  subtitle="由 Report Agent 使用确定性模板生成，数字与任务产物保持一致"
                  actions={
                    <>
                      <Button size="sm" variant={reportMode === 'rendered' ? 'secondary' : 'ghost'} onClick={() => setReportMode('rendered')}>
                        <Eye size={13} /> Rendered HTML
                      </Button>
                      <Button size="sm" variant={reportMode === 'markdown' ? 'secondary' : 'ghost'} onClick={() => setReportMode('markdown')}>
                        <Code2 size={13} /> Markdown
                      </Button>
                    </>
                  }
                >
                  {reportMode === 'rendered' ? (
                    <iframe className="report-frame" title="TestPilot quality report" sandbox="" srcDoc={reportQuery.data.html} />
                  ) : (
                    <pre className="req-doc" style={{ maxHeight: 680 }}>
                      {reportQuery.data.markdown}
                    </pre>
                  )}
                </Panel>
              )}
            </>
          )}

          {tab === 'executions' && (
            <Panel flush title={`Executions (${executions.length})`} subtitle={`${executionPassed} passed · ${executionFailed} failed`}>
              {resultsQuery.isLoading && <div style={{ padding: 12 }}><LoadingState label="正在加载执行记录…" cards={2} /></div>}
              {resultsQuery.isError && <div style={{ padding: 12 }}><ErrorState title="执行记录加载失败" error={resultsQuery.error} onRetry={() => resultsQuery.refetch()} compact /></div>}
              {!resultsQuery.isLoading && executions.length === 0 && (
                <EmptyState title="没有执行记录" description="该项目尚未审批并执行用例。" action={task.status === 'waiting_review' ? <Button size="sm" variant="primary" onClick={() => navigate(`/cases?task=${task.id}`)}>Review cases</Button> : undefined} />
              )}
              {executions.length > 0 && (
                <div className="table-wrap">
                  <table className="data-table compact">
                    <thead>
                      <tr>
                        <th>Case</th>
                        <th>Status</th>
                        <th className="num">HTTP</th>
                        <th className="num">Duration</th>
                        <th>Assertion / response</th>
                        <th />
                      </tr>
                    </thead>
                    <tbody>
                      {executions.map((execution) => (
                        <tr key={execution.id}>
                          <td className="mono" style={{ color: 'var(--cyan)', fontSize: 10.5 }}>{execution.case_key}</td>
                          <td>
                            <Badge tone={execution.status === 'passed' ? 'success' : execution.status === 'failed' ? 'danger' : 'warning'}>{execution.status}</Badge>
                          </td>
                          <td className="num">{execution.http_status ?? '—'}</td>
                          <td className="num">{execution.duration_ms !== null && execution.duration_ms !== undefined ? `${Math.round(execution.duration_ms)} ms` : '—'}</td>
                          <td>
                            <div className="small" style={{ color: 'var(--text-2)', maxWidth: 520, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                              {execution.assertion_message || execution.response_excerpt || '—'}
                            </div>
                          </td>
                          <td className="actions">
                            <Button size="sm" variant="ghost" onClick={() => navigate(`/runs/${task.id}?tab=results`)}>
                              Run detail
                            </Button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Panel>
          )}
        </>
      )}
    </div>
  );
}