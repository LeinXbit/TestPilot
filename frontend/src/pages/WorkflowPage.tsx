import { useEffect, useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { Activity, ArrowRight, Bot, FileCheck2, RefreshCw, Wrench } from 'lucide-react';
import { api } from '../api/endpoints';
import { queryKeys } from '../api/queryKeys';
import { TASK_STATUS_LABEL, TASK_STATUS_TONE } from '../lib/constants';
import { shortId } from '../lib/format';
import { taskRefetchInterval, useDocumentTitle, useUrlParam } from '../lib/hooks';
import { TaskSelector } from '../components/TaskSelector';
import { WorkflowBoard } from '../components/WorkflowGraph';
import {
  Badge,
  Button,
  EmptyState,
  ErrorState,
  LoadingState,
  PageHeader,
  Panel,
  StatusPill,
} from '../components/ui';

export function WorkflowPage() {
  useDocumentTitle('Agent Workflow');
  const navigate = useNavigate();
  const [taskParam, setTaskParam] = useUrlParam('task', '');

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

  const taskQuery = useQuery({
    queryKey: queryKeys.tasks.detail(selectedTaskId),
    queryFn: ({ signal }) => api.tasks.get(selectedTaskId, signal),
    enabled: Boolean(selectedTaskId),
    refetchInterval: (query) => taskRefetchInterval(query.state.data?.status),
  });
  const graphQuery = useQuery({
    queryKey: queryKeys.tasks.graph(selectedTaskId),
    queryFn: ({ signal }) => api.tasks.graph(selectedTaskId, signal),
    enabled: Boolean(selectedTaskId),
    refetchInterval: () => (taskQuery.data?.status === 'running' ? 2500 : false),
  });
  const agentsQuery = useQuery({
    queryKey: queryKeys.system.agents,
    queryFn: ({ signal }) => api.system.agents(signal),
    staleTime: 120_000,
  });

  const task = taskQuery.data;
  const agents = agentsQuery.data?.agents ?? [];

  const catalogStats = useMemo(() => {
    const list = agents;
    return {
      agents: list.filter((item) => item.kind === 'agent').length,
      tools: list.filter((item) => item.kind !== 'agent').length,
    };
  }, [agents]);

  return (
    <div className="page">
      <PageHeader
        title="Agent Workflow"
        description="查看 TestPilot 多 Agent 工作流的实时执行图、节点契约、Supervisor 决策、Agentic RAG 轮次与每阶段成本。"
        actions={
          <>
            <Button variant="secondary" icon={<RefreshCw size={14} />} onClick={() => { graphQuery.refetch(); taskQuery.refetch(); }}>
              Refresh
            </Button>
            {task && (
              <Button variant="secondary" icon={<ArrowRight size={14} />} onClick={() => navigate(`/runs/${task.id}`)}>
                Open run detail
              </Button>
            )}
          </>
        }
      />

      <Panel>
        <div className="row-between">
          <div className="row" style={{ gap: 8, flex: 1 }}>
            <span className="small dim">Run</span>
            <TaskSelector tasks={tasks} value={selectedTaskId} onChange={setTaskParam} />
            {task && (
              <>
                <StatusPill tone={TASK_STATUS_TONE[task.status] ?? 'neutral'} pulse={task.status === 'running'}>
                  {TASK_STATUS_LABEL[task.status] ?? task.status}
                </StatusPill>
                <span className="small dim">
                  {task.target_name || task.target_key} · <span className="mono">{task.model_name || 'default'}</span>
                </span>
              </>
            )}
          </div>
          {task && task.status === 'waiting_review' && (
            <Button size="sm" variant="primary" icon={<FileCheck2 size={13} />} onClick={() => navigate(`/cases?task=${task.id}`)}>
              Review cases
            </Button>
          )}
        </div>
      </Panel>

      {tasksQuery.isLoading && <LoadingState label="正在加载工作流…" cards={3} />}
      {tasksQuery.isError && <ErrorState title="项目列表加载失败" error={tasksQuery.error} onRetry={() => tasksQuery.refetch()} />}
      {!tasksQuery.isLoading && tasks.length === 0 && (
        <Panel>
          <EmptyState icon={<Activity size={20} />} title="没有可展示的工作流" description="创建并运行一个测试项目后，这里会显示 12 阶段的 Agent 编排执行图。" action={<Button variant="primary" onClick={() => navigate('/runs')}>Go to Test Runs</Button>} />
        </Panel>
      )}

      {selectedTaskId && graphQuery.isLoading && <LoadingState label="正在加载 Agent 执行图…" cards={3} />}
      {graphQuery.isError && <ErrorState title="工作流图加载失败" error={graphQuery.error} onRetry={() => graphQuery.refetch()} />}
      {graphQuery.data && <WorkflowBoard graph={graphQuery.data} />}

      <Panel
        title="Agent & tool catalog"
        subtitle={`${catalogStats.agents} agents · ${catalogStats.tools} deterministic tools / gates · runtime roles are pluggable`}
        actions={
          <Button size="sm" variant="ghost" onClick={() => navigate('/runtimes')}>
            Runtime matrix <ArrowRight size={12} />
          </Button>
        }
      >
        {agentsQuery.isLoading && <LoadingState label="正在加载 Agent 目录…" cards={3} />}
        {agentsQuery.isError && <ErrorState title="Agent 目录加载失败" error={agentsQuery.error} onRetry={() => agentsQuery.refetch()} compact />}
        <div className="target-grid">
          {agents.map((agent) => (
            <div className="runtime-card" key={agent.id}>
              <div className="runtime-card-head">
                <div className="row" style={{ gap: 7 }}>
                  {agent.kind === 'agent' ? <Bot size={14} style={{ color: 'var(--cyan)' }} /> : <Wrench size={14} style={{ color: 'var(--violet)' }} />}
                  <span className="runtime-role">{agent.name}</span>
                </div>
                <Badge tone={agent.kind === 'agent' ? 'info' : 'violet'}>{agent.kind}</Badge>
              </div>
              <div className="small dim">
                {agent.role} · <span className="mono">{agent.id}</span>
              </div>
              <p className="target-desc">{agent.responsibility}</p>
              <div className="row" style={{ gap: 4 }}>
                <span className="small dim">in:</span>
                {agent.inputs.map((input) => (
                  <span className="tag" key={input}>
                    {input}
                  </span>
                ))}
              </div>
              <div className="row" style={{ gap: 4 }}>
                <span className="small dim">out:</span>
                {agent.outputs.map((output) => (
                  <span className="tag tone-info" key={output}>
                    {output}
                  </span>
                ))}
              </div>
            </div>
          ))}
        </div>
      </Panel>
      {task && (
        <div className="small dim">
          Selected project <span className="mono">{shortId(task.id)}</span>
        </div>
      )}
    </div>
  );
}