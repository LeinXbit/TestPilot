import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { Activity, CheckCircle2, FileJson, RefreshCw, Save, ShieldCheck, WifiOff } from 'lucide-react';
import { api } from '../api/endpoints';
import { describeError } from '../api/client';
import { queryKeys } from '../api/queryKeys';
import { fmtCompactTime, fmtNumber, fmtTime, safeJson } from '../lib/format';
import { useDocumentTitle } from '../lib/hooks';
import {
  Badge,
  Button,
  EmptyState,
  ErrorState,
  Field,
  InlineNotice,
  JsonBlock,
  LoadingState,
  Modal,
  PageHeader,
  Panel,
  StatusPill,
  useToast,
} from '../components/ui';

export function SystemPage() {
  useDocumentTitle('系统设置');
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { toast } = useToast();
  const [rawOpen, setRawOpen] = useState(false);
  const [hostsText, setHostsText] = useState('');
  const [hostsDirty, setHostsDirty] = useState(false);

  const statusQuery = useQuery({
    queryKey: queryKeys.system.status,
    queryFn: ({ signal }) => api.system.status(signal),
    refetchInterval: 30_000,
  });
  const settingsQuery = useQuery({
    queryKey: queryKeys.system.settings,
    queryFn: ({ signal }) => api.system.settings(signal),
  });
  const status = statusQuery.data;
  const settings = settingsQuery.data;

  useEffect(() => {
    if (!settings) return;
    setHostsText(settings.allowed_target_hosts.join('\n'));
    setHostsDirty(false);
  }, [settings]);

  const saveHostsMutation = useMutation({
    mutationFn: () => {
      const hosts = hostsText
        .split(/[\n,，]+/)
        .map((item) => item.trim().toLowerCase())
        .filter(Boolean);
      if (hosts.length === 0) throw new Error('至少保留一个主机名');
      return api.system.updateSettings({ allowed_target_hosts: hosts, note: '控制台更新' });
    },
    onSuccess: async () => {
      toast('系统设置已保存', 'success');
      setHostsDirty(false);
      await queryClient.invalidateQueries({ queryKey: queryKeys.system.settings });
      await queryClient.invalidateQueries({ queryKey: queryKeys.system.status });
    },
    onError: (error) => toast(`保存失败：${describeError(error)}`, 'danger'),
  });

  const ollamaState = status?.llm.ollama.enabled
    ? status.llm.ollama.reachable
      ? status.llm.ollama.model_available
        ? '可用'
        : '模型缺失'
      : '不可达'
    : '未启用（可选）';

  return (
    <div className="page">
      <PageHeader
        title="系统设置"
        description="检查当前启用的模型 Provider、向量与知识库依赖、已接入目标的连通性，并管理外部 MCP 访问白名单。未启用的可选依赖不会被当核心故障。"
        actions={
          <>
            <Button variant="secondary" icon={<RefreshCw size={14} />} onClick={() => { statusQuery.refetch(); settingsQuery.refetch(); }}>
              刷新
            </Button>
            {status && (
              <Button variant="secondary" icon={<FileJson size={14} />} onClick={() => setRawOpen(true)}>
                原始状态
              </Button>
            )}
          </>
        }
      />

      {statusQuery.isLoading && <LoadingState label="正在检查系统依赖…" cards={3} />}
      {statusQuery.isError && <ErrorState title="系统状态加载失败" error={statusQuery.error} onRetry={() => statusQuery.refetch()} />}

      {status && (
        <>
          {status.llm.fallback_note && (
            <InlineNotice tone={status.llm.configured ? 'info' : 'warning'} title={status.llm.configured ? '运行提示' : '需要配置模型'}>
              {status.llm.fallback_note}
              {!status.llm.configured && (
                <div style={{ marginTop: 6 }}>
                  <Button size="sm" variant="secondary" onClick={() => navigate('/runtimes')}>前往配置模型 Provider</Button>
                </div>
              )}
            </InlineNotice>
          )}

          <div className="metric-grid">
            <div className="metric-box">
              <span>应用版本</span>
              <strong>{status.app.name} v{status.app.version}</strong>
            </div>
            <div className="metric-box">
              <span>当前模型 Provider</span>
              <strong>{status.llm.provider} / {status.llm.profile ?? 'default'}</strong>
            </div>
            <div className="metric-box">
              <span>生效模型</span>
              <strong style={{ fontSize: 13 }}>{status.llm.model}</strong>
            </div>
            <div className="metric-box">
              <span>Ollama（可选）</span>
              <strong>{ollamaState}</strong>
            </div>
            <div className="metric-box">
              <span>知识文档 / 分块</span>
              <strong>{status.knowledge.documents} / {fmtNumber(status.knowledge.chunks)}</strong>
            </div>
            <div className="metric-box">
              <span>向量化分块</span>
              <strong>{fmtNumber(status.knowledge.embedded_chunks)}</strong>
            </div>
          </div>

          <div className="split-2">
            <Panel
              title="语言模型"
              subtitle="默认使用 OpenAI-compatible API；本地 Ollama 作为可选 Provider，未启用不影响健康状态"
              actions={
                <Button size="sm" variant="secondary" onClick={() => navigate('/runtimes')}>管理模型</Button>
              }
            >
              <dl className="kv-list">
                <div className="kv-row">
                  <dt>配置来源</dt>
                  <dd className="mono small">{status.llm.source ?? 'default'}{status.llm.profile ? ` · ${status.llm.profile}` : ''}</dd>
                </div>
                <div className="kv-row">
                  <dt>当前 Provider</dt>
                  <dd>
                    <Badge tone={status.llm.provider === 'stub' ? 'warning' : 'success'} mono>{status.llm.provider}</Badge>
                  </dd>
                </div>
                <div className="kv-row">
                  <dt>生效模型</dt>
                  <dd className="mono small">{status.llm.model}</dd>
                </div>
                <div className="kv-row">
                  <dt>模型就绪</dt>
                  <dd>
                    <Badge tone={status.llm.configured ? 'success' : 'warning'}>{status.llm.configured ? '已配置' : '未配置'}</Badge>
                  </dd>
                </div>
                <div className="kv-row">
                  <dt>Ollama 状态</dt>
                  <dd>
                    {status.llm.ollama.enabled ? (
                      <StatusPill tone={status.llm.ollama.reachable ? 'success' : 'danger'}>
                        {status.llm.ollama.reachable ? '在线' : '离线'}
                      </StatusPill>
                    ) : (
                      <Badge tone="neutral">未启用（可选）</Badge>
                    )}
                    <span className="small dim" style={{ marginLeft: 8 }}>{status.llm.ollama.detail}</span>
                  </dd>
                </div>
                <div className="kv-row">
                  <dt>Ollama 地址</dt>
                  <dd className="mono small">{status.llm.ollama.url}</dd>
                </div>
                {status.llm.ollama.enabled && (
                  <div className="kv-row">
                    <dt>Ollama 模型</dt>
                    <dd className="mono small">{status.llm.ollama.model} · {status.llm.ollama.model_available ? '可用' : '未找到'}</dd>
                  </div>
                )}
              </dl>
            </Panel>

            <Panel title="嵌入与向量存储" subtitle="默认本地哈希嵌入 + SQLite 向量；支持替换为外部嵌入与向量库">
              <dl className="kv-list">
                <div className="kv-row">
                  <dt>嵌入 Provider</dt>
                  <dd className="mono small">{status.embedding.provider} · {status.embedding.dim} 维</dd>
                </div>
                <div className="kv-row">
                  <dt>嵌入配置</dt>
                  <dd>
                    <Badge tone={status.embedding.configured ? 'success' : 'warning'}>{status.embedding.configured ? '已配置' : '未配置'}</Badge>
                  </dd>
                </div>
                <div className="kv-row">
                  <dt>向量后端</dt>
                  <dd className="mono small">{status.vector.backend}</dd>
                </div>
                <div className="kv-row">
                  <dt>Qdrant 地址</dt>
                  <dd className="mono small">{status.vector.qdrant_url ?? '—'}</dd>
                </div>
                <div className="kv-row">
                  <dt>Collection</dt>
                  <dd className="mono small">{status.vector.collection ?? '—'}</dd>
                </div>
                <div className="kv-row">
                  <dt>知识文档 / 分块</dt>
                  <dd className="mono small">{status.knowledge.documents} / {status.knowledge.chunks}（已向量化 {status.knowledge.embedded_chunks}）</dd>
                </div>
              </dl>
            </Panel>
          </div>

          <div className="split-2">
            <Panel
              title="已接入测试目标"
              subtitle="只探测你在“项目与测试目标”中显式接入并授权的目标；内置适配器仅作可选示例，不作为默认目标"
              actions={
                <Button size="sm" variant="secondary" onClick={() => navigate('/projects?tab=targets')}>管理测试目标</Button>
              }
              flush
            >
              {status.targets.length === 0 ? (
                <EmptyState
                  title="尚未接入测试目标"
                  description="接入你自己的 OpenAPI 文档、Base URL 或手动 HTTP 端点后，这里会显示连通性检查结果。"
                  action={<Button variant="primary" size="sm" onClick={() => navigate('/projects?tab=targets')}>接入测试目标</Button>}
                />
              ) : (
                <div className="table-wrap">
                  <table className="data-table compact">
                    <thead>
                      <tr>
                        <th>目标</th>
                        <th>Base URL</th>
                        <th>状态</th>
                        <th>说明</th>
                      </tr>
                    </thead>
                    <tbody>
                      {status.targets.map((target) => (
                        <tr key={target.key}>
                          <td>
                            <div className="cell-main small">{target.name}</div>
                            <div className="cell-id">{target.id ? `目标 #${target.id}` : target.key}</div>
                          </td>
                          <td className="mono small">{target.base_url}</td>
                          <td>
                            <StatusPill tone={target.reachable ? 'success' : target.authorized === false ? 'muted' : 'danger'}>
                              {target.reachable ? <CheckCircle2 size={11} /> : <WifiOff size={11} />}
                              {target.reachable ? '可达' : target.authorized === false ? '未授权' : '不可达'}
                            </StatusPill>
                          </td>
                          <td className="small dim" style={{ maxWidth: 260, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                            {target.detail ?? '—'}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Panel>

            <Panel title="可选中间件" subtitle="向量库 / 缓存服务；未启用时显示为可选，不计入核心故障" flush>
              <div className="table-wrap">
                <table className="data-table compact">
                  <thead>
                    <tr>
                      <th>服务</th>
                      <th>地址</th>
                      <th>状态</th>
                      <th>说明</th>
                    </tr>
                  </thead>
                  <tbody>
                    {status.middleware.map((item) => (
                      <tr key={item.name}>
                        <td>
                          <div className="cell-main small">{item.name}</div>
                          <div className="cell-id">{item.enabled ? '已启用' : '可选 / 未启用'}</div>
                        </td>
                        <td className="mono small">{item.url}</td>
                        <td>
                          <StatusPill tone={item.reachable ? 'success' : item.enabled ? 'danger' : 'muted'}>
                            {item.reachable ? '在线' : item.enabled ? '不可达' : '未启用'}
                          </StatusPill>
                        </td>
                        <td className="small dim">{item.detail ?? '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Panel>
          </div>

          <div className="split-2">
            <Panel
              title="外部 MCP 访问白名单"
              subtitle="仅约束外部 MCP 调用方通过 base_url 覆盖访问的主机；本地控制台添加测试目标不受此限制"
              actions={
                <Button
                  variant="primary"
                  size="sm"
                  icon={<Save size={13} />}
                  loading={saveHostsMutation.isPending}
                  disabled={!hostsDirty || !hostsText.trim()}
                  onClick={() => saveHostsMutation.mutate()}
                >
                  保存白名单
                </Button>
              }
            >
              {settingsQuery.isError && <InlineNotice tone="danger" title="设置加载失败">{describeError(settingsQuery.error)}</InlineNotice>}
              <div className="stack" style={{ gap: 8 }}>
                <Field label="允许的主机名（每行一个）" hint="当前默认来自环境变量；保存后生成新版本并立即生效">
                  <textarea
                    rows={5}
                    value={hostsText}
                    onChange={(event) => {
                      setHostsText(event.target.value);
                      setHostsDirty(true);
                    }}
                    placeholder={'127.0.0.1\nlocalhost'}
                  />
                </Field>
                {settings && (
                  <div className="small dim">
                    当前配置 v{settings.version || 0} · 环境变量默认：{settings.env_default_hosts.join('、') || '—'}
                  </div>
                )}
              </div>
            </Panel>

            <Panel
              title="护栏与运行限制"
              subtitle="小模型工作流依赖的结构化护栏与修复预算"
              actions={<ShieldCheck size={15} style={{ color: 'var(--green)' }} />}
            >
              <dl className="kv-list">
                {Object.entries(status.guardrails).map(([key, value]) => (
                  <div className="kv-row" key={key}>
                    <dt className="mono">{key}</dt>
                    <dd>
                      {Array.isArray(value) ? (
                        <div className="row" style={{ gap: 4, flexWrap: 'wrap' }}>
                          {value.map((item) => <span className="tag" key={String(item)}>{String(item)}</span>)}
                        </div>
                      ) : (
                        <span className="mono small">{String(value)}</span>
                      )}
                    </dd>
                  </div>
                ))}
              </dl>
            </Panel>
          </div>

          {settings && settings.versions.length > 0 && (
            <Panel title="系统设置版本" subtitle="每次保存都会保留版本，可核对变更记录" flush>
              <div className="table-wrap">
                <table className="data-table compact">
                  <thead>
                    <tr>
                      <th>版本</th>
                      <th>说明</th>
                      <th>状态</th>
                      <th>时间</th>
                    </tr>
                  </thead>
                  <tbody>
                    {settings.versions.slice(0, 6).map((item) => (
                      <tr key={item.version}>
                        <td className="mono">v{item.version}</td>
                        <td className="small">{item.summary || '—'}</td>
                        <td>{item.active ? <Badge tone="success">当前生效</Badge> : <Badge tone="neutral">历史</Badge>}</td>
                        <td className="small dim">{item.created_at ? fmtCompactTime(item.created_at) : '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Panel>
          )}

          <div className="small dim">
            <Activity size={12} style={{ verticalAlign: -2, marginRight: 4 }} />
            最近刷新：{fmtTime(statusQuery.dataUpdatedAt ? new Date(statusQuery.dataUpdatedAt).toISOString() : null)}
          </div>
        </>
      )}

      <Modal open={rawOpen} onClose={() => setRawOpen(false)} title="系统状态 JSON" subtitle={status ? `${status.app.name} v${status.app.version}` : ''} size="xl">
        {status ? <JsonBlock value={status} maxHeight={640} /> : <span className="dim small">{describeError(statusQuery.error) || safeJson({})}</span>}
      </Modal>
    </div>
  );
}