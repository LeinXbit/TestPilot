import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import {
  CheckCircle2,
  CircleAlert,
  ExternalLink,
  FolderKanban,
  Plus,
  Radio,
  RefreshCw,
} from 'lucide-react';
import { api } from '../api/endpoints';
import { describeError } from '../api/client';
import { queryKeys } from '../api/queryKeys';
import type { ConfiguredTarget, InspectorReport, TargetCreateInput } from '../api/types';
import { TASK_STATUS_LABEL, TASK_STATUS_TONE, NODE_LABEL, SEVERITY_TONE, type Tone } from '../lib/constants';
import { fmtCompactTime, fmtNumber, fmtPercentValue, shortId } from '../lib/format';
import { useDocumentTitle, useUrlParam } from '../lib/hooks';
import { NewRunModal } from '../components/NewRunModal';
import {
  Badge,
  Button,
  ConfirmDialog,
  EmptyState,
  ErrorState,
  Field,
  InlineNotice,
  LoadingState,
  Modal,
  PageHeader,
  Panel,
  SearchInput,
  Select,
  StatusPill,
  Tabs,
  useToast,
} from '../components/ui';

type RunPreset = { key?: string; id?: string } | null;

import {
  BuiltinTargetCard,
  ConfiguredTargetCard,
  EMPTY_FORM,
  buildAuthConfig,
  type TargetFormState,
} from '../components/TargetCards';

