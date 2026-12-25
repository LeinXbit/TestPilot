import { useMemo } from 'react';
import { useQueries, useQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { ArrowRight, Bot, CheckCircle2, Copy, FileText, Plug, RefreshCw, ShieldCheck } from 'lucide-react';
import { api } from '../api/endpoints';
import { queryKeys } from '../api/queryKeys';
import { TASK_STATUS_LABEL, TASK_STATUS_TONE } from '../lib/constants';
import { fmtCompactTime, fmtNumber, shortId } from '../lib/format';
import { useDocumentTitle } from '../lib/hooks';
import {
  Badge,
  Button,
  CodeBlock,
  CopyButton,
  EmptyState,
  ErrorState,
  InlineNotice,
  LoadingState,
  PageHeader,
  Panel,
  StatusPill,
} from '../components/ui';

const MCP_CONFIG = `{
  "mcpServers": {
    "testpilot": {
      "command": "python",
      "args": ["-m", "backend.mcp_server"],
      "cwd": "<TestPilot repository root>"
    }
  }
}`;

const MCP_TOOLS: Array<{ name: string; purpose: string; writes: boolean }> = [
  { name: 'create_test_project', purpose: '登记需求文本与目标环境，创建共享测试项目', writes: true },
  { name: 'analyze_api_contract', purpose: '解析目标 OpenAPI / 适配器契约并返回接口目录', writes: false },
  { name: 'analyze_requirements', purpose: '异步启动需求分析，抽取可测需求与规则', writes: true },
  { name: 'generate_test_cases', purpose: '启动用例设计、校验、评审与 Supervisor 门禁', writes: true },
  { name: 'get_generated_cases', purpose: '读取生成的用例、评审结果与需求覆盖', writes: false },
  { name: 'approve_test_cases', purpose: '人工显式确认后批准用例（confirmed=true）', writes: true },
  { name: 'run_api_tests', purpose: '校验审批记录后调度真实 API 执行与缺陷分析', writes: true },
  { name: 'get_project_status', purpose: '查询异步任务状态、阶段与产物状态', writes: false },
  { name: 'get_test_report', purpose: '获取 Markdown / HTML 质量报告与缺陷摘要', writes: false },
];

export function McpIntegrationPage() {
  useDocumentTitle('MCP Integration');
  const navigate = useNavigate();

  const runtimesQuery = useQuery({
    queryKey: queryKeys.system.runtimes,
    queryFn: ({ signal }) => api.system.runtimes(signal),
    staleTime: 60_000,
  });
  const tasksQuery = useQuery({
    queryKey: queryKeys.tasks.list({ limit: 12, with_stats: true }),
    queryFn: ({ signal }) => api.tasks.list({ limit: 12, with_stats: true }, signal),
    refetchInterval: 10_000,
  });

  const recentTasks = useMemo(() => tasksQuery.data?.items ?? [], [tasksQuery.data]);
  const eventQueries = useQueries({
    queries: recentTasks.map((task) => ({
      queryKey: queryKeys.tasks.events(task.id),
      queryFn: ({ signal }: { signal: AbortSignal }) => api.tasks.events(task.id, 0, signal),
      staleTime: 30_000,
    })),
  });

  const sharedProjects = useMemo(() => {
    return recentTasks
      .map((task, index) => {
        const events = eventQueries[index]?.data?.events ?? [];
        const created = events.find((event) => event.event_type === 'task_created');
        const source = String(created?.payload?.source ?? '').toLowerCase();
        const approval = events.find((event) => event.event_type === 'approval_recorded');
        return { task, source: source || 'web', approval };
      })
      .filter((item) => item.source === 'mcp');
  }, [recentTasks, eventQueries]);

  const loadingSources = eventQueries.some((query) => query.isLoading);

  return (
    <div className="page">
      <PageHeader
        title="MCP Integration"
        description="TestPilot 同时作为独立 Testing Platform 与 MCP stdio 插件运行。外部用户 Agent 可通过 9 个业务工具驱动同一套项目、审批、执行与报告能力，无需学习控制台操作。"
        actions={
          <>
            <Button variant="secondary" icon={<RefreshCw size={14} />} onClick={() => { tasksQuery.refetch(); runtimesQuery.refetch(); }}>
              Refresh
            </Button>
            <Button variant="primary" icon={<Bot size={14} />} onClick={() => navigate('/runs')}>
              Open workspaces
            </Button>
          </>
        }
      />

      <div className="split-2">
        <Panel
          title="Connect from your own agent"
          subtitle="MCP Server 通过 stdio 暴露工具；添加到任意 MCP-compatible 用户 Agent 即可"
          actions={<CopyButton text={MCP_CONFIG} label="Copy config" />}
        >
          <div className="stack" style={{ gap: 10 }}>
            <CodeBlock maxHeight={230}>{MCP_CONFIG}</CodeBlock>
            <div className="kv-list">
              <div className="kv-row">
                <dt>Transport</dt>
                <dd className="mono small">stdio (FastMCP)</dd>
              </div>
              <div className="kv-row">
                <dt>Server name</dt>
                <dd className="mono small">testpilot</dd>
              </div>
              <div className="kv-row">
                <dt>Agent contract</dt>
                <dd className="mono small">{runtimesQuery.data?.contract ?? 'testpilot.agent.v1'}</dd>
              </div>
              <div className="kv-row">
                <dt>Shared storage</dt>
                <dd className="small">本地 SQLite 工作区 + runs/&lt;task_id&gt; 产物（Web 与 MCP 共用）</dd>
              </div>
            </div>
            <InlineNotice tone="info">
              配置中的 <span className="code-inline">cwd</span> 指向 TestPilot 仓库根目录，<span className="code-inline">python</span> 需为安装项目依赖的解释器。MCP 服务不需要额外 HTTP 端口。
            </InlineNotice>
          </div>
        </Panel>

        <Panel title="Interaction model" subtitle="外部 Agent 引导用户完成自然语言测试，无状态、可崩溃恢复、共享同一工作区">
          <div className="step-list">
            {[
              { title: 'User agent calls create_test_project', text: '登记需求文本与目标环境，返回 project_id；事件源标记为 mcp。' },
              { title: 'Analyze contract & requirements', text: '先分析 OpenAPI 契约与需求文档，明确可测接口与业务规则。' },
              { title: 'Generate test cases', text: '启动多 Agent 工作流，生成用例并返回 proposed 用例集合。' },
              { title: 'Explicit human approval', text: '向用户展示用例摘要，收到明确授权后调用 approve_test_cases(confirmed=true)。' },
              { title: 'Run, poll & report', text: 'run_api_tests 调度真实执行；轮询 get_project_status 后获取 get_test_report。' },
            ].map((step, index) => (
              <div className="step-item" key={step.title}>
                <div className="step-num">{index + 1}</div>
                <div className="step-copy">
                  <strong>{step.title}</strong>
                  <span>{step.text}</span>
                </div>
              </div>
            ))}
          </div>
        </Panel>
      </div>

      <div className="split-2">
        <Panel title={`MCP tools (${MCP_TOOLS.length})`} subtitle="业务能力与 Web 控制台完全共享，全部经 Core Service 门面进入" flush>
          <div className="table-wrap">
            <table className="data-table compact">
              <thead>
                <tr>
                  <th>Tool</th>
                  <th>Purpose</th>
                  <th>Operation</th>
                </tr>
              </thead>
              <tbody>
                {MCP_TOOLS.map((tool) => (
                  <tr key={tool.name}>
                    <td>
                      <span className="mono" style={{ color: 'var(--cyan)', fontSize: 11 }}>
                        {tool.name}
                      </span>
                    </td>
                    <td className="small">{tool.purpose}</td>
                    <td>
                      <Badge tone={tool.writes ? 'warning' : 'neutral'}>{tool.writes ? 'state change' : 'read'}</Badge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>

        <div className="stack">
          <Panel title="Security boundary" subtitle="插件表面不暴露本地文件系统与运行时配置">
            <div className="stack" style={{ gap: 8 }}>
              {[
                'approve_test_cases 必须显式 confirmed=true；审批记录写入 approval.json 并与 LangGraph checkpoint 双重校验。',
                'run_api_tests 拒绝未审批或审批状态不一致的用例集。',
                '外部客户端不能指定本地文件路径、命令行、环境变量或 Runtime 配置。',
                '没有 auto_approve 参数；base_url 必须命中 ALLOWED_TARGET_HOSTS 或已授权 Configured Target 主机。',
                '推理型 Agent 运行时只允许本地 AGENT_RUNTIMES_JSON 配置；validator / executor / approval 永不被替代。',
              ].map((line) => (
                <div className="row" key={line} style={{ alignItems: 'flex-start', flexWrap: 'nowrap', gap: 8 }}>
                  <ShieldCheck size={14} style={{ color: 'var(--green)', flex: '0 0 auto', marginTop: 2 }} />
                  <span className="small muted" style={{ lineHeight: 1.55 }}>
                    {line}
                  </span>
                </div>
              ))}
            </div>
          </Panel>

          <Panel title="Plugin capability flags" subtitle="当前后端对 MCP 与 Runtime 的只读契约">
            <dl className="kv-list">
              <div className="kv-row">
                <dt>Runtime contract</dt>
                <dd>
                  <Badge tone="info" mono>{runtimesQuery.data?.contract ?? 'testpilot.agent.v1'}</Badge>
                </dd>
              </div>
              <div className="kv-row">
                <dt>Runtime override env</dt>
                <dd className="mono small">{runtimesQuery.data?.override_env ?? 'AGENT_RUNTIMES_JSON'}</dd>
              </div>
              <div className="kv-row">
                <dt>Deterministic core</dt>
                <dd className="row" style={{ gap: 4 }}>
                  {(runtimesQuery.data?.deterministic_components ?? []).map((item) => (
                    <span className="tag" key={item}>
                      {item}
                    </span>
                  ))}
                </dd>
              </div>
            </dl>
          </Panel>
        </div>
      </div>

      <Panel
        title="Shared project workspace"
        subtitle="最近项目中由 MCP 外部用户 Agent 创建的任务（Web 控制台可直接打开、审批状态与报告同源）"
        flush
        actions={
          <Badge tone={sharedProjects.length > 0 ? 'success' : 'neutral'} mono>
            {sharedProjects.length} MCP project{sharedProjects.length === 1 ? '' : 's'}
          </Badge>
        }
      >
        {tasksQuery.isLoading && <div style={{ padding: 12 }}><LoadingState label="正在加载共享工作区…" cards={2} /></div>}
        {tasksQuery.isError && <div style={{ padding: 12 }}><ErrorState title="工作区加载失败" error={tasksQuery.error} onRetry={() => tasksQuery.refetch()} compact /></div>}
        {!tasksQuery.isLoading && !tasksQuery.isError && sharedProjects.length === 0 && (
          <EmptyState
            icon={<Plug size={20} />}
            title={loadingSources ? '正在识别项目来源…' : '最近项目中没有 MCP 来源的任务'}
            description="使用上面的配置将 TestPilot 添加到你的 Agent，并通过 MCP tool 创建测试项目；该项目会出现在 Web 控制台的 Test Runs、Requirements & Cases 与 Defects & Reports 中。"
          />
        )}
        {sharedProjects.length > 0 && (
          <div className="table-wrap">
            <table className="data-table compact">
              <thead>
                <tr>
                  <th>Project</th>
                  <th>Origin</th>
                  <th>Target</th>
                  <th>Status</th>
                  <th className="num">Cases</th>
                  <th className="num">Defects</th>
                  <th>Approval</th>
                  <th>Created</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {sharedProjects.map(({ task, approval }) => (
                  <tr key={task.id} className="clickable" onClick={() => navigate(`/runs/${task.id}`)}>
                    <td>
                      <div className="cell-main" style={{ maxWidth: 280, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                        {task.title}
                      </div>
                      <div className="cell-id">{shortId(task.id, 12)}</div>
                    </td>
                    <td>
                      <Badge tone="violet" mono>
                        MCP
                      </Badge>
                    </td>
                    <td className="small">{task.target_name || task.target_key}</td>
                    <td>
                      <StatusPill tone={TASK_STATUS_TONE[task.status] ?? 'neutral'}>{TASK_STATUS_LABEL[task.status] ?? task.status}</StatusPill>
                    </td>
                    <td className="num">{fmtNumber(Number(task.stats?.cases_total ?? 0))}</td>
                    <td className="num" style={{ color: Number(task.stats?.defects ?? 0) > 0 ? 'var(--red)' : undefined }}>
                      {fmtNumber(Number(task.stats?.defects ?? 0))}
                    </td>
                    <td>
                      {approval ? (
                        <Badge tone="success">
                          <CheckCircle2 size={11} /> {String((approval.payload as Record<string, unknown>)?.approved_count ?? 'recorded')} approved
                        </Badge>
                      ) : (
                        <span className="dim small">not yet approved</span>
                      )}
                    </td>
                    <td className="small dim">{fmtCompactTime(task.created_at)}</td>
                    <td className="actions" onClick={(event) => event.stopPropagation()}>
                      <div className="row" style={{ gap: 4, justifyContent: 'flex-end' }}>
                        <Button size="sm" variant="ghost" icon={<FileText size={12} />} onClick={() => navigate(`/defects?task=${task.id}&tab=report`)}>
                          Report
                        </Button>
                        <Button size="sm" variant="secondary" onClick={() => navigate(`/runs/${task.id}`)}>
                          Open <ArrowRight size={11} />
                        </Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>

      {sharedProjects.length > 0 && (
        <div className="small dim">
          <Copy size={12} style={{ verticalAlign: -2, marginRight: 4 }} />
          MCP-created projects and Web-created projects use the same approval.json, task events, runs/&lt;task_id&gt; artefacts and report generator.
        </div>
      )}
    </div>
  );
}