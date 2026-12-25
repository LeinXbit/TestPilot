import { useEffect, useMemo, useState } from 'react';
import { ChevronRight, GitBranch, ShieldCheck, Timer, Wrench } from 'lucide-react';
import type { GraphNode, TaskGraph } from '../api/types';
import { NODE_STATUS_LABEL, NODE_STATUS_TONE } from '../lib/constants';
import { fmtMs, fmtNumber } from '../lib/format';
import { Badge, JsonBlock, Panel, StatusPill } from './ui';

function pickDefaultNode(graph: TaskGraph): string {
  const active = graph.nodes.find((node) => node.status === 'running' || node.status === 'waiting' || node.status === 'error');
  if (active) return active.id;
  const done = [...graph.nodes].reverse().find((node) => node.status === 'done');
  return done?.id ?? graph.nodes[0]?.id ?? '';
}

export function WorkflowGraph({
  nodes,
  selectedId,
  onSelect,
}: {
  nodes: GraphNode[];
  selectedId: string;
  onSelect: (id: string) => void;
}) {
  return (
    <div className="workflow-board">
      <div className="workflow-grid">
        {nodes.map((node, index) => {
          const col = (index % 4) + 1;
          return (
            <button
              key={node.id}
              type="button"
              className={`workflow-node${selectedId === node.id ? ' selected' : ''}`}
              data-status={node.status}
              data-col={col}
              onClick={() => onSelect(node.id)}
              aria-pressed={selectedId === node.id}
            >
              <div className="workflow-node-top">
                <span className="workflow-step">{String(index + 1).padStart(2, '0')}</span>
                <span className="workflow-kind">{node.kind}</span>
              </div>
              <div className="workflow-node-name">{node.name}</div>
              <div className="workflow-node-role">{node.role}</div>
              <div className="row-between" style={{ gap: 4 }}>
                <StatusPill tone={NODE_STATUS_TONE[node.status] ?? 'neutral'}>{NODE_STATUS_LABEL[node.status] ?? node.status}</StatusPill>
                {node.status !== 'pending' && node.status !== 'skipped' && (
                  <span className="workflow-node-metrics">{fmtMs(node.duration_ms)}</span>
                )}
              </div>
              <div className="workflow-node-metrics">
                {node.calls > 0 && <span>{node.calls} calls</span>}
                {node.tokens_in + node.tokens_out > 0 && <span>{fmtNumber(node.tokens_in + node.tokens_out)} tok</span>}
                {node.attempts > 1 && <span>{node.attempts} attempts</span>}
              </div>
              {col < 4 && <ChevronRight size={14} className="workflow-arrow" aria-hidden />}
            </button>
          );
        })}
      </div>
    </div>
  );
}

export function NodeInspector({ node }: { node: GraphNode | undefined }) {
  if (!node) {
    return (
      <div className="empty-state" style={{ padding: '20px 8px' }}>
        <p>选择工作流节点查看执行详情</p>
      </div>
    );
  }
  const decisions = node.decisions ?? [];
  const retrieval = node.retrieval;
  const totalTokens = node.tokens_in + node.tokens_out;

  return (
    <div className="node-detail">
      <div className="node-detail-title">
        <div>
          <h4>{node.name}</h4>
          <div className="small dim">
            {node.role} · <span className="mono">{node.id}</span>
          </div>
        </div>
        <StatusPill tone={NODE_STATUS_TONE[node.status] ?? 'neutral'}>{NODE_STATUS_LABEL[node.status] ?? node.status}</StatusPill>
      </div>
      <p className="node-detail-desc">{node.description}</p>

      <div className="mini-metrics">
        <div className="mini-metric">
          <span>Duration</span>
          <strong>{fmtMs(node.duration_ms)}</strong>
        </div>
        <div className="mini-metric">
          <span>LLM calls</span>
          <strong>{node.calls}</strong>
        </div>
        <div className="mini-metric">
          <span>Attempts</span>
          <strong>{node.attempts}</strong>
        </div>
        <div className="mini-metric">
          <span>Tokens</span>
          <strong>{fmtNumber(totalTokens)}</strong>
        </div>
      </div>

      {node.error && (
        <div className="notice notice-danger">
          <div className="notice-body">
            <strong>节点错误</strong>
            <div>{node.error}</div>
          </div>
        </div>
      )}

      {node.summary && (
        <div className="case-detail-section" style={{ marginBottom: 0 }}>
          <h5>Node summary</h5>
          <div className="json-block" style={{ whiteSpace: 'pre-wrap' }}>
            {node.summary}
          </div>
        </div>
      )}

      {decisions.length > 0 && (
        <div className="case-detail-section" style={{ marginBottom: 0 }}>
          <h5>Supervisor decisions ({decisions.length})</h5>
          <JsonBlock value={decisions.map((item) => item.payload)} maxHeight={180} />
        </div>
      )}

      {retrieval && (
        <div className="case-detail-section" style={{ marginBottom: 0 }}>
          <h5>Agentic RAG</h5>
          <JsonBlock value={retrieval} maxHeight={220} />
        </div>
      )}

      {node.discovery && (
        <div className="case-detail-section" style={{ marginBottom: 0 }}>
          <h5>Discovery</h5>
          <JsonBlock value={node.discovery} maxHeight={200} />
        </div>
      )}
    </div>
  );
}

