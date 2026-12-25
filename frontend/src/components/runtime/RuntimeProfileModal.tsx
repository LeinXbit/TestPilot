import { Play, Save } from 'lucide-react';
import type { RuntimeTestResult } from '../../api/types';
import { Button, Field, InlineNotice, Modal, Select } from '../ui';
import { PROTOCOL_NOTE, type RuntimeFormState } from './runtimeHelpers';

export function RuntimeProfileModal({
  open,
  editingName,
  form,
  setForm,
  error,
  testResult,
  saving,
  testing,
  onClose,
  onTest,
  onSave,
}: {
  open: boolean;
  editingName: string | null;
  form: RuntimeFormState;
  setForm: React.Dispatch<React.SetStateAction<RuntimeFormState>>;
  error: string;
  testResult: RuntimeTestResult | null;
  saving: boolean;
  testing: boolean;
  onClose: () => void;
  onTest: () => void;
  onSave: () => void;
}) {
  return (
    <Modal
      open={open}
      onClose={saving ? () => undefined : onClose}
      title={editingName ? `编辑 Runtime Profile · ${editingName}` : '新增 Runtime Profile'}
      subtitle="内置 LLM 或外部命令 Agent；外部 Agent 必须实现 testpilot.agent.v1 协议"
      size="lg"
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={saving}>取消</Button>
          <Button
            variant="secondary"
            icon={<Play size={13} />}
            loading={testing}
            onClick={onTest}
            title={form.kind === 'command' && !editingName ? '保存后从 Profile 列表执行协议测试' : '测试已保存的 Runtime Profile'}
          >
            {form.kind === 'command' && editingName ? '测试已保存版本' : '协议测试'}
          </Button>
          <Button variant="primary" icon={<Save size={13} />} loading={saving} onClick={onSave}>
            保存 Profile
          </Button>
        </>
      }
    >
      <div className="stack">
        {error && <InlineNotice tone="danger" title="无法保存">{error}</InlineNotice>}
        {testResult && (
          <InlineNotice tone={testResult.ok ? 'success' : 'danger'} title={testResult.ok ? '协议测试通过' : '协议测试失败'}>
            {testResult.detail} · 耗时 {Math.round(testResult.latency_ms)} ms
          </InlineNotice>
        )}
        <div className="field-grid">
          <Field label="Profile 名称" required hint="小写字母、数字、下划线或连字符；保存后在角色绑定中使用">
            <input value={form.name} disabled={Boolean(editingName)} onChange={(event) => setForm((prev) => ({ ...prev, name: event.target.value.toLowerCase() }))} placeholder="例如 claude-code / my-wrapper" />
          </Field>
          <Field label="Runtime 类型" required>
            <Select
              value={form.kind}
              disabled={form.name === 'builtin'}
              onChange={(value) => setForm((prev) => ({ ...prev, kind: value === 'builtin' ? 'builtin' : 'command' }))}
              options={[
                { value: 'builtin', label: '内置 LLM Runtime' },
                { value: 'command', label: '外部命令 Runtime（testpilot.agent.v1）' },
              ]}
              ariaLabel="Runtime 类型"
            />
          </Field>
          <Field label="说明" className="full">
            <input value={form.description} onChange={(event) => setForm((prev) => ({ ...prev, description: event.target.value }))} placeholder="这个 Runtime 负责哪些角色、接入的是什么 Agent" />
          </Field>
        </div>
        {form.kind === 'command' && (
          <>
            <Field label="启动命令（每行一个参数）" required hint="直接 argv 执行，不经过 shell；第一行是可执行文件，后续每行是一个参数">
              <textarea rows={4} value={form.commandText} onChange={(event) => setForm((prev) => ({ ...prev, commandText: event.target.value }))} placeholder={'python\nmy_agent_wrapper.py'} />
            </Field>
            <div className="field-grid">
              <Field label="超时（秒）">
                <input type="number" min="1" max="1800" value={form.timeout_s} onChange={(event) => setForm((prev) => ({ ...prev, timeout_s: Number(event.target.value) }))} />
              </Field>
              <Field label="工作目录（可选）" hint="留空使用后端项目根目录">
                <input value={form.working_dir} onChange={(event) => setForm((prev) => ({ ...prev, working_dir: event.target.value }))} placeholder="留空即可" />
              </Field>
            </div>
            <Field label="环境变量（每行 KEY=VALUE）" hint="编辑已有 Profile 时，*** 表示沿用已保存的值；外部 MCP 调用无法读取或修改这些变量">
              <textarea rows={3} value={form.envText} onChange={(event) => setForm((prev) => ({ ...prev, envText: event.target.value }))} placeholder="MY_AGENT_HOME=/opt/agent" />
            </Field>
            <label className="checkbox-row">
              <input type="checkbox" checked={form.append_task_file} onChange={(event) => setForm((prev) => ({ ...prev, append_task_file: event.target.checked }))} />
              <span>把 task 信封 JSON 文件路径作为最后一个参数追加（取消勾选则使用占位符 {'{task_file}'}）</span>
            </label>
          </>
        )}
        <div className="small dim">{PROTOCOL_NOTE}</div>
      </div>
    </Modal>
  );
}