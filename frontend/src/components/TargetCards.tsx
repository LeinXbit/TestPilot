import { Eye, Plus, ShieldAlert, ShieldCheck, Trash2 } from 'lucide-react';
import type { BuiltinTarget, ConfiguredTarget, InspectorReport } from '../api/types';
import type { Tone } from '../lib/constants';
import { fmtCompactTime } from '../lib/format';
import { Badge, Button, StatusPill } from './ui';

export interface TargetFormState {
  name: string;
  adapter_type: 'openapi' | 'postman' | 'http';
  base_url: string;
  spec_url: string;
  auth_type: 'none' | 'bearer' | 'basic' | 'api_key';
  auth_token: string;
  auth_api_key: string;
  auth_api_key_location: 'header' | 'query' | 'cookie';
  auth_api_key_name: string;
  auth_username: string;
  auth_password: string;
  endpoints_text: string;
  variables_text: string;
  description: string;
  environment: 'development' | 'testing' | 'staging' | 'production';
  timeout_s: string;
  allow_write: boolean;
  authorized: boolean;
}

export const EMPTY_FORM: TargetFormState = {
  name: '',
  adapter_type: 'openapi',
  base_url: '',
  spec_url: '',
  auth_type: 'none',
  auth_token: '',
  auth_api_key: '',
  auth_api_key_location: 'header',
  auth_api_key_name: 'X-API-Key',
  auth_username: '',
  auth_password: '',
  endpoints_text: '[{"method":"GET","path":"/health","description":"health probe","auth":"none"}]',
  variables_text: '{}',
  description: '',
  environment: 'testing',
  timeout_s: '15',
  allow_write: false,
  authorized: false,
};

export function buildAuthConfig(form: TargetFormState): Record<string, unknown> {
  if (form.auth_type === 'bearer' && form.auth_token.trim()) return { token: form.auth_token.trim() };
  if (form.auth_type === 'api_key') {
    const name = form.auth_api_key_name.trim() || (form.auth_api_key_location === 'header' ? 'X-API-Key' : 'api_key');
    if (form.auth_api_key_location === 'header') {
      return { api_key: form.auth_api_key.trim() || undefined, header: name };
    }
    return { api_key: form.auth_api_key.trim() || undefined, location: form.auth_api_key_location, name };
  }
  if (form.auth_type === 'basic') return { username: form.auth_username.trim(), password: form.auth_password };
  return {};
}

export function TargetInspector({ report }: { report: InspectorReport }) {
  return (
    <div className="inspector-result">
      <div className="row-between">
        <div className="row" style={{ gap: 6 }}>
          <StatusPill tone={report.ready ? 'success' : 'danger'}>{report.ready ? '就绪' : '有阻塞'}</StatusPill>
          <span className="small dim">{report.base_url}</span>
        </div>
        <span className="small dim">{fmtCompactTime(report.checked_at)}</span>
      </div>
      <div className="inspector-checks">
        {report.checks.map((check, index) => {
          const status = check.status ?? 'warn';
          const tone: Tone = status === 'pass' ? 'success' : status === 'fail' ? 'danger' : 'warning';
          return (
            <div className="inspector-check" key={`${check.id ?? index}`}>
              <span className="inspector-check-id">{check.label ?? check.name ?? check.id}</span>
              <Badge tone={tone}>{status}</Badge>
              <span className="muted" style={{ flex: 1 }}>
                {String(check.detail ?? check.message ?? '')}
              </span>
            </div>
          );
        })}
      </div>
      {report.blocking_reasons.length > 0 && (
        <div className="small" style={{ color: 'var(--red)' }}>
          屏蔽原因：{report.blocking_reasons.join('；')}
        </div>
      )}
    </div>
  );
}

