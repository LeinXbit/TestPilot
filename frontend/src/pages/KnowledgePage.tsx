import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { BookOpen, Database, RefreshCw, Search, Sigma } from 'lucide-react';
import { api } from '../api/endpoints';
import { describeError } from '../api/client';
import { queryKeys } from '../api/queryKeys';
import { fmtNumber, safeJson } from '../lib/format';
import { useDocumentTitle } from '../lib/hooks';
import {
  Badge,
  Button,
  EmptyState,
  ErrorState,
  InlineNotice,
  LoadingState,
  PageHeader,
  Panel,
  StatTile,
} from '../components/ui';

export function KnowledgePage() {
  useDocumentTitle('Knowledge Base');
  const [input, setInput] = useState('');
  const [searchTerm, setSearchTerm] = useState('');
  const [targetKey, setTargetKey] = useState('');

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

  const data = knowledgeQuery.data;
  const stats = data?.stats;

  const baseName = (value?: string | null) => {
    if (!value) return '—';
    const parts = value.split(/[\\/]/).filter(Boolean);
    return parts[parts.length - 1] ?? value;
  };

  const submitSearch = () => {
    const value = input.trim();
    if (!value) return;
    setSearchTerm(value);
  };

  return (
    <div className="page">
      <PageHeader
        title="Knowledge Base"
        description="Agentic RAG 的证据库：目标 OpenAPI 规范、业务规则与夹具说明按 Markdown 标题分块并混合检索（词法 + 向量）。"
        actions={
          <Button variant="secondary" icon={<RefreshCw size={14} />} onClick={() => knowledgeQuery.refetch()}>
            Refresh
          </Button>
        }
      />

      {knowledgeQuery.isLoading && <LoadingState label="正在加载知识库…" cards={3} />}
      {knowledgeQuery.isError && <ErrorState title="知识库加载失败" error={knowledgeQuery.error} onRetry={() => knowledgeQuery.refetch()} />}

      {data && stats && (
        <>
          <div className="stat-grid">
            <StatTile label="Documents" value={stats.documents} hint="indexed source documents" tone="info" icon={<BookOpen size={15} />} />
            <StatTile label="Chunks" value={fmtNumber(stats.chunks)} hint="heading-aware markdown chunks" tone="neutral" icon={<Database size={15} />} />
            <StatTile
              label="Embedded"
              value={fmtNumber(stats.embedded_chunks)}
              hint={`${stats.embedding_provider} · ${stats.embedding_dim}d`}
              tone={stats.embedded_chunks === stats.chunks ? 'success' : 'warning'}
              icon={<Sigma size={15} />}
            />
            <StatTile label="Retriever" value={stats.vector_backend} hint={stats.retriever} tone="violet" />
            <StatTile label="Top-K" value={stats.top_k} hint={`min score ${stats.min_score}`} tone="neutral" />
            <StatTile label="RAG rounds" value={stats.max_rounds} hint="max evidence refinement rounds" tone="neutral" />
          </div>

          <Panel title="Retrieval playground" subtitle="直接调用与 Knowledge Agent 相同的混合检索器，检查证据召回质量">
            <div className="row" style={{ gap: 8 }}>
              <div className="search-input" style={{ maxWidth: 'none', flex: 1 }}>
                <Search size={14} />
                <input
                  value={input}
                  onChange={(event) => setInput(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter') submitSearch();
                  }}
                  placeholder="输入查询，例如：取消订单的业务规则 / 越权访问应该返回什么错误码"
                />
              </div>
              <input
                type="text"
                value={targetKey}
                onChange={(event) => setTargetKey(event.target.value)}
                placeholder="target_key（可选，如 mock_shop）"
                style={{ width: 220 }}
              />
              <Button variant="primary" icon={<Search size={14} />} onClick={submitSearch} loading={searchQuery.isFetching} disabled={!input.trim()}>
                Search evidence
              </Button>
            </div>

            {searchQuery.isError && <div style={{ marginTop: 10 }}><InlineNotice tone="danger" title="检索失败">{describeError(searchQuery.error)}</InlineNotice></div>}

            {searchQuery.isFetching && <div className="small dim" style={{ marginTop: 10 }}>正在检索证据…</div>}

            {searchQuery.isSuccess && (
              <div className="stack" style={{ marginTop: 12, gap: 8 }}>
                <div className="row-between">
                  <span className="small dim">
                    Query: <span className="mono">{searchQuery.data.query}</span> · {searchQuery.data.hits.length} hits
                  </span>
                  {searchQuery.data.target_key && <Badge tone="info">{searchQuery.data.target_key}</Badge>}
                </div>
                {searchQuery.data.hits.length === 0 && <EmptyState title="没有召回证据" description="尝试更具体的关键词，或确认知识库中已包含目标规范与业务规则。" />}
                {searchQuery.data.hits.map((hit, index) => (
                  <div className="doc-chunk" key={`${String(hit.chunk_key ?? index)}-${index}`}>
                    <div className="doc-chunk-head">
                      <div className="row" style={{ gap: 6 }}>
                        <span className="tag tone-info">#{index + 1}</span>
                        <span className="cell-main small">{String(hit.heading ?? hit.chunk_key ?? 'chunk')}</span>
                        {hit.source && <span className="tag">{String(hit.source)}</span>}
                      </div>
                      {hit.score !== undefined && (
                        <Badge tone="success" mono>
                          score {typeof hit.score === 'number' ? hit.score.toFixed(3) : String(hit.score)}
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
            <Panel title={`Indexed documents (${data.documents.length})`} subtitle="知识库文档及切块统计" flush>
              {data.documents.length === 0 ? (
                <EmptyState title="知识库为空" description="索引源文件后文档会显示在这里。" />
              ) : (
                <div className="table-wrap">
                  <table className="data-table compact">
                    <thead>
                      <tr>
                        <th>Document</th>
                        <th>Source</th>
                        <th className="num">Chars</th>
                        <th className="num">Chunks</th>
                        <th>SHA</th>
                      </tr>
                    </thead>
                    <tbody>
                      {data.documents.map((doc) => (
                        <tr key={doc.id}>
                          <td>
                            <div className="cell-main small">{doc.name}</div>
                            <div className="cell-id">doc #{doc.id}</div>
                          </td>
                          <td className="mono small" style={{ color: 'var(--text-2)' }} title={baseName(doc.source_path)}>
                            {baseName(doc.source_path)}
                          </td>
                          <td className="num">{doc.chars !== null && doc.chars !== undefined ? fmtNumber(doc.chars) : '—'}</td>
                          <td className="num">{doc.chunks}</td>
                          <td className="cell-id">{doc.sha256 ?? '—'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Panel>

            <Panel title="Embedding configuration" subtitle="向量存储与嵌入适配层（预留扩展点）">
              <dl className="kv-list">
                <div className="kv-row">
                  <dt>Embedding provider</dt>
                  <dd>
                    <Badge tone="info" mono>{stats.embedding_provider}</Badge>
                  </dd>
                </div>
                <div className="kv-row">
                  <dt>Dimensions</dt>
                  <dd className="mono small">{stats.embedding_dim}</dd>
                </div>
                <div className="kv-row">
                  <dt>Vector backend</dt>
                  <dd className="mono small">{stats.vector_backend}</dd>
                </div>
                <div className="kv-row">
                  <dt>Retriever</dt>
                  <dd className="small">{stats.retriever}</dd>
                </div>
                <div className="kv-row">
                  <dt>RAG policy</dt>
                  <dd className="small">
                    top_k={stats.top_k} · min_score={stats.min_score} · max_rounds={stats.max_rounds}
                  </dd>
                </div>
              </dl>
              <div className="small dim" style={{ marginTop: 10, lineHeight: 1.6 }}>
                Knowledge Agent 执行「规划查询 → 混合召回 → 证据评分 → 证据不足时追问补检」的 Agentic RAG 流程。每个生成的测试用例都携带 <span className="code-inline">knowledge_refs</span> 证据引用，供 Reviewer 与 Defect Analyst 审计。
              </div>
            </Panel>
          </div>

          <Panel title={`Indexed chunks preview (${data.chunks.length})`} subtitle="按标题切分的知识片段预览">
            {data.chunks.length === 0 ? (
              <EmptyState title="没有知识切块" />
            ) : (
              <div className="target-grid">
                {data.chunks.slice(0, 24).map((chunk) => (
                  <div className="doc-chunk" key={chunk.chunk_key}>
                    <div className="doc-chunk-head">
                      <div className="row" style={{ gap: 6 }}>
                        <span className="tag tone-info">{chunk.chunk_key}</span>
                        {chunk.heading && <span className="small muted truncate" style={{ maxWidth: 180 }}>{chunk.heading}</span>}
                      </div>
                      <Badge tone={chunk.embedded ? 'success' : 'warning'}>{chunk.embedded ? 'embedded' : 'lexical only'}</Badge>
                    </div>
                    <p>{chunk.content}</p>
                  </div>
                ))}
              </div>
            )}
            {data.chunks.length > 24 && <div className="small dim" style={{ marginTop: 8 }}>Showing first 24 of {data.chunks.length} chunks. Use retrieval playground to search the full index.</div>}
          </Panel>
        </>
      )}
    </div>
  );
}