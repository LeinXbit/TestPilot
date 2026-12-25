import { useEffect, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  Clock3,
  Cpu,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  Save,
  ShieldCheck,
  Terminal,
  Trash2,
} from 'lucide-react';
import { api } from '../api/endpoints';
import { describeError } from '../api/client';
import { queryKeys } from '../api/queryKeys';
import type {
  ModelConnectionResult,
  ModelProfile,
  ModelProfileInput,
  RuntimeProfile,
  RuntimeProfileInput,
  RuntimeRole,
  RuntimeTestResult,
} from '../api/types';
import { fmtCompactTime, fmtNumber } from '../lib/format';
import { useDocumentTitle } from '../lib/hooks';
import {
  Badge,
  Button,
  CodeBlock,
  ConfirmDialog,
  CopyButton,
  ErrorState,
  Field,
  InlineNotice,
  LoadingState,
  PageHeader,
  Panel,
  Select,
  StatusPill,
  Tabs,
  useToast,
} from '../components/ui';

import {
  HistoryPanel,
  PROTOCOL_NOTE,
  REASONING_ROLES,
  ROLE_LABELS,
  RUNTIME_EXAMPLE,
  emptyModelForm,
  emptyRuntimeForm,
  formToRuntimePayload,
  runtimeToForm,
  type RuntimeFormState,
} from '../components/runtime/runtimeHelpers';
import { ModelProfileModal } from '../components/runtime/ModelProfileModal';
import { RuntimeProfileModal } from '../components/runtime/RuntimeProfileModal';

