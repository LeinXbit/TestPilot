import { useEffect, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { FileText, Play, Rocket, Upload, X } from 'lucide-react';
import { api } from '../api/endpoints';
import { queryKeys } from '../api/queryKeys';
import { describeError } from '../api/client';
import type { DocumentUploadResponse, TargetCreateInput } from '../api/types';
import { cn, Field, InlineNotice, Modal, Button, Select, useToast } from './ui';

interface NewRunModalProps {
  open: boolean;
  onClose: () => void;
  initialTargetKey?: string;
  initialTargetId?: string;
}

export function NewRunModal({ open, onClose, initialTargetKey, initialTargetId }: NewRunModalProps) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const { toast } = useToast();

  const targetsQuery = useQuery({
    queryKey: queryKeys.targets.all,
    queryFn: ({ signal }) => api.targets.list(signal),
    enabled: open,
  });
  const modelsQuery = useQuery({
    queryKey: queryKeys.system.models,
    queryFn: ({ signal }) => api.system.models(signal),
    enabled: open,
    staleTime: 60_000,
  });

  const [title, setTitle] = useState('');
  const [targetValue, setTargetValue] = useState('');
  const [baseUrl, setBaseUrl] = useState('');
  const [requirementText, setRequirementText] = useState('');
  const [mode, setMode] = useState<'text' | 'file'>('text');
  const [file, setFile] = useState<File | null>(null);
  const [uploaded, setUploaded] = useState<DocumentUploadResponse | null>(null);
  const [uploading, setUploading] = useState(false);
  const [modelOverride, setModelOverride] = useState('');
  const [autoApprove, setAutoApprove] = useState(false);
  const [startNow, setStartNow] = useState(true);
  const [formError, setFormError] = useState('');

  const targets = targetsQuery.data;
  const selectedConfig = useMemo(() => {
    if (!targets || !targetValue) return null;
    if (targetValue.startsWith('cfg:')) {
      const id = targetValue.slice(4);
      const target = targets.configured.find((item) => item.id === id);
      return target
        ? {
            key: target.adapter_key,
            id: target.id,
            name: target.name,
            baseUrl: target.base_url,
            sample: undefined as string | undefined,
            endpoints: target.endpoints ?? [],
            configured: true,
          }
        : null;
    }
    const target = targets.builtin.find((item) => item.key === targetValue);
    return target
      ? {
          key: target.key,
          id: undefined as string | undefined,
          name: target.name,
          baseUrl: target.default_base_url,
          sample: target.sample_requirement,
          endpoints: target.endpoints ?? [],
          configured: false,
        }
      : null;
  }, [targets, targetValue]);

  useEffect(() => {
    if (!open) return;
    setTitle('');
    setMode('text');
    setRequirementText('');
    setFile(null);
    setUploaded(null);
    setModelOverride('');
    setAutoApprove(false);
    setStartNow(true);
    setFormError('');
    setBaseUrl('');
    if (initialTargetId) setTargetValue(`cfg:${initialTargetId}`);
    else if (initialTargetKey) setTargetValue(initialTargetKey);
    else setTargetValue('gin_vue_admin');
  }, [open, initialTargetId, initialTargetKey]);

  useEffect(() => {
    if (selectedConfig) setBaseUrl(selectedConfig.baseUrl);
  }, [selectedConfig]);

  const modelOptions = useMemo(() => {
    const models = modelsQuery.data;
    if (!models) return [];
    const entries = Object.entries(models.profiles ?? {});
    return entries.map(([name, profile]) => ({
      label: `${name} · ${profile.model ?? 'default'}`,
      value: `${name}:${profile.model ?? ''}`,
    }));
  }, [modelsQuery.data]);

  const createMutation = useMutation({
    mutationFn: async () => {
      if (!selectedConfig) throw new Error('请选择测试目标');
      if (!title.trim()) throw new Error('请填写测试项目标题');
      let documentId: number | undefined;
      if (mode === 'file') {
        if (!file) throw new Error('请选择要上传的需求文档');
        let doc = uploaded;
        if (!doc || doc.filename !== file.name) {
          doc = await api.documents.upload(file);
          setUploaded(doc);
        }
        documentId = doc.document_id;
      } else if (!requirementText.trim()) {
        throw new Error('请粘贴需求文本，或切换为上传需求文档');
      }

      const payload = {
        title: title.trim(),
        ...(mode === 'text' ? { requirement_text: requirementText.trim() } : { document_id: documentId }),
        target_key: selectedConfig.key,
        ...(selectedConfig.id ? { target_id: selectedConfig.id } : {}),
        ...(baseUrl.trim() && baseUrl.trim() !== selectedConfig.baseUrl ? { target_base_url: baseUrl.trim() } : {}),
        ...(modelOverride.trim() ? { model_override: modelOverride.trim() } : {}),
        auto_approve: autoApprove,
      };

      const task = await api.tasks.create(payload);
      let started = false;
      if (startNow) {
        try {
          await api.tasks.run(task.id);
          started = true;
        } catch (error) {
          // The project exists even if the immediate run request failed; keep it and inform the user.
          return { taskId: task.id, started, runError: describeError(error) };
        }
      }
      return { taskId: task.id, started, runError: '' };
    },
    onSuccess: async ({ taskId, started, runError }) => {
      await queryClient.invalidateQueries({ queryKey: queryKeys.tasks.all });
      await queryClient.invalidateQueries({ queryKey: queryKeys.overview });
      if (runError) {
        toast(`项目已创建，但启动执行失败：${runError}`, 'warning');
      } else {
        toast(started ? '测试项目已创建并开始运行' : '测试项目已创建', 'success');
      }
      onClose();
      navigate(`/runs/${taskId}`);
    },
  });

  const submit = () => {
    setFormError('');
    createMutation.mutate(undefined, {
      onError: (error) => setFormError(describeError(error)),
    });
  };

  const onFileChange = async (nextFile: File | null) => {
    setFile(nextFile);
    setUploaded(null);
    setFormError('');
    if (!nextFile) return;
    setUploading(true);
    try {
      const doc = await api.documents.upload(nextFile);
      setUploaded(doc);
    } catch (error) {
      setFile(null);
      setFormError(`文档上传失败：${describeError(error)}`);
    } finally {
      setUploading(false);
    }
  };

  const targetSelectOptions = useMemo(() => {
    if (!targets) return [{ value: '', label: '加载目标中…' }];
    return [
      ...targets.builtin.map((target) => ({
        value: target.key,
        label: `Builtin · ${target.name}`,
      })),
      ...targets.configured.map((target) => ({
        value: `cfg:${target.id}`,
        label: `Configured · ${target.name} (${target.environment})`,
      })),
    ];
  }, [targets]);

  // Avoid unused type import while keeping the payload type documented for future field additions.
  const _targetTypeCheck: TargetCreateInput | null = null;
  void _targetTypeCheck;

  const sampleBtn = selectedConfig?.sample ? (
    <Button
      size="sm"
      variant="ghost"
      icon={<FileText size={13} />}
      onClick={() => {
        setMode('text');
        setRequirementText(selectedConfig.sample ?? '');
        if (!title.trim()) setTitle(`${selectedConfig.name} requirement run`);
      }}
    >
      载入示例需求
    </Button>
  ) : null;

  return (
    <Modal
      open={open}
      onClose={createMutation.isPending ? () => undefined : onClose}
      title="New Test Project"
      subtitle="接入一个需求文档，选择目标环境并启动多 Agent 测试流程"
      size="lg"
      footer={
        <>
          <span className="small dim" style={{ marginRight: 'auto' }}>
            {selectedConfig ? `${selectedConfig.endpoints.length} endpoints in catalogue` : ''}
          </span>
          <Button variant="ghost" onClick={onClose} disabled={createMutation.isPending}>
            取消
          </Button>
          <Button variant="primary" icon={startNow ? <Rocket size={14} /> : <Play size={14} />} loading={createMutation.isPending} onClick={submit}>
            {startNow ? '创建并运行' : '仅创建项目'}
          </Button>
        </>
      }
    >
      <div className="stack">
        {formError && <InlineNotice tone="danger" title="无法创建测试项目">{formError}</InlineNotice>}
        {targetsQuery.isError && (
          <InlineNotice tone="danger" title="目标目录加载失败">{describeError(targetsQuery.error)}</InlineNotice>
        )}

        <div className="field-grid">
          <Field label="项目标题" required className="full">
            <input
              type="text"
              value={title}
              onChange={(event) => setTitle(event.target.value)}
              placeholder="例如：gin-vue-admin 用户管理回归测试"
              maxLength={200}
            />
          </Field>

          <Field label="测试目标" required hint="Builtin 适配器或已在 Projects & Targets 中接入的 Configured Target">
            <Select value={targetValue} onChange={setTargetValue} options={targetSelectOptions} ariaLabel="测试目标" />
          </Field>

          <Field label="Base URL 覆盖" hint="留空使用目标默认地址；仅允许已授权主机">
            <input type="url" value={baseUrl} onChange={(event) => setBaseUrl(event.target.value)} placeholder="http://127.0.0.1:8888" />
          </Field>

          <Field label="模型覆盖（可选）" hint={modelsQuery.data?.override_format ?? 'provider:model，例如 local:qwen2.5:3b 或 cloud:deepseek-ai/...'}>
            <input
              type="text"
              list="model-override-options"
              value={modelOverride}
              onChange={(event) => setModelOverride(event.target.value)}
              placeholder="使用系统默认模型"
              maxLength={160}
            />
            <datalist id="model-override-options">
              {modelOptions.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </datalist>
          </Field>

          <Field label="审批策略" hint="默认在生成用例后暂停，等待人工审批再执行">
            <label className="checkbox-row" style={{ paddingTop: 5 }}>
              <input type="checkbox" checked={autoApprove} onChange={(event) => setAutoApprove(event.target.checked)} />
              <span>
                自动批准全部用例（跳过 Human Approval）
                <span className="field-hint" style={{ display: 'block' }}>
                  仅用于受控回归；自动执行生成的用例可能产生写操作。
                </span>
              </span>
            </label>
          </Field>

          <div className="full">
            <div className="row-between" style={{ marginBottom: 6 }}>
              <div className="tabs" style={{ borderBottom: 'none' }}>
                <button type="button" className={cn('tab', mode === 'text' && 'active')} onClick={() => setMode('text')}>
                  <FileText size={13} /> 粘贴需求文本
                </button>
                <button type="button" className={cn('tab', mode === 'file' && 'active')} onClick={() => setMode('file')}>
                  <Upload size={13} /> 上传需求文档
                </button>
              </div>
              {sampleBtn}
            </div>

            {mode === 'text' ? (
              <Field label="需求说明（Markdown / 纯文本）" required>
                <textarea
                  rows={10}
                  value={requirementText}
                  onChange={(event) => setRequirementText(event.target.value)}
                  placeholder={'粘贴接口需求、业务规则或验收标准。\n\n系统将按 Markdown 分块抽取可测需求、检索知识库证据、生成 API 测试用例并进入人工审批。'}
                />
              </Field>
            ) : (
              <div className="stack" style={{ gap: 8 }}>
                <Field label="需求文档" hint="支持 .md / .markdown / .txt / .pdf，最大 5MB">
                  <input
                    key={file ? file.name : 'empty'}
                    type="file"
                    accept=".md,.markdown,.txt,.pdf"
                    onChange={(event) => onFileChange(event.target.files?.[0] ?? null)}
                    disabled={uploading}
                    style={{ padding: '5px 7px', height: 'auto', background: 'var(--bg-0)' }}
                  />
                </Field>
                {(uploading || uploaded || file) && (
                  <div className="row" style={{ fontSize: 11.5 }}>
                    {uploading ? (
                      <span className="muted">正在上传并解析文档…</span>
                    ) : uploaded ? (
                      <>
                        <span className="badge tone-success">Document #{uploaded.document_id}</span>
                        <span className="muted">
                          {uploaded.filename} · {uploaded.chars.toLocaleString()} chars
                        </span>
                        <Button
                          size="sm"
                          variant="ghost"
                          icon={<X size={12} />}
                          onClick={() => {
                            setFile(null);
                            setUploaded(null);
                          }}
                        >
                          移除
                        </Button>
                      </>
                    ) : file ? (
                      <span className="muted">{file.name}</span>
                    ) : null}
                  </div>
                )}
              </div>
            )}
          </div>
        </div>

        <label className="checkbox-row">
          <input type="checkbox" checked={startNow} onChange={(event) => setStartNow(event.target.checked)} />
          <span>
            创建后立即启动运行
            <span className="field-hint" style={{ display: 'block' }}>
              取消勾选则仅登记项目，可在 Test Runs 页面稍后启动。
            </span>
          </span>
        </label>
      </div>
    </Modal>
  );
}