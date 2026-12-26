import { Workflow, Download, ShieldCheck, FileCheck2 } from 'lucide-react';
import { api } from '../../api/endpoints';
import type { BackgroundJob, GraphNode, TaskDetail, TaskGraph } from '../../api/types';
import { JOB_KIND_LABEL, JOB_STATUS_LABEL } from '../../lib/constants';
import { fmtCompactTime, fmtMs, shortId } from '../../lib/format';
import { Badge, Button, EmptyState, InlineNotice, Panel, ProgressBar, StatusPill } from '../ui';

interface RunOverviewTabProps {
  task: TaskDetail;
  graph?: TaskGraph;
  nodes: GraphNode[];
  doneNodes: number;
  activeNode?: GraphNode;
  progressValue: number;
  latestJob: BackgroundJob | null;
  jobs: BackgroundJob[];
  onTab: (tab: string) => void;
  onNavigate: (to: string) => void;
}

export function RunOverviewTab({
  task,
  graph,
  nodes,
  doneNodes,
  activeNode,
  progressValue,
  latestJob,
  jobs,
  onTab,
  onNavigate,
}: RunOverviewTabProps) {
  return (
      <div className="split-2">
        <div className="stack">
          <Panel title="工作流进度" subtitle={`已完成 ${doneNodes}/${nodes.length || 12} 个阶段`} actions={(
            <Button size="sm" variant="ghost" icon={<Workflow size={13} />} onClick={() => onTab('workflow')}>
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
            {(jobs.length ?? 0) === 0 ? (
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
                    {jobs.slice(0, 6).map((job) => (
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
              <Button size="sm" icon={<FileCheck2 size={13} />} onClick={() => onNavigate(`/cases?task=${task.id}`)}>
                需求与测试用例
              </Button>
              <Button size="sm" icon={<Workflow size={13} />} onClick={() => onTab('workflow')}>
                Agent 工作流
              </Button>
              <Button size="sm" icon={<ShieldCheck size={13} />} onClick={() => onTab('trace')}>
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
  );
}
