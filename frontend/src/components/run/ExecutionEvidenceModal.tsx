import type { Execution } from '../../api/types';
import { fmtMs } from '../../lib/format';
import { InlineNotice, JsonBlock, Modal } from '../ui';

interface ExecutionEvidenceModalProps {
  execution: Execution | null;
  onClose: () => void;
}

export function ExecutionEvidenceModal({ execution, onClose }: ExecutionEvidenceModalProps) {
  return (
    <Modal
      open={execution !== null}
      onClose={onClose}
      title={execution ? `执行详情 · ${execution.case_key}` : ''}
      subtitle={execution ? `${execution.status} · HTTP ${execution.http_status ?? '—'} · ${fmtMs(execution.duration_ms)} · 请求状态 ${execution.request_state ?? '—'}${execution.result_unknown ? ' · 结果未知' : ''}` : undefined}
      size="lg"
    >
      {execution && (
        <div className="stack">
          {execution.result_unknown && (
            <InlineNotice tone="danger" title="写请求结果未知">
              请求已发送但未收到响应（或套件超时）。系统未自动重放该写操作，请先核对目标侧状态/流水，再决定人工处理方式。
            </InlineNotice>
          )}
          {execution.assertion_message && (
            <InlineNotice tone={execution.status === 'passed' ? 'success' : 'warning'} title="断言结果">
              {execution.assertion_message}
            </InlineNotice>
          )}
          {execution?.steps && execution.steps.length > 0 && (
            <div className="case-detail-section" style={{ marginBottom: 0 }}>
              <h5>多步骤执行证据（{execution.steps.length} 步）</h5>
              <div className="stack" style={{ gap: 8 }}>
                {execution.steps.map((step, index) => (
                  <div key={`${step.step_id}-${index}`} className="panel" style={{ padding: 10 }}>
                    <div className="row" style={{ gap: 7, flexWrap: 'wrap', marginBottom: 4 }}>
                      <strong className="mono">{index + 1}. {step.step_id}</strong>
                      <span className="small" style={{ color: 'var(--text-1)' }}>{step.title || step.step_id}</span>
                      <span className="tag mono">{step.status}</span>
                      <span className="small dim">HTTP {step.http_status ?? '—'}</span>
                      <span className="small dim">{fmtMs(step.duration_ms)}</span>
                      <span className="small dim">请求状态 {step.request_state ?? 'not_sent'}</span>
                      {(step.depends_on ?? []).length > 0 && <span className="small dim">依赖：{(step.depends_on ?? []).join(', ')}</span>}
                      {(step.extracted_variables ?? []).length > 0 && <span className="small dim">提取：{(step.extracted_variables ?? []).join(', ')}</span>}
                    </div>
                    {step.assertion_message && <div className="small" style={{ color: 'var(--text-0)', marginBottom: 4 }}>{step.assertion_message}</div>}
                    {step.status !== 'skipped' && (
                      <details>
                        <summary className="small dim">步骤请求 / 响应</summary>
                        <div className="small dim" style={{ marginTop: 4 }}>请求摘要</div>
                        <JsonBlock value={step.request_excerpt ?? '—'} maxHeight={140} />
                        <div className="small dim" style={{ marginTop: 4 }}>响应摘要</div>
                        <JsonBlock value={step.response_excerpt ?? '—'} maxHeight={160} />
                      </details>
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}
          <div className="case-detail-section" style={{ marginBottom: 0 }}>
            <h5>{execution.steps && execution.steps.length > 0 ? '关键步骤请求摘要' : '请求摘要'}</h5>
            <JsonBlock
              value={{
                request: execution.request_excerpt ?? '—',
                attempt: execution.attempt ?? 1,
                request_state: execution.request_state ?? 'not_sent',
                result_unknown: Boolean(execution.result_unknown),
                idempotency_key: execution.idempotency_key || undefined,
              }}
              maxHeight={220}
            />
          </div>
          <div className="case-detail-section" style={{ marginBottom: 0 }}>
            <h5>{execution.steps && execution.steps.length > 0 ? '关键步骤响应摘要' : '响应摘要'}</h5>
            <JsonBlock value={execution.response_excerpt ?? '—'} maxHeight={260} />
          </div>
        </div>
      )}
    </Modal>
  );
}