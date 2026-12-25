import { describe, expect, it } from 'vitest';
import { ApiError, buildUrl, describeError, normalizeDetail } from './client';

describe('normalizeDetail', () => {
  it('returns string details unchanged', () => {
    expect(normalizeDetail({ detail: 'task not found' }, 'fallback')).toBe('task not found');
  });

  it('flattens pydantic validation errors into one message', () => {
    const detail = normalizeDetail(
      { detail: [{ loc: ['body', 'title'], msg: 'Field required' }, { loc: ['body', 'requirement_text'], msg: 'String should have at least 1 character' }] },
      'fallback',
    );
    expect(detail).toBe('title: Field required；requirement_text: String should have at least 1 character');
  });

  it('supports message and error keys', () => {
    expect(normalizeDetail({ message: 'boom' }, 'fallback')).toBe('boom');
    expect(normalizeDetail({ error: 'bad gateway' }, 'fallback')).toBe('bad gateway');
    expect(normalizeDetail('plain text', 'fallback')).toBe('plain text');
    expect(normalizeDetail(null, 'fallback')).toBe('fallback');
  });
});

describe('buildUrl', () => {
  it('prefixes relative paths with /api and serialises query params', () => {
    expect(buildUrl('/tasks', { limit: 20, with_stats: true, offset: 0, target_key: undefined })).toBe('/api/tasks?limit=20&with_stats=true&offset=0');
  });

  it('keeps absolute URLs and skips nullish query values', () => {
    expect(buildUrl('http://127.0.0.1:8000/health', { a: '', b: null })).toBe('http://127.0.0.1:8000/health');
  });
});

describe('describeError', () => {
  it('gives actionable hint for network failures', () => {
    const message = describeError(new ApiError({ kind: 'network', detail: '无法连接后端服务：Failed to fetch' }));
    expect(message).toContain('127.0.0.1:8000');
  });

  it('returns timeout detail verbatim', () => {
    expect(describeError(new ApiError({ kind: 'timeout', detail: '请求超时（30s）' }))).toBe('请求超时（30s）');
  });
});