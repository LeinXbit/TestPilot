/**
 * Single HTTP boundary for the console.
 *
 * Responsibilities:
 *  - resolve API base URL (same-origin `/api`; Vite dev proxy handles `/api`)
 *  - attach timeouts and propagate caller AbortSignals
 *  - normalize every failure into `ApiError` (status, detail, payload, kind)
 *  - parse JSON safely and surface empty/non-JSON responses with readable messages
 */

export type ApiErrorKind = 'http' | 'network' | 'timeout' | 'aborted' | 'parse' | 'unknown';

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;
  readonly kind: ApiErrorKind;
  readonly method: string;
  readonly path: string;
  readonly payload?: unknown;

  constructor(opts: {
    status?: number;
    detail: string;
    kind?: ApiErrorKind;
    method?: string;
    path?: string;
    payload?: unknown;
  }) {
    super(opts.detail);
    this.name = 'ApiError';
    this.status = opts.status ?? 0;
    this.detail = opts.detail;
    this.kind = opts.kind ?? 'unknown';
    this.method = opts.method ?? 'GET';
    this.path = opts.path ?? '';
    this.payload = opts.payload;
  }

  get isNotFound(): boolean {
    return this.status === 404;
  }

  get isConflict(): boolean {
    return this.status === 409;
  }

  get isValidation(): boolean {
    return this.status === 400 || this.status === 422;
  }
}

export interface RequestOptions {
  method?: string;
  body?: unknown;
  formData?: FormData;
  signal?: AbortSignal;
  timeoutMs?: number;
  query?: Record<string, string | number | boolean | undefined | null>;
  /** Bypass the `/api` prefix (used for root-level probes such as `/health`). */
  root?: boolean;
}

const DEFAULT_TIMEOUT_MS = 30_000;

/** FastAPI returns `{detail: string}` or Pydantic's `{detail: [{loc, msg, ...}]}`. */
export function normalizeDetail(payload: unknown, fallback: string): string {
  if (!payload) return fallback;
  if (typeof payload === 'string') return payload.trim() || fallback;
  if (typeof payload === 'object' && 'detail' in (payload as Record<string, unknown>)) {
    const detail = (payload as Record<string, unknown>).detail;
    if (typeof detail === 'string') return detail;
    if (Array.isArray(detail)) {
      const parts = detail
        .map((item) => {
          if (typeof item === 'string') return item;
          if (item && typeof item === 'object') {
            const row = item as Record<string, unknown>;
            const loc = Array.isArray(row.loc) ? row.loc.filter((x) => x !== 'body').join('.') : '';
            const msg = typeof row.msg === 'string' ? row.msg : JSON.stringify(row);
            return loc ? `${loc}: ${msg}` : msg;
          }
          return String(item);
        })
        .filter(Boolean);
      return parts.join('；') || fallback;
    }
    if (detail && typeof detail === 'object') return JSON.stringify(detail);
  }
  if (typeof payload === 'object') {
    const record = payload as Record<string, unknown>;
    if (typeof record.message === 'string') return record.message;
    if (typeof record.error === 'string') return record.error;
  }
  return fallback;
}

export function buildUrl(path: string, query?: RequestOptions['query'], root = false): string {
  const base = path.startsWith('http') || root ? path : `/api${path.startsWith('/') ? path : `/${path}`}`;
  if (!query) return base;
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === '') continue;
    params.set(key, String(value));
  }
  const qs = params.toString();
  if (!qs) return base;
  return `${base}${base.includes('?') ? '&' : '?'}${qs}`;
}

interface InternalFetchInit extends Omit<RequestInit, 'body' | 'signal'> {
  body?: BodyInit;
}

async function doFetch(url: string, init: InternalFetchInit, timeoutMs: number, callerSignal?: AbortSignal): Promise<Response> {
  const controller = new AbortController();
  let timedOut = false;
  const timer = window.setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);

  const onAbort = () => controller.abort();
  if (callerSignal) {
    if (callerSignal.aborted) controller.abort();
    else callerSignal.addEventListener('abort', onAbort, { once: true });
  }

  try {
    return await fetch(url, { ...init, signal: controller.signal, credentials: 'same-origin' });
  } catch (error) {
    if (timedOut) {
      throw new ApiError({ kind: 'timeout', detail: `请求超时（${Math.round(timeoutMs / 1000)}s），请检查后端服务或稍后重试`, path: url });
    }
    if (callerSignal?.aborted || (error instanceof DOMException && error.name === 'AbortError')) {
      throw new ApiError({ kind: 'aborted', detail: '请求已取消', path: url });
    }
    const message = error instanceof Error ? error.message : String(error);
    throw new ApiError({ kind: 'network', detail: `无法连接后端服务：${message}`, path: url });
  } finally {
    window.clearTimeout(timer);
    callerSignal?.removeEventListener('abort', onAbort);
  }
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const method = (options.method ?? 'GET').toUpperCase();
  const url = buildUrl(path, options.query, options.root === true);
  const headers: Record<string, string> = { Accept: 'application/json' };
  let body: BodyInit | undefined;

  if (options.formData) {
    body = options.formData;
  } else if (options.body !== undefined) {
    headers['Content-Type'] = 'application/json';
    body = JSON.stringify(options.body);
  }

  let response: Response;
  try {
    response = await doFetch(url, { method, headers, body }, options.timeoutMs ?? DEFAULT_TIMEOUT_MS, options.signal);
  } catch (error) {
    if (error instanceof ApiError) {
      throw new ApiError({ ...error, method, path });
    }
    throw error;
  }

  const contentType = response.headers.get('content-type') ?? '';
  const isJson = contentType.includes('application/json');
  let payload: unknown = undefined;

  if (isJson) {
    try {
      const text = await response.text();
      payload = text ? JSON.parse(text) : undefined;
    } catch {
      if (response.ok) {
        throw new ApiError({
          kind: 'parse',
          status: response.status,
          detail: '后端返回了无法解析的 JSON 响应',
          method,
          path: url,
        });
      }
    }
  } else {
    const text = await response.text();
    payload = text;
  }

  if (!response.ok) {
    const fallback = `请求失败（HTTP ${response.status}）`;
    const detail = normalizeDetail(payload, fallback);
    throw new ApiError({
      status: response.status,
      detail,
      kind: 'http',
      method,
      path: url,
      payload,
    });
  }

  return payload as T;
}

export function get<T>(path: string, options?: Omit<RequestOptions, 'method' | 'body'>): Promise<T> {
  return request<T>(path, { ...options, method: 'GET' });
}

export function post<T>(path: string, body?: unknown, options?: Omit<RequestOptions, 'method' | 'body'>): Promise<T> {
  return request<T>(path, { ...options, method: 'POST', body });
}

export function put<T>(path: string, body?: unknown, options?: Omit<RequestOptions, 'method' | 'body'>): Promise<T> {
  return request<T>(path, { ...options, method: 'PUT', body });
}

export function del<T>(path: string, options?: Omit<RequestOptions, 'method' | 'body'>): Promise<T> {
  return request<T>(path, { ...options, method: 'DELETE' });
}

/** Human-friendly error text for banners, toasts and retry prompts. */
export function describeError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.kind === 'timeout') return error.detail;
    if (error.kind === 'network') return `${error.detail}。请确认后端服务（通常为 127.0.0.1:8000）正在运行。`;
    return error.detail;
  }
  if (error instanceof Error) return error.message;
  return String(error);
}

/** Build an absolute API URL for downloads / iframes / anchors. */
export function apiPath(path: string): string {
  return `/api${path.startsWith('/') ? path : `/${path}`}`;
}