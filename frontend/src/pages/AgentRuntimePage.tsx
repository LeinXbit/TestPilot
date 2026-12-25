import { useQuery } from '@tanstack/react-query';
import { AlertTriangle, Bot, CheckCircle2, Cpu, Info, RefreshCw, ShieldCheck, Terminal } from 'lucide-react';
import { api } from '../api/endpoints';
import { describeError } from '../api/client';
import { queryKeys } from '../api/queryKeys';
import { fmtNumber, safeJson } from '../lib/format';
import { useDocumentTitle } from '../lib/hooks';
import {
  Badge,
  Button,
  CodeBlock,
  CopyButton,
  ErrorState,
  InlineNotice,
  LoadingState,
  PageHeader,
  Panel,
  StatusPill,
} from '../components/ui';

const ROLE_LABELS: Record<string, string> = {
  requirement: 'Requirement Analyst',
  knowledge: 'Knowledge Agent',
  test_design: 'Test Designer',
  review: 'Test Reviewer',
  defect: 'Defect Analyst',
  default: 'Default profile',
};

const RUNTIME_EXAMPLE = `{
  "test_design": {
    "type": "command",
    "command": ["python", "my_agent_wrapper.py"],
    "args": [],
    "timeout_s": 180,
    "append_task_file": true
  }
}`;

