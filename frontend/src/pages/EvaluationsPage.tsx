import { useEffect, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { CheckCircle2, Database, FileJson, FlaskConical, RefreshCw, XCircle } from 'lucide-react';
import { api } from '../api/endpoints';
import { describeError } from '../api/client';
import { queryKeys } from '../api/queryKeys';
import type { EvaluationDetail } from '../api/types';
import { fmtCompactTime, fmtMs, fmtNumber, fmtTime, pct, safeJson, shortId } from '../lib/format';
import { useDocumentTitle, useUrlParam } from '../lib/hooks';
import {
  Badge,
  Button,
  EmptyState,
  ErrorState,
  InlineNotice,
  JsonBlock,
  LoadingState,
  Modal,
  PageHeader,
  Panel,
  StatTile,
  StatusPill,
} from '../components/ui';

interface CheckRow {
  scope?: string;
  threshold?: string;
  metric?: string;
  comparator?: string;
  value?: number;
  actual?: number;
  passed?: boolean;
  [key: string]: unknown;
}

interface ScenarioRow {
  id?: string;
  name?: string;
  bug_mode?: boolean;
  task_id?: string;
  task_status?: string;
  task_error?: string | null;
  metrics?: Record<string, unknown>;
  thresholds?: Record<string, unknown>;
  [key: string]: unknown;
}

function metricValue(value: unknown): string {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'number') return Number.isInteger(value) ? fmtNumber(value) : value.toFixed(4);
  return String(value);
}

/** Summary rows may carry either a plain string or a full nested object for dataset/model. */
function nestedLabel(value: unknown, keys: string[] = ['name', 'id', 'label']): string {
  if (typeof value === 'string') return value || '—';
  if (value && typeof value === 'object') {
    const record = value as Record<string, unknown>;
    for (const key of keys) {
      const candidate = record[key];
      if (typeof candidate === 'string' && candidate) return candidate;
    }
  }
  return '—';
}

