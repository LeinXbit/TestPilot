import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { BookOpen, Database, FilePlus2, RefreshCw, Search, Sigma, Trash2, Upload } from 'lucide-react';
import { api } from '../api/endpoints';
import { describeError } from '../api/client';
import { queryKeys } from '../api/queryKeys';
import { fmtNumber, safeJson } from '../lib/format';
import { useDocumentTitle } from '../lib/hooks';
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
  StatTile,
  useToast,
} from '../components/ui';

export function KnowledgePage() {
  useDocumentTitle('知识库');
  const queryClient = useQueryClient();
  const { toast } = useToast();
  const [input, setInput] = useState('');
  const [searchTerm, setSearchTerm] = useState('');
  const [targetKey, setTargetKey] = useState('');
  const [addOpen, setAddOpen] = useState(false);
  const [title, setTitle] = useState('');
  const [scope, setScope] = useState('');
  const [content, setContent] = useState('');
  const [formError, setFormError] = useState('');
  const [deleteDoc, setDeleteDoc] = useState<{ id: number; title: string } | null>(null);

  const knowledgeQuery = useQuery({
    queryKey: queryKeys.system.knowledge,
    queryFn: ({ signal }) => api.system.knowledge(signal),
  });
  const searchQuery = useQuery({
    queryKey: queryKeys.system.search(`${searchTerm}|${targetKey}`),
    queryFn: ({ signal }) => api.system.searchKnowledge({ query: searchTerm, ...(targetKey ? { target_key: targetKey } : {}), top_k: 5 }, signal),
    enabled: Boolean(searchTerm),
    retry: false,
  });

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: queryKeys.system.knowledge });
    queryClient.invalidateQueries({ queryKey: queryKeys.system.status });
    queryClient.invalidateQueries({ queryKey: queryKeys.overview });
  };

  const createMutation = useMutation({
    mutationFn: () => {
      if (!title.trim()) throw new Error('请填写知识标题');
      if (!content.trim()) throw new Error('请填写知识内容');
      return api.system.createKnowledge({ title: title.trim(), content: content.trim(), scope: scope.trim() });
    },
    onSuccess: async () => {
      toast('知识文档已添加并完成索引', 'success');
      setAddOpen(false);
      setTitle('');
      setScope('');
      setContent('');
      setFormError('');
      refresh();
    },
    onError: (error) => setFormError(describeError(error)),
  });

  const deleteMutation = useMutation({
    mutationFn: (id: number) => api.system.deleteKnowledge(id),
    onSuccess: async () => {
      toast('知识文档已删除', 'success');
      setDeleteDoc(null);
      refresh();
    },
    onError: (error) => toast(`删除失败：${describeError(error)}`, 'danger'),
  });

  const reindexMutation = useMutation({
    mutationFn: () => api.system.reindexKnowledge(),
    onSuccess: () => {
      toast('知识库索引已重建', 'success');
      refresh();
    },
    onError: (error) => toast(`重建索引失败：${describeError(error)}`, 'danger'),
  });

  const data = knowledgeQuery.data;
  const stats = data?.stats;

  const submitSearch = () => {
    const value = input.trim();
    if (!value) return;
    setSearchTerm(value);
  };

  const loadFile = async (file: File | null) => {
    if (!file) return;
    if (file.size > 1024 * 1024) {
      setFormError('知识文件请控制在 1MB 以内');
      return;
    }
    try {
      const text = await file.text();
      setContent(text);
      if (!title.trim()) setTitle(file.name.replace(/\.(md|markdown|txt)$/i, ''));
      setFormError('');
    } catch (error) {
      setFormError(`读取文件失败：${describeError(error)}`);
    }
  };

  return (
    <div className="page">
      <PageHeader
        title="知识库"
        description="Agentic RAG 的证据库：上传业务规则、接口说明与验收标准，系统按 Markdown 标题分块并执行词法与向量混合检索。"
        actions={
          <>
            <Button
              variant="secondary"
              icon={<RefreshCw size={14} />}
              loading={reindexMutation.isPending}
              onClick={() => reindexMutation.mutate()}
            >
              重建索引
            </Button>
            <Button
              variant="primary"
              icon={<FilePlus2 size={14} />}
              onClick={() => {
                setFormError('');
                setAddOpen(true);
              }}
            >
              新增知识
            </Button>
          </>
        }
      />

      {knowledgeQuery.isLoading && <LoadingState label="正在加载知识库…" cards={3} />}
      {knowledgeQuery.isError && <ErrorState title="知识库加载失败" error={knowledgeQuery.error} onRetry={() => knowledgeQuery.refetch()} />}

      {data && stats && (
        <>
          <div className="stat-grid">
            <StatTile label="文档" value={stats.documents} hint="已索引文档" tone="info" icon={<BookOpen size={15} />} />
            <StatTile label="知识分块" value={fmtNumber(stats.chunks)} hint="按标题切分" tone="neutral" icon={<Database size={15} />} />
            <StatTile
              label="向量化分块"
              value={fmtNumber(stats.embedded_chunks)}
              hint={`${stats.embedding_provider} · ${stats.embedding_dim} 维`}
              tone={stats.embedded_chunks === stats.chunks ? 'success' : 'warning'}
              icon={<Sigma size={15} />}
            />
            <StatTile label="检索器" value={stats.vector_backend} hint={stats.retriever} tone="violet" />
            <StatTile label="Top-K" value={stats.top_k} hint={`最低分 ${stats.min_score}`} tone="neutral" />
            <StatTile label="RAG 轮次" value={stats.max_rounds} hint="证据不足时最多补检轮数" tone="neutral" />
          </div>

          <Panel title="检索测试" subtitle="调用与知识检索 Agent 相同的混合检索器，检查证据召回质量">
            <div className="row" style={{ gap: 8 }}>
              <div className="search-input" style={{ maxWidth: 'none', flex: 1 }}>
                <Search size={14} />
                <input
                  value={input}
                  onChange={(event) => setInput(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter') submitSearch();
                  }}
                  placeholder="输入查询，例如：取消订单的业务规则 / 越权访问应返回什么错误码"
                />
              </div>
              <input
                type="text"
                value={targetKey}
                onChange={(event) => setTargetKey(event.target.value)}
                placeholder="目标范围（可选）"
                style={{ width: 200 }}
              />
              <Button variant="primary" icon={<Search size={14} />} onClick={submitSearch} loading={searchQuery.isFetching} disabled={!input.trim()}>
                检索证据
              </Button>
            </div>

            {searchQuery.isError && (
              <div style={{ marginTop: 10 }}>
                <InlineNotice tone="danger" title="检索失败">{describeError(searchQuery.error)}</InlineNotice>
              </div>
            )}
            {searchQuery.isFetching && <div className="small dim" style={{ marginTop: 10 }}>正在检索证据…</div>}

            {searchQuery.isSuccess && (
              <div className="stack" style={{ marginTop: 12, gap: 8 }}>
                <div className="row-between">
                  <span className="small dim">
                    查询：<span className="mono">{searchQuery.data.query}</span> · 召回 {searchQuery.data.hits.length} 条
                  </span>
                  {searchQuery.data.target_key && <Badge tone="info">{searchQuery.data.target_key}</Badge>}
                </div>
                {searchQuery.data.hits.length === 0 && <EmptyState title="没有召回证据" description="尝试更具体的关键词，或确认知识库中已包含相关接口说明与业务规则。" />}
                {searchQuery.data.hits.map((hit, index) => (
                  <div className="doc-chunk" key={`${String(hit.chunk_key ?? index)}-${index}`}>
                    <div className="doc-chunk-head">
                      <div className="row" style={{ gap: 6 }}>
                        <span className="tag tone-info">#{index + 1}</span>
                        <span className="cell-main small">{String(hit.heading ?? hit.chunk_key ?? '知识片段')}</span>
                        {hit.source && <span className="tag">{String(hit.source)}</span>}
                      </div>
                      {hit.score !== undefined && (
                        <Badge tone="success" mono>
                          得分 {typeof hit.score === 'number' ? hit.score.toFixed(3) : String(hit.score)}
                        </Badge>
                      )}
                    </div>
                    <p>{String(hit.content ?? hit.text ?? safeJson(hit))}</p>
                  </div>
                ))}
              </div>
            )}
          </Panel>

          <div className="split-2">
            <Panel title={`知识文档（${data.documents.length}）`} subtitle="“自定义”文档可删除并按需重建索引；内置示例知识保持只读" flush>
              {data.documents.length === 0 ? (
                <EmptyState title="知识库为空" description="点击“新增知识”上传业务规则或接口说明后，文档会显示在这里。" />
              ) : (
                <div className="table-wrap">
                  <table className="data-table compact">
                    <thead>
                      <tr>
                        <th>文档</th>
                        <th>来源</th>
                        <th className="num">分块</th>
                        <th>摘要</th>
                        <th />
                      </tr>
                    </thead>
                    <tbody>
                      {data.documents.map((doc) => (
                        <tr key={doc.id}>
                          <td>
                            <div className="cell-main small">{doc.title || doc.name}</div>
                            <div className="cell-id">{doc.source || doc.name}</div>
                          </td>
                          <td>
                            <Badge tone={doc.editable ? 'info' : 'neutral'}>{doc.editable ? '自定义' : '内置示例'}</Badge>
                          </td>
                          <td className="num">{doc.chunks}</td>
                          <td className="mono small dim">{doc.sha256 ?? '—'}</td>
                          <td className="actions">
                            {doc.editable ? (
                              <Button
                                size="sm"
                                variant="ghost"
                                icon={<Trash2 size={12} />}
                                onClick={() => setDeleteDoc({ id: doc.id, title: doc.title || doc.name })}
                              >
                                删除
                              </Button>
                            ) : (
                              <span className="small dim">只读</span>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Panel>

            <Panel title="嵌入与向量配置" subtitle="向量存储与嵌入适配层（预留扩展点）">
              <dl className="kv-list">
                <div className="kv-row">
                  <dt>嵌入 Provider</dt>
                  <dd><Badge tone="info" mono>{stats.embedding_provider}</Badge></dd>
                </div>
                <div className="kv-row">
                  <dt>向量维度</dt>
                  <dd className="mono small">{stats.embedding_dim}</dd>
                </div>
                <div className="kv-row">
                  <dt>向量后端</dt>
                  <dd className="mono small">{stats.vector_backend}</dd>
                </div>
                <div className="kv-row">
                  <dt>检索器</dt>
                  <dd className="small">{stats.retriever}</dd>
                </div>
                <div className="kv-row">
                  <dt>RAG 策略</dt>
                  <dd className="small">top_k={stats.top_k} · min_score={stats.min_score} · max_rounds={stats.max_rounds}</dd>
                </div>
              </dl>
              <div className="small dim" style={{ marginTop: 10, lineHeight: 1.6 }}>
                知识检索 Agent 会执行“规划查询 → 混合召回 → 证据评分 → 证据不足时补检”的 Agentic RAG 流程。每条生成的测试用例都携带 <span className="code-inline">knowledge_refs</span> 证据引用，供评审与缺陷分析审计。
              </div>
            </Panel>
          </div>

          <Panel title={`知识分块预览（${data.chunks.length}）`} subtitle="按标题切分的知识片段预览">
            {data.chunks.length === 0 ? (
              <EmptyState title="没有知识分块" />
            ) : (
              <div className="target-grid">
                {data.chunks.slice(0, 24).map((chunk) => (
                  <div className="doc-chunk" key={chunk.chunk_key}>
                    <div className="doc-chunk-head">
                      <div className="row" style={{ gap: 6 }}>
                        <span className="tag tone-info">{chunk.chunk_key}</span>
                        {chunk.heading && <span className="small muted truncate" style={{ maxWidth: 180 }}>{chunk.heading}</span>}
                      </div>
                      <Badge tone={chunk.embedded ? 'success' : 'warning'}>{chunk.embedded ? '已向量化' : '仅词法'}</Badge>
                    </div>
                    <p>{chunk.content}</p>
                  </div>
                ))}
              </div>
            )}
            {data.chunks.length > 24 && (
              <div className="small dim" style={{ marginTop: 8 }}>
                仅展示前 24 个分块（共 {data.chunks.length} 个），可使用上方检索测试查询完整索引。
              </div>
            )}
          </Panel>
        </>
      )}

      <Modal
        open={addOpen}
        onClose={createMutation.isPending ? () => undefined : () => setAddOpen(false)}
        title="新增知识文档"
        subtitle="内容支持 Markdown，保存后立即分块并写入索引；将用于需求分析、测试设计与缺陷分析"
        size="lg"
        footer={
          <>
            <Button variant="ghost" onClick={() => setAddOpen(false)} disabled={createMutation.isPending}>取消</Button>
            <Button
              variant="primary"
              icon={<FilePlus2 size={13} />}
              loading={createMutation.isPending}
              onClick={() => createMutation.mutate()}
            >
              保存并索引
            </Button>
          </>
        }
      >
        <div className="stack">
          {formError && <InlineNotice tone="danger" title="无法保存">{formError}</InlineNotice>}
          <div className="field-grid">
            <Field label="知识标题" required hint="标题会写入索引；重复标题请先删除旧文档">
              <input value={title} onChange={(event) => setTitle(event.target.value)} placeholder="例如：订单退款业务规则" maxLength={120} />
            </Field>
            <Field label="适用目标（可选）" hint="填写目标标识后，检索时可按该范围过滤">
              <input value={scope} onChange={(event) => setScope(event.target.value)} placeholder="留空表示通用知识" maxLength={60} />
            </Field>
          </div>
          <Field label="从本地文件载入（可选）" hint="支持 .md / .markdown / .txt，最大 1MB；读取后仍可继续编辑">
            <label className="btn btn-secondary btn-sm" style={{ cursor: 'pointer', width: 'fit-content' }}>
              <Upload size={13} />
              <span>选择文件</span>
              <input
                type="file"
                accept=".md,.markdown,.txt"
                style={{ display: 'none' }}
                onChange={(event) => loadFile(event.target.files?.[0] ?? null)}
              />
            </label>
          </Field>
          <Field label="知识内容（Markdown）" required hint="使用 # / ## 标题组织内容，可获得更准确的分块与引用定位">
            <textarea
              rows={13}
              value={content}
              onChange={(event) => setContent(event.target.value)}
              placeholder={'# 业务规则\n\n## 取消订单\n- 只有待支付订单允许取消\n- 已支付订单需走退款流程'}
            />
          </Field>
        </div>
      </Modal>

      <ConfirmDialog
        open={Boolean(deleteDoc)}
        title="删除知识文档"
        message={`确认删除「${deleteDoc?.title ?? ''}」？该文档及其知识分块会从索引中移除，引用它的新测试任务将不再召回这些内容。`}
        confirmLabel="删除文档"
        loading={deleteMutation.isPending}
        onClose={() => setDeleteDoc(null)}
        onConfirm={() => deleteDoc && deleteMutation.mutate(deleteDoc.id)}
      />
    </div>
  );
}