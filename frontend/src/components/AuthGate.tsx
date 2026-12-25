import { Fragment, useEffect, useState, type FormEvent, type ReactNode } from 'react';
import { AUTH_REQUIRED_EVENT, describeError, loginWithAdminToken, refreshAuthSession } from '../api/client';

/**
 * Admin authentication gate.
 *
 * Loopback browser sessions bootstrap a local token automatically; remote or
 * environment-token deployments show a focused token entry screen instead of
 * rendering an unusable console full of 401 errors.
 */
export function AuthGate({ children, onSessionReset }: { children: ReactNode; onSessionReset?: () => void }) {
  const [status, setStatus] = useState<'checking' | 'ready' | 'needs_token' | 'error'>('checking');
  const [mode, setMode] = useState<'environment-token' | 'local-token-file' | 'unknown'>('unknown');
  const [token, setToken] = useState('');
  const [error, setError] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [epoch, setEpoch] = useState(0);

  const check = async () => {
    setStatus('checking');
    setError('');
    try {
      const session = await refreshAuthSession();
      setMode(session.mode);
      setStatus(session.authenticated ? 'ready' : 'needs_token');
    } catch (err) {
      setError(describeError(err));
      setStatus('error');
    }
  };

  useEffect(() => {
    void check();
  }, []);

  useEffect(() => {
    const onUnauthorized = () => {
      setStatus('needs_token');
      setError('登录状态已失效，请重新输入管理员访问令牌。');
    };
    window.addEventListener(AUTH_REQUIRED_EVENT, onUnauthorized);
    return () => window.removeEventListener(AUTH_REQUIRED_EVENT, onUnauthorized);
  }, []);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setSubmitting(true);
    setError('');
    try {
      await loginWithAdminToken(token);
      setToken('');
      onSessionReset?.();
      setEpoch((value) => value + 1);
      setStatus('ready');
    } catch (err) {
      setError(describeError(err));
    } finally {
      setSubmitting(false);
    }
  };

  if (status === 'ready') {
    return <Fragment key={epoch}>{children}</Fragment>;
  }

  return (
    <div className="auth-screen">
      <div className="auth-card">
        <div className="auth-brand">
          <span className="auth-logo" aria-hidden>TP</span>
          <div>
            <h1>TestPilot 管理控制台</h1>
            <p>Testing Platform · 控制面与证据面</p>
          </div>
        </div>
        {status === 'checking' && <p className="auth-hint">正在验证本机管理会话…</p>}
        {status === 'error' && (
          <div className="auth-error" role="alert">
            <strong>无法连接后端服务</strong>
            <p>{error}</p>
            <button type="button" className="auth-submit" onClick={() => void check()}>重试</button>
          </div>
        )}
        {status === 'needs_token' && (
          <form className="auth-form" onSubmit={(event) => void submit(event)}>
            <p className="auth-hint">
              控制面接口需要管理员认证。{mode === 'environment-token'
                ? '当前服务通过环境变量 ADMIN_API_TOKEN 管理访问令牌。'
                : '请输入服务端配置的管理员令牌（可在启动日志或 data/admin_token 文件中查看）；本机浏览器通常会自动完成引导。'}
            </p>
            <label className="auth-field">
              <span>管理员访问令牌</span>
              <input
                type="password"
                value={token}
                onChange={(event) => setToken(event.target.value)}
                placeholder="粘贴管理员令牌"
                autoComplete="current-password"
                autoFocus
                disabled={submitting}
              />
            </label>
            {error && <div className="auth-error" role="alert">{error}</div>}
            <button type="submit" className="auth-submit" disabled={submitting || !token.trim()}>
              {submitting ? '验证中…' : '进入控制台'}
            </button>
            <p className="auth-footnote">令牌只保存在当前标签页会话中，不会写入长期存储。</p>
          </form>
        )}
      </div>
    </div>
  );
}