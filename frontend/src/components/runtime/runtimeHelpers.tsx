import type { ConfigVersion, ModelProfileInput, RuntimeProfile, RuntimeProfileInput } from '../../api/types';
import { fmtCompactTime } from '../../lib/format';
import { Badge, Button, Panel } from '../ui';

export const ROLE_LABELS: Record<string, string> = {
  requirement: '需求分析 Agent',
  knowledge: '知识检索 Agent',
  business: '业务理解 Agent',
  test_design: '测试设计 Agent',
  review: '评审 Agent',
  defect: '缺陷分析 Agent',
  default: '默认模型',
};

export const REASONING_ROLES = ['requirement', 'knowledge', 'business', 'test_design', 'review', 'defect'];
export const RUNTIME_EXAMPLE = `{
  "task_id": "…",
  "role": "test_design",
  "node": "test_design_agent",
  "system_prompt": "…",
  "context": { … },
  "schema_name": "TestDesignOutput",
  "json_schema": { … }
}`;
export const PROTOCOL_NOTE = '实现 testpilot.agent.v1 的外部 Agent 需在 role=protocol_test 时输出 {"ok": true, "message": "pong"}，用于控制台协议握手测试。';

export function emptyModelForm(): ModelProfileInput {
  return {
    name: '',
    type: 'openai',
    label: '',
    model: '',
    base_url: 'https://api.siliconflow.cn/v1',
    api_key: '',
    temperature: 0.1,
    timeout_s: 120,
    num_ctx: 2048,
    num_predict: 620,
    keep_alive: '30m',
  };
}

export interface RuntimeFormState {
  name: string;
  kind: 'builtin' | 'command';
  description: string;
  enabled: boolean;
  commandText: string;
  timeout_s: number;
  working_dir: string;
  envText: string;
  append_task_file: boolean;
}

export function emptyRuntimeForm(): RuntimeFormState {
  return {
    name: '',
    kind: 'command',
    description: '',
    enabled: true,
    commandText: 'python\nmy_agent_wrapper.py',
    timeout_s: 180,
    working_dir: '',
    envText: '',
    append_task_file: true,
  };
}

export function runtimeToForm(profile: RuntimeProfile): RuntimeFormState {
  return {
    name: profile.name,
    kind: profile.kind === 'builtin' ? 'builtin' : 'command',
    description: profile.description ?? '',
    enabled: profile.enabled !== false,
    commandText: [...(profile.command ?? []), ...(profile.args ?? [])].join('\n'),
    timeout_s: profile.timeout_s ?? 180,
    working_dir: profile.working_dir ?? '',
    envText: Object.keys(profile.env ?? {}).map((key) => `${key}=***`).join('\n'),
    append_task_file: profile.append_task_file !== false,
  };
}

export function formToRuntimePayload(form: RuntimeFormState): RuntimeProfileInput {
  const command = form.commandText
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean);
  const env: Record<string, string> = {};
  for (const line of form.envText.split('\n')) {
    const text = line.trim();
    if (!text) continue;
    const idx = text.indexOf('=');
    if (idx <= 0) throw new Error(`环境变量格式应为 KEY=VALUE：${text}`);
    env[text.slice(0, idx).trim()] = text.slice(idx + 1);
  }
  return {
    name: form.name.trim(),
    kind: form.kind,
    description: form.description.trim(),
    enabled: form.enabled,
    ...(form.kind === 'command'
      ? {
          command,
          args: [],
          timeout_s: Number(form.timeout_s) || 180,
          env,
          working_dir: form.working_dir.trim() || null,
          append_task_file: form.append_task_file,
        }
      : {}),
  };
}

export function HistoryPanel({
  title,
  versions,
  onRollback,
  rolling,
}: {
  title: string;
  versions: ConfigVersion[];
  onRollback: (version: number) => void;
  rolling: boolean;
}) {
  return (
    <Panel title={title} subtitle="每次修改生成不可变版本；回滚会创建新版本并保留完整历史" flush>
      {versions.length === 0 ? (
        <div className="empty-inline">尚无持久化版本，当前使用环境变量或默认值。</div>
      ) : (
        <div className="table-wrap">
          <table className="data-table compact">
            <thead>
              <tr>
                <th>版本</th>
                <th>说明</th>
                <th>状态</th>
                <th>时间</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {versions.map((version) => (
                <tr key={`${version.namespace}-${version.version}`}>
                  <td className="mono">v{version.version}</td>
                  <td className="small">{version.summary || '—'}</td>
                  <td>{version.active ? <Badge tone="success">当前生效</Badge> : <Badge tone="neutral">历史</Badge>}</td>
                  <td className="small dim">{version.created_at ? fmtCompactTime(version.created_at) : '—'}</td>
                  <td className="actions">
                    <Button
                      size="sm"
                      variant="secondary"
                      disabled={version.active || rolling}
                      onClick={() => onRollback(version.version)}
                    >
                      回滚至此版本
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}