import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Activity, CheckCircle2, FileJson, RefreshCw, ShieldCheck, WifiOff } from 'lucide-react';
import { api } from '../api/endpoints';
import { describeError } from '../api/client';
import { queryKeys } from '../api/queryKeys';
import { fmtNumber, fmtTime, safeJson } from '../lib/format';
import { useDocumentTitle } from '../lib/hooks';
import {
  Badge,
  Button,
  ErrorState,
  InlineNotice,
  JsonBlock,
  LoadingState,
  Modal,
  PageHeader,
  Panel,
  StatusPill,
} from '../components/ui';

export function SystemPage() {
  useDocumentTitle('System');
  const [rawOpen, setRawOpen] = useState(false);

  const statusQuery = useQuery({
    queryKey: queryKeys.system.status,
    queryFn: ({ signal }) => api.system.status(signal),
    refetchInterval: 30_000,
  });
  const status = statusQuery.data;

  return (
    <div className="page">
      <PageHeader
        title="System"
        description="部署与依赖诊断：LLM / Ollama 连通性、嵌入与向量后端、可选中间件、内置目标可达性、护栏参数与已接目标。"
        actions={
          <>
            <Button variant="secondary" icon={<RefreshCw size={14} />} onClick={() => statusQuery.refetch()}>
              Refresh
            </Button>
            {status && (
              <Button variant="secondary" icon={<FileJson size={14} />} onClick={() => setRawOpen(true)}>
                Raw status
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
            <InlineNotice tone="warning" title="LLM fallback notice">
              {status.llm.fallback_note}
            </InlineNotice>
          )}

          <div className="metric-grid">
            <div className="metric-box">
              <span>Application</span>
              <strong>
                {status.app.name} v{status.app.version}
              </strong>
            </div>
            <div className="metric-box">
              <span>LLM mode</span>
              <strong>{status.llm.provider}</strong>
            </div>
            <div className="metric-box">
              <span>Ollama</span>
              <strong>{status.llm.ollama.reachable ? (status.llm.ollama.model_available ? 'ready' : 'model missing') : 'unreachable'}</strong>
            </div>
            <div className="metric-box">
              <span>Knowledge chunks</span>
              <strong>{fmtNumber(status.knowledge.chunks)}</strong>
            </div>
            <div className="metric-box">
              <span>Embedded chunks</span>
              <strong>{fmtNumber(status.knowledge.embedded_chunks)}</strong>
            </div>
            <div className="metric-box">
              <span>Vector backend</span>
              <strong>{status.vector.backend}</strong>
            </div>
          </div>

          <div className="split-2">
            <Panel
              title="Language Model"
              subtitle="本地 Ollama 与 OpenAI-compatible API 均可作为 provider；离线 stub 仅用于自动化测试"
              actions={<Badge tone={status.llm.provider === 'stub' ? 'warning' : 'success'} mono>{status.llm.provider}</Badge>}
            >
              <dl className="kv-list">
                <div className="kv-row">
                  <dt>Mode / provider</dt>
                  <dd>
                    <span className="mono small">
                      {status.llm.mode} → {status.llm.provider}
                    </span>
                  </dd>
                </div>
                <div className="kv-row">
                  <dt>Active model</dt>
                  <dd className="mono small">{status.llm.model}</dd>
                </div>
                <div className="kv-row">
                  <dt>Configured</dt>
                  <dd>
                    <Badge tone={status.llm.configured ? 'success' : 'warning'}>{status.llm.configured ? 'yes' : 'no'}</Badge>
                  </dd>
                </div>
                <div className="kv-row">
                  <dt>Ollama URL</dt>
                  <dd className="mono small">{status.llm.ollama.url}</dd>
                </div>
                <div className="kv-row">
                  <dt>Ollama reachable</dt>
                  <dd>
                    <StatusPill tone={status.llm.ollama.reachable ? 'success' : 'danger'}>
                      {status.llm.ollama.reachable ? 'online' : 'offline'}
                    </StatusPill>
                  </dd>
                </div>
                <div className="kv-row">
                  <dt>Ollama model</dt>
                  <dd className="mono small">
                    {status.llm.ollama.model} · {status.llm.ollama.model_available ? 'available' : 'not found'}
                  </dd>
                </div>
                <div className="kv-row">
                  <dt>Installed models</dt>
                  <dd className="row" style={{ gap: 4 }}>
                    {(status.llm.ollama.models ?? []).length === 0 ? (
                      <span className="small dim">{status.llm.ollama.error ? status.llm.ollama.error : '—'}</span>
                    ) : (
                      status.llm.ollama.models.map((model) => (
                        <span className={`tag ${model === status.llm.ollama.model ? 'tone-info' : ''}`} key={model}>
                          {model}
                        </span>
                      ))
                    )}
                  </dd>
                </div>
              </dl>
            </Panel>

            <Panel title="Embedding & vector store" subtitle="默认本地哈希嵌入 + SQLite 向量；预留外部嵌入与向量库适配">
              <dl className="kv-list">
                <div className="kv-row">
                  <dt>Embedding provider</dt>
                  <dd className="mono small">{status.embedding.provider} · {status.embedding.dim}d</dd>
                </div>
                <div className="kv-row">
                  <dt>Embedding configured</dt>
                  <dd>
                    <Badge tone={status.embedding.configured ? 'success' : 'warning'}>{status.embedding.configured ? 'yes' : 'no'}</Badge>
                  </dd>
                </div>
                <div className="kv-row">
                  <dt>Vector backend</dt>
                  <dd className="mono small">{status.vector.backend}</dd>
                </div>
                <div className="kv-row">
                  <dt>Qdrant URL</dt>
                  <dd className="mono small">{status.vector.qdrant_url ?? '—'}</dd>
                </div>
                <div className="kv-row">
                  <dt>Collection</dt>
                  <dd className="mono small">{status.vector.collection ?? '—'}</dd>
                </div>
                <div className="kv-row">
                  <dt>Documents / chunks</dt>
                  <dd className="mono small">
                    {status.knowledge.documents} / {status.knowledge.chunks} ({status.knowledge.embedded_chunks} embedded)
                  </dd>
                </div>
              </dl>
            </Panel>
          </div>

          <div className="split-2">
            <Panel title="Targets reachability" subtitle="内置目标与服务健康探测" flush>
              <div className="table-wrap">
                <table className="data-table compact">
                  <thead>
                    <tr>
                      <th>Target</th>
                      <th>Base URL</th>
                      <th>Status</th>
                      <th>Detail</th>
                    </tr>
                  </thead>
                  <tbody>
                    {status.targets.map((target) => (
                      <tr key={target.key}>
                        <td>
                          <div className="cell-main small">{target.name}</div>
                          <div className="cell-id">{target.key}</div>
                        </td>
                        <td className="mono small">{target.base_url}</td>
                        <td>
                          <StatusPill tone={target.reachable ? 'success' : 'danger'}>
                            {target.reachable ? <CheckCircle2 size={11} /> : <WifiOff size={11} />}
                            {target.reachable ? 'reachable' : 'unreachable'}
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
              {status.configured_targets && status.configured_targets.length > 0 && (
                <div style={{ padding: 12, borderTop: '1px solid var(--border)' }}>
                  <div className="small dim" style={{ marginBottom: 6 }}>
                    Configured targets ({status.configured_targets.length})
                  </div>
                  <div className="row" style={{ gap: 6 }}>
                    {status.configured_targets.map((target) => (
                      <span className="tag" key={target.id}>
                        {target.name} · {target.environment} · {target.authorized ? 'authorized' : 'disabled'}
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </Panel>

            <Panel title="Middleware" subtitle="可选的向量库 / 缓存服务（Docker 镜像可替换本地依赖）" flush>
              <div className="table-wrap">
                <table className="data-table compact">
                  <thead>
                    <tr>
                      <th>Service</th>
                      <th>Endpoint</th>
                      <th>Status</th>
                      <th>Detail</th>
                    </tr>
                  </thead>
                  <tbody>
                    {status.middleware.map((item) => (
                      <tr key={item.name}>
                        <td>
                          <div className="cell-main small">{item.name}</div>
                          <div className="cell-id">{item.enabled ? 'enabled' : 'optional / disabled'}</div>
                        </td>
                        <td className="mono small">{item.url}</td>
                        <td>
                          <StatusPill tone={item.reachable ? 'success' : item.enabled ? 'danger' : 'muted'}>
                            {item.reachable ? 'online' : 'offline'}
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

          <Panel
            title="Guardrails & runtime limits"
            subtitle="小模型工作流依赖的结构化护栏与修复预算"
            actions={<ShieldCheck size={15} style={{ color: 'var(--green)' }} />}
          >
            <dl className="kv-list">
              {Object.entries(status.guardrails).map(([key, value]) => (
                <div className="kv-row" key={key}>
                  <dt className="mono">{key}</dt>
                  <dd>
                    {Array.isArray(value) ? (
                      <div className="row" style={{ gap: 4 }}>
                        {value.map((item) => (
                          <span className="tag" key={String(item)}>
                            {String(item)}
                          </span>
                        ))}
                      </div>
                    ) : (
                      <span className="mono small">{String(value)}</span>
                    )}
                  </dd>
                </div>
              ))}
            </dl>
            <div className="small dim" style={{ marginTop: 8 }}>
              <Activity size={12} style={{ verticalAlign: -2, marginRight: 4 }} />
              Last refreshed {fmtTime(statusQuery.dataUpdatedAt ? new Date(statusQuery.dataUpdatedAt).toISOString() : null)}
            </div>
          </Panel>
        </>
      )}

      <Modal open={rawOpen} onClose={() => setRawOpen(false)} title="System status JSON" subtitle={status ? `${status.app.name} v${status.app.version}` : ''} size="xl">
        {status ? <JsonBlock value={status} maxHeight={640} /> : <span className="dim small">{describeError(statusQuery.error) || safeJson({})}</span>}
      </Modal>
    </div>
  );
}