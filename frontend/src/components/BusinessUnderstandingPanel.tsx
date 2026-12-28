import { useMemo, useState } from 'react';
import type { Dispatch, SetStateAction } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../api/endpoints';
import { describeError } from '../api/client';
import { queryKeys } from '../api/queryKeys';
import type {
  BusinessAnalysis,
  BusinessConfirmInput,
  BusinessCoverageDimension,
  BusinessScenario,
  BusinessTransition,
} from '../api/types';
import { Badge, Button, EmptyState, ErrorState, InlineNotice, LoadingState, Panel, ProgressBar, useToast } from './ui';

const DIMENSION_LABEL: Record<string, string> = {
  requirements: '需求',
  rules: '业务规则',
  transitions: '状态转换',
  scenarios: '业务场景',
  apis: 'API 操作',
};

const STAGE_LABEL: Record<string, string> = {
  verified: '已验证',
  executed: '已执行',
  approved: '已审批',
  generated: '已生成',
  uncovered: '未覆盖',
};

const STAGE_TONE: Record<string, 'success' | 'info' | 'warning' | 'neutral'> = {
  verified: 'success',
  executed: 'info',
  approved: 'warning',
  generated: 'neutral',
  uncovered: 'neutral',
};

const PROVENANCE_LABEL: Record<string, string> = {
  requirement: '需求原文',
  api_contract: '接口契约',
  inferred: '模型推断',
  human_confirmed: '人工确认',
};

const SCENARIO_KIND_LABEL: Record<string, string> = {
  normal: '正常场景',
  exception: '异常场景',
  boundary: '边界场景',
  permission: '权限场景',
  authentication: '认证场景',
  state_transition: '状态转换',
  security: '安全场景',
};

function pct(value: number | undefined | null): string {
  return `${Math.round((Number(value) || 0) * 100)}%`;
}

function confidenceLabel(value: number | undefined | null): string {
  return value === null || value === undefined ? '—' : `${Math.round(Number(value) * 100)}%`;
}

function CoverageCard({ label, dim }: { label: string; dim: BusinessCoverageDimension }) {
  return (
    <div className="card" style={{ padding: '10px 12px', display: 'flex', flexDirection: 'column', gap: 6 }}>
      <div className="row-between" style={{ gap: 6 }}>
        <span className="small" style={{ fontWeight: 600 }}>{label}</span>
        <Badge tone={dim.verified_rate >= 0.9 ? 'success' : dim.verified ? 'info' : dim.generated ? 'warning' : 'neutral'} mono>
          已验证 {pct(dim.verified_rate)}
        </Badge>
      </div>
      <ProgressBar value={dim.verified_rate * 100} tone={dim.verified_rate >= 0.9 ? 'success' : dim.verified ? 'info' : 'warning'} height={5} />
      <div className="small dim" style={{ display: 'flex', flexWrap: 'wrap', gap: '2px 8px' }}>
        <span>总数 {dim.total}</span>
        <span>生成 {dim.generated}</span>
        <span>审批 {dim.approved}</span>
        <span>执行 {dim.executed}</span>
        <span>验证 {dim.verified}</span>
      </div>
    </div>
  );
}

function CaseLinks({ keys }: { keys: string[] }) {
  if (!keys.length) return <span className="small dim">暂无关联系例</span>;
  return (
    <span className="small dim">
      关联用例：
      <span className="mono" style={{ color: 'var(--text)' }}>{keys.join(', ')}</span>
    </span>
  );
}

