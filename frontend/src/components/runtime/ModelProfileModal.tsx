import { Play, Save } from 'lucide-react';
import type { ModelConnectionResult, ModelProfileInput } from '../../api/types';
import { Button, Field, InlineNotice, Modal, Select } from '../ui';

export function ModelProfileModal({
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
  form: ModelProfileInput;
  setForm: React.Dispatch<React.SetStateAction<ModelProfileInput>>;
  error: string;
  testResult: ModelConnectionResult | null;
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
      title={editingName ? `编辑模型 Provider · ${editingName}` : '新增模型 Provider'}
      subtitle="API-first：填写 OpenAI-compatible 服务地址与模型；Ollama 作为可选本地 Provider"
      size="lg"
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={saving}>取消</Button>
          <Button variant="secondary" icon={<Play size={13} />} loading={testing} onClick={onTest}>
            测试连接
          </Button>
          <Button variant="primary" icon={<Save size={13} />} loading={saving} onClick={onSave}>
            保存 Provider
          </Button>
        </>
      }
    >
      <div className="stack">
        {error && <InlineNotice tone="danger" title="保存失败">{error}</InlineNotice>}
        {testResult && (
          <InlineNotice tone={testResult.ok ? 'success' : 'danger'} title={testResult.ok ? '连接成功' : '连接失败'}>
            {testResult.detail}{testResult.ok ? ` · 耗时 ${Math.round(testResult.latency_ms)} ms` : ''}
            {testResult.available_models && testResult.available_models.length > 0 && (
              <div className="small dim" style={{ marginTop: 4 }}>
                可用模型示例：{testResult.available_models.slice(0, 5).join('、')}
              </div>
            )}
          </InlineNotice>
        )}
        <div className="field-grid">
          <Field label="Provider 名称" required hint="小写字母、数字、下划线或连字符；编辑时不可改名">
            <input
              value={form.name}
              disabled={Boolean(editingName)}
              onChange={(event) => setForm((prev) => ({ ...prev, name: event.target.value.toLowerCase() }))}
              placeholder="例如 siliconflow / deepseek / local"
            />
          </Field>
          <Field label="接入类型" required>
            <Select
              value={form.type}
              onChange={(value) =>
                setForm((prev) => ({
                  ...prev,
                  type: value as ModelProfileInput['type'],
                  base_url:
                    value === 'ollama'
                      ? 'http://127.0.0.1:11434'
                      : value === 'openai' && prev.type !== 'openai'
                        ? 'https://api.siliconflow.cn/v1'
                        : prev.base_url,
                }))
              }
              options={[
                { value: 'openai', label: 'OpenAI-compatible API（推荐）' },
                { value: 'ollama', label: '本地 Ollama（可选）' },
              ]}
              ariaLabel="接入类型"
            />
          </Field>
          <Field label="显示名称">
            <input value={form.label ?? ''} onChange={(event) => setForm((prev) => ({ ...prev, label: event.target.value }))} placeholder="例如 SiliconFlow DeepSeek" />
          </Field>
          <Field label="模型名称" required hint="使用服务商提供的完整模型 ID">
            <input value={form.model} onChange={(event) => setForm((prev) => ({ ...prev, model: event.target.value }))} placeholder="deepseek-ai/DeepSeek-V3" />
          </Field>
          <Field label="Base URL" required className="full" hint={form.type === 'ollama' ? 'Ollama 服务地址，例如 http://127.0.0.1:11434' : 'OpenAI-compatible 地址，通常以 /v1 结尾'}>
            <input value={form.base_url} onChange={(event) => setForm((prev) => ({ ...prev, base_url: event.target.value }))} placeholder="https://api.siliconflow.cn/v1" />
          </Field>
          {form.type !== 'ollama' && form.type !== 'stub' && (
            <Field label="API Key" className="full" hint={editingName ? '留空表示保持原有密钥不变；密钥保存后不会再回显' : '密钥只写不读，保存后界面仅显示是否已配置'}>
              <input
                type="password"
                autoComplete="new-password"
                value={form.api_key ?? ''}
                onChange={(event) => setForm((prev) => ({ ...prev, api_key: event.target.value }))}
                placeholder={editingName ? '留空保持不变' : '粘贴 API Key'}
              />
            </Field>
          )}
          <Field label="Temperature">
            <input type="number" step="0.05" min="0" max="2" value={form.temperature ?? 0.1} onChange={(event) => setForm((prev) => ({ ...prev, temperature: Number(event.target.value) }))} />
          </Field>
          <Field label="超时（秒）">
            <input type="number" min="1" max="1800" value={form.timeout_s ?? 120} onChange={(event) => setForm((prev) => ({ ...prev, timeout_s: Number(event.target.value) }))} />
          </Field>
          {form.type === 'ollama' && (
            <>
              <Field label="上下文窗口 num_ctx">
                <input type="number" min="256" max="131072" value={form.num_ctx ?? 2048} onChange={(event) => setForm((prev) => ({ ...prev, num_ctx: Number(event.target.value) }))} />
              </Field>
              <Field label="最大输出 num_predict">
                <input type="number" min="64" max="16384" value={form.num_predict ?? 620} onChange={(event) => setForm((prev) => ({ ...prev, num_predict: Number(event.target.value) }))} />
              </Field>
            </>
          )}
        </div>
      </div>
    </Modal>
  );
}