export function AgentRuntimePage() {
  useDocumentTitle('模型与 Agent 运行时');
  const queryClient = useQueryClient();
  const { toast } = useToast();
  const [tab, setTab] = useState<'models' | 'runtimes' | 'history'>('models');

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
  const profiles = models?.profiles ?? [];
  const runtimeProfiles = runtimes?.profiles ?? [];

  const refreshAll = () => {
    queryClient.invalidateQueries({ queryKey: queryKeys.system.models });
    queryClient.invalidateQueries({ queryKey: queryKeys.system.runtimes });
    queryClient.invalidateQueries({ queryKey: queryKeys.system.status });
    queryClient.invalidateQueries({ queryKey: queryKeys.overview });
    queryClient.invalidateQueries({ queryKey: queryKeys.health });
  };

  /* ------------------------------------------------------------ model profile modal */
  const [profileModalOpen, setProfileModalOpen] = useState(false);
  const [editingProfileName, setEditingProfileName] = useState<string | null>(null);
  const [modelForm, setModelForm] = useState<ModelProfileInput>(emptyModelForm());
  const [profileError, setProfileError] = useState('');
  const [profileTest, setProfileTest] = useState<ModelConnectionResult | null>(null);
  const [deleteProfileName, setDeleteProfileName] = useState<string | null>(null);
  const [testedModels, setTestedModels] = useState<Record<string, ModelConnectionResult>>({});

  const openCreateProfile = () => {
    setEditingProfileName(null);
    setModelForm(emptyModelForm());
    setProfileError('');
    setProfileTest(null);
    setProfileModalOpen(true);
  };

  const openEditProfile = (profile: ModelProfile) => {
    const name = String(profile.name ?? '');
    setEditingProfileName(name);
    setModelForm({
      name,
      type: (profile.type as ModelProfileInput['type']) ?? 'openai',
      label: String(profile.label ?? ''),
      model: String(profile.model ?? ''),
      base_url: String(profile.base_url ?? ''),
      api_key: '',
      temperature: Number(profile.temperature ?? 0.1),
      timeout_s: Number(profile.timeout_s ?? 120),
      num_ctx: Number(profile.num_ctx ?? 2048),
      num_predict: Number(profile.num_predict ?? 620),
      keep_alive: String(profile.keep_alive ?? '30m'),
    });
    setProfileError('');
    setProfileTest(null);
    setProfileModalOpen(true);
  };

  const normPayload = (): ModelProfileInput => ({
    ...modelForm,
    name: modelForm.name.trim(),
    model: modelForm.model.trim(),
    base_url: modelForm.base_url.trim(),
    label: modelForm.label?.trim() ?? '',
    api_key: editingProfileName
      ? modelForm.api_key?.trim()
        ? modelForm.api_key.trim()
        : '***'
      : (modelForm.api_key ?? '').trim(),
  });

  const saveProfileMutation = useMutation({
    mutationFn: async () => {
      const payload = normPayload();
      if (!payload.name) throw new Error('请填写 Provider 名称');
      if (!payload.model) throw new Error('请填写模型名称');
      if (editingProfileName) return api.system.updateModelProfile(editingProfileName, payload);
      return api.system.saveModelProfile(payload);
    },
    onSuccess: async () => {
      toast(editingProfileName ? '模型 Provider 已更新，新任务立即生效' : '模型 Provider 已添加', 'success');
      setProfileModalOpen(false);
      await refreshAll();
    },
    onError: (error) => setProfileError(describeError(error)),
  });

  const testInlineMutation = useMutation({
    mutationFn: (payload: ModelProfileInput) => api.system.testModelInline(payload),
    onSuccess: (result) => setProfileTest(result),
    onError: (error) => setProfileTest({ ok: false, latency_ms: 0, detail: describeError(error) }),
  });

  const testSavedMutation = useMutation({
    mutationFn: (name: string) => api.system.testModelProfile(name),
    onSuccess: (result, name) => {
      setTestedModels((prev) => ({ ...prev, [name]: result }));
      toast(result.ok ? `连接成功（${Math.round(result.latency_ms)} ms）` : `连接失败：${result.detail}`, result.ok ? 'success' : 'warning');
    },
    onError: (error, name) => {
      setTestedModels((prev) => ({ ...prev, [name]: { ok: false, latency_ms: 0, detail: describeError(error) } }));
    },
  });

  const deleteProfileMutation = useMutation({
    mutationFn: (name: string) => api.system.deleteModelProfile(name),
    onSuccess: async () => {
      toast('模型 Provider 已删除', 'success');
      setDeleteProfileName(null);
      await refreshAll();
    },
    onError: (error) => toast(`删除失败：${describeError(error)}`, 'danger'),
  });

  const inlineTestProfile = () => {
    setProfileError('');
    setProfileTest(null);
    if (editingProfileName && !modelForm.api_key?.trim()) {
      testSavedMutation.mutate(editingProfileName, {
        onSuccess: (result) => setProfileTest(result),
      });
      return;
    }
    if (!modelForm.model.trim() || !modelForm.base_url.trim()) {
      setProfileError('请先填写模型与 Base URL 再测试连接');
      return;
    }
    testInlineMutation.mutate(normPayload());
  };

  /* ------------------------------------------------------------ routing */
  const [defaultRef, setDefaultRef] = useState('');
  const [roleRefs, setRoleRefs] = useState<Record<string, string>>({});
  const [routingDirty, setRoutingDirty] = useState(false);

  useEffect(() => {
    if (!models) return;
    const nextDefault = models.routing?.default_ref ?? models.default_ref ?? models.default_profile ?? '';
    setDefaultRef(nextDefault);
    setRoleRefs(models.routing?.roles ?? {});
    setRoutingDirty(false);
  }, [models]);

  const refOptions = useMemo(() => {
    const values = new Set<string>();
    for (const profile of profiles) {
      const name = String(profile.name ?? '');
      const model = String(profile.model ?? '');
      if (name && model) values.add(`${name}:${model}`);
    }
    values.add(defaultRef);
    return [...values].filter(Boolean);
  }, [profiles, defaultRef]);

  const saveRoutingMutation = useMutation({
    mutationFn: () =>
      api.system.saveModelRouting({
        default_ref: defaultRef.trim(),
        roles: Object.fromEntries(Object.entries(roleRefs).filter(([, value]) => value.trim())),
        note: '控制台更新',
      }),
    onSuccess: async () => {
      toast('默认模型与角色路由已保存', 'success');
      setRoutingDirty(false);
      await refreshAll();
    },
    onError: (error) => toast(`保存失败：${describeError(error)}`, 'danger'),
  });

  /* ------------------------------------------------------------ runtime profile modal */
  const [runtimeModalOpen, setRuntimeModalOpen] = useState(false);
  const [editingRuntimeName, setEditingRuntimeName] = useState<string | null>(null);
  const [runtimeForm, setRuntimeForm] = useState<RuntimeFormState>(emptyRuntimeForm());
  const [runtimeError, setRuntimeError] = useState('');
  const [runtimeTest, setRuntimeTest] = useState<RuntimeTestResult | null>(null);
  const [deleteRuntimeName, setDeleteRuntimeName] = useState<string | null>(null);
  const [testedRuntimes, setTestedRuntimes] = useState<Record<string, RuntimeTestResult>>({});

  const openCreateRuntime = () => {
    setEditingRuntimeName(null);
    setRuntimeForm(emptyRuntimeForm());
    setRuntimeError('');
    setRuntimeTest(null);
    setRuntimeModalOpen(true);
  };

  const openEditRuntime = (profile: RuntimeProfile) => {
    setEditingRuntimeName(profile.name);
    setRuntimeForm(runtimeToForm(profile));
    setRuntimeError('');
    setRuntimeTest(null);
    setRuntimeModalOpen(true);
  };

  const runtimePayload = (): RuntimeProfileInput => formToRuntimePayload(runtimeForm);

  const saveRuntimeMutation = useMutation({
    mutationFn: async () => {
      const payload = runtimePayload();
      if (!payload.name) throw new Error('请填写 Runtime Profile 名称');
      if (payload.kind === 'command' && (!payload.command || payload.command.length === 0)) throw new Error('请填写启动命令');
      if (editingRuntimeName) return api.system.updateRuntimeProfile(editingRuntimeName, payload);
      return api.system.saveRuntimeProfile(payload);
    },
    onSuccess: async () => {
      toast(editingRuntimeName ? 'Runtime Profile 已更新' : 'Runtime Profile 已添加', 'success');
      setRuntimeModalOpen(false);
      await refreshAll();
    },
    onError: (error) => setRuntimeError(describeError(error)),
  });

  const testSavedRuntimeMutation = useMutation({
    mutationFn: (name: string) => api.system.testRuntimeProfile(name),
    onSuccess: (result, name) => {
      setTestedRuntimes((prev) => ({ ...prev, [name]: result }));
      toast(result.ok ? `协议测试通过（${Math.round(result.latency_ms)} ms）` : `协议测试失败：${result.detail}`, result.ok ? 'success' : 'warning');
      queryClient.invalidateQueries({ queryKey: queryKeys.system.runtimes });
    },
    onError: (error, name) => {
      setTestedRuntimes((prev) => ({ ...prev, [name]: { ok: false, profile: name, kind: 'command', latency_ms: 0, detail: describeError(error) } }));
    },
  });

  const deleteRuntimeMutation = useMutation({
    mutationFn: (name: string) => api.system.deleteRuntimeProfile(name),
    onSuccess: async () => {
      toast('Runtime Profile 已删除', 'success');
      setDeleteRuntimeName(null);
      await refreshAll();
    },
    onError: (error) => toast(`删除失败：${describeError(error)}`, 'danger'),
  });

  const inlineTestRuntime = () => {
    setRuntimeError('');
    setRuntimeTest(null);
    if (runtimeForm.kind === 'builtin') {
      testSavedRuntimeMutation.mutate('builtin', {
        onSuccess: (result) => setRuntimeTest(result),
      });
      return;
    }
    if (editingRuntimeName) {
      // Command runtimes are tested from the saved profile only (no inline arbitrary execution).
      testSavedRuntimeMutation.mutate(editingRuntimeName, {
        onSuccess: (result) => setRuntimeTest(result),
      });
      return;
    }
    setRuntimeTest({
      ok: false,
      profile: runtimeForm.name || 'draft',
      kind: 'command',
      latency_ms: 0,
      detail: '出于安全考虑，外部命令 Runtime 必须先保存 Profile，再从列表中执行协议测试。',
    });
  };

  /* ------------------------------------------------------------ bindings & rollback */
  const [bindings, setBindings] = useState<Record<string, string>>({});
  const [fallback, setFallback] = useState<'builtin' | 'fail'>('builtin');
  const [bindingsDirty, setBindingsDirty] = useState(false);

  useEffect(() => {
    if (!runtimes) return;
    setBindings(runtimes.bindings ?? Object.fromEntries(REASONING_ROLES.map((role) => [role, 'builtin'])));
    setFallback(runtimes.fallback === 'fail' ? 'fail' : 'builtin');
    setBindingsDirty(false);
  }, [runtimes]);

  const saveBindingsMutation = useMutation({
    mutationFn: () => api.system.saveRuntimeConfig({ bindings, fallback, note: '控制台更新' }),
    onSuccess: async () => {
      toast('角色运行时绑定已保存', 'success');
      setBindingsDirty(false);
      await refreshAll();
    },
    onError: (error) => toast(`保存失败：${describeError(error)}`, 'danger'),
  });

  const [rollbackTarget, setRollbackTarget] = useState<{ kind: 'models' | 'runtimes'; version: number } | null>(null);
  const rollbackMutation = useMutation({
    mutationFn: async (input: { kind: 'models' | 'runtimes'; version: number }) =>
      input.kind === 'models'
        ? api.system.rollbackModels({ version: input.version, note: '控制台回滚' })
        : api.system.rollbackRuntimes({ version: input.version, note: '控制台回滚' }),
    onSuccess: async () => {
      toast('配置已回滚，新版本已生效', 'success');
      setRollbackTarget(null);
      await refreshAll();
    },
    onError: (error) => toast(`回滚失败：${describeError(error)}`, 'danger'),
  });

  const roleEntries = REASONING_ROLES
    .map((role) => runtimes?.roles?.[role])
    .filter((role): role is RuntimeRole => Boolean(role));
  const commandCount = roleEntries.filter((role) => role.type === 'command').length;
  const builtinCount = roleEntries.filter((role) => role.type !== 'command').length;

  return (
    <div className="page">
      <PageHeader
        title="模型与 Agent 运行时"
        description="这是平台的控制面：配置模型 Provider、默认与角色路由、可插拔 Agent Runtime，并验证连接、回滚历史版本。修改保存后对新任务立即生效。"
        actions={
          <Button
            variant="secondary"
            icon={<RefreshCw size={14} />}
            onClick={() => {
              modelsQuery.refetch();
              runtimesQuery.refetch();
            }}
          >
            刷新
          </Button>
        }
      />

      <InlineNotice tone="info" title="控制面可写，证据面只读">
        模型配置与 Runtime Profile 每次保存都会生成新版本；外部 MCP 调用方不能提交命令、路径或环境变量，只能使用这里已授权的配置。Validator、执行器、去重、人工审批与报告模板仍为确定性核心。
      </InlineNotice>

      <Tabs
        value={tab}
        onChange={(value) => setTab(value as typeof tab)}
        tabs={[
          { value: 'models', label: '模型 Provider 与路由', count: profiles.length },
          { value: 'runtimes', label: 'Agent Runtime', count: runtimeProfiles.length },
          { value: 'history', label: '版本历史与回滚' },
        ]}
      />

      {tab === 'models' && (
        <>
          {modelsQuery.isLoading && <LoadingState label="正在加载模型配置…" cards={3} />}
          {modelsQuery.isError && <ErrorState title="模型配置加载失败" error={modelsQuery.error} onRetry={() => modelsQuery.refetch()} />}
          {models && (
            <>
              <Panel
                title="模型 Provider"
                subtitle="默认推荐 OpenAI-compatible API（SiliconFlow、DeepSeek 等）；Ollama 仅作为可选 Provider。密钥只写不读，仅显示是否已配置。"
                actions={
                  <Button variant="primary" size="sm" icon={<Plus size={13} />} onClick={openCreateProfile}>
                    新增 Provider
                  </Button>
                }
                flush
              >
                {profiles.length === 0 ? (
                  <div className="empty-inline">尚未配置模型 Provider，请点击右上角新增。</div>
                ) : (
                  <div className="table-wrap">
                    <table className="data-table compact">
                      <thead>
                        <tr>
                          <th>名称</th>
                          <th>类型</th>
                          <th>模型</th>
                          <th>Base URL</th>
                          <th>凭证</th>
                          <th>状态</th>
                          <th />
                        </tr>
                      </thead>
                      <tbody>
                        {profiles.map((profile) => {
                          const name = String(profile.name ?? '');
                          const testResult = testedModels[name];
                          return (
                            <tr key={name}>
                              <td>
                                <div className="cell-main small">
                                  {name} {profile.is_default && <Badge tone="info">默认</Badge>}
                                </div>
                                <div className="cell-id">{profile.label || '—'}</div>
                              </td>
                              <td>
                                <Badge tone="neutral" mono>{profile.type}</Badge>
                              </td>
                              <td className="mono small">{profile.model}</td>
                              <td className="mono small" style={{ maxWidth: 240, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={profile.base_url}>
                                {profile.base_url || '—'}
                              </td>
                              <td>
                                {profile.type === 'stub' ? (
                                  <Badge tone="neutral">离线桩</Badge>
                                ) : profile.api_key_configured ? (
                                  <Badge tone="success">已配置</Badge>
                                ) : profile.type === 'ollama' ? (
                                  <Badge tone="neutral">无需密钥</Badge>
                                ) : (
                                  <Badge tone="warning">未配置</Badge>
                                )}
                              </td>
                              <td>
                                {testResult ? (
                                  <span className={`small ${testResult.ok ? 'text-success' : 'text-danger'}`} title={testResult.detail}>
                                    {testResult.ok ? `连接正常 · ${Math.round(testResult.latency_ms)}ms` : '连接失败'}
                                  </span>
                                ) : (
                                  <span className="small dim">未测试</span>
                                )}
                              </td>
                              <td className="actions">
                                <div className="row" style={{ gap: 4, justifyContent: 'flex-end' }}>
                                  <Button
                                    size="sm"
                                    variant="ghost"
                                    icon={<Play size={12} />}
                                    loading={testSavedMutation.isPending && testSavedMutation.variables === name}
                                    onClick={() => testSavedMutation.mutate(name)}
                                  >
                                    测试连接
                                  </Button>
                                  <Button size="sm" variant="ghost" icon={<Pencil size={12} />} onClick={() => openEditProfile(profile)}>
                                    编辑
                                  </Button>
                                  <Button size="sm" variant="ghost" icon={<Trash2 size={12} />} onClick={() => setDeleteProfileName(name)}>
                                    删除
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
                {Object.entries(testedModels).some(([, result]) => result.detail) && (
                  <div className="panel-foot-note">
                    {Object.entries(testedModels)
                      .filter(([, result]) => result.detail)
                      .map(([name, result]) => (
                        <div key={name} className={`small ${result.ok ? 'muted' : 'text-danger'}`}>
                          <strong>{name}</strong>：{result.detail}
                          {result.available_models && result.available_models.length > 0 ? `（发现 ${result.available_models.length} 个模型）` : ''}
                        </div>
                      ))}
                  </div>
                )}
              </Panel>

              <Panel
                title="默认模型与角色路由"
                subtitle="未单独配置的角色继承默认模型；也可为每个推理 Agent 指定不同的 Provider 与模型。"
                actions={
                  <Button
                    variant="primary"
                    size="sm"
                    icon={<Save size={13} />}
                    loading={saveRoutingMutation.isPending}
                    disabled={!routingDirty || !defaultRef.trim()}
                    onClick={() => saveRoutingMutation.mutate()}
                  >
                    保存路由
                  </Button>
                }
              >
                <div className="stack" style={{ gap: 12 }}>
                  <Field label="默认模型" hint={`格式：Provider:模型，例如 cloud:${profiles[0]?.model ?? 'deepseek-chat'}；当前配置 v${models.config_version || 0}`}>
                    <input
                      list="model-ref-options"
                      value={defaultRef}
                      onChange={(event) => {
                        setDefaultRef(event.target.value);
                        setRoutingDirty(true);
                      }}
                      placeholder="cloud:deepseek-ai/DeepSeek-V3"
                    />
                  </Field>
                  <div className="field-grid">
                    {REASONING_ROLES.map((role) => {
                      const effective = models.roles[role];
                      return (
                        <Field
                          key={role}
                          label={ROLE_LABELS[role] ?? role}
                          hint={effective?.model ? `当前生效：${effective.provider} / ${effective.model}` : '继承默认模型'}
                        >
                          <input
                            list="model-ref-options"
                            value={roleRefs[role] ?? ''}
                            onChange={(event) => {
                              setRoleRefs((prev) => ({ ...prev, [role]: event.target.value }));
                              setRoutingDirty(true);
                            }}
                            placeholder="留空 = 继承默认模型"
                          />
                        </Field>
                      );
                    })}
                  </div>
                  <datalist id="model-ref-options">
                    {refOptions.map((value) => (
                      <option key={value} value={value} />
                    ))}
                  </datalist>
                  <div className="small dim">当前生效模型：{models.roles.default?.provider} / {models.roles.default?.model}；角色覆盖保存后新任务立即使用新配置。</div>
                </div>
              </Panel>
            </>
          )}
        </>
      )}

      {tab === 'runtimes' && (
        <>
          {runtimesQuery.isLoading && <LoadingState label="正在加载 Agent Runtime…" cards={3} />}
          {runtimesQuery.isError && <ErrorState title="Runtime 信息加载失败" error={runtimesQuery.error} onRetry={() => runtimesQuery.refetch()} />}
          {runtimes && (
            <>
              {runtimes.config_error && <InlineNotice tone="danger" title="Runtime 配置错误">{runtimes.config_error}</InlineNotice>}
              <Panel
                title="Runtime Profile"
                subtitle={`协议契约 ${runtimes.contract} · 当前生效版本 v${runtimes.config_version || 0} · ${commandCount} 个外部命令 / ${builtinCount} 个内置`}
                actions={
                  <Button variant="primary" size="sm" icon={<Plus size={13} />} onClick={openCreateRuntime}>
                    新增 Runtime Profile
                  </Button>
                }
              >
                <div className="target-grid">
                  {runtimeProfiles.map((profile) => {
                    const result = testedRuntimes[profile.name];
                    const isBuiltin = profile.kind === 'builtin';
                    const testing = testSavedRuntimeMutation.isPending && testSavedRuntimeMutation.variables === profile.name;
                    return (
                      <div className="runtime-card" key={profile.name}>
                        <div className="runtime-card-head">
                          <div className="row" style={{ gap: 7 }}>
                            {isBuiltin ? <Bot size={14} style={{ color: 'var(--cyan)' }} /> : <Terminal size={14} style={{ color: 'var(--violet)' }} />}
                            <span className="runtime-role">{profile.name}</span>
                            {isBuiltin && <Badge tone="info">内置</Badge>}
                          </div>
                          <StatusPill tone={!profile.enabled ? 'neutral' : result ? (result.ok ? 'success' : 'danger') : 'success'}>
                            {!profile.enabled ? '已停用' : result ? (result.ok ? '协议通过' : '协议失败') : '已启用'}
                          </StatusPill>
                        </div>
                        <div className="small dim">{profile.description || (isBuiltin ? '使用平台模型配置执行推理角色' : '外部命令 Agent Runtime')}</div>
                        {!isBuiltin && (
                          <dl className="kv-list">
                            <div className="kv-row">
                              <dt>启动命令</dt>
                              <dd className="mono small">{(profile.command ?? []).join(' ') || '—'}</dd>
                            </div>
                            <div className="kv-row">
                              <dt>超时 / 任务信封</dt>
                              <dd className="small">{profile.timeout_s ?? 180}s · {profile.append_task_file !== false ? '作为参数追加 task 文件' : '占位符 {task_file}'}</dd>
                            </div>
                            {profile.env_keys && profile.env_keys.length > 0 && (
                              <div className="kv-row">
                                <dt>环境变量</dt>
                                <dd className="row" style={{ gap: 4 }}>
                                  {profile.env_keys.map((key) => <span className="tag" key={key}>{key}</span>)}
                                </dd>
                              </div>
                            )}
                          </dl>
                        )}
                        {result && (
                          <div className={`notice ${result.ok ? 'notice-success' : 'notice-danger'}`} style={{ marginTop: 8 }}>
                            <div className="notice-body small">{result.detail}</div>
                          </div>
                        )}
                        <div className="row" style={{ gap: 4, marginTop: 8 }}>
                          <Button size="sm" variant="secondary" icon={<Play size={12} />} loading={testing} onClick={() => testSavedRuntimeMutation.mutate(profile.name)}>
                            协议测试
                          </Button>
                          <Button size="sm" variant="ghost" icon={<Pencil size={12} />} onClick={() => openEditRuntime(profile)}>
                            编辑
                          </Button>
                          {!isBuiltin && (
                            <Button size="sm" variant="ghost" icon={<Trash2 size={12} />} onClick={() => setDeleteRuntimeName(profile.name)}>
                              删除
                            </Button>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </Panel>

              <div className="grid grid-2">
                <Panel
                  title="角色绑定与降级策略"
                  subtitle="只有推理角色可替换；外部命令不可用时按策略回退内置 LLM 或直接失败"
                  actions={
                    <Button
                      variant="primary"
                      size="sm"
                      icon={<Save size={13} />}
                      loading={saveBindingsMutation.isPending}
                      disabled={!bindingsDirty}
                      onClick={() => saveBindingsMutation.mutate()}
                    >
                      保存绑定
                    </Button>
                  }
                >
                  <div className="stack" style={{ gap: 10 }}>
                    <div className="field-grid">
                      {REASONING_ROLES.map((role) => (
                        <Field key={role} label={ROLE_LABELS[role] ?? role}>
                          <Select
                            value={bindings[role] ?? 'builtin'}
                            onChange={(value) => {
                              setBindings((prev) => ({ ...prev, [role]: value }));
                              setBindingsDirty(true);
                            }}
                            options={runtimeProfiles.map((profile) => ({
                              value: profile.name,
                              label: `${profile.name}${profile.kind === 'builtin' ? '（内置）' : '（外部命令）'}${profile.enabled ? '' : ' · 已停用'}`,
                            }))}
                            ariaLabel={`${ROLE_LABELS[role] ?? role} Runtime`}
                          />
                        </Field>
                      ))}
                    </div>
                    <Field label="降级策略" hint="绑定的 Profile 被停用或删除时的行为">
                      <Select
                        value={fallback}
                        onChange={(value) => {
                          setFallback(value === 'fail' ? 'fail' : 'builtin');
                          setBindingsDirty(true);
                        }}
                        options={[
                          { value: 'builtin', label: '回退到内置 LLM Runtime' },
                          { value: 'fail', label: '直接失败（不静默回退）' },
                        ]}
                        ariaLabel="降级策略"
                      />
                    </Field>
                  </div>
                </Panel>

                <Panel
                  title="协议与安全边界"
                  subtitle="外部 Agent 需要实现 testpilot.agent.v1 的任务信封"
                  actions={<CopyButton text={RUNTIME_EXAMPLE} label="复制信封示例" />}
                >
                  <CodeBlock maxHeight={170}>{RUNTIME_EXAMPLE}</CodeBlock>
                  <div className="small dim" style={{ marginTop: 8, lineHeight: 1.6 }}>{PROTOCOL_NOTE}</div>
                  <div className="row" style={{ gap: 6, marginTop: 10, flexWrap: 'wrap' }}>
                    {runtimes.deterministic_components.map((component) => (
                      <Badge tone="success" mono key={component}>
                        <CheckCircle2 size={11} /> {component}
                      </Badge>
                    ))}
                  </div>
                </Panel>
              </div>

              <Panel title="生效运行时矩阵" subtitle="每个推理角色当前解析到的 Runtime 与模型" flush>
                <div className="table-wrap">
                  <table className="data-table compact">
                    <thead>
                      <tr>
                        <th>角色</th>
                        <th>Runtime</th>
                        <th>Profile</th>
                        <th>生效模型 / 命令</th>
                        <th>来源</th>
                      </tr>
                    </thead>
                    <tbody>
                      {roleEntries.map((role) => {
                        const isCommand = role.type === 'command';
                        return (
                          <tr key={role.role}>
                            <td>
                              <div className="cell-main small">{ROLE_LABELS[role.role] ?? role.role}</div>
                              <div className="cell-id">{role.role}</div>
                            </td>
                            <td>
                              <Badge tone={isCommand ? 'violet' : 'info'}>{isCommand ? '外部命令' : '内置 LLM'}</Badge>
                            </td>
                            <td className="mono small">{role.profile ?? 'builtin'}</td>
                            <td className="mono small">{isCommand ? role.name : `${role.provider ?? '—'} / ${role.model ?? '—'}`}</td>
                            <td className="small dim">{role.source ?? 'default'}{role.fallback_reason ? ` · ${role.fallback_reason}` : ''}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </Panel>

              {runtimes.test_records && runtimes.test_records.length > 0 && (
                <Panel title="最近协议与连接测试记录" subtitle="测试结果会写入审计记录，便于排查外部 Agent 接入问题" flush>
                  <div className="table-wrap">
                    <table className="data-table compact">
                      <thead>
                        <tr>
                          <th>Profile</th>
                          <th>类型</th>
                          <th>结果</th>
                          <th className="num">耗时</th>
                          <th>说明</th>
                          <th>时间</th>
                        </tr>
                      </thead>
                      <tbody>
                        {runtimes.test_records.slice(0, 10).map((record, index) => (
                          <tr key={record.id ?? index}>
                            <td className="mono small">{record.profile}</td>
                            <td className="small">{record.kind}</td>
                            <td><Badge tone={record.ok ? 'success' : 'danger'}>{record.ok ? '通过' : '失败'}</Badge></td>
                            <td className="num small">{Math.round(record.latency_ms)} ms</td>
                            <td className="small" style={{ maxWidth: 380 }}>{record.message}</td>
                            <td className="small dim">{record.created_at ? fmtCompactTime(record.created_at) : '—'}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </Panel>
              )}
            </>
          )}
        </>
      )}

      {tab === 'history' && (
        <div className="grid grid-2">
          <HistoryPanel
            title="模型配置版本"
            versions={models?.versions ?? []}
            rolling={rollbackMutation.isPending}
            onRollback={(version) => setRollbackTarget({ kind: 'models', version })}
          />
          <HistoryPanel
            title="Agent Runtime 配置版本"
            versions={runtimes?.versions ?? []}
            rolling={rollbackMutation.isPending}
            onRollback={(version) => setRollbackTarget({ kind: 'runtimes', version })}
          />
        </div>
      )}

      <ModelProfileModal
        open={profileModalOpen}
        editingName={editingProfileName}
        form={modelForm}
        setForm={setModelForm}
        error={profileError}
        testResult={profileTest}
        saving={saveProfileMutation.isPending}
        testing={testInlineMutation.isPending || testSavedMutation.isPending}
        onClose={() => setProfileModalOpen(false)}
        onTest={inlineTestProfile}
        onSave={() => saveProfileMutation.mutate()}
      />

      <RuntimeProfileModal
        open={runtimeModalOpen}
        editingName={editingRuntimeName}
        form={runtimeForm}
        setForm={setRuntimeForm}
        error={runtimeError}
        testResult={runtimeTest}
        saving={saveRuntimeMutation.isPending}
        testing={testSavedRuntimeMutation.isPending}
        onClose={() => setRuntimeModalOpen(false)}
        onTest={inlineTestRuntime}
        onSave={() => saveRuntimeMutation.mutate()}
      />

      <ConfirmDialog
        open={Boolean(deleteProfileName)}
        title="删除模型 Provider"
        message={`确认删除 Provider「${deleteProfileName}」？正在被默认模型或角色路由引用的 Provider 无法删除。`}
        confirmLabel="删除"
        loading={deleteProfileMutation.isPending}
        onClose={() => setDeleteProfileName(null)}
        onConfirm={() => deleteProfileName && deleteProfileMutation.mutate(deleteProfileName)}
      />
      <ConfirmDialog
        open={Boolean(deleteRuntimeName)}
        title="删除 Runtime Profile"
        message={`确认删除 Runtime Profile「${deleteRuntimeName}」？仍被角色绑定的 Profile 需要先解除绑定。`}
        confirmLabel="删除"
        loading={deleteRuntimeMutation.isPending}
        onClose={() => setDeleteRuntimeName(null)}
        onConfirm={() => deleteRuntimeName && deleteRuntimeMutation.mutate(deleteRuntimeName)}
      />
      <ConfirmDialog
        open={Boolean(rollbackTarget)}
        title="回滚配置版本"
        message={rollbackTarget ? `确认将${rollbackTarget.kind === 'models' ? '模型配置' : 'Agent Runtime 配置'}回滚到 v${rollbackTarget.version}？系统会创建一个新版本并立即生效。` : ''}
        confirmLabel="确认回滚"
        tone="primary"
        loading={rollbackMutation.isPending}
        onClose={() => setRollbackTarget(null)}
        onConfirm={() => rollbackTarget && rollbackMutation.mutate(rollbackTarget)}
      />

      {modelsQuery.isError && (
        <div className="small dim"><AlertTriangle size={12} /> {describeError(modelsQuery.error)}</div>
      )}
      {models && profiles.length > 0 && (
        <div className="small dim">
          <Clock3 size={12} style={{ verticalAlign: -2, marginRight: 4 }} />
          当前模型配置 v{models.config_version || 0} · 已配置 {profiles.length} 个 Provider · 默认 {models.default_ref || models.default_profile}
        </div>
      )}
      <div className="small dim">
        <Cpu size={12} style={{ verticalAlign: -2, marginRight: 4 }} />
        <ShieldCheck size={12} style={{ verticalAlign: -2, marginRight: 4 }} />
        运行时替换不影响确定性核心：validator、executor、dedup、human approval、report template。
      </div>
      {models && profiles.length > 0 && Object.keys(models.roles).length > 0 && (
        <span className="sr-only">{fmtNumber(profiles.length)}</span>
      )}
    </div>
  );
}