export function BusinessUnderstandingPanel({ taskId, running = false }: { taskId: string; running?: boolean }) {
  const { toast } = useToast();
  const queryClient = useQueryClient();
  const [tab, setTab] = useState<'rules' | 'transitions' | 'scenarios' | 'gaps'>('rules');
  const [selectedRules, setSelectedRules] = useState<Set<string>>(new Set());
  const [selectedTransitions, setSelectedTransitions] = useState<Set<string>>(new Set());
  const [selectedScenarios, setSelectedScenarios] = useState<Set<string>>(new Set());

  const query = useQuery({
    queryKey: queryKeys.tasks.business(taskId),
    queryFn: ({ signal }) => api.tasks.businessAnalysis(taskId, signal),
    enabled: Boolean(taskId),
    refetchInterval: running ? 4000 : false,
  });

  const mutation = useMutation({
    mutationFn: (input: BusinessConfirmInput) => api.tasks.confirmBusiness(taskId, input),
    onSuccess: async (data) => {
      setSelectedRules(new Set());
      setSelectedTransitions(new Set());
      setSelectedScenarios(new Set());
      queryClient.setQueryData(queryKeys.tasks.business(taskId), data);
      toast('业务理解确认状态已保存', 'success');
      await queryClient.invalidateQueries({ queryKey: queryKeys.tasks.detail(taskId) });
    },
    onError: (error) => toast(`确认失败：${describeError(error)}`, 'danger'),
  });

  const analysis: BusinessAnalysis | undefined = query.data;
  const pending = useMemo(() => {
    if (!analysis?.available) return { rules: [], transitions: [], scenarios: [] };
    return {
      rules: analysis.rules.filter((r) => !r.confirmed).map((r) => r.id),
      transitions: analysis.transitions.filter((t) => !t.confirmed).map((t) => t.id),
      scenarios: analysis.scenarios.filter((s) => !s.confirmed).map((s) => s.id),
    };
  }, [analysis]);
  const pendingTotal = pending.rules.length + pending.transitions.length + pending.scenarios.length;
  const selectedTotal = selectedRules.size + selectedTransitions.size + selectedScenarios.size;

  if (query.isLoading) return <LoadingState label="正在加载业务理解与覆盖…" cards={2} />;
  if (query.isError) return <ErrorState title="业务理解加载失败" error={query.error} onRetry={() => query.refetch()} />;
  if (!analysis || !analysis.available) {
    return (
      <Panel title="业务理解与场景覆盖" subtitle="尚未生成">
        <EmptyState
          title="尚无业务理解产物"
          description="运行需求分析与用例设计后，系统会抽取业务实体、规则、状态机与正常/异常业务场景，并关联每个场景的已生成、已审批、已执行、已验证用例。"
        />
      </Panel>
    );
  }

  const summary = analysis.confirmation_summary;
  const dimensions = analysis.coverage.dimensions;

  const toggle = (setter: Dispatch<SetStateAction<Set<string>>>, id: string) => {
    setter((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const confirmSelected = () => {
    mutation.mutate({
      rule_ids: [...selectedRules],
      transition_ids: [...selectedTransitions],
      scenario_ids: [...selectedScenarios],
      confirmed: true,
      note: 'Web 人工确认所选业务项',
    });
  };

  const confirmAllPending = () => {
    mutation.mutate({ confirm_all: true, confirmed: true, note: 'Web 人工确认全部业务项' });
  };

  const confirmOne = (kind: 'rule' | 'transition' | 'scenario', id: string) => {
    if (kind === 'rule') mutation.mutate({ rule_ids: [id], confirmed: true });
    if (kind === 'transition') mutation.mutate({ transition_ids: [id], confirmed: true });
    if (kind === 'scenario') mutation.mutate({ scenario_ids: [id], confirmed: true });
  };

  const renderTransition = (tr: BusinessTransition) => {
    const illegal = tr.transition_kind === 'illegal';
    return (
      <div key={tr.id} className="card" style={{ padding: '10px 12px', display: 'flex', gap: 10, alignItems: 'flex-start' }}>
        <input
          type="checkbox"
          checked={selectedTransitions.has(tr.id)}
          onChange={() => toggle(setSelectedTransitions, tr.id)}
          aria-label={`选择状态转换 ${tr.id}`}
          style={{ marginTop: 3 }}
        />
        <div className="stack" style={{ gap: 4, flex: 1 }}>
          <div className="row" style={{ gap: 6, flexWrap: 'wrap' }}>
            <span className="mono small" style={{ fontWeight: 600 }}>{tr.id}</span>
            <Badge tone={illegal ? 'danger' : 'info'}>{illegal ? '非法转换' : '正常转换'}</Badge>
            <span className="small" style={{ fontWeight: 600 }}>{tr.entity}：{tr.from_state} → {tr.to_state}</span>
            <Badge tone={tr.confirmed ? 'success' : 'neutral'}>{tr.confirmed ? '已人工确认' : '未确认'}</Badge>
            <span className="small dim">置信度 {confidenceLabel(tr.confidence)}</span>
          </div>
          <div className="small dim">
            动作：{tr.action || '—'} · 期望：{tr.expected_outcome || '—'} · API：<span className="mono">{tr.api_operation || '—'}</span>
          </div>
          <div className="small dim">需求：{(tr.requirement_ids ?? []).join(', ') || '—'} · 规则：{(tr.rule_ids ?? []).join(', ') || '—'}</div>
        </div>
        {!tr.confirmed && (
          <Button size="sm" variant="secondary" loading={mutation.isPending} onClick={() => confirmOne('transition', tr.id)}>
            确认
          </Button>
        )}
      </div>
    );
  };

  const renderScenario = (sc: BusinessScenario) => {
    const linked = dimensions.scenarios.items.find((item) => item.id === sc.id);
    return (
      <div key={sc.id} className="card" style={{ padding: '10px 12px', display: 'flex', gap: 10, alignItems: 'flex-start' }}>
        <input
          type="checkbox"
          checked={selectedScenarios.has(sc.id)}
          onChange={() => toggle(setSelectedScenarios, sc.id)}
          aria-label={`选择业务场景 ${sc.id}`}
          style={{ marginTop: 3 }}
        />
        <div className="stack" style={{ gap: 4, flex: 1 }}>
          <div className="row" style={{ gap: 6, flexWrap: 'wrap' }}>
            <span className="mono small" style={{ fontWeight: 600 }}>{sc.id}</span>
            <Badge tone={sc.kind === 'normal' ? 'info' : 'warning'}>{SCENARIO_KIND_LABEL[sc.kind] ?? sc.kind}</Badge>
            <span className="small" style={{ fontWeight: 600 }}>{sc.title}</span>
            <Badge tone={sc.confirmed ? 'success' : 'neutral'}>{sc.confirmed ? '已人工确认' : '未确认'}</Badge>
            <Badge tone={STAGE_TONE[linked?.status ?? 'uncovered'] ?? 'neutral'}>{STAGE_LABEL[linked?.status ?? 'uncovered'] ?? linked?.status}</Badge>
            <span className="small dim">置信度 {confidenceLabel(sc.confidence)}</span>
          </div>
          <div className="small dim">
            需求：{(sc.requirement_ids ?? []).join(', ') || '—'} · 规则：{(sc.rule_ids ?? []).join(', ') || '—'} · 转换：{(sc.transition_ids ?? []).join(', ') || '—'}
          </div>
          <div className="small dim">
            API：<span className="mono">{(sc.api_operations ?? []).join(' | ') || '—'}</span>
          </div>
          {(sc.expected_outcomes ?? []).length > 0 && (
            <div className="small dim">预期：{(sc.expected_outcomes ?? []).join('；')}</div>
          )}
          <CaseLinks keys={linked?.case_keys ?? []} />
        </div>
        {!sc.confirmed && (
          <Button size="sm" variant="secondary" loading={mutation.isPending} onClick={() => confirmOne('scenario', sc.id)}>
            确认
          </Button>
        )}
      </div>
    );
  };

  return (
    <Panel
      title="业务理解与场景覆盖"
      subtitle={`${analysis.source === 'deterministic_fallback' ? '确定性兜底模型' : '业务理解 Agent'} · ${analysis.summary || '实体 / 规则 / 状态机 / 业务场景'}`}
      actions={
        <div className="row" style={{ gap: 6, flexWrap: 'wrap' }}>
          <Badge tone={summary.all_confirmed ? 'success' : summary.rules_confirmed + summary.scenarios_confirmed + summary.transitions_confirmed > 0 ? 'warning' : 'neutral'}>
            人工确认：规则 {summary.rules_confirmed}/{summary.rules_total} · 场景 {summary.scenarios_confirmed}/{summary.scenarios_total} · 转换 {summary.transitions_confirmed}/{summary.transitions_total}
          </Badge>
          {selectedTotal > 0 && (
            <Button size="sm" variant="secondary" loading={mutation.isPending} onClick={confirmSelected}>
              确认已选（{selectedTotal}）
            </Button>
          )}
          {pendingTotal > 0 && (
            <Button size="sm" variant="primary" loading={mutation.isPending} onClick={confirmAllPending}>
              全部确认（{pendingTotal}）
            </Button>
          )}
          <Button size="sm" variant="secondary" onClick={() => query.refetch()}>刷新</Button>
        </div>
      }
    >
      <div className="stack" style={{ gap: 12 }}>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(170px, 1fr))', gap: 8 }}>
          {(['requirements', 'rules', 'transitions', 'scenarios', 'apis'] as const).map((name) => (
            <CoverageCard key={name} label={DIMENSION_LABEL[name]} dim={dimensions[name]} />
          ))}
        </div>
        <div className="small dim">
          覆盖阶段：生成 → 审批 → 执行 → 验证；每个业务项关联到具体测试用例，并回溯真实执行结果（已验证 = 至少一条关联用例执行通过）。
        </div>

        <div className="row" style={{ gap: 6, flexWrap: 'wrap', borderBottom: '1px solid var(--border)', paddingBottom: 8 }}>
          {([
            ['rules', `业务规则（${analysis.rules.length}）`],
            ['transitions', `状态转换（${analysis.transitions.length}）`],
            ['scenarios', `业务场景（${analysis.scenarios.length}）`],
            ['gaps', `未映射与缺口（${analysis.unmapped_requirements.length + analysis.gaps.length}）`],
          ] as const).map(([key, label]) => (
            <Button key={key} size="sm" variant={tab === key ? 'primary' : 'secondary'} onClick={() => setTab(key)}>
              {label}
            </Button>
          ))}
          <span className="small dim" style={{ marginLeft: 'auto' }}>
            实体 {analysis.entities.length} · 关系 {analysis.relations.length} · 动作→API {analysis.actions.length}
          </span>
        </div>

        {tab === 'rules' && (
          <div className="stack" style={{ gap: 8 }}>
            {analysis.rules.length === 0 && <EmptyState title="暂无业务规则" description="业务理解 Agent 未抽取到规则。" />}
            {analysis.rules.map((rule) => {
              const linked = dimensions.rules.items.find((item) => item.id === rule.id);
              return (
                <div key={rule.id} className="card" style={{ padding: '10px 12px', display: 'flex', gap: 10, alignItems: 'flex-start' }}>
                  <input
                    type="checkbox"
                    checked={selectedRules.has(rule.id)}
                    onChange={() => toggle(setSelectedRules, rule.id)}
                    aria-label={`选择业务规则 ${rule.id}`}
                    style={{ marginTop: 3 }}
                  />
                  <div className="stack" style={{ gap: 4, flex: 1 }}>
                    <div className="row" style={{ gap: 6, flexWrap: 'wrap' }}>
                      <span className="mono small" style={{ fontWeight: 600 }}>{rule.id}</span>
                      <Badge tone={rule.kind === 'authorization' ? 'danger' : rule.kind === 'state_transition' ? 'info' : 'neutral'}>{rule.kind}</Badge>
                      <Badge tone={rule.provenance === 'human_confirmed' ? 'success' : rule.provenance === 'inferred' ? 'warning' : 'neutral'}>
                        {PROVENANCE_LABEL[rule.provenance ?? ''] ?? rule.provenance ?? '未知来源'}
                      </Badge>
                      <Badge tone={rule.confirmed ? 'success' : 'neutral'}>{rule.confirmed ? '已人工确认' : '未确认'}</Badge>
                      <Badge tone={STAGE_TONE[linked?.status ?? 'uncovered'] ?? 'neutral'}>{STAGE_LABEL[linked?.status ?? 'uncovered'] ?? linked?.status}</Badge>
                      <span className="small dim">置信度 {confidenceLabel(rule.confidence)}</span>
                    </div>
                    <div className="small" style={{ fontWeight: 500 }}>{rule.statement}</div>
                    <div className="small dim">
                      需求：{(rule.requirement_ids ?? []).join(', ') || '—'} · 来源：{rule.source_ref || '—'}
                    </div>
                    <CaseLinks keys={linked?.case_keys ?? []} />
                  </div>
                  {!rule.confirmed && (
                    <Button size="sm" variant="secondary" loading={mutation.isPending} onClick={() => confirmOne('rule', rule.id)}>
                      确认
                    </Button>
                  )}
                </div>
              );
            })}
          </div>
        )}

        {tab === 'transitions' && (
          <div className="stack" style={{ gap: 8 }}>
            {analysis.transitions.length === 0 && <EmptyState title="暂无状态转换" description="当前业务未识别到状态机，或目标操作不涉及状态变更。" />}
            {analysis.transitions.map(renderTransition)}
          </div>
        )}

        {tab === 'scenarios' && (
          <div className="stack" style={{ gap: 8 }}>
            {analysis.scenarios.length === 0 && <EmptyState title="暂无业务场景" description="业务理解 Agent 未生成业务场景。" />}
            {analysis.scenarios.map(renderScenario)}
          </div>
        )}

        {tab === 'gaps' && (
          <div className="stack" style={{ gap: 8 }}>
            {analysis.unmapped_requirements.length === 0 && analysis.gaps.length === 0 ? (
              <InlineNotice tone="success" title="未发现未映射需求或覆盖缺口">所有需求均已映射到业务规则/API，且关键状态转换与异常场景均有覆盖。</InlineNotice>
            ) : (
              <>
                {analysis.unmapped_requirements.length > 0 && (
                  <InlineNotice tone="warning" title={`未映射到 API 的需求（${analysis.unmapped_requirements.length}）`}>
                    {analysis.unmapped_requirements.join(', ')}
                  </InlineNotice>
                )}
                {analysis.gaps.length > 0 && (
                  <div className="stack" style={{ gap: 6 }}>
                    {analysis.gaps.map((gap, idx) => (
                      <div key={`${idx}-${gap}`} className="card small" style={{ padding: '8px 10px' }}>{gap}</div>
                    ))}
                  </div>
                )}
              </>
            )}
          </div>
        )}
      </div>
    </Panel>
  );
}