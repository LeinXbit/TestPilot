import { describe, expect, it, vi } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { BuiltinTargetCard, ConfiguredTargetCard, buildAuthConfig, EMPTY_FORM } from './TargetCards';
import { formToRuntimePayload, runtimeToForm, emptyRuntimeForm, REASONING_ROLES } from './runtime/runtimeHelpers';
import type { BuiltinTarget, ConfiguredTarget } from '../api/types';

const builtin: BuiltinTarget = {
  key: 'mock_shop',
  name: 'Mock Shop',
  description: '可选回归夹具',
  default_base_url: 'http://127.0.0.1:8001',
  auth_scheme: 'none',
  auth_header: '',
  endpoints: [{ method: 'GET', path: '/api/orders' }],
  fixtures: [{ placeholder: '{order_id}', meaning: '订单号' }],
};

const configured: ConfiguredTarget = {
  id: 'tgt-1',
  adapter_key: 'tgt:tgt-1',
  name: '我的订单服务',
  adapter_type: 'openapi',
  base_url: 'http://127.0.0.1:9000',
  spec_url: null,
  auth_type: 'none',
  endpoints: [{ method: 'GET', path: '/health' }],
  endpoint_count: 1,
  description: '',
  environment: 'testing',
  timeout_s: 15,
  allow_write: false,
  authorized: false,
  kind: 'configured',
};

describe('TargetCards business components', () => {
  it('labels built-in targets as optional examples with fixture metadata', () => {
    const html = renderToStaticMarkup(
      <BuiltinTargetCard target={builtin} liveReachable inspecting={false} onInspect={vi.fn()} onRun={vi.fn()} />,
    );
    expect(html).toContain('可选示例');
    expect(html).toContain('Mock Shop');
    expect(html).toContain('1 个夹具');
    expect(html).toContain('可达');
  });

  it('renders an unauthorized configured target with disabled run action', () => {
    const html = renderToStaticMarkup(
      <ConfiguredTargetCard
        target={configured}
        inspecting={false}
        toggling={false}
        onInspect={vi.fn()}
        onRun={vi.fn()}
        onToggleAuthorized={vi.fn()}
        onToggleWrite={vi.fn()}
        onDelete={vi.fn()}
      />,
    );
    expect(html).toContain('未授权');
    expect(html).toContain('授权使用');
    expect(html).toMatch(/<button[^>]*disabled=""[^>]*>[\s\S]*新建测试项目/);
  });

  it('builds auth config without leaking empty optional secrets', () => {
    expect(buildAuthConfig({ ...EMPTY_FORM, auth_type: 'none' })).toEqual({});
    expect(buildAuthConfig({ ...EMPTY_FORM, auth_type: 'bearer', auth_token: '  tok  ' })).toEqual({ token: 'tok' });
    expect(buildAuthConfig({ ...EMPTY_FORM, auth_type: 'api_key', auth_api_key: '' })).toEqual({ api_key: undefined, header: 'X-API-Key' });
    expect(
      buildAuthConfig({
        ...EMPTY_FORM,
        auth_type: 'api_key',
        auth_api_key: 'k',
        auth_api_key_location: 'query',
        auth_api_key_name: 'api_key',
      }),
    ).toEqual({ api_key: 'k', location: 'query', name: 'api_key' });
    expect(buildAuthConfig({ ...EMPTY_FORM, auth_type: 'basic', auth_username: 'u', auth_password: 'p' })).toEqual({ username: 'u', password: 'p' });
  });
});

describe('Runtime profile form helpers', () => {
  it('parses argv and KEY=VALUE environment lines for command runtimes', () => {
    const form = {
      ...emptyRuntimeForm(),
      name: ' my-agent ',
      commandText: 'python\nmy_agent.py\n--json',
      timeout_s: 90,
      envText: 'MY_AGENT_HOME=/opt/agent\nMODE=review',
    };
    const payload = formToRuntimePayload(form);
    expect(payload.kind).toBe('command');
    expect(payload.command).toEqual(['python', 'my_agent.py', '--json']);
    expect(payload.args).toEqual([]);
    expect(payload.env).toEqual({ MY_AGENT_HOME: '/opt/agent', MODE: 'review' });
    expect(payload.timeout_s).toBe(90);
  });

  it('rejects malformed environment variable lines', () => {
    expect(() => formToRuntimePayload({ ...emptyRuntimeForm(), envText: 'NO_EQUALS_SIGN' })).toThrow(/KEY=VALUE/);
  });

  it('masks persisted environment values when loading a runtime profile into the form', () => {
    const form = runtimeToForm({
      name: 'reviewer',
      kind: 'command',
      description: '外部评审 Agent',
      enabled: true,
      command: ['python', 'reviewer.py'],
      args: ['--json'],
      timeout_s: 60,
      env: { REVIEW_TOKEN: 'super-secret' },
    });
    expect(form.commandText).toBe('python\nreviewer.py\n--json');
    expect(form.envText).toBe('REVIEW_TOKEN=***');
    expect(form.envText).not.toContain('super-secret');
    expect(REASONING_ROLES).toEqual(['requirement', 'knowledge', 'business', 'test_design', 'review', 'defect']);
  });
});