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
      subtitle={execution ? `${execution.status} · HTTP ${execution.http_status ?? '—'} · ${fmtMs(execution.duration_ms)}` : undefined}
      size="lg"
    >
      {execution && (
        <div className="stack">
          {execution.assertion_message && (
            <InlineNotice tone={execution.status === 'passed' ? 'success' : 'warning'} title="断言结果">
              {execution.assertion_message}
            </InlineNotice>
          )}
          <div className="case-detail-section" style={{ marginBottom: 0 }}>
            <h5>请求摘要</h5>
            <JsonBlock value={execution.request_excerpt ?? '—'} maxHeight={220} />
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