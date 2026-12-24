/* TestPilot industrial control console — build-free ES module (served from /ui/). */
const $ = (sel) => document.querySelector(sel)
const $$ = (sel) => [...document.querySelectorAll(sel)]

const esc = (value) =>
  String(value ?? '').replace(/[&<>"']/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]))

const ICONS = {
  dashboard: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
  workflow: '<rect x="2" y="4" width="6" height="5" rx="1"/><rect x="16" y="4" width="6" height="5" rx="1"/><rect x="9" y="15" width="6" height="5" rx="1"/><path d="M5 9v3h14V9M12 12v3"/>',
  flask: '<path d="M9 3h6M10 3v5l-5 9a2 2 0 0 0 1.7 3h10.6a2 2 0 0 0 1.7-3l-5-9V3"/><path d="M7.5 14h9"/>',
  chart: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
  book: '<path d="M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2z"/><path d="M4 19a2 2 0 0 1 2-2h13"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.9-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1-1.5 1.7 1.7 0 0 0-1.9.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.9 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1 1.7 1.7 0 0 0-.3-1.9l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.9.3 1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.9-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.9 1.7 1.7 0 0 0 1.5 1h.1a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
  refresh: '<path d="M21 12a9 9 0 1 1-2.6-6.4M21 3v6h-6"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  play: '<path d="M7 4l13 8-13 8z"/>',
  check: '<path d="M20 6L9 17l-5-5"/>',
  x: '<path d="M18 6L6 18M6 6l12 12"/>',
  alert: '<path d="M12 3l10 18H2zM12 9v5M12 17h.01"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/>',
  arrow: '<path d="M5 12h14M13 6l6 6-6 6"/>',
  chevron: '<path d="M9 6l6 6-6 6"/>',
  external: '<path d="M14 3h7v7M21 3l-9 9M10 5H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-5"/>',
  file: '<path d="M6 2h8l5 5v15H6z"/><path d="M14 2v6h6M9 13h7M9 17h7"/>',
  cpu: '<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/>',
  shield: '<path d="M12 3l8 3v6c0 5-3.5 8-8 10-4.5-2-8-5-8-10V6z"/><path d="M9 12l2 2 4-4"/>',
  terminal: '<path d="M4 5h16v14H4z"/><path d="M8 10l2 2-2 2M13 14h3"/>',
  branch: '<circle cx="6" cy="5" r="2"/><circle cx="6" cy="19" r="2"/><circle cx="18" cy="8" r="2"/><path d="M6 7v10M18 10c0 4-6 3-8 5"/>',
  layers: '<path d="M12 3l9 5-9 5-9-5zM3 13l9 5 9-5M3 18l9 5 9-5"/>',
  database: '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
  loader: '<path d="M12 2v4M12 18v4M4.9 4.9l2.8 2.8M16.3 16.3l2.8 2.8M2 12h4M18 12h4M4.9 19.1l2.8-2.8M16.3 7.7l2.8-2.8"/>',
  server: '<rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/><path d="M7 7.5h.01M7 16.5h.01"/>',
}

function ic(name, size = 15) {
  return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ICONS.dashboard}</svg>`
}

const TONES = {
  completed: 'green', passed: 'green', approved: 'green', done: 'green', ok: 'green', healthy: 'green',
  running: 'blue', waiting_review: 'amber', waiting: 'amber', revise: 'amber', created: 'gray', pending: 'gray', skipped: 'gray',
  failed: 'red', error: 'red', rejected: 'red', product_defect: 'red', critical: 'red', high: 'red', low: 'blue',
  test_case_issue: 'amber', medium: 'amber', env_issue: 'purple', unreachable: 'red',
}
const tone = (value) => TONES[value] || 'gray'

function badge(value, label, forced) {
  const t = forced || tone(value)
  return `<span class="badge badge-${t}"><span class="badge-dot"></span>${esc(label ?? value ?? '')}</span>`
}

function fmtMs(value) {
  if (value === null || value === undefined || value === '') return '—'
  const ms = Number(value)
  if (!Number.isFinite(ms)) return '—'
  if (ms < 1000) return `${Math.round(ms)}ms`
  if (ms < 60000) return `${(ms / 1000).toFixed(1)}s`
  return `${(ms / 60000).toFixed(1)}m`
}
function fmtTime(value) {
  if (!value) return '—'
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return '—'
  return d.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })
}
function pct(value) {
  if (value === null || value === undefined) return '—'
  const n = Number(value)
  return Number.isFinite(n) ? `${Math.round(n * 1000) / 10}%` : '—'
}
function shortId(id) {
  return id ? String(id).slice(0, 8) : '—'
}
function jsonBlock(value, maxHeight = 300) {
  return `<pre class="codeblock" style="max-height:${maxHeight}px">${esc(JSON.stringify(value, null, 2))}</pre>`
}
function miniBar(value, color = 'var(--blue)') {
  const width = Math.max(0, Math.min(100, (Number(value) || 0) * 100))
  return `<div class="minibar"><span style="width:${width}%;background:${color}"></span></div>`
}

/* ------------------------------------------------------------------ API */
async function request(path, options = {}) {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    ...options,
  })
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`
    try {
      const body = await res.json()
      detail = body.detail || detail
    } catch { /* ignore */ }
    throw new Error(detail)
  }
  const text = await res.text()
  return text ? JSON.parse(text) : null
}
const api = {
  overview: () => request('/api/overview'),
  status: () => request('/api/system/status'),
  targets: () => request('/api/targets'),
  agents: () => request('/api/agents'),
  knowledge: () => request('/api/knowledge'),
  searchKnowledge: (query, target_key) => request('/api/knowledge/search', { method: 'POST', body: JSON.stringify({ query, target_key }) }),
  tasks: () => request('/api/tasks?limit=50&with_stats=true'),
  createTask: (payload) => request('/api/tasks', { method: 'POST', body: JSON.stringify(payload) }),
  runTask: (id) => request(`/api/tasks/${id}/run`, { method: 'POST', body: '{}' }),
  graph: (id) => request(`/api/tasks/${id}/graph`),
  events: (id) => request(`/api/tasks/${id}/events`),
  cases: (id) => request(`/api/tasks/${id}/cases`),
  results: (id) => request(`/api/tasks/${id}/results`),
  approve: (id, approved_case_ids, approve_all) => request(`/api/tasks/${id}/approve`, { method: 'POST', body: JSON.stringify({ approved_case_ids, approve_all }) }),
  report: (id) => request(`/api/tasks/${id}/report?format=json`),
}

/* ------------------------------------------------------------------ state */
const NAV = [
  { id: 'dashboard', label: 'Dashboard', icon: 'dashboard' },
  { id: 'orchestrations', label: 'Orchestrations', icon: 'workflow' },
  { id: 'cases', label: 'Test Cases', icon: 'flask' },
  { id: 'reports', label: 'Reports', icon: 'chart' },
  { id: 'knowledge', label: 'Knowledge', icon: 'book' },
  { id: 'system', label: 'System', icon: 'settings' },
]

const state = {
  page: 'dashboard',
  taskId: null,
  tasks: [],
  targets: [],
  status: null,
  booting: true,
  error: '',
  // dashboard
  overview: null,
  // orchestration
  graph: null,
  events: [],
  selectedNode: 'supervisor_gate',
  showNew: false,
  // cases
  cases: [],
  selectedCaseKey: null,
  checked: {},
  caseQuery: '',
  caseFilter: 'all',
  // reports
  results: null,
  reportCases: [],
  reportMd: '',
  reportTaskId: null,
  // knowledge
  knowledge: null,
  hits: null,
  hitQuery: '',
  hitTarget: '',
  // system
  agents: [],
}

const NODE_ROWS = [
  ['load_context', 'api_discovery_agent', 'requirement_agent', 'knowledge_agent', 'test_design_agent'],
  ['post_validate', 'review_agent', 'supervisor_gate', 'human_review', 'execute_tests'],
  ['defect_analysis_agent', 'report_generator'],
]

let liveTimer = null
let statusTimer = null

