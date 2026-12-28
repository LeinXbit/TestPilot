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
          <div className="case-detail-section" style={{ marginBottom: 0 }}>
            <h5>请求摘要</h5>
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
            <h5>响应摘要</h5>
            <JsonBlock value={execution.response_excerpt ?? '—'} maxHeight={260} />
          </div>
        </div>
      )}
    </Modal>
  );
}