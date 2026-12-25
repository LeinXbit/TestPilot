import { useMemo, useState } from 'react';
import { useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { ArrowRight, Bot, CheckCircle2, Copy, FileText, Plug, RefreshCw, ShieldCheck, Wrench } from 'lucide-react';
import { api } from '../api/endpoints';
import { describeError } from '../api/client';
import { queryKeys } from '../api/queryKeys';
import { TASK_STATUS_LABEL, TASK_STATUS_TONE } from '../lib/constants';
import { fmtCompactTime, fmtNumber, safeJson, shortId } from '../lib/format';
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
  Tabs,
} from '../components/ui';

const MCP_TOOL_PURPOSES: Record<string, { purpose: string; writes: boolean }> = {
  create_test_project: { purpose: '登记需求文本与目标环境，创建共享测试项目', writes: true },
  analyze_api_contract: { purpose: '解析目标 OpenAPI / 适配器契约并返回接口目录', writes: false },
  analyze_requirements: { purpose: '异步启动需求分析，抽取可测需求与规则', writes: true },
  generate_test_cases: { purpose: '启动用例设计、校验、评审与 Supervisor 门禁', writes: true },
  get_generated_cases: { purpose: '读取生成的用例、评审结果与需求覆盖', writes: false },
  approve_test_cases: { purpose: '人工显式确认后批准用例（confirmed=true）', writes: true },
  run_api_tests: { purpose: '校验审批记录后调度真实 API 执行与缺陷分析', writes: true },
  get_project_status: { purpose: '查询异步任务状态、阶段与产物状态', writes: false },
  get_test_report: { purpose: '获取 Markdown / HTML 质量报告与缺陷摘要', writes: false },
};

