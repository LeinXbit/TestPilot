import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import {
  CheckCircle2,
  CircleAlert,
  ExternalLink,
  Eye,
  FolderKanban,
  Plus,
  Radio,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Trash2,
} from 'lucide-react';
import { api } from '../api/endpoints';
import { describeError } from '../api/client';
import { queryKeys } from '../api/queryKeys';
import type { BuiltinTarget, ConfiguredTarget, InspectorReport, TargetCreateInput } from '../api/types';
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

interface TargetFormState {
  name: string;
  adapter_type: 'openapi' | 'http';
  base_url: string;
  spec_url: string;
  auth_type: 'none' | 'bearer' | 'basic' | 'api_key';
  auth_token: string;
  auth_api_key: string;
  auth_username: string;
  auth_password: string;
  endpoints_text: string;
  description: string;
  environment: 'development' | 'testing' | 'staging' | 'production';
  timeout_s: string;
  allow_write: boolean;
  authorized: boolean;
}

const EMPTY_FORM: TargetFormState = {
  name: '',
  adapter_type: 'openapi',
  base_url: '',
  spec_url: '',
  auth_type: 'none',
  auth_token: '',
  auth_api_key: '',
  auth_username: '',
  auth_password: '',
  endpoints_text: '[{"method":"GET","path":"/health","description":"health probe","auth":"none"}]',
  description: '',
  environment: 'testing',
  timeout_s: '15',
  allow_write: false,
  authorized: false,
};

function buildAuthConfig(form: TargetFormState): Record<string, unknown> {
  if (form.auth_type === 'bearer' && form.auth_token.trim()) return { token: form.auth_token.trim() };
  if (form.auth_type === 'api_key') return { api_key: form.auth_api_key.trim() || undefined, header: 'X-API-Key' };
  if (form.auth_type === 'basic') return { username: form.auth_username.trim(), password: form.auth_password };
  return {};
}

function TargetInspector({ report }: { report: InspectorReport }) {
  return (
    <div className="inspector-result">
      <div className="row-between">
        <div className="row" style={{ gap: 6 }}>
          <StatusPill tone={report.ready ? 'success' : 'danger'}>{report.ready ? '就绪' : '有阻塞'}</StatusPill>
          <span className="small dim">{report.base_url}</span>
        </div>
        <span className="small dim">{fmtCompactTime(report.checked_at)}</span>
      </div>
      <div className="inspector-checks">
        {report.checks.map((check, index) => {
          const status = check.status ?? 'warn';
          const tone: Tone = status === 'pass' ? 'success' : status === 'fail' ? 'danger' : 'warning';
          return (
            <div className="inspector-check" key={`${check.id ?? index}`}>
              <span className="inspector-check-id">{check.label ?? check.name ?? check.id}</span>
              <Badge tone={tone}>{status}</Badge>
              <span className="muted" style={{ flex: 1 }}>
                {String(check.detail ?? check.message ?? '')}
              </span>
            </div>
          );
        })}
      </div>
      {report.blocking_reasons.length > 0 && (
        <div className="small" style={{ color: 'var(--red)' }}>
          屏蔽原因：{report.blocking_reasons.join('；')}
        </div>
      )}
    </div>
  );
}

function BuiltinTargetCard({
  target,
  liveReachable,
  inspecting,
  report,
  onInspect,
  onRun,
}: {
  target: BuiltinTarget;
  liveReachable?: boolean;
  inspecting: boolean;
  report?: InspectorReport;
  onInspect: () => void;
  onRun: () => void;
}) {
  return (
    <div className="target-card">
      <div className="target-card-head">
        <div>
          <div className="row" style={{ gap: 6 }}>
            <span className="target-name">{target.name}</span>
            <Badge tone="neutral" mono>
              可选示例
            </Badge>
            <Badge tone="info" mono>
              {target.key}
            </Badge>
          </div>
          <div className="target-url">{target.default_base_url}</div>
        </div>
        {liveReachable !== undefined && (
          <StatusPill tone={liveReachable ? 'success' : 'danger'}>{liveReachable ? '可达' : '不可达'}</StatusPill>
        )}
      </div>
      <p className="target-desc">{target.description}</p>
      <div className="target-meta">
        <span className="tag">{target.endpoints.length} 个端点</span>
        <span className="tag">{target.auth_scheme}</span>
        <span className="tag">{target.auth_header}</span>
        {(target.fixtures?.length ?? 0) > 0 && <span className="tag tone-info">{target.fixtures?.length} 个夹具</span>}
      </div>
      {report && <TargetInspector report={report} />}
      <div className="target-foot">
        <Button size="sm" variant="secondary" icon={<Eye size={13} />} loading={inspecting} onClick={onInspect}>
          检查环境
        </Button>
        <Button size="sm" variant="primary" icon={<Plus size={13} />} onClick={onRun}>
          新建测试项目
        </Button>
      </div>
    </div>
  );
}

