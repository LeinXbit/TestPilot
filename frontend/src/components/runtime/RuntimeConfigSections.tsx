import { Bot, CheckCircle2, Pencil, Play, Save, Terminal, Trash2 } from 'lucide-react';
import type { RuntimeProfile, RuntimeRole, RuntimeTestRecord, RuntimeTestResult } from '../../api/types';
import { fmtCompactTime } from '../../lib/format';
import { Badge, Button, CodeBlock, CopyButton, Field, Panel, Select, StatusPill } from '../ui';
import { PROTOCOL_NOTE, REASONING_ROLES, ROLE_LABELS, RUNTIME_EXAMPLE } from './runtimeHelpers';

interface RuntimeProfileCardProps {
  profile: RuntimeProfile;
  result?: RuntimeTestResult;
  testing: boolean;
  onTest: () => void;
  onEdit: () => void;
  onDelete: () => void;
}

export function RuntimeProfileCard({ profile, result, testing, onTest, onEdit, onDelete }: RuntimeProfileCardProps) {
  const isBuiltin = profile.kind === 'builtin';
  return (
    <div className="runtime-card">
      <div className="runtime-card-head">
        <div className="row" style={{ gap: 7 }}>
          {isBuiltin ? <Bot size={14} style={{ color: 'var(--cyan)' }} /> : <Terminal size={14} style={{ color: 'var(--violet)' }} />}
          <span className="runtime-role">{profile.name}</span>
          {isBuiltin && <Badge tone="info">内置</Badge>}
        </div>
        <StatusPill tone={!profile.enabled ? 'neutral' : result ? (result.ok ? 'success' : 'danger') : 'success'}>
          {!profile.enabled ? '已停用' : result ? (result.ok ? '协议通过' : '协议失败') : '已启用'}
        </StatusPill>
      </div>
      <div className="small dim">{profile.description || (isBuiltin ? '使用平台模型配置执行推理角色' : '外部命令 Agent Runtime')}</div>
      {!isBuiltin && (
        <dl className="kv-list">
          <div className="kv-row">
            <dt>启动命令</dt>
            <dd className="mono small">{(profile.command ?? []).join(' ') || '—'}</dd>
          </div>
          <div className="kv-row">
            <dt>超时 / 任务信封</dt>
            <dd className="small">{profile.timeout_s ?? 180}s · {profile.append_task_file !== false ? '作为参数追加 task 文件' : '占位符 {task_file}'}</dd>
          </div>
          {profile.env_keys && profile.env_keys.length > 0 && (
            <div className="kv-row">
              <dt>环境变量</dt>
              <dd className="row" style={{ gap: 4 }}>
                {profile.env_keys.map((key) => <span className="tag" key={key}>{key}</span>)}
              </dd>
            </div>
          )}
        </dl>
      )}
      {result && (
        <div className={`notice ${result.ok ? 'notice-success' : 'notice-danger'}`} style={{ marginTop: 8 }}>
          <div className="notice-body small">{result.detail}</div>
        </div>
      )}
      <div className="row" style={{ gap: 4, marginTop: 8 }}>
        <Button size="sm" variant="secondary" icon={<Play size={12} />} loading={testing} onClick={onTest}>
          协议测试
        </Button>
        <Button size="sm" variant="ghost" icon={<Pencil size={12} />} onClick={onEdit}>
          编辑
        </Button>
        {!isBuiltin && (
          <Button size="sm" variant="ghost" icon={<Trash2 size={12} />} onClick={onDelete}>
            删除
          </Button>
        )}
      </div>
    </div>
  );
}

interface RoleBindingsPanelProps {
  bindings: Record<string, string>;
  fallback: string;
  profiles: RuntimeProfile[];
  dirty: boolean;
  saving: boolean;
  onBindingChange: (role: string, value: string) => void;
  onFallbackChange: (value: string) => void;
  onSave: () => void;
}