export function WorkflowBoard({ graph }: { graph: TaskGraph }) {
  const [selectedId, setSelectedId] = useState('');
  const defaultNode = useMemo(() => pickDefaultNode(graph), [graph]);

  useEffect(() => {
    if (!selectedId || !graph.nodes.some((node) => node.id === selectedId)) {
      setSelectedId(defaultNode);
    }
  }, [defaultNode, graph.nodes, selectedId]);

  const selected = graph.nodes.find((node) => node.id === selectedId);
  const repairEdges = graph.edges.filter((edge) => edge.type !== 'main');
  const doneCount = graph.nodes.filter((node) => node.status === 'done').length;
  const activeCount = graph.nodes.filter((node) => node.status === 'running' || node.status === 'waiting').length;

  return (
    <div className="stack">
      <Panel
        title="Agent Orchestration Graph"
        subtitle={`12 stages · ${doneCount} done · ${activeCount} active · ${graph.tasks.total_events} events`}
        actions={
          <>
            {graph.review?.score !== undefined && graph.review.score !== null && (
              <Badge tone="info" mono>
                review {String(graph.review.score)}
              </Badge>
            )}
            {graph.review?.verdict && <Badge tone={graph.review.verdict === 'approve' ? 'success' : 'warning'}>{graph.review.verdict}</Badge>}
          </>
        }
      >
        <WorkflowGraph nodes={graph.nodes} selectedId={selectedId} onSelect={setSelectedId} />
        <div className="workflow-edges">
          <GitBranch size={13} />
          <span>Feedback / policy edges</span>
          {repairEdges.length === 0 && <span className="dim">none</span>}
          {repairEdges.map((edge) => (
            <span key={`${edge.from}-${edge.to}-${edge.type}`} className={`workflow-edge-chip${edge.type === 'repair' ? ' repair' : ''}`}>
              {edge.from} → {edge.to}
            </span>
          ))}
          <span className="dim" style={{ marginLeft: 'auto' }}>
            <ShieldCheck size={12} style={{ verticalAlign: -2, marginRight: 3 }} />
            deterministic guardrails + agent runtime boundary
          </span>
        </div>
      </Panel>

      <div className="split-4">
        <Panel title="Selected Stage" subtitle="点击上方任意节点查看契约、调用统计与中间产物">
          <NodeInspector node={selected} />
        </Panel>
        <Panel title="Run Signals" subtitle="当前任务的执行摘要">
          <div className="stack" style={{ gap: 8 }}>
            <div className="mini-metrics" style={{ gridTemplateColumns: 'repeat(2, 1fr)' }}>
              <div className="mini-metric">
                <span>Total stages</span>
                <strong>{graph.nodes.length}</strong>
              </div>
              <div className="mini-metric">
                <span>Completed</span>
                <strong>{doneCount}</strong>
              </div>
              <div className="mini-metric">
                <span>LLM calls</span>
                <strong>{graph.nodes.reduce((sum, node) => sum + node.calls, 0)}</strong>
              </div>
              <div className="mini-metric">
                <span>Tool calls</span>
                <strong>{graph.nodes.reduce((sum, node) => sum + node.tool_calls, 0)}</strong>
              </div>
            </div>
            <div className="kv-list">
              <div className="kv-row">
                <dt>
                  <Timer size={12} style={{ verticalAlign: -2, marginRight: 4 }} />
                  Summed stage time
                </dt>
                <dd className="mono">{fmtMs(graph.nodes.reduce((sum, node) => sum + node.duration_ms, 0))}</dd>
              </div>
              <div className="kv-row">
                <dt>
                  <Wrench size={12} style={{ verticalAlign: -2, marginRight: 4 }} />
                  Tokens (in / out)
                </dt>
                <dd className="mono">
                  {fmtNumber(graph.nodes.reduce((sum, node) => sum + node.tokens_in, 0))} / {fmtNumber(graph.nodes.reduce((sum, node) => sum + node.tokens_out, 0))}
                </dd>
              </div>
              <div className="kv-row">
                <dt>Review verdict</dt>
                <dd>
                  {graph.review?.verdict ? `${graph.review.verdict} (${graph.review.score ?? '—'})` : <span className="dim">not available</span>}
                </dd>
              </div>
              <div className="kv-row">
                <dt>Retry / repair edges</dt>
                <dd>{repairEdges.length}</dd>
              </div>
            </div>
          </div>
        </Panel>
      </div>
    </div>
  );
}