export function EvaluationsPage() {
  useDocumentTitle('Evaluations');
  const navigate = useNavigate();
  const [evalParam, setEvalParam] = useUrlParam('eval', '');
  const [rawOpen, setRawOpen] = useState(false);

  const listQuery = useQuery({
    queryKey: queryKeys.evaluations.list,
    queryFn: ({ signal }) => api.evaluations.list(50, signal),
  });
  const datasetsQuery = useQuery({
    queryKey: queryKeys.evaluations.datasets,
    queryFn: ({ signal }) => api.evaluations.datasets(signal),
  });

  const evaluations = listQuery.data?.items ?? [];
  const selectedId = evalParam || evaluations[0]?.evaluation_id || '';

  useEffect(() => {
    if (!evalParam && evaluations[0]?.evaluation_id) setEvalParam(evaluations[0].evaluation_id);
  }, [evalParam, evaluations, setEvalParam]);

  const detailQuery = useQuery({
    queryKey: queryKeys.evaluations.detail(selectedId),
    queryFn: ({ signal }) => api.evaluations.get(selectedId, signal),
    enabled: Boolean(selectedId),
  });

  const detail = detailQuery.data;
  const aggregateChecks = useMemo<CheckRow[]>(() => {
    if (!detail) return [];
    const value = (detail as EvaluationDetail).aggregate_checks;
    return Array.isArray(value) ? (value as CheckRow[]) : [];
  }, [detail]);
  const scenarios = useMemo<ScenarioRow[]>(() => {
    if (!detail) return [];
    const value = (detail as EvaluationDetail).scenarios;
    return Array.isArray(value) ? (value as ScenarioRow[]) : [];
  }, [detail]);

  const checksByScope = useMemo(() => {
    if (!detail) return [];
    const raw = (detail as EvaluationDetail).checks;
    if (!Array.isArray(raw)) return [];
    const map = new Map<string, CheckRow[]>();
    for (const item of raw as CheckRow[]) {
      const scope = String(item.scope ?? 'general');
      map.set(scope, [...(map.get(scope) ?? []), item]);
    }
    return Array.from(map.entries());
  }, [detail]);

  const metrics = (detail?.metrics ?? {}) as Record<string, unknown>;
  const thresholds = (detail?.thresholds ?? {}) as Record<string, unknown>;
  const model = ((detail as Record<string, unknown> | undefined)?.model ?? {}) as Record<string, unknown>;
  const dataset = ((detail as Record<string, unknown> | undefined)?.dataset ?? {}) as Record<string, unknown>;

  const metricCards: Array<{ key: string; label: string }> = [
    { key: 'pass_rate', label: 'Execution pass rate' },
    { key: 'valid_case_rate', label: 'Valid case rate' },
    { key: 'requirement_coverage', label: 'Requirement coverage' },
    { key: 'defect_detection_rate', label: 'Defect detection' },
    { key: 'false_positives', label: 'False positives' },
    { key: 'dedup_rate', label: 'Dedup rate' },
    { key: 'cases_total', label: 'Cases executed' },
    { key: 'tokens_total', label: 'Total tokens' },
  ];

  return (
    <div className="page">
      <PageHeader
        title="Evaluations"
        description="Golden Dataset 回归评估：用固定数据集与阈值检查用例有效率、需求覆盖、缺陷检出率、误报与去重率，量化系统级质量。"
        actions={
          <Button variant="secondary" icon={<RefreshCw size={14} />} onClick={() => { listQuery.refetch(); datasetsQuery.refetch(); detailQuery.refetch(); }}>
            Refresh
          </Button>
        }
      />

      {listQuery.isLoading && <LoadingState label="正在加载评估结果…" cards={2} />}
      {listQuery.isError && <ErrorState title="评估列表加载失败" error={listQuery.error} onRetry={() => listQuery.refetch()} />}

      {listQuery.isSuccess && evaluations.length === 0 && (
        <Panel>
          <EmptyState
            icon={<FlaskConical size={20} />}
            title="尚无已保存的评估结果"
            description="Golden Dataset 已就绪。通过评估 CLI 对数据集执行一次回归后，评估摘要、阈值检查与场景明细会展示在此处。"
          />
        </Panel>
      )}

      {evaluations.length > 0 && (
        <div className="split-catalog">
          <Panel title="Saved evaluations" subtitle={`${evaluations.length} run${evaluations.length === 1 ? '' : 's'} · click to inspect`} flush>
            <div className="stack" style={{ gap: 0 }}>
              {evaluations.map((item) => {
                const selected = item.evaluation_id === selectedId;
                const itemMetrics = (item.metrics ?? {}) as Record<string, unknown>;
                return (
                  <button
                    key={item.evaluation_id}
                    type="button"
                    onClick={() => setEvalParam(item.evaluation_id)}
                    style={{
                      textAlign: 'left',
                      background: selected ? 'var(--bg-active)' : 'transparent',
                      border: 'none',
                      borderBottom: '1px solid var(--border)',
                      borderLeft: selected ? '2px solid var(--cyan)' : '2px solid transparent',
                      padding: '10px 12px',
                      cursor: 'pointer',
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 5,
                    }}
                  >
                    <div className="row-between" style={{ gap: 6 }}>
                      <span className="cell-main small">{item.label || item.evaluation_id}</span>
                      <StatusPill tone={item.passed ? 'success' : 'danger'}>{item.passed ? 'PASSED' : 'FAILED'}</StatusPill>
                    </div>
                    <div className="row" style={{ gap: 5 }}>
                      <Badge tone="neutral" mono>{nestedLabel(item.dataset, ['id', 'name'])}</Badge>
                      <span className="small dim">v{String(item.system_version ?? '—')}</span>
                    </div>
                    <div className="small dim truncate" title={nestedLabel(item.model, ['name', 'model', 'id'])}>
                      {nestedLabel(item.model, ['name', 'model', 'id'])}
                    </div>
                    <div className="row small" style={{ gap: 10 }}>
                      <span className="dim">pass <span style={{ color: 'var(--text-1)' }}>{metricValue(itemMetrics.pass_rate ?? '—')}</span></span>
                      <span className="dim">coverage <span style={{ color: 'var(--text-1)' }}>{metricValue(itemMetrics.requirement_coverage ?? '—')}</span></span>
                      <span className="dim">detect <span style={{ color: 'var(--text-1)' }}>{metricValue(itemMetrics.defect_detection_rate ?? '—')}</span></span>
                    </div>
                    <div className="cell-id">{fmtCompactTime(item.generated_at)}</div>
                  </button>
                );
              })}
            </div>
          </Panel>

          <div className="stack">
            {detailQuery.isLoading && <LoadingState label="正在加载评估详情…" cards={3} />}
            {detailQuery.isError && <ErrorState title="评估详情加载失败" error={detailQuery.error} onRetry={() => detailQuery.refetch()} />}
            {detail && (
              <>
                <Panel
                  title={detail.label || detail.evaluation_id}
                  subtitle={
                    <>
                      <span className="mono">{detail.evaluation_id}</span> · {fmtTime(detail.generated_at)}
                    </>
                  }
                  actions={
                    <>
                      <StatusPill tone={detail.passed ? 'success' : 'danger'}>{detail.passed ? 'PASSED' : 'FAILED'}</StatusPill>
                      <Button size="sm" variant="ghost" icon={<FileJson size={13} />} onClick={() => setRawOpen(true)}>
                        Raw JSON
                      </Button>
                    </>
                  }
                >
                  <div className="stack" style={{ gap: 10 }}>
                    {(detail.failed_checks?.length ?? 0) > 0 && (
                      <InlineNotice tone="danger" title={`${detail.failed_checks?.length} threshold checks failed`}>
                        {detail.failed_checks?.join(', ')}
                      </InlineNotice>
                    )}
                    {detail.passed && (detail.failed_checks?.length ?? 0) === 0 && (
                      <InlineNotice tone="success" title="All quality thresholds satisfied">
                        本次评估满足数据集定义的全部阈值，可作为黄金基线用于后续回归比较。
                      </InlineNotice>
                    )}
                    <dl className="kv-list">
                      <div className="kv-row">
                        <dt>Dataset</dt>
                        <dd>
                          <span className="mono">{String(dataset.id ?? detail.dataset ?? '—')}</span>{' '}
                          <span className="dim small">v{String(dataset.version ?? '—')}</span>
                        </dd>
                      </div>
                      <div className="kv-row">
                        <dt>Model</dt>
                        <dd>
                          <span className="mono small">{String(model.name ?? detail.model ?? '—')}</span>{' '}
                          <span className="dim small">profile {String(model.profile ?? '—')} · source {String(model.source ?? '—')}</span>
                        </dd>
                      </div>
                      <div className="kv-row">
                        <dt>System version</dt>
                        <dd className="mono small">{String(detail.system_version ?? '—')}</dd>
                      </div>
                      <div className="kv-row">
                        <dt>Thresholds</dt>
                        <dd>
                          <div className="row" style={{ gap: 5 }}>
                            {Object.entries(thresholds).map(([key, value]) => (
                              <span className="tag" key={key} title={`${key} = ${String(value)}`}>
                                {key.replace(/^(min_|max_)/, '')} {String(value)}
                              </span>
                            ))}
                          </div>
                        </dd>
                      </div>
                    </dl>
                  </div>
                </Panel>

                <div className="stat-grid" style={{ gridTemplateColumns: 'repeat(4, minmax(0, 1fr))' }}>
                  {metricCards.map((card) => {
                    const raw = metrics[card.key];
                    const isRate = /rate|coverage/.test(card.key) && typeof raw === 'number';
                    const display = isRate ? pct(raw as number, 1) : metricValue(raw);
                    return (
                      <StatTile
                        key={card.key}
                        label={card.label}
                        value={display}
                        hint={<span className="mono">{card.key}</span>}
                        tone={isRate && (raw as number) >= 0.9 ? 'success' : isRate && (raw as number) < 0.8 ? 'warning' : 'neutral'}
                      />
                    );
                  })}
                </div>

                {aggregateChecks.length > 0 && (
                  <Panel title="Aggregate threshold checks" subtitle="全部场景汇总后的质量门禁">
                    <div className="table-wrap">
                      <table className="data-table compact">
                        <thead>
                          <tr>
                            <th>Result</th>
                            <th>Metric</th>
                            <th>Threshold</th>
                            <th className="num">Actual</th>
                            <th>Rule</th>
                          </tr>
                        </thead>
                        <tbody>
                          {aggregateChecks.map((check, index) => (
                            <tr key={`${check.metric ?? index}`}>
                              <td>
                                {check.passed ? (
                                  <Badge tone="success">
                                    <CheckCircle2 size={11} /> pass
                                  </Badge>
                                ) : (
                                  <Badge tone="danger">
                                    <XCircle size={11} /> fail
                                  </Badge>
                                )}
                              </td>
                              <td className="mono small">{check.metric}</td>
                              <td className="mono small">
                                {check.comparator} {String(check.value)}
                              </td>
                              <td className="num">{metricValue(check.actual)}</td>
                              <td className="small dim">{check.threshold}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </Panel>
                )}

                {scenarios.length > 0 && (
                  <Panel title={`Scenarios (${scenarios.length})`} subtitle="Golden Dataset 的每个场景对应一次真实测试执行" flush>
                    <div className="table-wrap">
                      <table className="data-table compact">
                        <thead>
                          <tr>
                            <th>Scenario</th>
                            <th>Mode</th>
                            <th>Task status</th>
                            <th>Task</th>
                            <th>Checks</th>
                          </tr>
                        </thead>
                        <tbody>
                          {scenarios.map((scenario, index) => {
                            const scenarioPrefix = `scenario:${scenario.id}`;
                            const scopedChecks = checksByScope.find(([scope]) => scope === scenarioPrefix)?.[1] ?? [];
                            const failed = scopedChecks.filter((item) => !item.passed).length;
                            return (
                              <tr key={scenario.id ?? index}>
                                <td>
                                  <div className="cell-main small">{scenario.name ?? scenario.id}</div>
                                  <div className="cell-id">{scenario.id}</div>
                                </td>
                                <td>
                                  <Badge tone={scenario.bug_mode ? 'danger' : 'success'}>{scenario.bug_mode ? 'bug mode' : 'normal'}</Badge>
                                </td>
                                <td>
                                  <Badge tone={scenario.task_status === 'completed' ? 'success' : 'warning'}>{scenario.task_status ?? '—'}</Badge>
                                </td>
                                <td>
                                  {scenario.task_id ? (
                                    <button type="button" className="btn btn-sm btn-ghost" onClick={() => navigate(`/runs/${scenario.task_id}`)}>
                                      <span className="mono">{shortId(scenario.task_id)}</span>
                                    </button>
                                  ) : (
                                    '—'
                                  )}
                                </td>
                                <td>
                                  {scopedChecks.length > 0 ? (
                                    <Badge tone={failed > 0 ? 'danger' : 'success'}>
                                      {scopedChecks.length - failed}/{scopedChecks.length} pass
                                    </Badge>
                                  ) : (
                                    <span className="dim small">—</span>
                                  )}
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  </Panel>
                )}
              </>
            )}
          </div>
        </div>
      )}

      <Panel
        title="Golden datasets"
        subtitle="版本化需求快照、期望缺陷与评估阈值"
        actions={<Badge tone="neutral" mono>{datasetsQuery.data?.total ?? 0} datasets</Badge>}
      >
        {datasetsQuery.isLoading && <LoadingState label="正在加载数据集…" cards={2} />}
        {datasetsQuery.isError && <ErrorState title="数据集加载失败" error={datasetsQuery.error} onRetry={() => datasetsQuery.refetch()} compact />}
        {datasetsQuery.data?.items.length === 0 && <EmptyState icon={<Database size={20} />} title="没有可用的 Golden Dataset" />}
        <div className="target-grid">
          {(datasetsQuery.data?.items ?? []).map((datasetItem) => (
            <div className="target-card" key={datasetItem.id}>
              <div className="target-card-head">
                <div>
                  <div className="row" style={{ gap: 6 }}>
                    <span className="target-name">{datasetItem.name ?? datasetItem.id}</span>
                    <Badge tone="info" mono>v{datasetItem.version ?? '—'}</Badge>
                  </div>
                  <div className="target-url">{datasetItem.id}</div>
                </div>
                <Badge tone="neutral" mono>{datasetItem.target_key ?? '—'}</Badge>
              </div>
              <p className="target-desc">{datasetItem.description}</p>
              <div className="target-meta">
                <span className="tag">{Array.isArray(datasetItem.scenarios) ? datasetItem.scenarios.length : Number(datasetItem.scenarios ?? 0)} scenarios</span>
                <span className="tag">{datasetItem.expected_defects?.length ?? 0} expected defects</span>
                {datasetItem.requirement_sha256 && <span className="tag">req sha {datasetItem.requirement_sha256.slice(0, 8)}</span>}
              </div>
              {datasetItem.thresholds && Object.keys(datasetItem.thresholds).length > 0 && (
                <div className="row" style={{ gap: 4 }}>
                  {Object.entries(datasetItem.thresholds).map(([key, value]) => (
                    <span className="tag" key={key}>
                      {key.replace(/^(min_|max_)/, '')}: {String(value)}
                    </span>
                  ))}
                </div>
              )}
              <div className="small dim">
                {fmtMs(0) === '0 ms' && datasetItem.requirement_sha256 ? `sha256 ${datasetItem.requirement_sha256.slice(0, 16)}…` : ''}
              </div>
            </div>
          ))}
        </div>
      </Panel>

      <Modal open={rawOpen} onClose={() => setRawOpen(false)} title="Evaluation JSON" subtitle={selectedId} size="xl">
        {detail ? <JsonBlock value={detail} maxHeight={620} /> : <div className="small dim">{describeError(detailQuery.error) || safeJson({})}</div>}
      </Modal>
    </div>
  );
}