export function BuiltinTargetCard({
  target,
  liveReachable,
  inspecting,
  report,
  onInspect,
  onRun,
}: {
  target: BuiltinTarget;
  liveReachable?: boolean;
  inspecting: boolean;
  report?: InspectorReport;
  onInspect: () => void;
  onRun: () => void;
}) {
  return (
    <div className="target-card">
      <div className="target-card-head">
        <div>
          <div className="row" style={{ gap: 6 }}>
            <span className="target-name">{target.name}</span>
            <Badge tone="neutral" mono>
              可选示例
            </Badge>
            <Badge tone="info" mono>
              {target.key}
            </Badge>
          </div>
          <div className="target-url">{target.default_base_url}</div>
        </div>
        {liveReachable !== undefined && (
          <StatusPill tone={liveReachable ? 'success' : 'danger'}>{liveReachable ? '可达' : '不可达'}</StatusPill>
        )}
      </div>
      <p className="target-desc">{target.description}</p>
      <div className="target-meta">
        <span className="tag">{target.endpoints.length} 个端点</span>
        <span className="tag">{target.auth_scheme}</span>
        <span className="tag">{target.auth_header}</span>
        {(target.fixtures?.length ?? 0) > 0 && <span className="tag tone-info">{target.fixtures?.length} 个夹具</span>}
      </div>
      {report && <TargetInspector report={report} />}
      <div className="target-foot">
        <Button size="sm" variant="secondary" icon={<Eye size={13} />} loading={inspecting} onClick={onInspect}>
          检查环境
        </Button>
        <Button size="sm" variant="primary" icon={<Plus size={13} />} onClick={onRun}>
          新建测试项目
        </Button>
      </div>
    </div>
  );
}

export function ConfiguredTargetCard({
  target,
  inspecting,
  report,
  onInspect,
  onRun,
  onToggleAuthorized,
  onToggleWrite,
  onDelete,
  toggling,
}: {
  target: ConfiguredTarget;
  inspecting: boolean;
  report?: InspectorReport;
  onInspect: () => void;
  onRun: () => void;
  onToggleAuthorized: () => void;
  onToggleWrite: () => void;
  onDelete: () => void;
  toggling: boolean;
}) {
  return (
    <div className="target-card">
      <div className="target-card-head">
        <div>
          <div className="row" style={{ gap: 6 }}>
            <span className="target-name">{target.name}</span>
            <Badge tone="violet" mono>
              {target.adapter_type.toUpperCase()}
            </Badge>
            <Badge tone={target.environment === 'production' ? 'danger' : 'neutral'}>{target.environment === 'production' ? '生产' : target.environment === 'staging' ? '预发' : target.environment === 'testing' ? '测试' : '开发'}</Badge>
          </div>
          <div className="target-url">{target.base_url}</div>
        </div>
        <StatusPill tone={target.authorized ? 'success' : 'muted'}>{target.authorized ? '已授权' : '未授权'}</StatusPill>
      </div>
      {target.description && <p className="target-desc">{target.description}</p>}
      <div className="target-meta">
        <span className="tag">{target.endpoint_count ?? target.endpoints?.length ?? 0} 个端点</span>
        <span className="tag">认证：{target.auth_type}</span>
        <span className="tag">超时 {target.timeout_s}s</span>
        <span className={`tag ${target.allow_write ? 'tone-warning' : ''}`}>{target.allow_write ? '允许写操作' : '只读'}</span>
        {target.spec_url && (
          <span className="tag" title={target.spec_url}>
            {target.adapter_type === 'postman' ? '已关联 Postman Collection' : '已关联 OpenAPI'}
          </span>
        )}
        {(target.variable_count ?? 0) > 0 && (
          <span className="tag tone-info">{target.variable_count} 个变量</span>
        )}
      </div>
      {report && <TargetInspector report={report} />}
      <div className="target-foot">
        <div className="row" style={{ gap: 4, flexWrap: 'wrap' }}>
          <Button size="sm" variant="secondary" icon={<Eye size={13} />} loading={inspecting} onClick={onInspect}>
            检查环境
          </Button>
          <Button size="sm" variant="ghost" icon={<ShieldCheck size={13} />} onClick={onToggleAuthorized} disabled={toggling}>
            {target.authorized ? '取消授权' : '授权使用'}
          </Button>
          <Button size="sm" variant="ghost" icon={<ShieldAlert size={13} />} onClick={onToggleWrite} disabled={toggling}>
            {target.allow_write ? '禁用写操作' : '允许写操作'}
          </Button>
          <Button size="sm" variant="ghost" icon={<Trash2 size={13} />} onClick={onDelete}>
            删除
          </Button>
        </div>
        <Button size="sm" variant="primary" icon={<Plus size={13} />} onClick={onRun} disabled={!target.authorized}>
          新建测试项目
        </Button>
      </div>
    </div>
  );
}