export function ProjectsTargetsPage() {
  useDocumentTitle('项目与测试目标');
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { toast } = useToast();
  const [tab, setTab] = useUrlParam('tab', 'projects');
  const [search, setSearch] = useState('');
  const [newRunOpen, setNewRunOpen] = useState(false);
  const [runPreset, setRunPreset] = useState<RunPreset>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [form, setForm] = useState<TargetFormState>(EMPTY_FORM);
  const [formError, setFormError] = useState('');
  const [inspectorKey, setInspectorKey] = useState('');
  const [inspectorData, setInspectorData] = useState<Record<string, InspectorReport>>({});
  const [deleteTarget, setDeleteTarget] = useState<ConfiguredTarget | null>(null);

  const tasksQuery = useQuery({
    queryKey: queryKeys.tasks.list({ limit: 100, with_stats: true }),
    queryFn: ({ signal }) => api.tasks.list({ limit: 100, with_stats: true }, signal),
    refetchInterval: (query) => (query.state.data?.items.some((task) => task.status === 'running') ? 3000 : false),
  });
  const targetsQuery = useQuery({
    queryKey: queryKeys.targets.all,
    queryFn: ({ signal }) => api.targets.list(signal),
    refetchInterval: 30_000,
  });
  const statusQuery = useQuery({
    queryKey: queryKeys.system.status,
    queryFn: ({ signal }) => api.system.status(signal),
    staleTime: 30_000,
    retry: false,
  });

  const createMutation = useMutation({
    mutationFn: (payload: TargetCreateInput) => api.targets.create(payload),
    onSuccess: async (target) => {
      await queryClient.invalidateQueries({ queryKey: queryKeys.targets.all });
      await queryClient.invalidateQueries({ queryKey: queryKeys.system.status });
      toast(`目标 ${target.name} 已接入`, 'success');
      setCreateOpen(false);
      setForm(EMPTY_FORM);
    },
  });

  const inspectMutation = useMutation({
    mutationFn: async (targetKey: string) => ({ targetKey, report: await api.targets.inspect(targetKey) }),
    onMutate: (targetKey) => setInspectorKey(targetKey),
    onSuccess: ({ targetKey, report }) => {
      setInspectorData((prev) => ({ ...prev, [targetKey]: report }));
      toast(report.ready ? `${report.name} 环境检查通过` : `${report.name} 存在阻塞项`, report.ready ? 'success' : 'warning');
    },
    onError: (error) => toast(`环境检查失败：${describeError(error)}`, 'danger'),
    onSettled: () => setInspectorKey(''),
  });

  const updateMutation = useMutation({
    mutationFn: ({ id, patch }: { id: string; patch: Record<string, unknown> }) => api.targets.update(id, patch),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: queryKeys.targets.all });
      await queryClient.invalidateQueries({ queryKey: queryKeys.system.status });
      toast('目标配置已更新', 'success');
    },
    onError: (error) => toast(`更新失败：${describeError(error)}`, 'danger'),
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => api.targets.remove(id),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: queryKeys.targets.all });
      await queryClient.invalidateQueries({ queryKey: queryKeys.system.status });
      toast('目标已删除', 'success');
      setDeleteTarget(null);
    },
    onError: (error) => toast(`删除失败：${describeError(error)}`, 'danger'),
  });

  const tasks = tasksQuery.data?.items ?? [];
  const targets = targetsQuery.data;

  const filteredTasks = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return tasks;
    return tasks.filter((task) =>
      [task.title, task.id, task.target_key, task.target_name ?? '', task.model_name, task.status].some((value) =>
        String(value).toLowerCase().includes(q),
      ),
    );
  }, [tasks, search]);

  const openRunFor = (preset: RunPreset) => {
    setRunPreset(preset);
    setNewRunOpen(true);
  };

  const reachableByKey = useMemo(() => {
    const map = new Map<string, boolean>();
    for (const target of statusQuery.data?.targets ?? []) map.set(target.key, target.reachable);
    return map;
  }, [statusQuery.data]);

  const submitTarget = () => {
    setFormError('');
    if (!form.name.trim()) return setFormError('请填写目标名称');
    if (!form.base_url.trim()) return setFormError('请填写 base_url');
    let variables: Record<string, string> = {};
    if (form.variables_text.trim()) {
      try {
        const parsedVariables = JSON.parse(form.variables_text);
        if (!parsedVariables || typeof parsedVariables !== 'object' || Array.isArray(parsedVariables)) {
          return setFormError('目标变量必须是 JSON 对象（字符串 -> 字符串）');
        }
        variables = Object.fromEntries(
          Object.entries(parsedVariables as Record<string, unknown>).map(([key, value]) => [key, value == null ? '' : String(value)]),
        );
      } catch {
        return setFormError('目标变量 JSON 格式不正确');
      }
    }
    const basePayload: TargetCreateInput = {
      name: form.name.trim(),
      adapter_type: form.adapter_type,
      base_url: form.base_url.trim(),
      auth_type: form.auth_type,
      auth_config: buildAuthConfig(form),
      variables,
      description: form.description.trim(),
      environment: form.environment,
      timeout_s: Number(form.timeout_s) || 15,
      allow_write: form.allow_write,
      authorized: form.authorized,
    };
    let payload: TargetCreateInput;
    if (form.adapter_type === 'http') {
      let endpoints: unknown;
      try {
        endpoints = JSON.parse(form.endpoints_text);
      } catch {
        return setFormError('Endpoints JSON 格式不正确');
      }
      if (!Array.isArray(endpoints) || endpoints.length === 0) return setFormError('HTTP 目标至少需要一个 endpoint');
      payload = { ...basePayload, endpoints: endpoints as TargetCreateInput['endpoints'] };
    } else {
      if (!form.spec_url.trim()) {
        return setFormError(form.adapter_type === 'postman' ? 'Postman Collection 目标必须填写 Collection JSON 路径或 URL' : 'OpenAPI 目标必须填写 spec_url');
      }
      payload = { ...basePayload, spec_url: form.spec_url.trim() };
    }
    createMutation.mutate(payload, { onError: (error) => setFormError(describeError(error)) });
  };

  return (
    <div className="page">
      <PageHeader
        title="项目与测试目标"
        description="项目是按任务隔离的测试工作区（需求、用例、执行、报告同源）；测试目标可插拔，支持 OpenAPI 导入或手工 HTTP 目录。内置适配器仅作可选示例，不会作为默认目标。"
        actions={
          <>
            <Button variant="secondary" icon={<Plus size={14} />} onClick={() => setCreateOpen(true)}>
              接入测试目标
            </Button>
            <Button variant="primary" icon={<Plus size={14} />} onClick={() => openRunFor(null)}>
              新建测试项目
            </Button>
          </>
        }
      />

      <Tabs
        value={tab}
        onChange={setTab}
        tabs={[
          { value: 'projects', label: '测试项目', count: tasksQuery.data?.total ?? tasks.length },
          {
            value: 'targets',
            label: '测试目标',
            count: (targets?.builtin.length ?? 0) + (targets?.configured.length ?? 0),
          },
        ]}
      />

      {tab === 'projects' && (
        <>
          <Panel
            flush
            title="工作区项目"
            subtitle="Web 与 MCP 共享同一项目存储与运行产物"
            actions={
              <>
                <SearchInput value={search} onChange={setSearch} placeholder="搜索标题 / ID / 目标 / 模型…" />
                <Button size="sm" variant="ghost" icon={<RefreshCw size={13} />} onClick={() => tasksQuery.refetch()}>
                  刷新
                </Button>
              </>
            }
          >
            {tasksQuery.isLoading && <LoadingState label="正在加载项目…" cards={2} />}
            {tasksQuery.isError && <div style={{ padding: 12 }}><ErrorState error={tasksQuery.error} onRetry={() => tasksQuery.refetch()} /></div>}
            {!tasksQuery.isLoading && !tasksQuery.isError && filteredTasks.length === 0 && (
              <EmptyState
                icon={<FolderKanban size={20} />}
                title={tasks.length === 0 ? '还没有测试项目' : '没有匹配的项目'}
                description={tasks.length === 0 ? '创建一个测试项目并接入需求文档，即可启动完整的测试闭环。' : '尝试调整搜索关键字。'}
                action={
                  tasks.length === 0 ? (
                    <Button variant="primary" icon={<Plus size={13} />} onClick={() => openRunFor(null)}>
                      新建测试项目
                    </Button>
                  ) : undefined
                }
              />
            )}
            {filteredTasks.length > 0 && (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>项目</th>
                      <th>测试目标</th>
                      <th>模型</th>
                      <th>状态</th>
                      <th>当前 / 最后阶段</th>
                      <th className="num">用例</th>
                      <th className="num">覆盖率</th>
                      <th className="num">已执行</th>
                      <th className="num">通过 / 失败</th>
                      <th className="num">缺陷</th>
                      <th>更新时间</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {filteredTasks.map((task) => {
                      const stats = task.stats ?? {};
                      const defects = Number(stats.defects ?? 0);
                      const severity = (stats.defect_severity ?? {}) as Record<string, number>;
                      const topSeverity = (['critical', 'high', 'medium', 'low'] as const).find((level) => (severity[level] ?? 0) > 0);
                      return (
                        <tr className="clickable" key={task.id} onClick={() => navigate(`/runs/${task.id}`)}>
                          <td>
                            <div className="cell-main" style={{ maxWidth: 280, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                              {task.title}
                            </div>
                            <div className="cell-id">{shortId(task.id, 12)}</div>
                          </td>
                          <td>
                            <div className="small nowrap-ellipsis" style={{ maxWidth: 150 }} title={task.target_name || task.target_key}>
                              {task.target_name || task.target_key}
                            </div>
                            <div className="cell-id nowrap-ellipsis" style={{ maxWidth: 150 }} title={task.target_id ? `tgt:${shortId(task.target_id)}` : task.target_key}>
                              {task.target_id ? `tgt:${shortId(task.target_id)}` : task.target_key}
                            </div>
                          </td>
                          <td>
                            <span className="mono small nowrap-ellipsis" style={{ display: 'block', maxWidth: 170 }} title={task.model_name || 'default'}>
                              {task.model_name || 'default'}
                            </span>
                          </td>
                          <td>
                            <StatusPill tone={TASK_STATUS_TONE[task.status] ?? 'neutral'} pulse={task.status === 'running'}>
                              {TASK_STATUS_LABEL[task.status] ?? task.status}
                            </StatusPill>
                          </td>
                          <td className="small dim">{task.current_node ? NODE_LABEL[task.current_node] ?? task.current_node : '—'}</td>
                          <td className="num">{Number(stats.cases_total ?? 0)}</td>
                          <td className="num">
                            {stats.requirement_coverage !== undefined ? fmtPercentValue(Number(stats.requirement_coverage) * 100, 0) : '—'}
                          </td>
                          <td className="num">{Number(stats.executed ?? 0)}</td>
                          <td className="num">
                            <span style={{ color: 'var(--green)' }}>{Number(stats.passed ?? 0)}</span>
                            <span className="dim"> / </span>
                            <span style={{ color: Number(stats.failed ?? 0) > 0 ? 'var(--red)' : undefined }}>{Number(stats.failed ?? 0)}</span>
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
                          <td className="small dim nowrap-ellipsis" style={{ maxWidth: 110 }} title={fmtCompactTime(task.updated_at)}>{fmtCompactTime(task.updated_at)}</td>
                          <td className="actions">
                            <Button
                              size="sm"
                              variant="ghost"
                              icon={<ExternalLink size={12} />}
                              onClick={(event) => {
                                event.stopPropagation();
                                navigate(task.status === 'waiting_review' ? `/cases?task=${task.id}` : `/runs/${task.id}`);
                              }}
                            >
                              {task.status === 'waiting_review' ? '审核用例' : '打开'}
                            </Button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>
        </>
      )}

      {tab === 'targets' && (
        <>
          {targetsQuery.isLoading && <LoadingState label="正在加载目标目录…" cards={2} />}
          {targetsQuery.isError && <ErrorState title="目标目录加载失败" error={targetsQuery.error} onRetry={() => targetsQuery.refetch()} />}
          {targets && (
            <>
              <Panel
                title="已接入的测试目标"
                subtitle="由你显式接入的可插拔测试对象（OpenAPI 导入或手工接口目录）；支持授权、写操作开关与环境检查"
                actions={
                  <Button size="sm" variant="primary" icon={<Plus size={13} />} onClick={() => setCreateOpen(true)}>
                    接入测试目标
                  </Button>
                }
              >
                {targets.configured.length === 0 ? (
                  <EmptyState
                    icon={<Radio size={20} />}
                    title="尚未接入自己的测试目标"
                    description="接入一个 OpenAPI 文档或手工 HTTP 接口目录，即可用于测试设计、执行与缺陷分析。陌生环境下先从你的实际服务开始。"
                    action={
                      <Button variant="primary" icon={<Plus size={13} />} onClick={() => setCreateOpen(true)}>
                        接入测试目标
                      </Button>
                    }
                  />
                ) : (
                  <div className="target-grid">
                    {targets.configured.map((target) => (
                      <ConfiguredTargetCard
                        key={target.id}
                        target={target}
                        inspecting={inspectorKey === target.adapter_key}
                        report={inspectorData[target.adapter_key]}
                        onInspect={() => inspectMutation.mutate(target.adapter_key)}
                        onRun={() => openRunFor({ id: target.id })}
                        toggling={updateMutation.isPending}
                        onToggleAuthorized={() =>
                          updateMutation.mutate({ id: target.id, patch: { authorized: !target.authorized } })
                        }
                        onToggleWrite={() =>
                          updateMutation.mutate({ id: target.id, patch: { allow_write: !target.allow_write } })
                        }
                        onDelete={() => setDeleteTarget(target)}
                      />
                    ))}
                  </div>
                )}
              </Panel>

              <Panel
                title="可选示例适配器"
                subtitle="随项目提供的演示与回归夹具，包含接口目录、夹具与鉴权策略；仅在显式选择后参与测试，不会作为默认目标"
                actions={
                  <Button size="sm" variant="ghost" icon={<RefreshCw size={13} />} onClick={() => targetsQuery.refetch()}>
                    刷新
                  </Button>
                }
              >
                <div className="target-grid">
                  {targets.builtin.map((target) => (
                    <BuiltinTargetCard
                      key={target.key}
                      target={target}
                      liveReachable={reachableByKey.get(target.key)}
                      inspecting={inspectorKey === target.key}
                      report={inspectorData[target.key]}
                      onInspect={() => inspectMutation.mutate(target.key)}
                      onRun={() => openRunFor({ key: target.key })}
                    />
                  ))}
                </div>
              </Panel>
            </>
          )}
        </>
      )}

      <Modal
        open={createOpen}
        onClose={createMutation.isPending ? () => undefined : () => setCreateOpen(false)}
        title="接入测试目标"
        subtitle="将外部服务接入为 TestPilot 可插拔测试对象"
        size="lg"
        footer={
          <>
            <Button variant="ghost" onClick={() => setCreateOpen(false)} disabled={createMutation.isPending}>
              取消
            </Button>
            <Button variant="primary" loading={createMutation.isPending} onClick={submitTarget}>
              保存目标
            </Button>
          </>
        }
      >
        <div className="stack">
          {formError && <InlineNotice tone="danger" title="无法接入目标">{formError}</InlineNotice>}
          <div className="field-grid">
            <Field label="目标名称" required className="full">
              <input type="text" value={form.name} onChange={(event) => setForm({ ...form, name: event.target.value })} placeholder="例如：订单服务 API" />
            </Field>
            <Field label="适配器类型" required>
              <Select
                value={form.adapter_type}
                onChange={(value) => setForm({ ...form, adapter_type: value as 'openapi' | 'postman' | 'http' })}
                options={[
                  { value: 'openapi', label: 'OpenAPI (自动导入接口)' },
                  { value: 'postman', label: 'Postman Collection v2.1' },
                  { value: 'http', label: 'HTTP (手工接口目录)' },
                ]}
              />
            </Field>
            <Field label="环境" required>
              <Select
                value={form.environment}
                onChange={(value) => setForm({ ...form, environment: value as TargetFormState['environment'] })}
                options={[
                  { value: 'development', label: '开发环境' },
                  { value: 'testing', label: '测试环境' },
                  { value: 'staging', label: '预发环境' },
                  { value: 'production', label: '生产环境' },
                ]}
              />
            </Field>
            <Field label="Base URL" required className="full">
              <input type="url" value={form.base_url} onChange={(event) => setForm({ ...form, base_url: event.target.value })} placeholder="http://127.0.0.1:8010" />
            </Field>
            {form.adapter_type !== 'http' ? (
              <Field
                label={form.adapter_type === 'postman' ? 'Postman Collection JSON URL / 服务端路径' : 'OpenAPI 文档 URL / 服务端路径'}
                required
                className="full"
                hint={form.adapter_type === 'postman' ? '支持 Postman Collection v2.1 JSON 的 URL 或服务端本地文件路径（沿用允许目录/符号链接/SSRF 安全限制）' : '支持 JSON / YAML 的 URL 或服务端本地文件路径'}
              >
                <input type="text" value={form.spec_url} onChange={(event) => setForm({ ...form, spec_url: event.target.value })} placeholder={form.adapter_type === 'postman' ? 'https://your-service.example/collection.json' : 'https://your-service.example/openapi.json'} />
              </Field>
            ) : (
              <Field label="Endpoints JSON" required className="full" hint='数组元素形如 {"method":"GET","path":"/health","description":"...","auth":"none"}'>
                <textarea rows={5} value={form.endpoints_text} onChange={(event) => setForm({ ...form, endpoints_text: event.target.value })} style={{ fontFamily: 'var(--font-mono)', fontSize: 11 }} />
              </Field>
            )}
            <Field label="认证方式">
              <Select
                value={form.auth_type}
                onChange={(value) => setForm({ ...form, auth_type: value as TargetFormState['auth_type'] })}
                options={[
                  { value: 'none', label: '无需认证' },
                  { value: 'bearer', label: 'Bearer Token' },
                  { value: 'api_key', label: 'API Key' },
                  { value: 'basic', label: 'Basic 认证' },
                ]}
              />
            </Field>
            <Field label="超时（秒）" hint="1 – 120 秒">
              <input type="number" min={1} max={120} value={form.timeout_s} onChange={(event) => setForm({ ...form, timeout_s: event.target.value })} />
            </Field>
            {form.auth_type === 'bearer' && (
              <Field label="Bearer token" className="full" hint="凭据仅存储在本地数据库，接口返回时会脱敏">
                <input type="password" value={form.auth_token} onChange={(event) => setForm({ ...form, auth_token: event.target.value })} autoComplete="new-password" />
              </Field>
            )}
            {form.auth_type === 'api_key' && (
              <>
                <Field label="API key 位置" className="full" hint="请求头 / 查询参数 / Cookie；执行器与 Agent 夹具目录会据此给出占位符位置">
                  <Select
                    value={form.auth_api_key_location}
                    onChange={(value) => setForm({
                      ...form,
                      auth_api_key_location: value as TargetFormState['auth_api_key_location'],
                      auth_api_key_name: value === 'header' ? 'X-API-Key' : 'api_key',
                    })}
                    options={[
                      { value: 'header', label: '请求头 (Header)' },
                      { value: 'query', label: '查询参数 (Query)' },
                      { value: 'cookie', label: 'Cookie' },
                    ]}
                  />
                </Field>
                <Field label="API key 参数名" className="full" hint="例如 X-API-Key、api_key 或 session_id">
                  <input type="text" value={form.auth_api_key_name} onChange={(event) => setForm({ ...form, auth_api_key_name: event.target.value })} autoComplete="off" />
                </Field>
                <Field label="API key" className="full" hint="凭据仅存储在本地数据库，接口返回时会脱敏">
                  <input type="password" value={form.auth_api_key} onChange={(event) => setForm({ ...form, auth_api_key: event.target.value })} autoComplete="new-password" />
                </Field>
              </>
            )}
            {form.auth_type === 'basic' && (
              <>
                <Field label="用户名">
                  <input type="text" value={form.auth_username} onChange={(event) => setForm({ ...form, auth_username: event.target.value })} autoComplete="off" />
                </Field>
                <Field label="密码">
                  <input type="password" value={form.auth_password} onChange={(event) => setForm({ ...form, auth_password: event.target.value })} autoComplete="new-password" />
                </Field>
              </>
            )}
            <Field label="目标变量（可选）" className="full" hint='JSON 对象，用例中通过 {{var:变量名}} 引用；名称匹配 [A-Za-z_][A-Za-z0-9_]*，值加密存储并按敏感名脱敏'>
              <textarea rows={3} value={form.variables_text} onChange={(event) => setForm({ ...form, variables_text: event.target.value })} placeholder='{"tenant_id":"demo"}' style={{ fontFamily: 'var(--font-mono)', fontSize: 11 }} />
            </Field>
            <Field label="描述" className="full">
              <input type="text" value={form.description} onChange={(event) => setForm({ ...form, description: event.target.value })} placeholder="可选：目标用途与测试范围说明" />
            </Field>
            <label className="checkbox-row">
              <input type="checkbox" checked={form.authorized} onChange={(event) => setForm({ ...form, authorized: event.target.checked })} />
              <span>我确认已获得对该目标执行测试的授权</span>
            </label>
            <label className="checkbox-row">
              <input type="checkbox" checked={form.allow_write} onChange={(event) => setForm({ ...form, allow_write: event.target.checked })} />
              <span>允许写操作（POST / PUT / PATCH / DELETE）</span>
            </label>
          </div>
          <InlineNotice tone="info">
            保存前不会对目标执行任何请求。OpenAPI / Postman 导入会在服务端解析文档并生成接口白名单，生产环境禁止开启写操作。
          </InlineNotice>
        </div>
      </Modal>

      <ConfirmDialog
        open={deleteTarget !== null}
        title="删除目标"
        message={
          <>
            确认删除 <strong>{deleteTarget?.name}</strong>？该目标将从可插拔目录中移除，历史项目不受影响。
          </>
        }
        confirmLabel="删除目标"
        loading={deleteMutation.isPending}
        onConfirm={() => deleteTarget && deleteMutation.mutate(deleteTarget.id)}
        onClose={() => setDeleteTarget(null)}
      >
        {deleteTarget && (
          <div className="notice notice-warning" style={{ marginTop: 10 }}>
            <div className="notice-body">
              <div>
                <CircleAlert size={13} style={{ verticalAlign: -2, marginRight: 4 }} />
                依赖此目标的自动化任务或脚本引用 <span className="code-inline">{deleteTarget.adapter_key}</span> 后将无法解析。
              </div>
            </div>
          </div>
        )}
      </ConfirmDialog>

      <NewRunModal
        open={newRunOpen}
        onClose={() => setNewRunOpen(false)}
        initialTargetKey={runPreset?.key}
        initialTargetId={runPreset?.id}
      />
      {tasksQuery.data && (
        <div className="small dim">
          <CheckCircle2 size={12} style={{ verticalAlign: -2, marginRight: 4 }} />
          {fmtNumber(tasksQuery.data.total)} 个项目 · Web 与 MCP 共享同一工作区
        </div>
      )}
    </div>
  );
}