export function RoleBindingsPanel({
  bindings,
  fallback,
  profiles,
  dirty,
  saving,
  onBindingChange,
  onFallbackChange,
  onSave,
}: RoleBindingsPanelProps) {
  return (
    <Panel
      title="角色绑定与降级策略"
      subtitle="只有推理角色可替换；外部命令不可用时按策略回退内置 LLM 或直接失败"
      actions={
        <Button variant="primary" size="sm" icon={<Save size={13} />} loading={saving} disabled={!dirty} onClick={onSave}>
          保存绑定
        </Button>
      }
    >
      <div className="stack" style={{ gap: 10 }}>
        <div className="field-grid">
          {REASONING_ROLES.map((role) => (
            <Field key={role} label={ROLE_LABELS[role] ?? role}>
              <Select
                value={bindings[role] ?? 'builtin'}
                onChange={(value) => onBindingChange(role, value)}
                options={profiles.map((profile) => ({
                  value: profile.name,
                  label: `${profile.name}${profile.kind === 'builtin' ? '（内置）' : '（外部命令）'}${profile.enabled ? '' : ' · 已停用'}`,
                }))}
                ariaLabel={`${ROLE_LABELS[role] ?? role} Runtime`}
              />
            </Field>
          ))}
        </div>
        <Field label="降级策略" hint="绑定的 Profile 被停用或删除时的行为">
          <Select
            value={fallback}
            onChange={onFallbackChange}
            options={[
              { value: 'builtin', label: '回退到内置 LLM Runtime' },
              { value: 'fail', label: '直接失败（不静默回退）' },
            ]}
            ariaLabel="降级策略"
          />
        </Field>
      </div>
    </Panel>
  );
}

export function RuntimeProtocolPanel({ deterministicComponents }: { deterministicComponents: string[] }) {
  return (
    <Panel
      title="协议与安全边界"
      subtitle="外部 Agent 需要实现 testpilot.agent.v1 的任务信封"
      actions={<CopyButton text={RUNTIME_EXAMPLE} label="复制信封示例" />}
    >
      <CodeBlock maxHeight={170}>{RUNTIME_EXAMPLE}</CodeBlock>
      <div className="small dim" style={{ marginTop: 8, lineHeight: 1.6 }}>{PROTOCOL_NOTE}</div>
      <div className="row" style={{ gap: 6, marginTop: 10, flexWrap: 'wrap' }}>
        {deterministicComponents.map((component) => (
          <Badge tone="success" mono key={component}>
            <CheckCircle2 size={11} /> {component}
          </Badge>
        ))}
      </div>
    </Panel>
  );
}

export function RuntimeMatrixPanel({ roleEntries }: { roleEntries: RuntimeRole[] }) {
  return (
    <Panel title="生效运行时矩阵" subtitle="每个推理角色当前解析到的 Runtime 与模型" flush>
      <div className="table-wrap">
        <table className="data-table compact">
          <thead>
            <tr>
              <th>角色</th>
              <th>Runtime</th>
              <th>Profile</th>
              <th>生效模型 / 命令</th>
              <th>来源</th>
            </tr>
          </thead>
          <tbody>
            {roleEntries.map((role) => {
              const isCommand = role.type === 'command';
              return (
                <tr key={role.role}>
                  <td>
                    <div className="cell-main small">{ROLE_LABELS[role.role] ?? role.role}</div>
                    <div className="cell-id">{role.role}</div>
                  </td>
                  <td>
                    <Badge tone={isCommand ? 'violet' : 'info'}>{isCommand ? '外部命令' : '内置 LLM'}</Badge>
                  </td>
                  <td className="mono small">{role.profile ?? 'builtin'}</td>
                  <td className="mono small">{isCommand ? role.name : `${role.provider ?? '—'} / ${role.model ?? '—'}`}</td>
                  <td className="small dim">{role.source ?? 'default'}{role.fallback_reason ? ` · ${role.fallback_reason}` : ''}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}

export function RuntimeTestRecordsPanel({ records }: { records: RuntimeTestRecord[] }) {
  if (!records || records.length === 0) return null;
  return (
    <Panel title="最近协议与连接测试记录" subtitle="测试结果会写入审计记录，便于排查外部 Agent 接入问题" flush>
      <div className="table-wrap">
        <table className="data-table compact">
          <thead>
            <tr>
              <th>Profile</th>
              <th>类型</th>
              <th>结果</th>
              <th className="num">耗时</th>
              <th>说明</th>
              <th>时间</th>
            </tr>
          </thead>
          <tbody>
            {records.slice(0, 10).map((record, index) => (
              <tr key={record.id ?? index}>
                <td className="mono small">{record.profile}</td>
                <td className="small">{record.kind}</td>
                <td><Badge tone={record.ok ? 'success' : 'danger'}>{record.ok ? '通过' : '失败'}</Badge></td>
                <td className="num small">{Math.round(record.latency_ms)} ms</td>
                <td className="small" style={{ maxWidth: 380 }}>{record.message}</td>
                <td className="small dim">{record.created_at ? fmtCompactTime(record.created_at) : '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}