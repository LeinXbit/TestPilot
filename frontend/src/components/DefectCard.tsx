import type { Defect } from '../api/types';
import { CATEGORY_TONE, DEFECT_CATEGORY_LABEL, SEVERITY_TONE } from '../lib/constants';
import { safeJson } from '../lib/format';
import { Badge } from './ui';

function textValue(value: unknown): string {
  if (value === null || value === undefined) return '';
  if (typeof value === 'string') return value;
  return safeJson(value);
}

export function DefectCard({ defect }: { defect: Defect }) {
  const evidence = defect.evidence && typeof defect.evidence === 'object' ? (defect.evidence as Record<string, unknown>) : {};
  const evidenceText = typeof defect.evidence === 'string' ? defect.evidence : '';
  const rows: Array<{ key: string; label: string; value: string; full?: boolean }> = [];
  if (evidence.expected) rows.push({ key: 'expected', label: 'Expected', value: textValue(evidence.expected) });
  if (evidence.actual) rows.push({ key: 'actual', label: 'Actual', value: textValue(evidence.actual) });
  if (evidence.request) rows.push({ key: 'request', label: 'Request', value: textValue(evidence.request) });
  if (evidence.response) rows.push({ key: 'response', label: 'Response', value: textValue(evidence.response) });
  if (evidence.rule_ref) rows.push({ key: 'rule', label: 'Rule reference', value: textValue(evidence.rule_ref), full: true });
  if (evidenceText) rows.push({ key: 'evidence', label: 'Evidence', value: evidenceText, full: true });
  if (defect.root_cause) rows.push({ key: 'root', label: 'Root cause', value: defect.root_cause, full: true });
  if (defect.suggestion) rows.push({ key: 'suggestion', label: 'Suggestion', value: defect.suggestion, full: true });

  return (
    <article className={`defect-card sev-${defect.severity}`}>
      <div className="defect-head">
        <div>
          <h4 className="defect-title">{defect.title}</h4>
          <div className="defect-meta">
            <span className="mono" style={{ fontSize: 10.5, color: 'var(--cyan)' }}>
              {defect.case_key}
            </span>
            <Badge tone={SEVERITY_TONE[defect.severity] ?? 'neutral'}>{defect.severity}</Badge>
            <Badge tone={CATEGORY_TONE[defect.category] ?? 'neutral'}>{DEFECT_CATEGORY_LABEL[defect.category] ?? defect.category}</Badge>
            {typeof defect.confidence === 'number' && (
              <span className="small dim">confidence {(defect.confidence * 100).toFixed(0)}%</span>
            )}
          </div>
        </div>
        <span className="cell-id">D-{defect.id}</span>
      </div>
      {rows.length > 0 && (
        <div className="defect-body">
          {rows.map((row) => (
            <div className={`defect-field${row.full ? ' full' : ''}`} key={row.key}>
              <span>{row.label}</span>
              <p>{row.value}</p>
            </div>
          ))}
        </div>
      )}
    </article>
  );
}