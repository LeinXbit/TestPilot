async function request(path, options = {}) {
  const response = await fetch(path, {
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    ...options,
  })
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`
    try {
      const body = await response.json()
      detail = body.detail || detail
    } catch {
      // ignore non-JSON error bodies
    }
    throw new Error(detail)
  }
  const text = await response.text()
  return text ? JSON.parse(text) : null
}

export const api = {
  get: (path) => request(path),
  post: (path, body) => request(path, { method: 'POST', body: JSON.stringify(body ?? {}) }),
  overview: () => request('/api/overview'),
  status: () => request('/api/system/status'),
  targets: () => request('/api/targets'),
  agents: () => request('/api/agents'),
  knowledge: () => request('/api/knowledge'),
  searchKnowledge: (query, target_key) => request('/api/knowledge/search', { method: 'POST', body: JSON.stringify({ query, target_key }) }),
  tasks: (withStats = true) => request(`/api/tasks?limit=50&with_stats=${withStats ? 'true' : 'false'}`),
  task: (id) => request(`/api/tasks/${id}`),
  createTask: (payload) => request('/api/tasks', { method: 'POST', body: JSON.stringify(payload) }),
  runTask: (id) => request(`/api/tasks/${id}/run`, { method: 'POST', body: '{}' }),
  graph: (id) => request(`/api/tasks/${id}/graph`),
  events: (id) => request(`/api/tasks/${id}/events`),
  cases: (id) => request(`/api/tasks/${id}/cases`),
  results: (id) => request(`/api/tasks/${id}/results`),
  approve: (id, approved_case_ids, approve_all = false) => request(`/api/tasks/${id}/approve`, { method: 'POST', body: JSON.stringify({ approved_case_ids, approve_all }) }),
  report: (id) => request(`/api/tasks/${id}/report?format=json`),
}

export function fmtMs(value) {
  if (value === null || value === undefined) return '—'
  const ms = Number(value)
  if (!Number.isFinite(ms)) return '—'
  if (ms < 1000) return `${Math.round(ms)}ms`
  if (ms < 60000) return `${(ms / 1000).toFixed(1)}s`
  return `${(ms / 60000).toFixed(1)}m`
}

export function fmtTime(value) {
  if (!value) return '—'
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return '—'
  return d.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })
}

export function pct(value) {
  if (value === null || value === undefined) return '—'
  return `${Math.round(Number(value) * 1000) / 10}%`
}

export function shortId(id) {
  return id ? String(id).slice(0, 8) : '—'
}