export function McpIntegrationPage() {
  useDocumentTitle('MCP 集成');
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [clientTab, setClientTab] = useState<'claude_desktop' | 'codex_generic'>('claude_desktop');

  const mcpQuery = useQuery({
    queryKey: queryKeys.system.mcp,
    queryFn: () => api.system.testMcp(),
    staleTime: 30_000,
    retry: false,
  });
  const configQuery = useQuery({
    queryKey: [...queryKeys.system.mcp, 'config'],
    queryFn: ({ signal }) => api.system.mcpConfig(signal),
    staleTime: 120_000,
  });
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
    return recentTasks.map((task, index) => {
      const events = eventQueries[index]?.data?.events ?? [];
      const created = events.find((event) => event.event_type === 'task_created');
      const source = String(created?.payload?.source ?? '').toLowerCase() || 'web';
      const approval = events.find((event) => event.event_type === 'approval_recorded');
      return { task, source, approval };
    });
  }, [recentTasks, eventQueries]);
  const mcpProjects = sharedProjects.filter((item) => item.source === 'mcp');
  const loadingSources = eventQueries.some((query) => query.isLoading);
  const diagnostics = mcpQuery.data;

  const clientConfigText = useMemo(() => {
    const clients = configQuery.data?.client_config?.clients;
    if (clients && clients[clientTab]) return safeJson(clients[clientTab], 2);
    return JSON.stringify(configQuery.data?.client_config?.mcpServers ?? {}, null, 2);
  }, [clientTab, configQuery.data]);

  const tools = useMemo(() => {
    if (diagnostics?.tools?.length) {
      return diagnostics.tools.map((tool) => ({
        name: tool.name,
        purpose: MCP_TOOL_PURPOSES[tool.name]?.purpose ?? tool.description,
        writes: MCP_TOOL_PURPOSES[tool.name]?.writes ?? false,
        fields: tool.input_fields,
      }));
    }
    return Object.entries(MCP_TOOL_PURPOSES).map(([name, meta]) => ({ name, ...meta, fields: [] as string[] }));
  }, [diagnostics]);

  return (
    <div className="page">
      <PageHeader
        title="MCP 集成"
        description="TestPilot 既可以独立运行，也可以作为 MCP stdio 插件接入你自己的用户 Agent。外部 Agent 通过 9 个业务工具驱动同一套项目、审批、执行与报告能力，Web 与 MCP 共享任务空间。"
        actions={
          <>
            <Button
              variant="secondary"
              icon={<RefreshCw size={14} />}
              loading={mcpQuery.isFetching}
              onClick={() => {
                queryClient.invalidateQueries({ queryKey: queryKeys.system.mcp });
                tasksQuery.refetch();
                runtimesQuery.refetch();
              }}
            >
              刷新
            </Button>
            <Button variant="primary" icon={<Bot size={14} />} onClick={() => navigate('/runs')}>
              打开任务空间
            </Button>
          </>
        }
      />

      <div className="split-2">
        <Panel
          title="在用户 Agent 中接入"
          subtitle="复制下方 stdio 配置到 MCP-compatible 客户端；路径由当前运行环境自动生成"
          actions={<CopyButton text={clientConfigText} label="复制配置" />}
        >
          <div className="stack" style={{ gap: 10 }}>
            <Tabs
              value={clientTab}
              onChange={(value) => setClientTab(value as typeof clientTab)}
              tabs={[
                { value: 'claude_desktop', label: 'Claude Desktop / 通用 mcpServers' },
                { value: 'codex_generic', label: 'Codex / mcp_servers' },
              ]}
            />
            {configQuery.isLoading && <LoadingState label="正在生成配置片段…" cards={1} />}
            {configQuery.isError && <InlineNotice tone="danger" title="配置生成失败">{describeError(configQuery.error)}</InlineNotice>}
            {!configQuery.isLoading && !configQuery.isError && <CodeBlock maxHeight={230}>{clientConfigText}</CodeBlock>}
            <div className="kv-list">
              <div className="kv-row">
                <dt>传输方式</dt>
                <dd className="mono small">stdio（FastMCP）</dd>
              </div>
              <div className="kv-row">
                <dt>服务名称</dt>
                <dd className="mono small">testpilot</dd>
              </div>
              <div className="kv-row">
                <dt>Agent 协议</dt>
                <dd className="mono small">{runtimesQuery.data?.contract ?? 'testpilot.agent.v1'}</dd>
              </div>
              <div className="kv-row">
                <dt>共享存储</dt>
                <dd className="small">本地 SQLite 工作区 + runs/&lt;task_id&gt; 产物（Web 与 MCP 共用）</dd>
              </div>
            </div>
            <InlineNotice tone="info">
              配置中的 <span className="code-inline">cwd</span> 指向当前 TestPilot 安装目录，<span className="code-inline">command</span> 是已安装项目依赖的 Python 解释器。MCP 服务不需要额外 HTTP 端口。
            </InlineNotice>
          </div>
        </Panel>

        <Panel
          title="连接诊断"
          subtitle="实时构建 MCP Server、枚举工具 Schema 并校验安全边界（不会修改任务数据）"
          actions={
            <Button
              size="sm"
              variant="secondary"
              icon={<Wrench size={13} />}
              loading={mcpQuery.isFetching}
              onClick={() => mcpQuery.refetch()}
            >
              重新检测
            </Button>
          }
        >
          {mcpQuery.isLoading && <LoadingState label="正在检测 MCP Server…" cards={1} />}
          {mcpQuery.isError && <InlineNotice tone="danger" title="诊断失败">{describeError(mcpQuery.error)}</InlineNotice>}
          {diagnostics && (
            <div className="stack" style={{ gap: 10 }}>
              <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
                <Badge tone={diagnostics.ok ? 'success' : 'danger'}>
                  {diagnostics.ok ? <CheckCircle2 size={11} /> : null} {diagnostics.ok ? 'MCP Server 可用' : 'MCP Server 异常'}
                </Badge>
                <Badge tone="info" mono>{diagnostics.tool_count} 个工具</Badge>
                <Badge tone="neutral" mono>{diagnostics.transport}</Badge>
              </div>
              {diagnostics.error && <InlineNotice tone="danger" title="诊断错误">{diagnostics.error}</InlineNotice>}
              <dl className="kv-list">
                <div className="kv-row">
                  <dt>人工审批门</dt>
                  <dd><Badge tone={diagnostics.safety.approval_required ? 'success' : 'danger'}>{diagnostics.safety.approval_required ? '不可绕过' : '异常'}</Badge></dd>
                </div>
                <div className="kv-row">
                  <dt>自动审批参数</dt>
                  <dd><Badge tone={!diagnostics.safety.auto_approve_supported ? 'success' : 'danger'}>{!diagnostics.safety.auto_approve_supported ? '外部不可用' : '异常'}</Badge></dd>
                </div>
                <div className="kv-row">
                  <dt>外部 Runtime 配置</dt>
                  <dd><Badge tone={!diagnostics.safety.external_runtime_config_allowed ? 'success' : 'danger'}>{!diagnostics.safety.external_runtime_config_allowed ? '禁止' : '异常'}</Badge></dd>
                </div>
                <div className="kv-row">
                  <dt>外部本地路径/命令</dt>
                  <dd><Badge tone={!diagnostics.safety.external_file_paths_allowed ? 'success' : 'danger'}>{!diagnostics.safety.external_file_paths_allowed ? '禁止' : '异常'}</Badge></dd>
                </div>
              </dl>
              <div className="small dim">检测时间：{fmtCompactTime(diagnostics.checked_at)}；同一 Core Service 同时服务 Web 与 MCP。</div>
            </div>
          )}
        </Panel>
      </div>

      <Panel title="外部 Agent 的交互流程" subtitle="用户只需用自然语言向自己的 Agent 描述测试需求，无需学习 TestPilot 控制台">
        <div className="step-list">
          {[
            { title: '创建测试项目', text: '用户 Agent 调用 create_test_project，显式传入测试目标和需求文本，返回 project_id；来源标记为 mcp。' },
            { title: '分析契约与需求', text: '调用 analyze_api_contract / analyze_requirements，明确可测接口、业务规则与证据。' },
            { title: '生成测试用例', text: '调用 generate_test_cases 启动多 Agent 工作流，生成 proposed 用例并经过确定性质检门禁。' },
            { title: '人工显式审批', text: '向用户展示用例摘要，得到明确同意后调用 approve_test_cases(confirmed=true)。' },
            { title: '执行、轮询与报告', text: 'run_api_tests 调度真实执行；轮询 get_project_status，最后用 get_test_report 获取报告。' },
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

      <div className="split-2">
        <Panel title={`MCP 业务工具（${tools.length}）`} subtitle="工具清单来自实时协议诊断，能力全部通过 Core Service 门面与 Web 共享" flush>
          <div className="table-wrap">
            <table className="data-table compact">
              <thead>
                <tr>
                  <th>工具</th>
                  <th>用途</th>
                  <th>操作类型</th>
                </tr>
              </thead>
              <tbody>
                {tools.map((tool) => (
                  <tr key={tool.name}>
                    <td>
                      <span className="mono" style={{ color: 'var(--cyan)', fontSize: 11 }}>{tool.name}</span>
                    </td>
                    <td className="small">{tool.purpose}</td>
                    <td>
                      <Badge tone={tool.writes ? 'warning' : 'neutral'}>{tool.writes ? '状态变更' : '只读'}</Badge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>

        <div className="stack">
          <Panel title="安全边界" subtitle="插件表面不暴露本地文件系统与运行时配置">
            <div className="stack" style={{ gap: 8 }}>
              {[
                'approve_test_cases 必须显式 confirmed=true；审批记录写入 approval.json 并与工作流检查点双重校验。',
                'run_api_tests 拒绝未审批或审批状态不一致的用例集。',
                '外部客户端不能指定本地文件路径、命令行、环境变量或 Agent Runtime 配置。',
                '没有 auto_approve 参数；base_url 必须命中可配置的主机白名单或已授权测试目标主机。',
                '推理角色只能使用控制台或本地配置的 Runtime；Validator、执行器、去重与审批永不被替代。',
              ].map((line) => (
                <div className="row" key={line} style={{ alignItems: 'flex-start', flexWrap: 'nowrap', gap: 8 }}>
                  <ShieldCheck size={14} style={{ color: 'var(--green)', flex: '0 0 auto', marginTop: 2 }} />
                  <span className="small muted" style={{ lineHeight: 1.55 }}>{line}</span>
                </div>
              ))}
            </div>
          </Panel>

          <Panel title="插件能力契约" subtitle="当前后端的 MCP 与 Agent Runtime 契约">
            <dl className="kv-list">
              <div className="kv-row">
                <dt>Runtime 契约</dt>
                <dd><Badge tone="info" mono>{runtimesQuery.data?.contract ?? 'testpilot.agent.v1'}</Badge></dd>
              </div>
              <div className="kv-row">
                <dt>环境变量导入</dt>
                <dd className="mono small">{runtimesQuery.data?.override_env ?? 'AGENT_RUNTIMES_JSON'}</dd>
              </div>
              <div className="kv-row">
                <dt>确定性核心</dt>
                <dd className="row" style={{ gap: 4, flexWrap: 'wrap' }}>
                  {(runtimesQuery.data?.deterministic_components ?? []).map((item) => (
                    <span className="tag" key={item}>{item}</span>
                  ))}
                </dd>
              </div>
            </dl>
          </Panel>
        </div>
      </div>

      <Panel
        title="共享任务空间"
        subtitle="Web 与 MCP 创建的任务共用同一状态、审批记录、执行结果和报告；这里显示全部最近任务及其来源"
        flush
        actions={
          <div className="row" style={{ gap: 6 }}>
            <Badge tone={sharedProjects.length > 0 ? 'success' : 'neutral'} mono>最近 {sharedProjects.length} 个任务</Badge>
            <Badge tone={mcpProjects.length > 0 ? 'violet' : 'neutral'} mono>其中 MCP 来源 {mcpProjects.length} 个</Badge>
          </div>
        }
      >
        {tasksQuery.isLoading && <div style={{ padding: 12 }}><LoadingState label="正在加载共享工作区…" cards={2} /></div>}
        {tasksQuery.isError && (
          <div style={{ padding: 12 }}>
            <ErrorState title="工作区加载失败" error={tasksQuery.error} onRetry={() => tasksQuery.refetch()} compact />
          </div>
        )}
        {!tasksQuery.isLoading && !tasksQuery.isError && sharedProjects.length === 0 && (
          <EmptyState
            icon={<Plug size={20} />}
            title="还没有测试项目"
            description="从 Web 新建项目，或使用上方配置把 TestPilot 接入你的 Agent 后调用 create_test_project；两个入口创建的任务都会出现在这里。"
          />
        )}
        {sharedProjects.length > 0 && (
          <div className="table-wrap">
            <table className="data-table compact">
              <thead>
                <tr>
                  <th>项目</th>
                  <th>来源</th>
                  <th>测试目标</th>
                  <th>状态</th>
                  <th className="num">用例</th>
                  <th className="num">缺陷</th>
                  <th>审批</th>
                  <th>创建时间</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {sharedProjects.map(({ task, source, approval }) => (
                  <tr key={task.id} className="clickable" onClick={() => navigate(`/runs/${task.id}`)}>
                    <td>
                      <div className="cell-main" style={{ maxWidth: 280, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{task.title}</div>
                      <div className="cell-id">{shortId(task.id, 12)}</div>
                    </td>
                    <td>
                      <Badge tone={source === 'mcp' ? 'violet' : 'info'} mono>
                        {source === 'mcp' ? 'MCP' : source === 'web' ? 'Web' : source}
                      </Badge>
                    </td>
                    <td className="small">{task.target_name || task.target_key || '—'}</td>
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
                          <CheckCircle2 size={11} /> 已审批 {String((approval.payload as Record<string, unknown>)?.approved_count ?? '已记录')}
                        </Badge>
                      ) : (
                        <span className="dim small">待审批</span>
                      )}
                    </td>
                    <td className="small dim">{fmtCompactTime(task.created_at)}</td>
                    <td className="actions" onClick={(event) => event.stopPropagation()}>
                      <div className="row" style={{ gap: 4, justifyContent: 'flex-end' }}>
                        <Button size="sm" variant="ghost" icon={<FileText size={12} />} onClick={() => navigate(`/defects?task=${task.id}&tab=report`)}>
                          报告
                        </Button>
                        <Button size="sm" variant="secondary" onClick={() => navigate(`/runs/${task.id}`)}>
                          打开 <ArrowRight size={11} />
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
          无论任务由 Web 还是 MCP 创建，都使用同一份 approval.json、任务事件、runs/&lt;task_id&gt; 产物和报告生成器；状态与并发修改由 Core Service 统一校验。
          {loadingSources && ' 正在识别任务来源…'}
        </div>
      )}
    </div>
  );
}