function ConfiguredTargetCard({
  target,
  inspecting,
  report,
  onInspect,
  onRun,
  onToggleAuthorized,
  onToggleWrite,
  onDelete,
  toggling,
}: {
  target: ConfiguredTarget;
  inspecting: boolean;
  report?: InspectorReport;
  onInspect: () => void;
  onRun: () => void;
  onToggleAuthorized: () => void;
  onToggleWrite: () => void;
  onDelete: () => void;
  toggling: boolean;
}) {
  return (
    <div className="target-card">
      <div className="target-card-head">
        <div>
          <div className="row" style={{ gap: 6 }}>
            <span className="target-name">{target.name}</span>
            <Badge tone="violet" mono>
              {target.adapter_type.toUpperCase()}
            </Badge>
            <Badge tone={target.environment === 'production' ? 'danger' : 'neutral'}>{target.environment === 'production' ? '生产' : target.environment === 'staging' ? '预发' : target.environment === 'testing' ? '测试' : '开发'}</Badge>
          </div>
          <div className="target-url">{target.base_url}</div>
        </div>
        <StatusPill tone={target.authorized ? 'success' : 'muted'}>{target.authorized ? '已授权' : '未授权'}</StatusPill>
      </div>
      {target.description && <p className="target-desc">{target.description}</p>}
      <div className="target-meta">
        <span className="tag">{target.endpoint_count ?? target.endpoints?.length ?? 0} 个端点</span>
        <span className="tag">认证：{target.auth_type}</span>
        <span className="tag">超时 {target.timeout_s}s</span>
        <span className={`tag ${target.allow_write ? 'tone-warning' : ''}`}>{target.allow_write ? '允许写操作' : '只读'}</span>
        {target.spec_url && (
          <span className="tag" title={target.spec_url}>
            已关联 OpenAPI
          </span>
        )}
      </div>
      {report && <TargetInspector report={report} />}
      <div className="target-foot">
        <div className="row" style={{ gap: 4, flexWrap: 'wrap' }}>
          <Button size="sm" variant="secondary" icon={<Eye size={13} />} loading={inspecting} onClick={onInspect}>
            检查环境
          </Button>
          <Button size="sm" variant="ghost" icon={<ShieldCheck size={13} />} onClick={onToggleAuthorized} disabled={toggling}>
            {target.authorized ? '取消授权' : '授权使用'}
          </Button>
          <Button size="sm" variant="ghost" icon={<ShieldAlert size={13} />} onClick={onToggleWrite} disabled={toggling}>
            {target.allow_write ? '禁用写操作' : '允许写操作'}
          </Button>
          <Button size="sm" variant="ghost" icon={<Trash2 size={13} />} onClick={onDelete}>
            删除
          </Button>
        </div>
        <Button size="sm" variant="primary" icon={<Plus size={13} />} onClick={onRun} disabled={!target.authorized}>
          新建测试项目
        </Button>
      </div>
    </div>
  );
}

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
    let payload: TargetCreateInput;
    try {
      if (form.adapter_type === 'openapi') {
        if (!form.spec_url.trim()) return setFormError('OpenAPI 目标必须填写 spec_url');
        payload = {
          name: form.name.trim(),
          adapter_type: 'openapi',
          base_url: form.base_url.trim(),
          spec_url: form.spec_url.trim(),
          auth_type: form.auth_type,
          auth_config: buildAuthConfig(form),
          description: form.description.trim(),
          environment: form.environment,
          timeout_s: Number(form.timeout_s) || 15,
          allow_write: form.allow_write,
          authorized: form.authorized,
        };
      } else {
        let endpoints: unknown;
        try {
          endpoints = JSON.parse(form.endpoints_text);
        } catch {
          return setFormError('Endpoints JSON 格式不正确');
        }
        if (!Array.isArray(endpoints) || endpoints.length === 0) return setFormError('HTTP 目标至少需要一个 endpoint');
        payload = {
          name: form.name.trim(),
          adapter_type: 'http',
          base_url: form.base_url.trim(),
          auth_type: form.auth_type,
          auth_config: buildAuthConfig(form),
          endpoints: endpoints as TargetCreateInput['endpoints'],
          description: form.description.trim(),
          environment: form.environment,
          timeout_s: Number(form.timeout_s) || 15,
          allow_write: form.allow_write,
          authorized: form.authorized,
        };
      }
    } catch {
      return setFormError('表单内容不完整');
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
                onChange={(value) => setForm({ ...form, adapter_type: value as 'openapi' | 'http' })}
                options={[
                  { value: 'openapi', label: 'OpenAPI (自动导入接口)' },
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
            {form.adapter_type === 'openapi' ? (
              <Field label="OpenAPI 文档 URL / 服务端路径" required className="full" hint="支持 JSON / YAML 的 URL 或服务端本地文件路径">
                <input type="text" value={form.spec_url} onChange={(event) => setForm({ ...form, spec_url: event.target.value })} placeholder="https://your-service.example/openapi.json" />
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
                  { value: 'api_key', label: 'API Key 请求头' },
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
              <Field label="API key" className="full">
                <input type="password" value={form.auth_api_key} onChange={(event) => setForm({ ...form, auth_api_key: event.target.value })} autoComplete="new-password" />
              </Field>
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
            保存前不会对目标执行任何请求。OpenAPI 导入会在服务端解析 spec 并生成接口白名单，生产环境禁止开启写操作。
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