export function AgentRuntimePage() {
  useDocumentTitle('Agent Runtime');
  const runtimesQuery = useQuery({
    queryKey: queryKeys.system.runtimes,
    queryFn: ({ signal }) => api.system.runtimes(signal),
  });
  const modelsQuery = useQuery({
    queryKey: queryKeys.system.models,
    queryFn: ({ signal }) => api.system.models(signal),
  });

  const runtimes = runtimesQuery.data;
  const models = modelsQuery.data;
  const roleEntries = Object.values(runtimes?.roles ?? {});
  const modelRoles = Object.entries(models?.roles ?? {});
  const profiles = Object.entries(models?.profiles ?? {});

  return (
    <div className="page">
      <PageHeader
        title="Agent Runtime"
        description="查看每个推理角色的生效运行时、模型路由与替换边界。推理型角色支持内置 LLM 或本地命令运行时；确定性护栏、执行器、审批与报告模板始终内建。"
        actions={
          <Button variant="secondary" icon={<RefreshCw size={14} />} onClick={() => { runtimesQuery.refetch(); modelsQuery.refetch(); }}>
            Refresh
          </Button>
        }
      />

      <InlineNotice tone="info" title="Runtime configuration is local-only">
        运行时替换通过后端环境变量 <span className="code-inline">AGENT_RUNTIMES_JSON</span> 配置并在进程启动时生效；本页面为只读诊断视图，不接受外部客户端提交命令或路径，修改后需重启后端。
      </InlineNotice>

      {runtimesQuery.isLoading && <LoadingState label="正在加载 Agent Runtime 诊断…" cards={4} />}
      {runtimesQuery.isError && <ErrorState title="Runtime 信息加载失败" error={runtimesQuery.error} onRetry={() => runtimesQuery.refetch()} />}

      {runtimes && (
        <>
          {runtimes.config_error && (
            <InlineNotice tone="danger" title="AGENT_RUNTIMES_JSON 配置错误">
              {runtimes.config_error}
            </InlineNotice>
          )}

          <Panel
            title="Reasoning runtime matrix"
            subtitle={`contract ${runtimes.contract} · override env ${runtimes.override_env} · 5 interchangeable reasoning roles`}
            actions={<Badge tone="violet" mono>{roleEntries.filter((role) => role.type === 'command').length} command / {roleEntries.filter((role) => role.type !== 'command').length} builtin</Badge>}
          >
            <div className="target-grid">
              {roleEntries.map((role) => {
                const isCommand = role.type === 'command';
                const hasError = Boolean(role.error);
                return (
                  <div className="runtime-card" key={role.role}>
                    <div className="runtime-card-head">
                      <div className="row" style={{ gap: 7 }}>
                        {isCommand ? <Terminal size={14} style={{ color: 'var(--violet)' }} /> : <Bot size={14} style={{ color: 'var(--cyan)' }} />}
                        <span className="runtime-role">{ROLE_LABELS[role.role] ?? role.role}</span>
                      </div>
                      <StatusPill tone={hasError ? 'danger' : isCommand ? 'violet' : 'success'}>
                        {hasError ? 'error' : role.configured ? 'configured' : 'default'}
                      </StatusPill>
                    </div>
                    <div className="small dim">
                      role <span className="mono">{role.role}</span> · <span className="runtime-type">{role.type ?? 'unknown'}</span> · source {role.source ?? 'default'}
                    </div>
                    {isCommand ? (
                      <dl className="kv-list">
                        <div className="kv-row">
                          <dt>Executable</dt>
                          <dd className="mono small">{role.name ?? role.executable ?? '—'}</dd>
                        </div>
                        <div className="kv-row">
                          <dt>Args / timeout</dt>
                          <dd className="mono small">
                            {role.arg_count ?? 0} args · {role.timeout_s ?? '—'}s
                          </dd>
                        </div>
                        <div className="kv-row">
                          <dt>Task envelope</dt>
                          <dd className="small">
                            {role.append_task_file ? 'appended as last argument' : 'placeholder {task_file} only'} · contract <span className="mono">{role.contract ?? runtimes.contract}</span>
                          </dd>
                        </div>
                        {role.env_keys && role.env_keys.length > 0 && (
                          <div className="kv-row">
                            <dt>Env keys</dt>
                            <dd className="row" style={{ gap: 4 }}>
                              {role.env_keys.map((key) => (
                                <span className="tag" key={key}>
                                  {key}
                                </span>
                              ))}
                            </dd>
                          </div>
                        )}
                      </dl>
                    ) : (
                      <dl className="kv-list">
                        <div className="kv-row">
                          <dt>Provider / model</dt>
                          <dd>
                            <Badge tone="info" mono>{role.provider ?? '—'}</Badge>{' '}
                            <span className="mono small">{role.model ?? '—'}</span>
                          </dd>
                        </div>
                        <div className="kv-row">
                          <dt>Profile</dt>
                          <dd className="mono small">{role.profile ?? 'default'}</dd>
                        </div>
                        <div className="kv-row">
                          <dt>Capabilities</dt>
                          <dd className="row" style={{ gap: 4 }}>
                            {Object.entries(role.capabilities ?? {}).slice(0, 4).map(([key, value]) => (
                              <span className="tag" key={key}>
                                {key}={String(value)}
                              </span>
                            ))}
                          </dd>
                        </div>
                      </dl>
                    )}
                    {role.error && (
                      <div className="notice notice-danger">
                        <div className="notice-body">
                          <div>
                            <AlertTriangle size={13} style={{ verticalAlign: -2, marginRight: 4 }} />
                            {role.error}
                          </div>
                        </div>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </Panel>

          <div className="grid grid-2">
            <Panel
              title="Deterministic boundary"
              subtitle="不可被外部 Agent 替代的安全与一致性组件"
              actions={<ShieldCheck size={15} style={{ color: 'var(--green)' }} />}
            >
              <div className="row" style={{ gap: 6, marginBottom: 10 }}>
                {runtimes.deterministic_components.map((component) => (
                  <Badge tone="success" mono key={component}>
                    <CheckCircle2 size={11} /> {component}
                  </Badge>
                ))}
              </div>
              <ul style={{ margin: 0, paddingLeft: 18, display: 'flex', flexDirection: 'column', gap: 5 }} className="small">
                {runtimes.notes.map((note) => (
                  <li key={note} className="muted">
                    {note}
                  </li>
                ))}
              </ul>
            </Panel>

            <Panel
              title="Attach a custom local agent"
              subtitle="任何实现 testpilot.agent.v1 的 CLI wrapper 都可替换推理角色"
              actions={<CopyButton text={RUNTIME_EXAMPLE} label="Copy JSON" />}
            >
              <CodeBlock maxHeight={220}>{RUNTIME_EXAMPLE}</CodeBlock>
              <div className="small dim" style={{ marginTop: 8, lineHeight: 1.6 }}>
                TestPilot 将 <span className="code-inline">task</span> envelope 写入临时 JSON 文件并通过 argv 传递（不经过 shell）；wrapper 需在 stdout 输出符合 JSON Schema 的单个 JSON 对象。输出在边界处经 Pydantic 校验，非法输出会触发有限修复重试（携带 <span className="code-inline">previous_error</span>）。
              </div>
            </Panel>
          </div>
        </>
      )}

      <Panel
        title="Model routing"
        subtitle={`default profile: ${models?.default_profile ?? '—'} · ${models?.override_format ?? ''}`}
        actions={
          <Button size="sm" variant="ghost" icon={<Cpu size={13} />} onClick={() => modelsQuery.refetch()}>
            Refresh
          </Button>
        }
      >
        {modelsQuery.isLoading && <LoadingState label="正在加载模型配置…" cards={2} />}
        {modelsQuery.isError && <ErrorState title="模型配置加载失败" error={modelsQuery.error} onRetry={() => modelsQuery.refetch()} compact />}
        {models && (
          <div className="stack" style={{ gap: 12 }}>
            <div className="target-grid">
              {profiles.map(([name, profile]) => (
                <div className="runtime-card" key={name}>
                  <div className="runtime-card-head">
                    <div className="row" style={{ gap: 7 }}>
                      <Cpu size={14} style={{ color: 'var(--cyan)' }} />
                      <span className="runtime-role">profile: {name}</span>
                    </div>
                    {name === models.default_profile && <Badge tone="info">default</Badge>}
                  </div>
                  <div className="row" style={{ gap: 5 }}>
                    <Badge tone="neutral" mono>{profile.type ?? 'unknown'}</Badge>
                    <Badge tone={profile.api_key_configured ? 'success' : 'warning'} mono>
                      api key {profile.api_key_configured ? 'configured' : 'missing'}
                    </Badge>
                  </div>
                  <dl className="kv-list">
                    <div className="kv-row">
                      <dt>Model</dt>
                      <dd className="mono small">{profile.model ?? '—'}</dd>
                    </div>
                    <div className="kv-row">
                      <dt>Base URL</dt>
                      <dd className="mono small">{profile.base_url ?? '—'}</dd>
                    </div>
                    <div className="kv-row">
                      <dt>Context / predict</dt>
                      <dd className="mono small">
                        num_ctx {fmtNumber(profile.num_ctx ?? 0)} · num_predict {fmtNumber(profile.num_predict ?? 0)}
                      </dd>
                    </div>
                    {profile.capabilities && Object.keys(profile.capabilities).length > 0 && (
                      <div className="kv-row">
                        <dt>Capabilities</dt>
                        <dd className="row" style={{ gap: 4 }}>
                          {Object.entries(profile.capabilities).map(([key, value]) => (
                            <span className="tag" key={key}>
                              {key}={String(value)}
                            </span>
                          ))}
                        </dd>
                      </div>
                    )}
                  </dl>
                </div>
              ))}
            </div>

            <div className="table-wrap">
              <table className="data-table compact">
                <thead>
                  <tr>
                    <th>Role</th>
                    <th>Provider</th>
                    <th>Model</th>
                    <th>Source</th>
                    <th className="num">Temperature</th>
                    <th className="num">num_ctx</th>
                    <th>Capabilities</th>
                  </tr>
                </thead>
                <tbody>
                  {modelRoles.map(([role, config]) => (
                    <tr key={role}>
                      <td>
                        <div className="cell-main small">{ROLE_LABELS[role] ?? role}</div>
                        <div className="cell-id">{role}</div>
                      </td>
                      <td>
                        <Badge tone="info" mono>{config.provider}</Badge>
                      </td>
                      <td className="mono small">{config.model}</td>
                      <td className="small dim">{config.source ?? 'default'}</td>
                      <td className="num">{config.temperature ?? '—'}</td>
                      <td className="num">{config.num_ctx ?? '—'}</td>
                      <td>
                        <div className="row" style={{ gap: 4 }}>
                          {Object.entries(config.capabilities ?? {}).slice(0, 4).map(([key, value]) => (
                            <span className="tag" key={key}>
                              {key}={String(value)}
                            </span>
                          ))}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {Object.keys(models.agent_overrides ?? {}).length > 0 && (
              <div>
                <div className="small dim" style={{ marginBottom: 4 }}>
                  <Info size={12} style={{ verticalAlign: -2, marginRight: 4 }} />
                  Per-agent overrides
                </div>
                <CodeBlock maxHeight={160}>{safeJson(models.agent_overrides, 2)}</CodeBlock>
              </div>
            )}
          </div>
        )}
        {modelsQuery.isError && <div className="small dim">{describeError(modelsQuery.error)}</div>}
      </Panel>
    </div>
  );
}