/* ------------------------------------------------------------------ shell */
function parseHash() {
  const raw = (location.hash || '').replace(/^#\/?/, '')
  const [page, query] = raw.split('?')
  const params = new URLSearchParams(query || '')
  return { page: NAV.some((n) => n.id === page) ? page : 'dashboard', taskId: params.get('task') }
}

function runtimeCard() {
  const s = state.status
  const llm = s?.llm
  const ok = llm?.ollama?.reachable && llm?.ollama?.model_available
  const gva = s?.targets?.find((t) => t.key === 'gin_vue_admin')
  const label = llm ? `${llm.provider} · ${llm.model}` : 'connecting…'
  return `
    <div class="runtime-row"><span class="dot ${state.booting ? 'gray' : ok ? 'green' : 'red'}"></span><span class="runtime-title">LOCAL MODEL</span></div>
    <div class="runtime-model mono" title="${esc(label)}">${esc(label)}</div>
    <div class="runtime-meta mono">${state.booting ? 'probing runtime…' : ok ? 'ollama · online' : 'runtime offline'}</div>
    <div class="runtime-sep"></div>
    <div class="runtime-row"><span class="dot ${gva?.reachable ? 'green' : 'gray'}"></span><span class="runtime-meta mono">target gin-vue-admin ${gva?.reachable ? 'up' : 'down'}</span></div>`
}

function shell() {
  const app = document.getElementById('app')
  app.innerHTML = `
    <div class="app-shell">
      <aside class="sidebar">
        <div class="brand">
          <div class="brand-mark">${ic('workflow', 18)}</div>
          <div><div class="brand-name">TESTPILOT</div><div class="brand-sub">API QUALITY CONTROL</div></div>
        </div>
        <div class="nav-section">WORKSPACE</div>
        <nav class="nav" id="nav-root">
          ${NAV.map((n) => `<button class="nav-item ${state.page === n.id ? 'active' : ''}" data-nav="${n.id}">${ic(n.icon, 16)}<span>${n.label}</span></button>`).join('')}
        </nav>
        <div class="sidebar-spacer"></div>
        <div class="runtime-card" id="runtime-card">${runtimeCard()}</div>
        <div class="sidebar-foot mono">v0.2.0 · LOCAL-FIRST</div>
      </aside>
      <div class="main">
        <header class="topbar">
          <div class="crumbs"><span class="mono muted">TestPilot</span>${ic('chevron', 13)}<span id="crumb-page">${NAV.find((n) => n.id === state.page)?.label || ''}</span></div>
          <div class="topbar-right">
            <span class="top-chip" id="model-chip"><span class="dot gray"></span> connecting</span>
            <span class="top-chip mono">${new Date().toLocaleDateString('zh-CN')}</span>
            <div class="avatar">TP</div>
          </div>
        </header>
        <main class="content"><div id="page-root" class="page"><div class="loading">${ic('loader', 16)} Loading…</div></div></main>
      </div>
    </div>
    <div id="modal-root"></div>`
  $$('#nav-root [data-nav]').forEach((btn) => btn.addEventListener('click', () => navigate(btn.dataset.nav)))
  updateRuntime()
}

function updateRuntime() {
  const card = document.getElementById('runtime-card')
  if (card) card.innerHTML = runtimeCard()
  const chip = document.getElementById('model-chip')
  const llm = state.status?.llm
  const ok = llm?.ollama?.reachable && llm?.ollama?.model_available
  if (chip) chip.innerHTML = `<span class="dot ${state.booting ? 'gray' : ok ? 'green' : 'amber'}"></span> ${ok ? 'Model ready' : 'Model check'}`
}

async function refreshStatus(initial = false) {
  try {
    state.status = await api.status()
  } catch { /* keep previous */ }
  if (initial) state.booting = false
  updateRuntime()
}

function navigate(page, taskId = null) {
  const parsed = parseHash()
  state.page = page
  if (taskId) state.taskId = taskId
  else if (page !== state.page) { /* keep current task if any */ }
  if (page === 'dashboard' && parsed.taskId === null && !taskId) { /* keep */ }
  const hash = `#/${page}${taskId ? `?task=${taskId}` : ''}`
  if (location.hash !== hash) history.replaceState(null, '', hash)
  if (liveTimer) { clearInterval(liveTimer); liveTimer = null }
  $$('#nav-root [data-nav]').forEach((btn) => btn.classList.toggle('active', btn.dataset.nav === page))
  const crumb = document.getElementById('crumb-page')
  if (crumb) crumb.textContent = NAV.find((n) => n.id === page)?.label || ''
  const root = document.getElementById('page-root')
  if (root) root.innerHTML = `<div class="loading">${ic('loader', 16)} Loading…</div>`
  loadPage()
}

function showError(error) {
  state.error = error
  const root = document.getElementById('page-root')
  if (!root) return
  const head = root.querySelector('.errorbar')
  if (head) head.remove()
  if (error) root.insertAdjacentHTML('afterbegin', `<div class="errorbar">${ic('alert', 15)}<span>${esc(error)}</span></div>`)
}

async function loadPage() {
  try {
    state.error = ''
    if (state.page === 'dashboard') await loadDashboard()
    else if (state.page === 'orchestrations') await loadOrchestrations()
    else if (state.page === 'cases') await loadCasesPage()
    else if (state.page === 'reports') await loadReports()
    else if (state.page === 'knowledge') await loadKnowledge()
    else if (state.page === 'system') await loadSystem()
  } catch (e) {
    const root = document.getElementById('page-root')
    if (root) root.innerHTML = `<div class="errorbar">${ic('alert', 15)}<span>${esc(e.message)}</span><button class="btn btn-ghost btn-xs" id="retry-page">Retry</button></div>`
    document.getElementById('retry-page')?.addEventListener('click', loadPage)
  }
}

/* ------------------------------------------------------------------ Dashboard */
function donutSvg(segments, centerTop, centerBottom, size = 156, thickness = 14) {
  const total = segments.reduce((s, it) => s + (Number(it.value) || 0), 0)
  const r = (size - thickness) / 2
  const c = 2 * Math.PI * r
  let offset = 0
  let circles = `<circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="var(--border-soft)" stroke-width="${thickness}"/>`
  if (total > 0) {
    for (const item of segments) {
      const v = Number(item.value) || 0
      if (!v) continue
      const len = (v / total) * c
      circles += `<circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="${item.color}" stroke-width="${thickness}" stroke-dasharray="${Math.max(0, len - 2)} ${c - Math.max(0, len - 2)}" stroke-dashoffset="${-offset}" transform="rotate(-90 ${size / 2} ${size / 2})"/>`
      offset += len
    }
  }
  return `<svg width="${size}" height="${size}" viewBox="0 0 ${size} ${size}" class="donut">${circles}<text x="50%" y="47%" text-anchor="middle" class="donut-top">${esc(centerTop)}</text><text x="50%" y="62%" text-anchor="middle" class="donut-bottom">${esc(centerBottom)}</text></svg>`
}

async function loadDashboard() {
  const [overview] = await Promise.all([api.overview(), refreshStatus()])
  state.overview = overview
  renderDashboard()
}

function renderDashboard() {
  const d = state.overview
  if (!d) return
  const { kpis, status_distribution, severity_distribution, trend, recent_runs, agent_stats, runtime } = d
  const trendMax = Math.max(1, ...trend.map((t) => t.passed + t.failed + t.error))
  const donutSegs = [
    { label: 'Passed', value: status_distribution.passed, color: 'var(--green)' },
    { label: 'Failed', value: status_distribution.failed, color: 'var(--red)' },
    { label: 'Error', value: status_distribution.error, color: 'var(--purple)' },
    { label: 'Pending', value: status_distribution.pending, color: 'var(--amber)' },
  ]
  const activeAgents = agent_stats.filter((a) => a.calls > 0 || a.invocations > 0).slice(0, 9)
  const root = document.getElementById('page-root')
  root.innerHTML = `
    <div class="page-head">
      <div>
        <div class="eyebrow">CONTROL PLANE / OVERVIEW</div>
        <h1>Dashboard</h1>
        <p>Real-time telemetry from the multi-agent API testing pipeline.</p>
      </div>
      <div class="page-head-actions">
        <span class="chip">${ic('cpu', 13)} ${esc(runtime.llm_provider)} · ${esc(runtime.model)}</span>
        <button class="btn btn-ghost" id="dash-refresh">${ic('refresh', 14)} Refresh</button>
      </div>
    </div>
    ${state.error ? `<div class="errorbar">${ic('alert', 15)}<span>${esc(state.error)}</span></div>` : ''}
    <div class="kpi-grid">
      <div class="kpi-card">
        <div class="kpi-label">Total Test Cases</div>
        <div class="kpi-row"><div class="kpi-value">${kpis.total_cases}</div><div class="kpi-icon blue">${ic('flask', 18)}</div></div>
        <div class="kpi-foot"><span>${kpis.requirement_covered}/${kpis.requirement_total} requirements covered</span>${miniBar(kpis.requirement_coverage)}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Pass Rate</div>
        <div class="kpi-row"><div class="kpi-value">${pct(kpis.pass_rate)}</div><div class="kpi-icon green">${ic('shield', 18)}</div></div>
        <div class="kpi-foot"><span>${kpis.passed} passed · ${kpis.failed} failed · ${kpis.error} error</span>${miniBar(kpis.pass_rate, 'var(--green)')}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Requirement Coverage</div>
        <div class="kpi-row"><div class="kpi-value">${pct(kpis.requirement_coverage)}</div><div class="kpi-icon cyan">${ic('layers', 18)}</div></div>
        <div class="kpi-foot"><span>${kpis.completed_tasks} completed · ${kpis.running_tasks} running · ${kpis.waiting_review} in review</span>${miniBar(kpis.requirement_coverage, 'var(--cyan)')}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Open Defects</div>
        <div class="kpi-row"><div class="kpi-value ${kpis.defects ? 'danger' : ''}">${kpis.defects}</div><div class="kpi-icon ${kpis.defects ? 'red' : 'gray'}">${ic('shield', 18)}</div></div>
        <div class="kpi-foot"><span>crit ${severity_distribution.critical} · high ${severity_distribution.high} · med ${severity_distribution.medium} · low ${severity_distribution.low}</span></div>
      </div>
    </div>
    <div class="grid-2-1">
      <section class="panel">
        <header class="panel-head"><div><h2 class="panel-title">Test Execution Trend</h2><p class="panel-sub">Last 7 days · passed / failed / error</p></div></header>
        <div class="panel-body">
          <div class="bar-chart">
            <div class="bar-y">${[trendMax, Math.round(trendMax * 0.66), Math.round(trendMax * 0.33), 0].map((v) => `<span>${v}</span>`).join('')}</div>
            <div class="bar-plot">
              <div class="bar-grid"><i></i><i></i><i></i><i></i></div>
              ${trend.map((t) => {
                const total = t.passed + t.failed + t.error
                return `<div class="bar-col" title="${esc(t.date)}: ${t.passed} passed, ${t.failed} failed, ${t.error} error">
                  <div class="bar-stack">
                    ${t.error ? `<span class="bar-seg purple" style="height:${(t.error / trendMax) * 100}%"></span>` : ''}
                    ${t.failed ? `<span class="bar-seg red" style="height:${(t.failed / trendMax) * 100}%"></span>` : ''}
                    ${t.passed ? `<span class="bar-seg green" style="height:${(t.passed / trendMax) * 100}%"></span>` : ''}
                    ${total === 0 ? '<span class="bar-zero"></span>' : ''}
                  </div><span class="bar-x">${esc(t.date)}</span>
                </div>`
              }).join('')}
            </div>
          </div>
          <div class="legend"><span><i class="dot green"></i> Passed</span><span><i class="dot red"></i> Failed</span><span><i class="dot purple"></i> Error</span></div>
        </div>
      </section>
      <section class="panel">
        <header class="panel-head"><div><h2 class="panel-title">Execution Distribution</h2><p class="panel-sub">All executed cases in this workspace</p></div></header>
        <div class="panel-body">
          <div class="donut-wrap">
            ${donutSvg(donutSegs, pct(kpis.pass_rate), 'PASS RATE')}
            <div class="donut-legend">
              ${donutSegs.map((s) => `<div class="dl-row"><span><i class="dot" style="background:${s.color}"></i> ${s.label}</span><strong>${s.value}</strong></div>`).join('')}
              <div class="dl-sep"></div>
              <div class="dl-row muted"><span>Avg run</span><strong>${fmtMs(kpis.avg_duration_ms)}</strong></div>
              <div class="dl-row muted"><span>Total tokens</span><strong>${Number(kpis.total_tokens).toLocaleString()}</strong></div>
            </div>
          </div>
        </div>
      </section>
    </div>
    <div class="grid-2-1">
      <section class="panel">
        <header class="panel-head">
          <div><h2 class="panel-title">Recent Test Runs</h2><p class="panel-sub">Latest orchestration tasks with live stats</p></div>
          <div class="panel-actions"><button class="btn btn-ghost btn-xs" id="dash-open-orch">Open console ${ic('chevron', 13)}</button></div>
        </header>
        <div class="table-scroll">
          ${recent_runs.length === 0 ? `<div class="empty">${ic('flask', 18)}<div><strong>No test runs yet</strong><p>Create a run from Orchestrations to see real telemetry here.</p></div><button class="btn btn-primary btn-xs" id="dash-new-run">${ic('plus', 13)} New Run</button></div>` : `
          <table class="dtable">
            <thead><tr><th>RUN</th><th>TARGET</th><th>STATUS</th><th>CASES</th><th>PASS RATE</th><th>DEFECTS</th><th>TOKENS</th><th>CREATED</th></tr></thead>
            <tbody>${recent_runs.map((run) => `
              <tr class="clickable" data-open-task="${esc(run.id)}" data-open-page="orchestrations">
                <td><div class="cell-title">${esc(run.title)}</div><div class="cell-sub mono">${esc(shortId(run.id))} · ${esc(run.model_name)}</div></td>
                <td><span class="tag">${esc(run.target_name)}</span></td>
                <td>${badge(run.status)}</td>
                <td class="mono">${run.stats.executed}/${run.stats.cases_total}</td>
                <td class="mono">${run.stats.pass_rate === null ? '—' : pct(run.stats.pass_rate)}</td>
                <td class="mono">${run.stats.defects}</td>
                <td class="mono">${((run.token_in || 0) + (run.token_out || 0)).toLocaleString()}</td>
                <td class="mono muted">${fmtTime(run.created_at)}</td>
              </tr>`).join('')}</tbody>
          </table>`}
        </div>
      </section>
      <section class="panel">
        <header class="panel-head"><div><h2 class="panel-title">Agent Activity</h2><p class="panel-sub">Calls, failures and token spend by role</p></div></header>
        <div class="agent-list">
          ${activeAgents.length ? activeAgents.map((a) => `
            <div class="agent-row">
              <div class="agent-main"><span class="mono agent-name">${esc(a.node)}</span><span class="cell-sub">${a.invocations} invocations · ${a.failures} failed calls</span></div>
              <div class="agent-metrics mono"><span>${(a.tokens_in + a.tokens_out).toLocaleString()} tok</span><span class="muted">${fmtMs(a.latency_ms)}</span></div>
            </div>`).join('') : `<div class="empty">${ic('cpu', 18)}<div><strong>No agent activity</strong><p>Run an orchestration to populate agent telemetry.</p></div></div>`}
        </div>
      </section>
    </div>`
  document.getElementById('dash-refresh')?.addEventListener('click', () => loadDashboard())
  document.getElementById('dash-open-orch')?.addEventListener('click', () => navigate('orchestrations'))
  document.getElementById('dash-new-run')?.addEventListener('click', () => { navigate('orchestrations'); setTimeout(() => openNewRunModal(), 0) })
  $$('[data-open-task]').forEach((row) => row.addEventListener('click', () => navigate(row.dataset.openPage, row.dataset.openTask)))
}

/* ---------------------------------------------------------------- Orchestration */
function eventSummary(e) {
  const p = e.payload || {}
  if (e.event_type === 'llm_call') return `${p.mode || 'llm'} · ${p.model || ''} · attempt ${p.attempt || 1} · ${p.ok ? 'ok' : 'FAILED'} · ${p.tokens_in || 0}/${p.tokens_out || 0} tok · ${fmtMs(p.latency_ms)}${p.error ? ` · ${p.error}` : ''}`
  if (e.event_type === 'validation') return `valid ${Array.isArray(p.valid) ? p.valid.length : p.valid ?? 0} · rejected ${(p.rejected || []).length}${p.feedback ? ' · feedback issued' : ''}`
  if (e.event_type === 'review_result') return `verdict=${p.verdict} score=${p.score} missing=${(p.missing_requirement_ids || []).join(',') || 'none'}`
  if (e.event_type === 'supervisor_decision') return `${p.action} — ${p.reason || ''}`
  if (e.event_type === 'tool_call') return `${p.tool} · ${p.target || ''} · operations=${p.operations ?? '—'}`
  if (e.event_type === 'retrieval_plan') return `plan queries=${(p.queries || []).length} source=${p.source || 'llm'}`
  if (e.event_type === 'retrieval_round') return `round ${p.round} · evidence=${p.evidence_count ?? p.count ?? '—'}`
  if (e.event_type === 'evidence_grade') return `sufficient=${p.sufficient} gaps=${(p.gaps || []).length}`
  if (e.event_type === 'error') return p.error || 'error'
  if (p.summary) return p.summary
  const text = JSON.stringify(p)
  return text === '{}' ? '' : text.slice(0, 140)
}

async function loadOrchestrations() {
  const [taskData, targetData] = await Promise.all([api.tasks(), api.targets(), refreshStatus()])
  state.tasks = taskData.items || []
  state.targets = targetData.targets || []
  if (!state.taskId && state.tasks.length) state.taskId = state.tasks[0].id
  if (state.taskId) await loadOrchGraph()
  renderOrchestrations()
  startLivePolling()
}

async function loadOrchGraph(silent = false) {
  if (!state.taskId) return
  try {
    const [g, ev] = await Promise.all([api.graph(state.taskId), api.events(state.taskId)])
    state.graph = g
    state.events = ev.events || []
    if (!silent) {
      const known = new Set((g.nodes || []).map((n) => n.id))
      if (!known.has(state.selectedNode)) state.selectedNode = 'supervisor_gate'
    }
  } catch (e) {
    if (!silent) throw e
  }
}

function startLivePolling() {
  if (liveTimer) clearInterval(liveTimer)
  liveTimer = setInterval(async () => {
    if (state.page !== 'orchestrations') return
    const status = state.graph?.task?.status
    if (status === 'running' || status === 'waiting_review' || status === 'created') {
      await loadOrchGraph(true)
      renderOrchestrations()
    } else if (Math.random() < 0.15) {
      try { state.tasks = (await api.tasks()).items || [] } catch { /* ignore */ }
    }
  }, 1800)
}

function renderOrchestrations() {
  const root = document.getElementById('page-root')
  const task = state.graph?.task
  const nodes = state.graph?.nodes || []
  const nodeMap = Object.fromEntries(nodes.map((n) => [n.id, n]))
  const active = nodeMap[state.selectedNode] || nodes[0]
  const stats = state.graph?.stats || task?.stats || {}
  const status = task?.status
  const live = status === 'running' || status === 'waiting_review'

  const rail = state.tasks.map((item) => `
    <button class="rail-item ${state.taskId === item.id ? 'active' : ''}" data-task="${esc(item.id)}">
      <div class="rail-top"><span class="truncate">${esc(item.title)}</span><span class="dot ${tone(item.status)}"></span></div>
      <div class="rail-meta mono"><span>${esc(item.target_key)}</span><span>${item.stats?.pass_rate === null || item.stats?.pass_rate === undefined ? '—' : pct(item.stats.pass_rate)}</span></div>
      <div class="rail-sub mono">${fmtTime(item.created_at)} · ${esc(item.status)}</div>
    </button>`).join('')

  let main = ''
  if (!task) {
    main = `<section class="panel"><div class="empty">${ic('workflow', 18)}<div><strong>Select or launch an orchestration</strong><p>Each run executes the real multi-agent workflow against the chosen target.</p></div><button class="btn btn-primary" id="orch-new-empty">${ic('plus', 14)} New Run</button></div></section>`
  } else {
    const flowRows = NODE_ROWS.map((row, rowIdx) => `
      <div class="flow-row">
        ${row.map((id, i) => {
          const n = nodeMap[id]
          if (!n) return ''
          const arrow = i < row.length - 1 ? `<span class="flow-arrow">${ic('arrow', 14)}</span>` : ''
          return `
            <button class="node-card ${state.selectedNode === id ? 'selected' : ''} st-${n.status}" data-node="${esc(id)}">
              <div class="node-top"><span class="node-status-dot ${tone(n.status)}"></span><span class="node-kind">${esc(n.kind)}</span><span class="node-ic">${ic(n.kind === 'agent' ? 'cpu' : n.kind === 'gate' ? 'shield' : 'terminal', 13)}</span></div>
              <div class="node-name">${esc(n.name)}</div>
              <div class="node-role">${esc(n.role)}</div>
              <div class="node-foot mono"><span>${esc(n.status)}</span><span>${n.duration_ms ? fmtMs(n.duration_ms) : '—'}</span></div>
              ${n.calls > 0 || n.tokens_in + n.tokens_out > 0 ? `<div class="node-stats mono">${n.calls} calls · ${(n.tokens_in + n.tokens_out).toLocaleString()} tok</div>` : ''}
            </button>${arrow}`
        }).join('')}
      </div>`).join('')

    let inspector = ''
    if (active) {
      inspector = `
        <div class="inspector">
          <div class="inspector-head">${badge(active.status)}<span class="mono muted">${esc(active.id)}</span>${active.attempts > 1 ? `<span class="chip">attempts ${active.attempts}</span>` : ''}</div>
          <p class="inspector-desc">${esc(active.description)}</p>
          <div class="metric-grid">
            <div><span>Duration</span><strong class="mono">${fmtMs(active.duration_ms)}</strong></div>
            <div><span>LLM calls</span><strong class="mono">${active.calls}</strong></div>
            <div><span>Tool calls</span><strong class="mono">${active.tool_calls}</strong></div>
            <div><span>Tokens in/out</span><strong class="mono">${active.tokens_in}/${active.tokens_out}</strong></div>
          </div>
          ${active.error ? `<div class="errorbar">${ic('alert', 14)}<span>${esc(active.error)}</span></div>` : ''}
          ${active.summary ? `<div class="kv"><span>Summary</span><code>${esc(active.summary)}</code></div>` : ''}
          ${active.decisions?.length ? `<div class="kv-block"><span>Supervisor decisions</span>${active.decisions.map((d) => `<div class="decision">${badge(d.payload.action)}<span>${esc(d.payload.reason || '')}</span></div>`).join('')}</div>` : ''}
          ${active.discovery ? `<div class="kv-block"><span>API discovery</span>${jsonBlock(active.discovery, 190)}</div>` : ''}
          ${active.retrieval ? `<div class="kv-block"><span>Agentic RAG trace</span>${jsonBlock(active.retrieval, 190)}</div>` : ''}
          ${!active.decisions?.length && !active.discovery && !active.retrieval ? `<div class="kv"><span>Node</span><code>${esc(active.kind)} / ${esc(active.role)}</code></div>` : ''}
        </div>`
    }

    const events = [...state.events].reverse().filter((e) => e.event_type !== 'node_start').slice(0, 60)
    main = `
      <div class="run-header">
        <div>
          <div class="run-title-row"><h2>${esc(task.title)}</h2>${badge(task.status)}${stats.requirement_coverage !== undefined ? `<span class="chip">coverage ${pct(stats.requirement_coverage)}</span>` : ''}${task.error ? badge('error', 'error') : ''}</div>
          <div class="run-meta mono">
            <span>run ${esc(shortId(task.id))}</span><span>target ${esc(task.target_name || task.target_key)}</span><span>model ${esc(task.model_name || '—')}</span>
            <span>${stats.cases_approved ?? 0} cases approved</span><span>${stats.passed ?? 0} passed · ${stats.failed ?? 0} failed</span>
            <span>${((task.token_in || 0) + (task.token_out || 0)).toLocaleString()} tokens</span>
          </div>
        </div>
        <div class="run-actions">
          ${status === 'waiting_review' ? `<button class="btn btn-primary" id="orch-approve">${ic('check', 14)} Approve all cases</button>` : ''}
          ${task.report_path ? `<a class="btn btn-ghost" href="/api/tasks/${esc(task.id)}/report?format=html" target="_blank" rel="noreferrer">${ic('file', 14)} Open report</a>` : ''}
          <span class="live-pill ${live ? 'on' : ''}"><span class="pulse"></span> ${live ? 'live' : 'idle'}</span>
        </div>
      </div>
      ${task.error ? `<div class="errorbar">${ic('alert', 15)}<span>${esc(task.error)}</span></div>` : ''}
      <div class="flow-panel">
        <div class="flow-toolbar">
          <div class="flow-legend"><span><i class="dot green"></i> done</span><span><i class="dot blue"></i> running</span><span><i class="dot amber"></i> waiting</span><span><i class="dot gray"></i> skipped / pending</span><span><i class="dot red"></i> error</span></div>
          <span class="mono muted">12 nodes · repair edges: post_validate → test_design, supervisor → test_design / execute</span>
        </div>
        <div class="flow-canvas">
          ${flowRows}
          <div class="flow-repair">${ic('branch', 13)}<span>repair loop → test_design_agent</span><span class="flow-sep"></span><span>auto policy → execute_tests</span></div>
        </div>
      </div>
      <div class="orch-bottom">
        <section class="panel">
          <header class="panel-head"><div><h2 class="panel-title">Node Inspector</h2><p class="panel-sub">${active ? `${esc(active.name)} · ${esc(active.role)}` : 'Select a node'}</p></div></header>
          ${inspector}
        </section>
        <section class="panel">
          <header class="panel-head"><div><h2 class="panel-title">Event Stream</h2><p class="panel-sub">Auditable trace of agent calls, guardrails and decisions</p></div></header>
          <div class="event-list">
            ${events.length ? events.map((e) => `
              <div class="event-row">
                <span class="event-seq mono">${String(e.seq).padStart(3, '0')}</span>
                <span class="event-node mono">${esc(e.node)}</span>
                <span class="event-type et-${esc(e.event_type)}">${esc(e.event_type)}</span>
                <span class="event-text">${esc(eventSummary(e))}</span>
              </div>`).join('') : `<div class="empty">${ic('terminal', 18)}<div><strong>No events yet</strong><p>Events appear as the graph executes.</p></div></div>`}
          </div>
        </section>
      </div>`
  }

  root.innerHTML = `
    <div class="page-head">
      <div>
        <div class="eyebrow">CONTROL PLANE / ORCHESTRATION</div>
        <h1>Orchestrations</h1>
        <p>LangGraph multi-agent workflow: discover → analyze → retrieve → design → review → execute → report.</p>
      </div>
      <div class="page-head-actions">
        <button class="btn btn-ghost" id="orch-refresh">${ic('refresh', 14)} Refresh</button>
        <button class="btn btn-primary" id="orch-new">${ic('plus', 14)} New Run</button>
      </div>
    </div>
    <div class="orch-layout">
      <aside class="task-rail">
        <div class="rail-head"><span>RUNS</span><span class="mono muted">${state.tasks.length}</span></div>
        <div class="rail-list">${rail || '<div class="rail-empty">No runs yet.</div>'}</div>
      </aside>
      <div class="orch-main">${main}</div>
    </div>`

  document.getElementById('orch-new')?.addEventListener('click', openNewRunModal)
  document.getElementById('orch-new-empty')?.addEventListener('click', openNewRunModal)
  document.getElementById('orch-refresh')?.addEventListener('click', async () => { await loadOrchestrations() })
  document.getElementById('orch-approve')?.addEventListener('click', async (e) => {
    e.preventDefault()
    try { await api.approve(state.taskId, null, true); await loadOrchGraph(); renderOrchestrations() } catch (err) { alert(err.message) }
  })
  $$('[data-task]').forEach((btn) => btn.addEventListener('click', async () => {
    state.taskId = btn.dataset.task
    state.graph = null
    history.replaceState(null, '', `#/orchestrations?task=${state.taskId}`)
    await loadOrchGraph()
    renderOrchestrations()
  }))
  $$('[data-node]').forEach((btn) => btn.addEventListener('click', () => {
    state.selectedNode = btn.dataset.node
    renderOrchestrations()
  }))
}

function openNewRunModal() {
  const targets = state.targets.length ? state.targets : [{ key: 'gin_vue_admin', name: 'Gin-Vue-Admin', default_base_url: 'http://127.0.0.1:8888', sample_requirement: '' }]
  const def = targets.find((t) => t.key === 'gin_vue_admin') || targets[0]
  const modal = document.getElementById('modal-root')
  modal.innerHTML = `
    <div class="modal-backdrop" id="modal-backdrop">
      <div class="modal">
        <header class="modal-head">
          <div><div class="eyebrow">NEW ORCHESTRATION</div><h2>Launch test pipeline</h2></div>
          <button class="icon-btn" id="modal-close">${ic('x', 16)}</button>
        </header>
        <div class="modal-body">
          <div class="errorbar" id="modal-error" style="display:none">${ic('alert', 14)}<span></span></div>
          <label class="field"><span>Run title</span><input id="nr-title" value="Gin-Vue-Admin 回归验证" /></label>
          <div class="field-row">
            <label class="field"><span>Target under test</span><select id="nr-target">${targets.map((t) => `<option value="${esc(t.key)}" ${t.key === def.key ? 'selected' : ''}>${esc(t.name)} (${esc(t.key)})</option>`).join('')}</select></label>
            <label class="field"><span>Base URL</span><input id="nr-url" value="${esc(def.default_base_url || '')}" /></label>
          </div>
          <label class="field"><span>Requirement / acceptance text</span>
            <div class="textarea-wrap">
              <textarea id="nr-req" rows="10" placeholder="Paste requirement markdown…">${esc(def.sample_requirement || '')}</textarea>
              <button class="btn btn-ghost btn-xs sample-btn" id="nr-sample">Load sample requirement</button>
            </div>
          </label>
          <label class="checkline"><input type="checkbox" id="nr-auto" checked /><span>Auto-approve after review quality gate (otherwise pause at human review)</span></label>
          <div class="modal-note">${ic('terminal', 14)}<span>Model calls go to the configured local Ollama runtime; offline stubs are reserved for automated tests.</span></div>
        </div>
        <footer class="modal-foot">
          <button class="btn btn-ghost" id="modal-cancel">Cancel</button>
          <button class="btn btn-primary" id="nr-submit">${ic('play', 14)} Start run</button>
        </footer>
      </div>
    </div>`
  const close = () => { modal.innerHTML = '' }
  document.getElementById('modal-close')?.addEventListener('click', close)
  document.getElementById('modal-cancel')?.addEventListener('click', close)
  document.getElementById('modal-backdrop')?.addEventListener('click', (e) => { if (e.target.id === 'modal-backdrop') close() })
  const targetSel = document.getElementById('nr-target')
  targetSel?.addEventListener('change', () => {
    const t = targets.find((x) => x.key === targetSel.value)
    if (!t) return
    document.getElementById('nr-url').value = t.default_base_url || ''
    document.getElementById('nr-req').value = t.sample_requirement || ''
  })
  document.getElementById('nr-sample')?.addEventListener('click', () => {
    const t = targets.find((x) => x.key === targetSel.value)
    if (t?.sample_requirement) document.getElementById('nr-req').value = t.sample_requirement
  })
  document.getElementById('nr-submit')?.addEventListener('click', async (e) => {
    const btn = e.currentTarget
    const errBox = document.getElementById('modal-error')
    const requirement = document.getElementById('nr-req').value
    if (!requirement.trim()) {
      errBox.style.display = 'flex'
      errBox.querySelector('span').textContent = 'Requirement text is required.'
      return
    }
    btn.disabled = true
    btn.innerHTML = `${ic('loader', 14)} Starting…`
    try {
      const task = await api.createTask({
        title: document.getElementById('nr-title').value.trim() || 'Untitled test run',
        requirement_text: requirement,
        target_key: targetSel.value,
        target_base_url: document.getElementById('nr-url').value.trim(),
        auto_approve: document.getElementById('nr-auto').checked,
      })
      await api.runTask(task.id)
      close()
      state.taskId = task.id
      state.graph = null
      history.replaceState(null, '', `#/orchestrations?task=${task.id}`)
      await loadOrchestrations()
    } catch (err) {
      errBox.style.display = 'flex'
      errBox.querySelector('span').textContent = err.message
      btn.disabled = false
      btn.innerHTML = `${ic('play', 14)} Start run`
    }
  })
}

/* ------------------------------------------------------------------ Test Cases */
async function loadCasesPage() {
  const [taskData] = await Promise.all([api.tasks(), refreshStatus()])
  state.tasks = taskData.items || []
  if (!state.taskId && state.tasks.length) state.taskId = state.tasks[0].id
  if (state.taskId) {
    const data = await api.cases(state.taskId)
    state.cases = data.cases || []
  } else {
    state.cases = []
  }
  renderCases()
}

function getFilteredCases() {
  const q = state.caseQuery.trim().toLowerCase()
  return state.cases.filter((c) => {
    const hay = `${c.case_key} ${c.title} ${c.request?.path || ''} ${(c.requirement_ids || []).join(' ')}`.toLowerCase()
    if (q && !hay.includes(q)) return false
    if (state.caseFilter !== 'all' && c.status !== state.caseFilter) return false
    return true
  })
}

function renderCaseRows() {
  const filtered = getFilteredCases()
  const tbody = document.getElementById('cases-tbody')
  if (!tbody) return
  tbody.innerHTML = filtered.map((c) => `
    <tr class="clickable ${state.selectedCaseKey === c.case_key ? 'selected' : ''}" data-case="${esc(c.case_key)}">
      <td data-stop="1"><input type="checkbox" ${state.checked[c.case_key] ? 'checked' : ''} data-check="${esc(c.case_key)}" /></td>
      <td class="mono accent">${esc(c.case_key)}</td>
      <td>${esc(c.title)}</td>
      <td class="mono muted">${esc((c.requirement_ids || []).join(', '))}</td>
      <td class="mono"><span class="method">${esc(c.request?.method)}</span> ${esc(c.request?.path)}</td>
      <td><span class="tag">${esc(c.category)}</span></td>
      <td class="mono">${esc(c.priority)}</td>
      <td class="mono">${c.review?.score ?? '—'}${c.review?.verdict ? `<span class="muted"> · ${esc(c.review.verdict)}</span>` : ''}</td>
      <td>${badge(c.status)}</td>
    </tr>`).join('') || `<tr><td colspan="9"><div class="empty">${ic('flask', 18)}<div><strong>No cases match</strong><p>Adjust the filter or select another run.</p></div></div></td></tr>`
  bindCaseRows()
  const count = document.getElementById('case-count')
  if (count) count.textContent = `${filtered.length} / ${state.cases.length} cases`
}

function bindCaseRows() {
  $$('[data-check]').forEach((box) => box.addEventListener('change', (e) => {
    e.stopPropagation()
    state.checked[box.dataset.check] = box.checked
    updateApproveLabel()
  }))
  $$('[data-case]').forEach((row) => row.addEventListener('click', () => {
    state.selectedCaseKey = row.dataset.case
    renderCases()
  }))
}

function updateApproveLabel() {
  const btn = document.getElementById('cases-approve')
  if (!btn) return
  const n = Object.values(state.checked).filter(Boolean).length
  btn.innerHTML = `${ic('check', 14)} ${n ? `Approve ${n} selected` : 'Approve all'}`
}

function renderCases() {
  const task = state.tasks.find((t) => t.id === state.taskId)
  const filtered = getFilteredCases()
  const selected = state.cases.find((c) => c.case_key === state.selectedCaseKey)
  const checkedCount = Object.values(state.checked).filter(Boolean).length
  const root = document.getElementById('page-root')
  const taskSelect = state.tasks.length ? state.tasks.map((t) => `<option value="${esc(t.id)}" ${t.id === state.taskId ? 'selected' : ''}>${esc(t.title)} · ${esc(t.target_key)}</option>`).join('') : '<option value="">No runs</option>'
  root.innerHTML = `
    <div class="page-head">
      <div>
        <div class="eyebrow">CONTROL PLANE / TEST ASSETS</div>
        <h1>Test Cases</h1>
        <p>Generated, reviewed and validated API test cases bound to concrete target contracts.</p>
      </div>
      <div class="page-head-actions">
        <select class="select" id="cases-task-select">${taskSelect}</select>
        <button class="btn btn-ghost" id="cases-refresh">${ic('refresh', 14)} Refresh</button>
      </div>
    </div>
    <div class="cases-layout">
      <div class="cases-main">
        <div class="toolbar">
          <div class="searchbox">${ic('search', 14)}<input id="case-query" value="${esc(state.caseQuery)}" placeholder="Filter by case, path, requirement…" /></div>
          <div class="seg" id="case-seg">
            ${['all', 'approved', 'pending'].map((s) => `<button class="${state.caseFilter === s ? 'active' : ''}" data-filter="${s}">${s}</button>`).join('')}
          </div>
          <div class="toolbar-spacer"></div>
          ${task?.status === 'waiting_review' ? `<button class="btn btn-primary" id="cases-approve">${ic('check', 14)} ${checkedCount ? `Approve ${checkedCount} selected` : 'Approve all'}</button>` : ''}
          <span class="mono muted" id="case-count">${filtered.length} / ${state.cases.length} cases</span>
        </div>
        <section class="panel cases-panel">
          <div class="table-scroll tall">
            <table class="dtable selectable">
              <thead><tr><th style="width:34px"></th><th>KEY</th><th>TITLE</th><th>REQUIREMENTS</th><th>REQUEST</th><th>CATEGORY</th><th>PRIORITY</th><th>REVIEW</th><th>STATUS</th></tr></thead>
              <tbody id="cases-tbody">
                ${filtered.map((c) => `
                  <tr class="clickable ${state.selectedCaseKey === c.case_key ? 'selected' : ''}" data-case="${esc(c.case_key)}">
                    <td data-stop="1"><input type="checkbox" ${state.checked[c.case_key] ? 'checked' : ''} data-check="${esc(c.case_key)}" /></td>
                    <td class="mono accent">${esc(c.case_key)}</td>
                    <td>${esc(c.title)}</td>
                    <td class="mono muted">${esc((c.requirement_ids || []).join(', '))}</td>
                    <td class="mono"><span class="method">${esc(c.request?.method)}</span> ${esc(c.request?.path)}</td>
                    <td><span class="tag">${esc(c.category)}</span></td>
                    <td class="mono">${esc(c.priority)}</td>
                    <td class="mono">${c.review?.score ?? '—'}${c.review?.verdict ? `<span class="muted"> · ${esc(c.review.verdict)}</span>` : ''}</td>
                    <td>${badge(c.status)}</td>
                  </tr>`).join('') || `<tr><td colspan="9"><div class="empty">${ic('flask', 18)}<div><strong>No cases</strong><p>Select an executed run or generate cases from Orchestrations.</p></div></div></td></tr>`}
              </tbody>
            </table>
          </div>
        </section>
      </div>
      <aside class="case-drawer">
        ${selected ? `
          <div class="drawer-head">
            <div><div class="eyebrow">${esc(selected.case_key)} · ${esc((selected.requirement_ids || []).join(', '))}</div><h2>${esc(selected.title)}</h2></div>
            <button class="icon-btn" id="drawer-close">${ic('x', 16)}</button>
          </div>
          <div class="drawer-body">
            <div class="drawer-badges">${badge(selected.status)}<span class="tag">${esc(selected.category)}</span><span class="tag">${esc(selected.priority)}</span>${selected.review?.score !== undefined ? `<span class="chip">review score ${selected.review.score}</span>` : ''}</div>
            <h3>Request</h3>${jsonBlock({ method: selected.request?.method, path: selected.request?.path, headers: selected.request?.headers, json: selected.request?.json }, 230)}
            <h3>Expected</h3>${jsonBlock(selected.expected, 200)}
            <h3>Rationale</h3><p class="drawer-text">${esc(selected.rationale || '—')}</p>
            <h3>Review</h3>${selected.review && Object.keys(selected.review).length ? jsonBlock(selected.review, 180) : '<p class="drawer-text muted">No review record.</p>'}
            <h3>Knowledge citations</h3><p class="mono drawer-text">${esc((selected.knowledge_refs || []).join(', ') || '—')}</p>
          </div>` : `
          <div class="drawer-empty">${ic('file', 20)}<strong>Case inspector</strong><p>Select a row to inspect request, expected assertions and reviewer findings.</p></div>`}
      </aside>
    </div>`

  document.getElementById('cases-task-select')?.addEventListener('change', async (e) => {
    state.taskId = e.target.value
    state.selectedCaseKey = null
    state.checked = {}
    const data = await api.cases(state.taskId)
    state.cases = data.cases || []
    renderCases()
  })
  document.getElementById('cases-refresh')?.addEventListener('click', () => loadCasesPage())
  document.getElementById('case-query')?.addEventListener('input', (e) => { state.caseQuery = e.target.value; renderCaseRows() })
  $$('#case-seg [data-filter]').forEach((btn) => btn.addEventListener('click', () => {
    state.caseFilter = btn.dataset.filter
    $$('#case-seg [data-filter]').forEach((b) => b.classList.toggle('active', b === btn))
    renderCaseRows()
  }))
  document.getElementById('drawer-close')?.addEventListener('click', () => { state.selectedCaseKey = null; renderCases() })
  document.getElementById('cases-approve')?.addEventListener('click', async () => {
    const ids = Object.keys(state.checked).filter((k) => state.checked[k])
    try {
      await api.approve(state.taskId, ids.length ? ids : null, ids.length === 0)
      await loadCasesPage()
    } catch (err) { alert(err.message) }
  })
  bindCaseRows()
}

/* ------------------------------------------------------------------ Reports */
async function loadReports() {
  const taskData = await api.tasks()
  state.tasks = taskData.items || []
  if (!state.taskId && state.tasks.length) state.taskId = state.tasks[0].id
  if (!state.taskId) { renderReports(); return }
  state.reportTaskId = state.taskId
  const [results, cases] = await Promise.all([api.results(state.taskId), api.cases(state.taskId)])
  state.results = results
  state.reportCases = cases.cases || []
  try {
    const rep = await api.report(state.taskId)
    state.reportMd = rep.markdown || ''
  } catch {
    state.reportMd = ''
  }
  await refreshStatus()
  renderReports()
}

function gaugeSvg(value, size = 176, label = 'PASS RATE') {
  const v = Math.max(0, Math.min(1, Number(value) || 0))
  const r = 62
  const c = 2 * Math.PI * r
  const color = v >= 0.95 ? 'var(--green)' : v >= 0.7 ? 'var(--amber)' : 'var(--red)'
  return `<div class="gauge"><svg width="${size}" height="${size}" viewBox="0 0 160 160">
    <circle cx="80" cy="80" r="${r}" fill="none" stroke="var(--border)" stroke-width="12"/>
    <circle cx="80" cy="80" r="${r}" fill="none" stroke="${color}" stroke-width="12" stroke-dasharray="${c * v} ${c}" transform="rotate(-90 80 80)"/>
    <text x="80" y="78" text-anchor="middle" class="gauge-value">${Math.round(v * 100)}%</text>
    <text x="80" y="97" text-anchor="middle" class="gauge-label">${label}</text>
  </svg></div>`
}

function renderReports() {
  const root = document.getElementById('page-root')
  const task = state.tasks.find((t) => t.id === state.taskId)
  const stats = task?.stats || {}
  const executions = state.results?.executions || []
  const defects = state.results?.defects || []
  const caseMap = Object.fromEntries(state.reportCases.map((c) => [c.case_key, c]))
  const passRate = executions.length ? executions.filter((e) => e.status === 'passed').length / executions.length : (stats.pass_rate ?? 0)
  const failed = executions.filter((e) => e.status !== 'passed')
  const taskSelect = state.tasks.length ? state.tasks.map((t) => `<option value="${esc(t.id)}" ${t.id === state.taskId ? 'selected' : ''}>${esc(t.title)} · ${esc(t.status)}</option>`).join('') : '<option value="">No runs</option>'
  root.innerHTML = `
    <div class="page-head">
      <div><div class="eyebrow">CONTROL PLANE / QUALITY REPORT</div><h1>API Testing Report</h1><p>Deterministic execution report with requirement coverage, live observations and defect triage.</p></div>
      <div class="page-head-actions">
        <select class="select" id="report-task-select">${taskSelect}</select>
        ${task?.report_path ? `<a class="btn btn-ghost" href="/api/tasks/${esc(task.id)}/report?format=md" target="_blank" rel="noreferrer">${ic('file', 14)} Markdown</a><a class="btn btn-primary" href="/api/tasks/${esc(task.id)}/report?format=html" target="_blank" rel="noreferrer">${ic('external', 14)} Open HTML report</a>` : ''}
      </div>
    </div>
    ${!task ? `<section class="panel"><div class="empty">${ic('chart', 18)}<div><strong>No report selected</strong><p>Run a task first from Orchestrations.</p></div></div></section>` : `
      <div class="report-top">
        <section class="panel">
          <header class="panel-head"><div><h2 class="panel-title">Overall Result</h2><p class="panel-sub">${esc(task.target_name || task.target_key)} · ${esc(task.model_name || '—')}</p></div></header>
          <div class="panel-body">
            <div class="report-summary">
              ${gaugeSvg(passRate)}
              <div class="report-facts">
                <div class="fact-row"><span>Status</span>${badge(task.status)}</div>
                <div class="fact-row"><span>Executed</span><strong class="mono">${executions.length}</strong></div>
                <div class="fact-row"><span>Passed</span><strong class="mono green-text">${executions.filter((e) => e.status === 'passed').length}</strong></div>
                <div class="fact-row"><span>Failed / Error</span><strong class="mono red-text">${failed.length}</strong></div>
                <div class="fact-row"><span>Requirement coverage</span><strong class="mono">${pct(stats.requirement_coverage)}</strong></div>
                <div class="fact-row"><span>Defects</span><strong class="mono">${defects.length}</strong></div>
                <div class="fact-row"><span>Tokens</span><strong class="mono">${((task.token_in || 0) + (task.token_out || 0)).toLocaleString()}</strong></div>
                <div class="fact-row"><span>Task ID</span><code title="${esc(task.id)}">${esc(task.id)}</code></div>
              </div>
            </div>
          </div>
        </section>
        <section class="panel">
          <header class="panel-head"><div><h2 class="panel-title">Assessment</h2><p class="panel-sub">Report narrative</p></div></header>
          <div class="panel-body">
            <div class="assessment">
              ${failed.length === 0 && defects.length === 0
                ? `<div class="verdict good">${ic('check', 16)}<span>All executed cases passed against the live target; no defects recorded.</span></div><p>Expected assertions matched live responses for every requirement covered by this run.</p>`
                : `<div class="verdict warn">${ic('alert', 16)}<span>${failed.length} execution(s) need triage; see defect classification below.</span></div><p>Review failed observations and classify product defects versus test-case issues using the evidence below.</p>`}
              ${state.reportMd ? `<details><summary>View deterministic Markdown report</summary><pre class="codeblock" style="max-height:260px">${esc(state.reportMd)}</pre></details>` : ''}
            </div>
          </div>
        </section>
      </div>
      <section class="panel">
        <header class="panel-head"><div><h2 class="panel-title">Execution Results</h2><p class="panel-sub">Live HTTP observations for each approved case</p></div></header>
        ${executions.length === 0 ? `<div class="empty">${ic('terminal', 18)}<div><strong>No executions recorded</strong><p>This run has not reached the execution stage.</p></div></div>` : `
        <div class="table-scroll"><table class="dtable">
          <thead><tr><th>CASE</th><th>TITLE</th><th>REQUEST</th><th>STATUS</th><th>HTTP</th><th>DURATION</th><th>ASSERTION / OBSERVATION</th></tr></thead>
          <tbody>${executions.map((ex) => {
            const c = caseMap[ex.case_key]
            return `<tr>
              <td class="mono accent">${esc(ex.case_key)}</td>
              <td>${esc(c?.title || '—')}</td>
              <td class="mono">${c ? `${esc(c.request?.method)} ${esc(c.request?.path)}` : '—'}</td>
              <td>${badge(ex.status)}</td><td class="mono">${ex.http_status ?? '—'}</td><td class="mono">${fmtMs(ex.duration_ms)}</td>
              <td class="obs">${esc(ex.assertion_message || ex.response_excerpt || '—')}</td>
            </tr>`
          }).join('')}</tbody>
        </table></div>`}
      </section>
      <section class="panel">
        <header class="panel-head"><div><h2 class="panel-title">Defect Triage</h2><p class="panel-sub">Classification by Defect Analyst agent</p></div></header>
        ${defects.length === 0 ? `<div class="empty">${ic('shield', 18)}<div><strong>No defects recorded</strong><p>All requirements covered by this run passed live execution.</p></div></div>` : `
        <div class="defect-list">${defects.map((d) => `
          <div class="defect-card">
            <div class="defect-head">
              <div class="defect-title"><span class="mono accent">${esc(d.case_key)}</span> ${esc(d.title)}</div>
              <div class="defect-badges">${badge(d.severity)}${badge(d.category)}${d.confidence ? `<span class="chip">confidence ${Math.round(d.confidence * 100)}%</span>` : ''}</div>
            </div>
            <div class="defect-grid">
              <div><span>Root cause</span><p>${esc(d.root_cause || '—')}</p></div>
              <div><span>Suggestion</span><p>${esc(d.suggestion || '—')}</p></div>
            </div>
            ${d.evidence && Object.keys(d.evidence).length ? jsonBlock(d.evidence, 150) : ''}
          </div>`).join('')}</div>`}
      </section>`}`
  document.getElementById('report-task-select')?.addEventListener('change', (e) => {
    state.taskId = e.target.value
    loadReports()
  })
}

/* ------------------------------------------------------------------ Knowledge */
async function loadKnowledge() {
  state.knowledge = await api.knowledge()
  renderKnowledge()
}

function renderHits() {
  const el = document.getElementById('hits-root')
  if (!el) return
  const hits = state.hits
  if (!hits) { el.innerHTML = ''; return }
  el.innerHTML = `<div class="hits">${hits.length ? hits.map((h) => `
    <div class="hit">
      <div class="hit-head"><span class="mono accent">${esc(h.chunk_key)}</span><span class="chip">${esc(h.method || 'hybrid')} · score ${Number(h.score || 0).toFixed(3)}</span></div>
      <div class="hit-title">${esc(h.heading)}</div>
      <p>${esc(h.content)}</p>
      ${miniBar(h.score, 'var(--cyan)')}
    </div>`).join('') : `<div class="empty">${ic('search', 18)}<div><strong>No matches</strong><p>Try broader keywords.</p></div></div>`}</div>`
}

function renderKnowledge() {
  const data = state.knowledge
  if (!data) return
  const stats = data.stats
  const root = document.getElementById('page-root')
  root.innerHTML = `
    <div class="page-head">
      <div><div class="eyebrow">CONTROL PLANE / AGENTIC RAG</div><h1>Knowledge</h1><p>Contract documents indexed for requirement-aware retrieval and evidence grading.</p></div>
      <div class="page-head-actions"><button class="btn btn-ghost" id="kb-refresh">${ic('refresh', 14)} Refresh</button></div>
    </div>
    <div class="kpi-grid four">
      <div class="kpi-card"><div class="kpi-label">Documents</div><div class="kpi-row"><div class="kpi-value">${stats.documents}</div><div class="kpi-icon cyan">${ic('book', 18)}</div></div><div class="kpi-foot"><span>Markdown contract sources</span></div></div>
      <div class="kpi-card"><div class="kpi-label">Chunks</div><div class="kpi-row"><div class="kpi-value">${stats.chunks}</div><div class="kpi-icon blue">${ic('layers', 18)}</div></div><div class="kpi-foot"><span>${stats.embedded_chunks} embedded · dim ${stats.embedding_dim}</span></div></div>
      <div class="kpi-card"><div class="kpi-label">Embedding</div><div class="kpi-row"><div class="kpi-value small">${esc(stats.embedding_provider)}</div><div class="kpi-icon purple">${ic('database', 18)}</div></div><div class="kpi-foot"><span>${esc(stats.vector_backend)} vector backend</span></div></div>
      <div class="kpi-card"><div class="kpi-label">Retriever</div><div class="kpi-row"><div class="kpi-value small">hybrid</div><div class="kpi-icon green">${ic('search', 18)}</div></div><div class="kpi-foot"><span>top_k ${stats.top_k} · min ${stats.min_score} · rounds ${stats.max_rounds}</span></div></div>
    </div>
    <section class="panel">
      <header class="panel-head"><div><h2 class="panel-title">Retrieval Probe</h2><p class="panel-sub">Run the exact hybrid retriever used by the Knowledge Agent</p></div></header>
      <div class="panel-body">
        <div class="searchbar-row">
          <div class="searchbox wide">${ic('search', 14)}<input id="kb-query" value="${esc(state.hitQuery)}" placeholder="e.g. 未登录 token 401 x-token / health captcha" /></div>
          <select class="select" id="kb-target">
            <option value="">All scopes</option>
            <option value="gin_vue_admin" ${state.hitTarget === 'gin_vue_admin' ? 'selected' : ''}>gin_vue_admin</option>
            <option value="mock_shop" ${state.hitTarget === 'mock_shop' ? 'selected' : ''}>mock_shop</option>
          </select>
          <button class="btn btn-primary" id="kb-search">${ic('search', 14)} Search</button>
        </div>
        <div id="hits-root"></div>
      </div>
    </section>
    <section class="panel">
      <header class="panel-head"><div><h2 class="panel-title">Indexed Documents</h2><p class="panel-sub">${stats.documents} documents · ${stats.chunks} chunks</p></div></header>
      <div class="table-scroll"><table class="dtable">
        <thead><tr><th>DOCUMENT</th><th>SOURCE</th><th>CHUNKS</th><th>SHA</th><th>SCOPE</th></tr></thead>
        <tbody>${data.documents.map((doc) => `
          <tr>
            <td><div class="cell-title">${esc(doc.name)}</div></td>
            <td class="mono muted">${esc(doc.source_path)}</td>
            <td class="mono">${doc.chunks}</td>
            <td class="mono muted">${esc(doc.sha256)}</td>
            <td><span class="tag">${doc.name.includes('gin_vue') ? 'gin_vue_admin' : /order|shop/.test(doc.name) ? 'mock_shop' : 'shared'}</span></td>
          </tr>`).join('')}</tbody>
      </table></div>
    </section>
    <section class="panel">
      <header class="panel-head"><div><h2 class="panel-title">Chunk Browser</h2><p class="panel-sub">First 120 chunks (truncated preview)</p></div></header>
      <div class="chunk-grid">
        ${data.chunks.slice(0, 24).map((c) => `<div class="chunk-card"><div class="mono accent">${esc(c.chunk_key)}</div><div class="chunk-title">${esc(c.heading)}</div><p>${esc(c.content)}</p></div>`).join('')}
      </div>
    </section>`
  document.getElementById('kb-refresh')?.addEventListener('click', () => loadKnowledge())
  const runSearch = async () => {
    const q = document.getElementById('kb-query').value.trim()
    if (!q) return
    state.hitQuery = q
    state.hitTarget = document.getElementById('kb-target').value
    try {
      const res = await api.searchKnowledge(q, state.hitTarget || null)
      state.hits = res.hits || []
      renderHits()
    } catch (err) { alert(err.message) }
  }
  document.getElementById('kb-search')?.addEventListener('click', runSearch)
  document.getElementById('kb-query')?.addEventListener('keydown', (e) => { if (e.key === 'Enter') runSearch() })
  document.getElementById('kb-target')?.addEventListener('change', (e) => { state.hitTarget = e.target.value })
  renderHits()
}

/* ------------------------------------------------------------------ System */
async function loadSystem() {
  const [status, agents] = await Promise.all([api.status(), api.agents()])
  state.status = status
  state.agents = agents.agents || []
  updateRuntime()
  renderSystem()
}

function renderSystem() {
  const s = state.status
  const root = document.getElementById('page-root')
  const llm = s.llm
  const ollama = llm.ollama
  root.innerHTML = `
    <div class="page-head">
      <div><div class="eyebrow">CONTROL PLANE / RUNTIME</div><h1>System</h1><p>Local model runtime, target health, middleware probes and deterministic guardrails.</p></div>
      <div class="page-head-actions"><button class="btn btn-ghost" id="sys-refresh">${ic('refresh', 14)} Refresh</button></div>
    </div>
    <div class="grid-2">
      <section class="panel">
        <header class="panel-head"><div><h2 class="panel-title">LLM Runtime</h2><p class="panel-sub">${esc(llm.provider)} · ${esc(llm.model)}</p></div></header>
        <div class="panel-body">
          <div class="status-grid">
            <div class="status-cell"><span>Mode</span><strong>${badge(llm.mode, llm.mode, llm.provider === 'ollama' ? 'green' : 'amber')}</strong></div>
            <div class="status-cell"><span>Configured</span><strong>${llm.configured ? 'yes' : 'no'}</strong></div>
            <div class="status-cell"><span>Ollama endpoint</span><strong class="mono">${esc(ollama.url)}</strong></div>
            <div class="status-cell"><span>Ollama reachable</span><strong>${ollama.reachable ? badge('ok', 'reachable') : badge('error', 'offline')}</strong></div>
            <div class="status-cell"><span>Model available</span><strong>${ollama.model_available ? badge('ok', 'available') : badge('waiting_review', 'missing')}</strong></div>
            <div class="status-cell"><span>Installed models</span><strong class="mono wrap">${esc((ollama.models || []).join(', ') || '—')}</strong></div>
          </div>
          ${ollama.error ? `<div class="errorbar" style="margin-top:10px">${ic('alert', 14)}<span>${esc(ollama.error)}</span></div>` : ''}
        </div>
      </section>
      <section class="panel">
        <header class="panel-head"><div><h2 class="panel-title">Embedding & Vector</h2><p class="panel-sub">Retrieval substrate</p></div></header>
        <div class="panel-body">
          <div class="status-grid">
            <div class="status-cell"><span>Embedding provider</span><strong>${esc(s.embedding.provider)} · ${s.embedding.dim}d</strong></div>
            <div class="status-cell"><span>Vector backend</span><strong>${esc(s.vector.backend)}</strong></div>
            <div class="status-cell"><span>Qdrant URL</span><strong class="mono">${esc(s.vector.qdrant_url)}</strong></div>
            <div class="status-cell"><span>Collection</span><strong class="mono">${esc(s.vector.collection)}</strong></div>
            <div class="status-cell"><span>Knowledge docs</span><strong class="mono">${s.knowledge.documents}</strong></div>
            <div class="status-cell"><span>Chunks / embedded</span><strong class="mono">${s.knowledge.chunks} / ${s.knowledge.embedded_chunks}</strong></div>
          </div>
        </div>
      </section>
    </div>
    <div class="grid-2">
      <section class="panel">
        <header class="panel-head"><div><h2 class="panel-title">Targets Under Test</h2><p class="panel-sub">Adapter health probes</p></div></header>
        <div class="panel-body">
          <div class="probe-list">
            ${s.targets.map((t) => `<div class="probe-row"><div><strong>${esc(t.name)}</strong><span class="mono muted">${esc(t.base_url)}</span></div>${t.reachable ? badge('ok', 'healthy') : badge('error', 'unreachable')}</div>`).join('')}
            ${s.targets.map((t) => `<div class="probe-detail mono">${esc(t.key)}/health → ${esc(String(t.detail).slice(0, 90))}</div>`).join('')}
          </div>
        </div>
      </section>
      <section class="panel">
        <header class="panel-head"><div><h2 class="panel-title">Middleware (Docker)</h2><p class="panel-sub">Optional compose services</p></div></header>
        <div class="panel-body">
          <div class="probe-list">
            ${s.middleware.map((m) => `<div class="probe-row"><div><strong>${esc(m.name)}</strong><span class="mono muted">${esc(m.url)}</span></div>${m.reachable ? badge('ok', 'up') : badge('pending', 'optional / down')}</div>`).join('')}
          </div>
        </div>
      </section>
    </div>
    <div class="grid-2">
      <section class="panel">
        <header class="panel-head"><div><h2 class="panel-title">Guardrails</h2><p class="panel-sub">Deterministic safety & validation limits</p></div></header>
        <div class="panel-body">
          <div class="kv-list">
            ${Object.entries(s.guardrails).map(([k, v]) => `<div class="kv"><span>${esc(k)}</span><code>${esc(Array.isArray(v) ? v.join(', ') : String(v))}</code></div>`).join('')}
          </div>
        </div>
      </section>
      <section class="panel">
        <header class="panel-head"><div><h2 class="panel-title">Adapters</h2><p class="panel-sub">Editable target contracts in backend/targets</p></div></header>
        <div class="panel-body">
          <div class="probe-list">
            ${s.targets_catalog.map((a) => `<div class="probe-row"><div><strong>${esc(a.name)}</strong><span class="muted">${esc(a.description)}</span></div><span class="tag">${esc(a.key)}</span></div>`).join('')}
          </div>
        </div>
      </section>
    </div>
    <section class="panel">
      <header class="panel-head"><div><h2 class="panel-title">Agent & Tool Catalog</h2><p class="panel-sub">Roles implemented in the LangGraph workflow</p></div></header>
      <div class="table-scroll"><table class="dtable">
        <thead><tr><th>AGENT / TOOL</th><th>ROLE</th><th>RESPONSIBILITY</th><th>INPUTS</th><th>OUTPUTS</th></tr></thead>
        <tbody>${state.agents.map((a) => `
          <tr>
            <td><div class="cell-title">${esc(a.name)}</div><div class="cell-sub mono">${esc(a.id)} · ${esc(a.kind)}</div></td>
            <td><span class="tag">${esc(a.role)}</span></td>
            <td class="cell-desc">${esc(a.responsibility)}</td>
            <td class="mono muted">${esc(a.inputs.join(', '))}</td>
            <td class="mono muted">${esc(a.outputs.join(', '))}</td>
          </tr>`).join('')}</tbody>
      </table></div>
    </section>`
  document.getElementById('sys-refresh')?.addEventListener('click', () => loadSystem())
}

/* ------------------------------------------------------------------ boot */
async function boot() {
  const parsed = parseHash()
  state.page = parsed.page
  state.taskId = parsed.taskId || null
  shell()
  await refreshStatus(true)
  updateRuntime()
  statusTimer = setInterval(() => refreshStatus(), 30000)
  window.addEventListener('hashchange', () => {
    const p = parseHash()
    if (p.page !== state.page || (p.taskId && p.taskId !== state.taskId)) {
      state.page = p.page
      if (p.taskId) state.taskId = p.taskId
      if (liveTimer) { clearInterval(liveTimer); liveTimer = null }
      $$('#nav-root [data-nav]').forEach((btn) => btn.classList.toggle('active', btn.dataset.nav === p.page))
      const crumb = document.getElementById('crumb-page')
      if (crumb) crumb.textContent = NAV.find((n) => n.id === p.page)?.label || ''
      loadPage()
    }
  })
  await loadPage()
}

boot()