import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  BookOpenText,
  Box,
  Check,
  CheckCircle2,
  ChevronRight,
  Circle,
  Cpu,
  Database,
  ExternalLink,
  FileBarChart2,
  FileText,
  FlaskConical,
  GitBranch,
  Layers,
  LayoutDashboard,
  Loader2,
  Play,
  Plus,
  RefreshCw,
  Search,
  Server,
  Settings2,
  ShieldCheck,
  Terminal,
  Workflow,
  X,
  XCircle,
} from 'lucide-react'
import { api, fmtMs, fmtTime, pct, shortId } from './api.js'

const NAV = [
  { id: 'dashboard', label: 'Dashboard', icon: LayoutDashboard },
  { id: 'orchestrations', label: 'Orchestrations', icon: Workflow },
  { id: 'cases', label: 'Test Cases', icon: FlaskConical },
  { id: 'reports', label: 'Reports', icon: FileBarChart2 },
  { id: 'knowledge', label: 'Knowledge', icon: BookOpenText },
  { id: 'system', label: 'System', icon: Settings2 },
]

const STATUS_TONE = {
  completed: 'green',
  passed: 'green',
  approved: 'green',
  done: 'green',
  ok: 'green',
  running: 'blue',
  waiting_review: 'amber',
  waiting: 'amber',
  created: 'gray',
  pending: 'gray',
  skipped: 'gray',
  failed: 'red',
  error: 'red',
  rejected: 'red',
  revise: 'amber',
  approve: 'green',
  product_defect: 'red',
  test_case_issue: 'amber',
  env_issue: 'purple',
  critical: 'red',
  high: 'red',
  medium: 'amber',
  low: 'blue',
}

function tone(value) {
  return STATUS_TONE[value] || 'gray'
}

function Badge({ children, value, tone: forcedTone, dot = true }) {
  const t = forcedTone || tone(value ?? children)
  return (
    <span className={`badge badge-${t}`}>
      {dot && <span className="badge-dot" />}
      {children}
    </span>
  )
}

function Panel({ title, subtitle, actions, children, className = '', padded = true }) {
  return (
    <section className={`panel ${className}`}>
      {(title || actions) && (
        <header className="panel-head">
          <div>
            {title && <h2 className="panel-title">{title}</h2>}
            {subtitle && <p className="panel-sub">{subtitle}</p>}
          </div>
          {actions && <div className="panel-actions">{actions}</div>}
        </header>
      )}
      <div className={padded ? 'panel-body' : ''}>{children}</div>
    </section>
  )
}

function Empty({ title, hint, action }) {
  return (
    <div className="empty">
      <Circle size={18} />
      <div>
        <strong>{title}</strong>
        {hint && <p>{hint}</p>}
      </div>
      {action}
    </div>
  )
}

function Loading({ label = 'Loading telemetry…' }) {
  return (
    <div className="loading">
      <Loader2 size={16} className="spin" />
      <span>{label}</span>
    </div>
  )
}

function ErrorBar({ error, onRetry }) {
  if (!error) return null
  return (
    <div className="errorbar">
      <AlertTriangle size={15} />
      <span>{String(error)}</span>
      {onRetry && (
        <button className="btn btn-ghost btn-xs" onClick={onRetry}>
          Retry
        </button>
      )}
    </div>
  )
}

function JsonBlock({ value, maxHeight = 320 }) {
  return (
    <pre className="codeblock" style={{ maxHeight }}>
      {JSON.stringify(value, null, 2)}
    </pre>
  )
}

function Donut({ segments, centerTop, centerBottom, size = 156, thickness = 14 }) {
  const total = segments.reduce((sum, item) => sum + (Number(item.value) || 0), 0)
  const r = (size - thickness) / 2
  const c = 2 * Math.PI * r
  let offset = 0
  if (!total) {
    return (
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} className="donut">
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--border)" strokeWidth={thickness} />
        <text x="50%" y="47%" textAnchor="middle" className="donut-top">{centerTop}</text>
        <text x="50%" y="62%" textAnchor="middle" className="donut-bottom">{centerBottom}</text>
      </svg>
    )
  }
  return (
    <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} className="donut">
      <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--border-soft)" strokeWidth={thickness} />
      {segments.map((item) => {
        const value = Number(item.value) || 0
        const len = (value / total) * c
        const el = (
          <circle
            key={item.label}
            cx={size / 2}
            cy={size / 2}
            r={r}
            fill="none"
            stroke={item.color}
            strokeWidth={thickness}
            strokeDasharray={`${Math.max(0, len - 2)} ${c - Math.max(0, len - 2)}`}
            strokeDashoffset={-offset}
            transform={`rotate(-90 ${size / 2} ${size / 2})`}
            strokeLinecap="butt"
          />
        )
        offset += len
        return el
      })}
      <text x="50%" y="47%" textAnchor="middle" className="donut-top">{centerTop}</text>
      <text x="50%" y="62%" textAnchor="middle" className="donut-bottom">{centerBottom}</text>
    </svg>
  )
}

function Gauge({ value, size = 176, label = 'PASS RATE' }) {
  const pctValue = Math.max(0, Math.min(1, Number(value) || 0))
  const r = 62
  const c = 2 * Math.PI * r
  const color = pctValue >= 0.95 ? 'var(--green)' : pctValue >= 0.7 ? 'var(--amber)' : 'var(--red)'
  return (
    <div className="gauge">
      <svg width={size} height={size} viewBox="0 0 160 160">
        <circle cx="80" cy="80" r={r} fill="none" stroke="var(--border)" strokeWidth="12" />
        <circle
          cx="80"
          cy="80"
          r={r}
          fill="none"
          stroke={color}
          strokeWidth="12"
          strokeDasharray={`${c * pctValue} ${c}`}
          transform="rotate(-90 80 80)"
          strokeLinecap="butt"
        />
        <text x="80" y="78" textAnchor="middle" className="gauge-value">{Math.round(pctValue * 100)}%</text>
        <text x="80" y="97" textAnchor="middle" className="gauge-label">{label}</text>
      </svg>
    </div>
  )
}

function MiniBar({ value, color = 'var(--blue)' }) {
  return (
    <div className="minibar">
      <span style={{ width: `${Math.max(0, Math.min(100, (Number(value) || 0) * 100))}%`, background: color }} />
    </div>
  )
}

/* ------------------------------------------------------------------ Dashboard */

function Dashboard({ onOpenTask, navigate }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const load = useCallback(async () => {
    setLoading(true)
    try {
      setData(await api.overview())
      setError('')
    } catch (e) {
      setError(e.message)
    } finally {
      setLoading(false)
    }
  }, [])
  useEffect(() => {
    load()
  }, [load])

  if (!data && loading) return <Loading />
  if (!data) return <ErrorBar error={error || 'No overview data'} onRetry={load} />

  const { kpis, status_distribution, severity_distribution, trend, recent_runs, agent_stats, runtime } = data
  const trendMax = Math.max(1, ...trend.map((d) => d.passed + d.failed + d.error))
  const donutSegments = [
    { label: 'Passed', value: status_distribution.passed, color: 'var(--green)' },
    { label: 'Failed', value: status_distribution.failed, color: 'var(--red)' },
    { label: 'Error', value: status_distribution.error, color: 'var(--purple)' },
    { label: 'Pending', value: status_distribution.pending, color: 'var(--amber)' },
  ]

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <div className="eyebrow">CONTROL PLANE / OVERVIEW</div>
          <h1>Dashboard</h1>
          <p>Real-time telemetry from the multi-agent API testing pipeline.</p>
        </div>
        <div className="page-head-actions">
          <span className="chip"><Cpu size={13} /> {runtime.llm_provider} · {runtime.model}</span>
          <button className="btn btn-ghost" onClick={load}><RefreshCw size={14} /> Refresh</button>
        </div>
      </div>
      <ErrorBar error={error} onRetry={load} />

      <div className="kpi-grid">
        <div className="kpi-card">
          <div className="kpi-label">Total Test Cases</div>
          <div className="kpi-row">
            <div className="kpi-value">{kpis.total_cases}</div>
            <div className="kpi-icon blue"><FlaskConical size={18} /></div>
          </div>
          <div className="kpi-foot">
            <span>{kpis.requirement_covered}/{kpis.requirement_total} requirements covered</span>
            <MiniBar value={kpis.requirement_coverage} />
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Pass Rate</div>
          <div className="kpi-row">
            <div className="kpi-value">{pct(kpis.pass_rate)}</div>
            <div className="kpi-icon green"><CheckCircle2 size={18} /></div>
          </div>
          <div className="kpi-foot">
            <span>{kpis.passed} passed · {kpis.failed} failed · {kpis.error} error</span>
            <MiniBar value={kpis.pass_rate} color="var(--green)" />
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Requirement Coverage</div>
          <div className="kpi-row">
            <div className="kpi-value">{pct(kpis.requirement_coverage)}</div>
            <div className="kpi-icon cyan"><Layers size={18} /></div>
          </div>
          <div className="kpi-foot">
            <span>{kpis.completed_tasks} completed · {kpis.running_tasks} running · {kpis.waiting_review} in review</span>
            <MiniBar value={kpis.requirement_coverage} color="var(--cyan)" />
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Open Defects</div>
          <div className="kpi-row">
            <div className={`kpi-value ${kpis.defects ? 'danger' : ''}`}>{kpis.defects}</div>
            <div className={`kpi-icon ${kpis.defects ? 'red' : 'gray'}`}><ShieldCheck size={18} /></div>
          </div>
          <div className="kpi-foot">
            <span>crit {severity_distribution.critical} · high {severity_distribution.high} · med {severity_distribution.medium} · low {severity_distribution.low}</span>
          </div>
        </div>
      </div>

      <div className="grid-2-1">
        <Panel title="Test Execution Trend" subtitle="Last 7 days · passed / failed / error">
          <div className="bar-chart">
            <div className="bar-y">
              {[trendMax, Math.round(trendMax * 0.66), Math.round(trendMax * 0.33), 0].map((v, i) => (
                <span key={i}>{v}</span>
              ))}
            </div>
            <div className="bar-plot">
              <div className="bar-grid"><i /><i /><i /><i /></div>
              {trend.map((d, idx) => {
                const total = d.passed + d.failed + d.error
                return (
                  <div className="bar-col" key={idx} title={`${d.date}: ${d.passed} passed, ${d.failed} failed, ${d.error} error`}>
                    <div className="bar-stack">
                      {d.error > 0 && <span className="bar-seg purple" style={{ height: `${(d.error / trendMax) * 100}%` }} />}
                      {d.failed > 0 && <span className="bar-seg red" style={{ height: `${(d.failed / trendMax) * 100}%` }} />}
                      {d.passed > 0 && <span className="bar-seg green" style={{ height: `${(d.passed / trendMax) * 100}%` }} />}
                      {total === 0 && <span className="bar-zero" />}
                    </div>
                    <span className="bar-x">{d.date}</span>
                  </div>
                )
              })}
            </div>
          </div>
          <div className="legend">
            <span><i className="dot green" /> Passed</span>
            <span><i className="dot red" /> Failed</span>
            <span><i className="dot purple" /> Error</span>
          </div>
        </Panel>

        <Panel title="Execution Distribution" subtitle="All executed cases in this workspace">
          <div className="donut-wrap">
            <Donut segments={donutSegments} centerTop={pct(kpis.pass_rate)} centerBottom="PASS RATE" />
            <div className="donut-legend">
              {donutSegments.map((s) => (
                <div className="dl-row" key={s.label}>
                  <span><i className="dot" style={{ background: s.color }} /> {s.label}</span>
                  <strong>{s.value}</strong>
                </div>
              ))}
              <div className="dl-sep" />
              <div className="dl-row muted"><span>Avg run</span><strong>{fmtMs(kpis.avg_duration_ms)}</strong></div>
              <div className="dl-row muted"><span>Total tokens</span><strong>{kpis.total_tokens.toLocaleString()}</strong></div>
            </div>
          </div>
        </Panel>
      </div>

      <div className="grid-2-1">
        <Panel
          title="Recent Test Runs"
          subtitle="Latest orchestration tasks with live stats"
          padded={false}
          actions={<button className="btn btn-ghost btn-xs" onClick={() => navigate('orchestrations')}>Open console <ChevronRight size={13} /></button>}
        >
          {recent_runs.length === 0 ? (
            <Empty title="No test runs yet" hint="Create a run from Orchestrations to see real telemetry here." />
          ) : (
            <div className="table-scroll">
              <table className="dtable">
                <thead>
                  <tr>
                    <th>RUN</th>
                    <th>TARGET</th>
                    <th>STATUS</th>
                    <th>CASES</th>
                    <th>PASS RATE</th>
                    <th>DEFECTS</th>
                    <th>TOKENS</th>
                    <th>CREATED</th>
                  </tr>
                </thead>
                <tbody>
                  {recent_runs.map((run) => (
                    <tr key={run.id} className="clickable" onClick={() => onOpenTask(run.id, 'orchestrations')}>
                      <td>
                        <div className="cell-title">{run.title}</div>
                        <div className="cell-sub mono">{shortId(run.id)} · {run.model_name}</div>
                      </td>
                      <td><span className="tag">{run.target_name}</span></td>
                      <td><Badge value={run.status}>{run.status}</Badge></td>
                      <td className="mono">{run.stats.executed}/{run.stats.cases_total}</td>
                      <td className="mono">{run.stats.pass_rate === null ? '—' : pct(run.stats.pass_rate)}</td>
                      <td className="mono">{run.stats.defects}</td>
                      <td className="mono">{((run.token_in || 0) + (run.token_out || 0)).toLocaleString()}</td>
                      <td className="mono muted">{fmtTime(run.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Panel>

        <Panel title="Agent Activity" subtitle="Calls, failures and token spend by role" padded={false}>
          <div className="agent-list">
            {agent_stats.filter((a) => a.calls > 0 || a.invocations > 0).slice(0, 9).map((a) => (
              <div className="agent-row" key={a.node}>
                <div className="agent-main">
                  <span className="mono agent-name">{a.node}</span>
                  <span className="cell-sub">{a.invocations} invocations · {a.failures} failed calls</span>
                </div>
                <div className="agent-metrics mono">
                  <span>{(a.tokens_in + a.tokens_out).toLocaleString()} tok</span>
                  <span className="muted">{fmtMs(a.latency_ms)}</span>
                </div>
              </div>
            ))}
            {agent_stats.every((a) => a.calls === 0 && a.invocations === 0) && (
              <Empty title="No agent activity" hint="Run an orchestration to populate agent telemetry." />
            )}
          </div>
        </Panel>
      </div>
    </div>
  )
}

/* ------------------------------------------------------------ Orchestrations */

const NODE_ROWS = [
  ['load_context', 'api_discovery_agent', 'requirement_agent', 'knowledge_agent', 'test_design_agent'],
  ['post_validate', 'review_agent', 'supervisor_gate', 'human_review', 'execute_tests'],
  ['defect_analysis_agent', 'report_generator'],
]

function eventSummary(event) {
  const p = event.payload || {}
  if (event.event_type === 'llm_call') {
    return `${p.mode || 'llm'} · ${p.model || ''} · attempt ${p.attempt || 1} · ${p.ok ? 'ok' : 'FAILED'} · ${p.tokens_in || 0}/${p.tokens_out || 0} tok · ${fmtMs(p.latency_ms)}`
  }
  if (event.event_type === 'validation') {
    return `valid ${Array.isArray(p.valid) ? p.valid.length : p.valid ?? 0} · rejected ${p.rejected?.length ?? 0}${p.feedback ? ' · feedback issued' : ''}`
  }
  if (event.event_type === 'review_result') return `verdict=${p.verdict} score=${p.score} missing=${(p.missing_requirement_ids || []).join(',') || 'none'}`
  if (event.event_type === 'supervisor_decision') return `${p.action} — ${p.reason || ''}`
  if (event.event_type === 'tool_call') return `${p.tool} · ${p.target || ''} · operations=${p.operations ?? '—'}`
  if (event.event_type === 'retrieval_plan') return `plan queries=${(p.queries || []).length} source=${p.source || 'llm'}`
  if (event.event_type === 'retrieval_round') return `round ${p.round} · evidence=${p.evidence_count ?? p.count ?? '—'}`
  if (event.event_type === 'evidence_grade') return `sufficient=${p.sufficient} gaps=${(p.gaps || []).length}`
  if (event.event_type === 'error') return p.error || 'error'
  if (p.summary) return p.summary
  const text = JSON.stringify(p)
  return text === '{}' ? '' : text.slice(0, 140)
}

function NewRunModal({ targets, onClose, onCreated, presetSample }) {
  const defaultTarget = targets.find((t) => t.key === 'gin_vue_admin') || targets[0]
  const [title, setTitle] = useState('Gin-Vue-Admin 回归验证')
  const [targetKey, setTargetKey] = useState(defaultTarget?.key || 'gin_vue_admin')
  const [requirement, setRequirement] = useState(presetSample || defaultTarget?.sample_requirement || '')
  const [baseUrl, setBaseUrl] = useState(defaultTarget?.default_base_url || 'http://127.0.0.1:8888')
  const [autoApprove, setAutoApprove] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const target = targets.find((t) => t.key === targetKey)

  useEffect(() => {
    if (target) {
      setBaseUrl(target.default_base_url || '')
      setRequirement((prev) => prev || target.sample_requirement || '')
    }
  }, [targetKey])

  const submit = async () => {
    if (!requirement.trim()) {
      setError('Requirement text is required.')
      return
    }
    setBusy(true)
    setError('')
    try {
      const task = await api.createTask({
        title: title.trim() || 'Untitled test run',
        requirement_text: requirement,
        target_key: targetKey,
        target_base_url: baseUrl,
        auto_approve: autoApprove,
      })
      await api.runTask(task.id)
      onCreated(task.id)
    } catch (e) {
      setError(e.message)
      setBusy(false)
    }
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <header className="modal-head">
          <div>
            <div className="eyebrow">NEW ORCHESTRATION</div>
            <h2>Launch test pipeline</h2>
          </div>
          <button className="icon-btn" onClick={onClose}><X size={16} /></button>
        </header>
        <div className="modal-body">
          <ErrorBar error={error} />
          <label className="field">
            <span>Run title</span>
            <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Gin-Vue-Admin auth regression" />
          </label>
          <div className="field-row">
            <label className="field">
              <span>Target under test</span>
              <select value={targetKey} onChange={(e) => setTargetKey(e.target.value)}>
                {targets.map((t) => <option key={t.key} value={t.key}>{t.name} ({t.key})</option>)}
              </select>
            </label>
            <label className="field">
              <span>Base URL</span>
              <input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} />
            </label>
          </div>
          <label className="field">
            <span>Requirement / acceptance text</span>
            <div className="textarea-wrap">
              <textarea value={requirement} onChange={(e) => setRequirement(e.target.value)} rows={10} placeholder="Paste requirement markdown…" />
              {target?.sample_requirement && (
                <button className="btn btn-ghost btn-xs sample-btn" onClick={() => setRequirement(target.sample_requirement)}>
                  Load sample requirement
                </button>
              )}
            </div>
          </label>
          <label className="checkline">
            <input type="checkbox" checked={autoApprove} onChange={(e) => setAutoApprove(e.target.checked)} />
            <span>Auto-approve after review quality gate (otherwise pause at human review)</span>
          </label>
          <div className="modal-note">
            <Terminal size={14} />
            <span>Model calls go to the configured local Ollama runtime; offline stubs are reserved for automated tests.</span>
          </div>
        </div>
        <footer className="modal-foot">
          <button className="btn btn-ghost" onClick={onClose}>Cancel</button>
          <button className="btn btn-primary" disabled={busy} onClick={submit}>
            {busy ? <Loader2 size={14} className="spin" /> : <Play size={14} />} Start run
          </button>
        </footer>
      </div>
    </div>
  )
}

function Orchestrations({ selectedTaskId, setSelectedTaskId, refreshKey }) {
  const [tasks, setTasks] = useState([])
  const [graph, setGraph] = useState(null)
  const [events, setEvents] = useState([])
  const [selectedNode, setSelectedNode] = useState('supervisor_gate')
  const [targets, setTargets] = useState([])
  const [showNew, setShowNew] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [tick, setTick] = useState(0)
  const graphTaskRef = useRef(null)

  const loadTasks = useCallback(async () => {
    try {
      const data = await api.tasks(true)
      setTasks(data.items || [])
      return data.items || []
    } catch (e) {
      setError(e.message)
      return []
    }
  }, [])

  const loadGraph = useCallback(async (id, silent = false) => {
    if (!id) return
    if (!silent) setError('')
    try {
      const [g, ev] = await Promise.all([api.graph(id), api.events(id)])
      setGraph(g)
      setEvents(ev.events || [])
    } catch (e) {
      if (!silent) setError(e.message)
    }
  }, [])

  useEffect(() => {
    loadTasks().then((items) => {
      if (!selectedTaskId && items.length) setSelectedTaskId(items[0].id)
    })
    api.targets().then((d) => setTargets(d.targets || [])).catch(() => {})
  }, [loadTasks, selectedTaskId, setSelectedTaskId, refreshKey])

  useEffect(() => {
    if (selectedTaskId) {
      if (graphTaskRef.current !== selectedTaskId) {
        setGraph(null)
        setSelectedNode('supervisor_gate')
        graphTaskRef.current = selectedTaskId
      }
      loadGraph(selectedTaskId)
    }
  }, [selectedTaskId, loadGraph, refreshKey, tick])

  useEffect(() => {
    const status = graph?.task?.status
    if (!selectedTaskId) return undefined
    const interval = status === 'running' || status === 'waiting_review' || status === 'created' ? 1600 : 8000
    const timer = setInterval(() => {
      setTick((n) => n + 1)
      if (status !== 'running' && status !== 'waiting_review' && status !== 'created') {
        loadTasks()
      }
    }, interval)
    return () => clearInterval(timer)
  }, [selectedTaskId, graph?.task?.status, loadGraph, loadTasks])

  const task = graph?.task
  const nodes = graph?.nodes || []
  const nodeMap = useMemo(() => Object.fromEntries(nodes.map((n) => [n.id, n])), [nodes])
  const active = nodeMap[selectedNode] || nodes[0]
  const stats = graph?.stats || task?.stats || {}

  const approveAll = async () => {
    if (!selectedTaskId) return
    setBusy(true)
    try {
      await api.approve(selectedTaskId, null, true)
      setTick((n) => n + 1)
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  const rerun = async () => {
    if (!selectedTaskId) return
    setBusy(true)
    try {
      setError('')
    } finally {
      setBusy(false)
    }
  }

  const status = task?.status
  const live = status === 'running' || status === 'waiting_review'

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <div className="eyebrow">CONTROL PLANE / ORCHESTRATION</div>
          <h1>Orchestrations</h1>
          <p>LangGraph multi-agent workflow: discover → analyze → retrieve → design → review → execute → report.</p>
        </div>
        <div className="page-head-actions">
          <button className="btn btn-ghost" onClick={() => { loadTasks(); setTick((n) => n + 1) }}><RefreshCw size={14} /> Refresh</button>
          <button className="btn btn-primary" onClick={() => setShowNew(true)}><Plus size={14} /> New Run</button>
        </div>
      </div>
      <ErrorBar error={error} onRetry={() => selectedTaskId && loadGraph(selectedTaskId)} />

      <div className="orch-layout">
        <aside className="task-rail">
          <div className="rail-head">
            <span>RUNS</span>
            <span className="mono muted">{tasks.length}</span>
          </div>
          <div className="rail-list">
            {tasks.map((item) => (
              <button
                key={item.id}
                className={`rail-item ${selectedTaskId === item.id ? 'active' : ''}`}
                onClick={() => setSelectedTaskId(item.id)}
              >
                <div className="rail-top">
                  <span className="truncate">{item.title}</span>
                  <span className={`dot ${tone(item.status)}`} />
                </div>
                <div className="rail-meta mono">
                  <span>{item.target_key}</span>
                  <span>{item.stats?.pass_rate === null || item.stats?.pass_rate === undefined ? '—' : pct(item.stats.pass_rate)}</span>
                </div>
                <div className="rail-sub mono">{fmtTime(item.created_at)} · {item.status}</div>
              </button>
            ))}
            {tasks.length === 0 && <div className="rail-empty">No runs yet.</div>}
          </div>
        </aside>

        <div className="orch-main">
          {!task ? (
            <Panel>
              <Empty
                title="Select or launch an orchestration"
                hint="Each run executes the real multi-agent workflow against the chosen target."
                action={<button className="btn btn-primary" onClick={() => setShowNew(true)}><Plus size={14} /> New Run</button>}
              />
            </Panel>
          ) : (
            <>
              <div className="run-header">
                <div>
                  <div className="run-title-row">
                    <h2>{task.title}</h2>
                    <Badge value={task.status}>{task.status}</Badge>
                    {stats.requirement_coverage !== undefined && (
                      <span className="chip">coverage {pct(stats.requirement_coverage)}</span>
                    )}
                    {task.error && <Badge tone="red">error</Badge>}
                  </div>
                  <div className="run-meta mono">
                    <span>run {shortId(task.id)}</span>
                    <span>target {task.target_name || task.target_key}</span>
                    <span>model {task.model_name || '—'}</span>
                    <span>{stats.cases_approved ?? 0} cases approved</span>
                    <span>{stats.passed ?? 0} passed · {stats.failed ?? 0} failed</span>
                    <span>{((task.token_in || 0) + (task.token_out || 0)).toLocaleString()} tokens</span>
                  </div>
                </div>
                <div className="run-actions">
                  {status === 'waiting_review' && (
                    <button className="btn btn-primary" disabled={busy} onClick={approveAll}>
                      <Check size={14} /> Approve all cases
                    </button>
                  )}
                  {task.report_path && (
                    <a className="btn btn-ghost" href={`/api/tasks/${task.id}/report?format=html`} target="_blank" rel="noreferrer">
                      <FileText size={14} /> Open report
                    </a>
                  )}
                  <span className={`live-pill ${live ? 'on' : ''}`}><span className="pulse" /> {live ? 'live' : 'idle'}</span>
                </div>
              </div>

              {task.error && <div className="errorbar"><AlertTriangle size={15} /><span>{task.error}</span></div>}

              <div className="flow-panel">
                <div className="flow-toolbar">
                  <div className="flow-legend">
                    <span><i className="dot green" /> done</span>
                    <span><i className="dot blue" /> running</span>
                    <span><i className="dot amber" /> waiting</span>
                    <span><i className="dot gray" /> skipped / pending</span>
                    <span><i className="dot red" /> error</span>
                  </div>
                  <span className="mono muted">12 nodes · repair edges: post_validate → test_design, supervisor → test_design / execute</span>
                </div>
                <div className="flow-canvas">
                  {NODE_ROWS.map((row, rowIdx) => (
                    <div className="flow-row" key={rowIdx}>
                      {row.map((id, i) => {
                        const n = nodeMap[id]
                        if (!n) return null
                        const icon = n.kind === 'agent' ? <Cpu size={13} /> : n.kind === 'gate' ? <ShieldCheck size={13} /> : <Terminal size={13} />
                        return (
                          <React.Fragment key={id}>
                            <button
                              className={`node-card ${selectedNode === id ? 'selected' : ''} st-${n.status}`}
                              onClick={() => setSelectedNode(id)}
                            >
                              <div className="node-top">
                                <span className={`node-status-dot ${tone(n.status)}`} />
                                <span className="node-kind">{n.kind}</span>
                                <span className="node-ic">{icon}</span>
                              </div>
                              <div className="node-name">{n.name}</div>
                              <div className="node-role">{n.role}</div>
                              <div className="node-foot mono">
                                <span>{n.status}</span>
                                <span>{n.duration_ms ? fmtMs(n.duration_ms) : '—'}</span>
                              </div>
                              {(n.calls > 0 || n.tokens_in + n.tokens_out > 0) && (
                                <div className="node-stats mono">
                                  {n.calls} calls · {(n.tokens_in + n.tokens_out).toLocaleString()} tok
                                </div>
                              )}
                            </button>
                            {i < row.length - 1 && <ArrowRight size={14} className="flow-arrow" />}
                          </React.Fragment>
                        )
                      })}
                    </div>
                  ))}
                  <div className="flow-repair">
                    <GitBranch size={13} />
                    <span>repair loop → test_design_agent</span>
                    <span className="flow-sep" />
                    <span>auto policy → execute_tests</span>
                  </div>
                </div>
              </div>

              <div className="orch-bottom">
                <Panel title="Node Inspector" subtitle={active ? `${active.name} · ${active.role}` : 'Select a node'} padded={false}>
                  {active && (
                    <div className="inspector">
                      <div className="inspector-head">
                        <Badge value={active.status}>{active.status}</Badge>
                        <span className="mono muted">{active.id}</span>
                        {active.attempts > 1 && <span className="chip">attempts {active.attempts}</span>}
                      </div>
                      <p className="inspector-desc">{active.description}</p>
                      <div className="metric-grid">
                        <div><span>Duration</span><strong className="mono">{fmtMs(active.duration_ms)}</strong></div>
                        <div><span>LLM calls</span><strong className="mono">{active.calls}</strong></div>
                        <div><span>Tool calls</span><strong className="mono">{active.tool_calls}</strong></div>
                        <div><span>Tokens in/out</span><strong className="mono">{active.tokens_in}/{active.tokens_out}</strong></div>
                      </div>
                      {active.error && <div className="errorbar"><AlertTriangle size={14} /><span>{active.error}</span></div>}
                      {active.summary && <div className="kv"><span>Summary</span><code>{active.summary}</code></div>}
                      {active.decisions?.length > 0 && (
                        <div className="kv-block">
                          <span>Supervisor decisions</span>
                          {active.decisions.map((d) => (
                            <div className="decision" key={d.seq}>
                              <Badge value={d.payload.action}>{d.payload.action}</Badge>
                              <span>{d.payload.reason}</span>
                            </div>
                          ))}
                        </div>
                      )}
                      {active.discovery && (
                        <div className="kv-block">
                          <span>API discovery</span>
                          <JsonBlock value={active.discovery} maxHeight={190} />
                        </div>
                      )}
                      {active.retrieval && (
                        <div className="kv-block">
                          <span>Agentic RAG trace</span>
                          <JsonBlock value={active.retrieval} maxHeight={190} />
                        </div>
                      )}
                      {!active.decisions?.length && !active.discovery && !active.retrieval && (
                        <div className="kv"><span>Node</span><code>{active.kind} / {active.role}</code></div>
                      )}
                    </div>
                  )}
                </Panel>

                <Panel title="Event Stream" subtitle="Auditable trace of agent calls, guardrails and decisions" padded={false}>
                  <div className="event-list">
                    {[...events].reverse().filter((e) => !['node_start'].includes(e.event_type)).slice(0, 60).map((e) => (
                      <div className="event-row" key={`${e.seq}-${e.event_type}`}>
                        <span className="event-seq mono">{String(e.seq).padStart(3, '0')}</span>
                        <span className="event-node mono">{e.node}</span>
                        <span className={`event-type et-${e.event_type}`}>{e.event_type}</span>
                        <span className="event-text">{eventSummary(e)}</span>
                      </div>
                    ))}
                    {events.length === 0 && <Empty title="No events yet" hint="Events appear as the graph executes." />}
                  </div>
                </Panel>
              </div>
            </>
          )}
        </div>
      </div>

      {showNew && (
        <NewRunModal
          targets={targets}
          onClose={() => setShowNew(false)}
          onCreated={async (id) => {
            setShowNew(false)
            await loadTasks()
            setSelectedTaskId(id)
            graphTaskRef.current = null
          }}
        />
      )}
    </div>
  )
}

/* --------------------------------------------------------------- Test Cases */

function TestCases({ selectedTaskId, setSelectedTaskId }) {
  const [tasks, setTasks] = useState([])
  const [cases, setCases] = useState([])
  const [selectedKey, setSelectedKey] = useState(null)
  const [checked, setChecked] = useState({})
  const [query, setQuery] = useState('')
  const [statusFilter, setStatusFilter] = useState('all')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(false)

  useEffect(() => {
    api.tasks(true).then((d) => {
      const items = d.items || []
      setTasks(items)
      if (!selectedTaskId && items.length) setSelectedTaskId(items[0].id)
    }).catch((e) => setError(e.message))
  }, [selectedTaskId, setSelectedTaskId])

  const loadCases = useCallback(async (id) => {
    if (!id) return
    setLoading(true)
    try {
      const data = await api.cases(id)
      setCases(data.cases || [])
      setError('')
    } catch (e) {
      setError(e.message)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    if (selectedTaskId) {
      setSelectedKey(null)
      setChecked({})
      loadCases(selectedTaskId)
    }
  }, [selectedTaskId, loadCases])

  const task = tasks.find((t) => t.id === selectedTaskId)
  const filtered = cases.filter((c) => {
    const hay = `${c.case_key} ${c.title} ${c.request?.path || ''} ${(c.requirement_ids || []).join(' ')}`.toLowerCase()
    if (query && !hay.includes(query.toLowerCase())) return false
    if (statusFilter !== 'all' && c.status !== statusFilter) return false
    return true
  })
  const selected = cases.find((c) => c.case_key === selectedKey)
  const selectedIds = Object.keys(checked).filter((k) => checked[k])
  const checkedCount = selectedIds.length

  const toggle = (key) => setChecked((prev) => ({ ...prev, [key]: !prev[key] }))

  const approve = async () => {
    if (!selectedTaskId) return
    setBusy(true)
    try {
      await api.approve(selectedTaskId, checkedCount ? selectedIds : null, checkedCount === 0)
      setError('')
      await api.tasks(true).then((d) => setTasks(d.items || []))
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <div className="eyebrow">CONTROL PLANE / TEST ASSETS</div>
          <h1>Test Cases</h1>
          <p>Generated, reviewed and validated API test cases bound to concrete target contracts.</p>
        </div>
        <div className="page-head-actions">
          <select className="select" value={selectedTaskId || ''} onChange={(e) => setSelectedTaskId(e.target.value)}>
            {tasks.map((t) => <option key={t.id} value={t.id}>{t.title} · {t.target_key}</option>)}
          </select>
          <button className="btn btn-ghost" onClick={() => selectedTaskId && loadCases(selectedTaskId)}><RefreshCw size={14} /> Refresh</button>
        </div>
      </div>
      <ErrorBar error={error} />

      <div className="cases-layout">
        <div className="cases-main">
          <div className="toolbar">
            <div className="searchbox">
              <Search size={14} />
              <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Filter by case, path, requirement…" />
            </div>
            <div className="seg">
              {['all', 'approved', 'pending'].map((s) => (
                <button key={s} className={statusFilter === s ? 'active' : ''} onClick={() => setStatusFilter(s)}>{s}</button>
              ))}
            </div>
            <div className="toolbar-spacer" />
            {task?.status === 'waiting_review' && (
              <button className="btn btn-primary" disabled={busy} onClick={approve}>
                <Check size={14} /> {checkedCount ? `Approve ${checkedCount} selected` : 'Approve all'}
              </button>
            )}
            <span className="mono muted">{filtered.length} / {cases.length} cases</span>
          </div>
          <Panel padded={false} className="cases-panel">
            {loading ? <Loading label="Loading cases…" /> : filtered.length === 0 ? (
              <Empty title="No cases" hint="Select an executed run or generate cases from Orchestrations." />
            ) : (
              <div className="table-scroll tall">
                <table className="dtable selectable">
                  <thead>
                    <tr>
                      <th style={{ width: 34 }} />
                      <th>KEY</th>
                      <th>TITLE</th>
                      <th>REQUIREMENTS</th>
                      <th>REQUEST</th>
                      <th>CATEGORY</th>
                      <th>PRIORITY</th>
                      <th>REVIEW</th>
                      <th>STATUS</th>
                    </tr>
                  </thead>
                  <tbody>
                    {filtered.map((c) => (
                      <tr key={c.case_key} className={`clickable ${selectedKey === c.case_key ? 'selected' : ''}`} onClick={() => setSelectedKey(c.case_key)}>
                        <td onClick={(e) => e.stopPropagation()}>
                          <input type="checkbox" checked={!!checked[c.case_key]} onChange={() => toggle(c.case_key)} />
                        </td>
                        <td className="mono accent">{c.case_key}</td>
                        <td>{c.title}</td>
                        <td className="mono muted">{(c.requirement_ids || []).join(', ')}</td>
                        <td className="mono">
                          <span className="method">{c.request?.method}</span> {c.request?.path}
                        </td>
                        <td><span className="tag">{c.category}</span></td>
                        <td className="mono">{c.priority}</td>
                        <td className="mono">{c.review?.score ?? '—'}{c.review?.verdict ? <span className="muted"> · {c.review.verdict}</span> : null}</td>
                        <td><Badge value={c.status}>{c.status}</Badge></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>
        </div>

        <aside className={`case-drawer ${selected ? 'open' : ''}`}>
          {selected ? (
            <>
              <div className="drawer-head">
                <div>
                  <div className="eyebrow">{selected.case_key} · {(selected.requirement_ids || []).join(', ')}</div>
                  <h2>{selected.title}</h2>
                </div>
                <button className="icon-btn" onClick={() => setSelectedKey(null)}><X size={16} /></button>
              </div>
              <div className="drawer-body">
                <div className="drawer-badges">
                  <Badge value={selected.status}>{selected.status}</Badge>
                  <span className="tag">{selected.category}</span>
                  <span className="tag">{selected.priority}</span>
                  {selected.review?.score !== undefined && <span className="chip">review score {selected.review.score}</span>}
                </div>
                <h3>Request</h3>
                <JsonBlock value={{ method: selected.request?.method, path: selected.request?.path, headers: selected.request?.headers, json: selected.request?.json }} maxHeight={230} />
                <h3>Expected</h3>
                <JsonBlock value={selected.expected} maxHeight={200} />
                <h3>Rationale</h3>
                <p className="drawer-text">{selected.rationale || '—'}</p>
                <h3>Review</h3>
                {selected.review && Object.keys(selected.review).length ? (
                  <JsonBlock value={selected.review} maxHeight={180} />
                ) : <p className="drawer-text muted">No review record.</p>}
                <h3>Knowledge citations</h3>
                <p className="mono drawer-text">{(selected.knowledge_refs || []).join(', ') || '—'}</p>
              </div>
            </>
          ) : (
            <div className="drawer-empty">
              <FileText size={20} />
              <strong>Case inspector</strong>
              <p>Select a row to inspect request, expected assertions and reviewer findings.</p>
            </div>
          )}
        </aside>
      </div>
    </div>
  )
}

/* -------------------------------------------------------------------- Reports */

function Reports({ selectedTaskId, setSelectedTaskId }) {
  const [tasks, setTasks] = useState([])
  const [results, setResults] = useState(null)
  const [cases, setCases] = useState([])
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [reportMd, setReportMd] = useState('')

  useEffect(() => {
    api.tasks(true).then((d) => {
      const items = d.items || []
      setTasks(items)
      if (!selectedTaskId && items.length) setSelectedTaskId(items[0].id)
    }).catch((e) => setError(e.message))
  }, [selectedTaskId, setSelectedTaskId])

  const load = useCallback(async (id) => {
    if (!id) return
    setLoading(true)
    try {
      const [r, c] = await Promise.all([api.results(id), api.cases(id)])
      setResults(r)
      setCases(c.cases || [])
      let md = ''
      try {
        const rep = await api.report(id)
        md = rep.markdown || ''
      } catch {
        md = ''
      }
      setReportMd(md)
      setError('')
    } catch (e) {
      setError(e.message)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    if (selectedTaskId) load(selectedTaskId)
  }, [selectedTaskId, load])

  const task = tasks.find((t) => t.id === selectedTaskId)
  const stats = task?.stats || {}
  const executions = results?.executions || []
  const defects = results?.defects || []
  const caseMap = Object.fromEntries(cases.map((c) => [c.case_key, c]))
  const passRate = executions.length ? executions.filter((e) => e.status === 'passed').length / executions.length : (stats.pass_rate ?? 0)
  const failed = executions.filter((e) => e.status !== 'passed')

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <div className="eyebrow">CONTROL PLANE / QUALITY REPORT</div>
          <h1>API Testing Report</h1>
          <p>Deterministic execution report with requirement coverage, live observations and defect triage.</p>
        </div>
        <div className="page-head-actions">
          <select className="select" value={selectedTaskId || ''} onChange={(e) => setSelectedTaskId(e.target.value)}>
            {tasks.map((t) => <option key={t.id} value={t.id}>{t.title} · {t.status}</option>)}
          </select>
          {selectedTaskId && task?.report_path && (
            <>
              <a className="btn btn-ghost" href={`/api/tasks/${selectedTaskId}/report?format=md`} target="_blank" rel="noreferrer"><FileText size={14} /> Markdown</a>
              <a className="btn btn-primary" href={`/api/tasks/${selectedTaskId}/report?format=html`} target="_blank" rel="noreferrer"><ExternalLink size={14} /> Open HTML report</a>
            </>
          )}
        </div>
      </div>
      <ErrorBar error={error} />

      {loading ? <Loading label="Loading report…" /> : !task ? (
        <Panel><Empty title="No report selected" hint="Run a task first." /></Panel>
      ) : (
        <>
          <div className="report-top">
            <Panel title="Overall Result" subtitle={`${task.target_name || task.target_key} · ${task.model_name || '—'}`}>
              <div className="report-summary">
                <Gauge value={passRate} />
                <div className="report-facts">
                  <div className="fact-row"><span>Status</span><Badge value={task.status}>{task.status}</Badge></div>
                  <div className="fact-row"><span>Executed</span><strong className="mono">{executions.length}</strong></div>
                  <div className="fact-row"><span>Passed</span><strong className="mono green-text">{executions.filter((e) => e.status === 'passed').length}</strong></div>
                  <div className="fact-row"><span>Failed / Error</span><strong className="mono red-text">{failed.length}</strong></div>
                  <div className="fact-row"><span>Requirement coverage</span><strong className="mono">{pct(stats.requirement_coverage)}</strong></div>
                  <div className="fact-row"><span>Defects</span><strong className="mono">{defects.length}</strong></div>
                  <div className="fact-row"><span>Tokens</span><strong className="mono">{((task.token_in || 0) + (task.token_out || 0)).toLocaleString()}</strong></div>
                  <div className="fact-row"><span>Task ID</span><code>{task.id}</code></div>
                </div>
              </div>
            </Panel>
            <Panel title="Assessment" subtitle="Report narrative">
              <div className="assessment">
                {failed.length === 0 && defects.length === 0 ? (
                  <div className="verdict good"><CheckCircle2 size={16} /><span>All executed cases passed against the live target; no defects recorded.</span></div>
                ) : (
                  <div className="verdict warn"><AlertTriangle size={16} /><span>{failed.length} execution(s) need triage; see defect classification below.</span></div>
                )}
                <p>{failed.length === 0 ? 'Expected assertions matched live responses for every requirement covered by this run.' : 'Review failed observations and classify product defects versus test-case issues using the evidence below.'}</p>
                {reportMd && <details><summary>View deterministic Markdown report</summary><pre className="codeblock" style={{ maxHeight: 260 }}>{reportMd}</pre></details>}
              </div>
            </Panel>
          </div>

          <Panel title="Execution Results" subtitle="Live HTTP observations for each approved case" padded={false}>
            {executions.length === 0 ? <Empty title="No executions recorded" hint="This run has not reached the execution stage." /> : (
              <div className="table-scroll">
                <table className="dtable">
                  <thead>
                    <tr>
                      <th>CASE</th>
                      <th>TITLE</th>
                      <th>REQUEST</th>
                      <th>STATUS</th>
                      <th>HTTP</th>
                      <th>DURATION</th>
                      <th>ASSERTION / OBSERVATION</th>
                    </tr>
                  </thead>
                  <tbody>
                    {executions.map((ex) => {
                      const c = caseMap[ex.case_key]
                      return (
                        <tr key={ex.id}>
                          <td className="mono accent">{ex.case_key}</td>
                          <td>{c?.title || '—'}</td>
                          <td className="mono">{c ? `${c.request?.method} ${c.request?.path}` : '—'}</td>
                          <td><Badge value={ex.status}>{ex.status}</Badge></td>
                          <td className="mono">{ex.http_status ?? '—'}</td>
                          <td className="mono">{fmtMs(ex.duration_ms)}</td>
                          <td className="obs">{ex.assertion_message || ex.response_excerpt || '—'}</td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>

          <Panel title="Defect Triage" subtitle="Classification by Defect Analyst agent" padded={false}>
            {defects.length === 0 ? <Empty title="No defects recorded" hint="All requirements covered by this run passed live execution." /> : (
              <div className="defect-list">
                {defects.map((d) => (
                  <div className="defect-card" key={d.id}>
                    <div className="defect-head">
                      <div className="defect-title"><span className="mono accent">{d.case_key}</span> {d.title}</div>
                      <div className="defect-badges">
                        <Badge value={d.severity}>{d.severity}</Badge>
                        <Badge value={d.category}>{d.category}</Badge>
                        {d.confidence ? <span className="chip">confidence {Math.round(d.confidence * 100)}%</span> : null}
                      </div>
                    </div>
                    <div className="defect-grid">
                      <div><span>Root cause</span><p>{d.root_cause || '—'}</p></div>
                      <div><span>Suggestion</span><p>{d.suggestion || '—'}</p></div>
                    </div>
                    {d.evidence && Object.keys(d.evidence).length > 0 && <JsonBlock value={d.evidence} maxHeight={150} />}
                  </div>
                ))}
              </div>
            )}
          </Panel>
        </>
      )}
    </div>
  )
}

/* ------------------------------------------------------------------ Knowledge */

function Knowledge() {
  const [data, setData] = useState(null)
  const [query, setQuery] = useState('')
  const [target, setTarget] = useState('')
  const [hits, setHits] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const load = useCallback(async () => {
    try {
      setData(await api.knowledge())
      setError('')
    } catch (e) {
      setError(e.message)
    }
  }, [])
  useEffect(() => { load() }, [load])

  const search = async () => {
    if (!query.trim()) return
    setBusy(true)
    try {
      const res = await api.searchKnowledge(query.trim(), target || null)
      setHits(res.hits || [])
      setError('')
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  const stats = data?.stats
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <div className="eyebrow">CONTROL PLANE / AGENTIC RAG</div>
          <h1>Knowledge</h1>
          <p>Contract documents indexed for requirement-aware retrieval and evidence grading.</p>
        </div>
        <div className="page-head-actions">
          <button className="btn btn-ghost" onClick={load}><RefreshCw size={14} /> Refresh</button>
        </div>
      </div>
      <ErrorBar error={error} />
      {!data ? <Loading /> : (
        <>
          <div className="kpi-grid four">
            <div className="kpi-card"><div className="kpi-label">Documents</div><div className="kpi-row"><div className="kpi-value">{stats.documents}</div><div className="kpi-icon cyan"><BookOpenText size={18} /></div></div><div className="kpi-foot"><span>Markdown contract sources</span></div></div>
            <div className="kpi-card"><div className="kpi-label">Chunks</div><div className="kpi-row"><div className="kpi-value">{stats.chunks}</div><div className="kpi-icon blue"><Layers size={18} /></div></div><div className="kpi-foot"><span>{stats.embedded_chunks} embedded · dim {stats.embedding_dim}</span></div></div>
            <div className="kpi-card"><div className="kpi-label">Embedding</div><div className="kpi-row"><div className="kpi-value small">{stats.embedding_provider}</div><div className="kpi-icon purple"><Database size={18} /></div></div><div className="kpi-foot"><span>{stats.vector_backend} vector backend</span></div></div>
            <div className="kpi-card"><div className="kpi-label">Retriever</div><div className="kpi-row"><div className="kpi-value small">hybrid</div><div className="kpi-icon green"><Search size={18} /></div></div><div className="kpi-foot"><span>top_k {stats.top_k} · min {stats.min_score} · rounds {stats.max_rounds}</span></div></div>
          </div>

          <Panel title="Retrieval Probe" subtitle="Run the exact hybrid retriever used by the Knowledge Agent">
            <div className="searchbar-row">
              <div className="searchbox wide"><Search size={14} /><input value={query} onChange={(e) => setQuery(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && search()} placeholder="e.g. 未登录 token 401 x-token / health captcha" /></div>
              <select className="select" value={target} onChange={(e) => setTarget(e.target.value)}>
                <option value="">All scopes</option>
                <option value="gin_vue_admin">gin_vue_admin</option>
                <option value="mock_shop">mock_shop</option>
              </select>
              <button className="btn btn-primary" onClick={search} disabled={busy}>{busy ? <Loader2 size={14} className="spin" /> : <Search size={14} />} Search</button>
            </div>
            {hits && (
              <div className="hits">
                {hits.length === 0 && <Empty title="No matches" hint="Try broader keywords." />}
                {hits.map((h) => (
                  <div className="hit" key={h.chunk_key}>
                    <div className="hit-head">
                      <span className="mono accent">{h.chunk_key}</span>
                      <span className="chip">{h.method || 'hybrid'} · score {Number(h.score || 0).toFixed(3)}</span>
                    </div>
                    <div className="hit-title">{h.heading}</div>
                    <p>{h.content}</p>
                    <MiniBar value={h.score} color="var(--cyan)" />
                  </div>
                ))}
              </div>
            )}
          </Panel>

          <Panel title="Indexed Documents" subtitle={`${stats.documents} documents · ${stats.chunks} chunks`} padded={false}>
            <div className="table-scroll">
              <table className="dtable">
                <thead><tr><th>DOCUMENT</th><th>SOURCE</th><th>CHUNKS</th><th>SHA</th><th>SCOPE</th></tr></thead>
                <tbody>
                  {data.documents.map((doc) => (
                    <tr key={doc.id}>
                      <td><div className="cell-title">{doc.name}</div></td>
                      <td className="mono muted">{doc.source_path}</td>
                      <td className="mono">{doc.chunks}</td>
                      <td className="mono muted">{doc.sha256}</td>
                      <td>{doc.name.includes('gin_vue') ? <span className="tag">gin_vue_admin</span> : doc.name.includes('order') || doc.name.includes('shop') ? <span className="tag">mock_shop</span> : <span className="tag">shared</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Panel>

          <Panel title="Chunk Browser" subtitle="First 120 chunks (truncated preview)" padded={false}>
            <div className="chunk-grid">
              {data.chunks.slice(0, 24).map((c) => (
                <div className="chunk-card" key={c.chunk_key}>
                  <div className="mono accent">{c.chunk_key}</div>
                  <div className="chunk-title">{c.heading}</div>
                  <p>{c.content}</p>
                </div>
              ))}
            </div>
          </Panel>
        </>
      )}
    </div>
  )
}

/* --------------------------------------------------------------------- System */

function System() {
  const [status, setStatus] = useState(null)
  const [agents, setAgents] = useState([])
  const [error, setError] = useState('')
  const load = useCallback(async () => {
    try {
      const [s, a] = await Promise.all([api.status(), api.agents()])
      setStatus(s)
      setAgents(a.agents || [])
      setError('')
    } catch (e) {
      setError(e.message)
    }
  }, [])
  useEffect(() => { load() }, [load])

  if (!status) return <div className="page"><ErrorBar error={error} onRetry={load} />{!error && <Loading />}</div>
  const ollama = status.llm.ollama
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <div className="eyebrow">CONTROL PLANE / RUNTIME</div>
          <h1>System</h1>
          <p>Local model runtime, target health, middleware probes and deterministic guardrails.</p>
        </div>
        <div className="page-head-actions"><button className="btn btn-ghost" onClick={load}><RefreshCw size={14} /> Refresh</button></div>
      </div>
      <ErrorBar error={error} />
      <div className="grid-2">
        <Panel title="LLM Runtime" subtitle={`${status.llm.provider} · ${status.llm.model}`}>
          <div className="status-grid">
            <div className="status-cell"><span>Mode</span><strong><Badge value={status.llm.mode} tone={status.llm.provider === 'ollama' ? 'green' : 'amber'}>{status.llm.mode}</Badge></strong></div>
            <div className="status-cell"><span>Configured</span><strong>{status.llm.configured ? 'yes' : 'no'}</strong></div>
            <div className="status-cell"><span>Ollama endpoint</span><strong className="mono">{ollama.url}</strong></div>
            <div className="status-cell"><span>Ollama reachable</span><strong>{ollama.reachable ? <Badge tone="green">reachable</Badge> : <Badge tone="red">offline</Badge>}</strong></div>
            <div className="status-cell"><span>Model available</span><strong>{ollama.model_available ? <Badge tone="green">available</Badge> : <Badge tone="amber">missing</Badge>}</strong></div>
            <div className="status-cell"><span>Installed models</span><strong className="mono wrap">{(ollama.models || []).join(', ') || '—'}</strong></div>
          </div>
          {ollama.error && <div className="errorbar"><AlertTriangle size={14} /><span>{ollama.error}</span></div>}
        </Panel>
        <Panel title="Embedding & Vector" subtitle="Retrieval substrate">
          <div className="status-grid">
            <div className="status-cell"><span>Embedding provider</span><strong>{status.embedding.provider} · {status.embedding.dim}d</strong></div>
            <div className="status-cell"><span>Vector backend</span><strong>{status.vector.backend}</strong></div>
            <div className="status-cell"><span>Qdrant URL</span><strong className="mono">{status.vector.qdrant_url}</strong></div>
            <div className="status-cell"><span>Collection</span><strong className="mono">{status.vector.collection}</strong></div>
            <div className="status-cell"><span>Knowledge docs</span><strong className="mono">{status.knowledge.documents}</strong></div>
            <div className="status-cell"><span>Chunks / embedded</span><strong className="mono">{status.knowledge.chunks} / {status.knowledge.embedded_chunks}</strong></div>
          </div>
        </Panel>
      </div>

      <div className="grid-2">
        <Panel title="Targets Under Test" subtitle="Adapter health probes">
          <div className="probe-list">
            {status.targets.map((t) => (
              <div className="probe-row" key={t.key}>
                <div><strong>{t.name}</strong><span className="mono muted">{t.base_url}</span></div>
                {t.reachable ? <Badge tone="green">healthy</Badge> : <Badge tone="red">unreachable</Badge>}
              </div>
            ))}
            {status.targets.map((t) => <div className="probe-detail mono" key={`${t.key}-d`}>{t.key}/health → {String(t.detail).slice(0, 90)}</div>)}
          </div>
        </Panel>
        <Panel title="Middleware (Docker)" subtitle="Optional compose services">
          <div className="probe-list">
            {status.middleware.map((m) => (
              <div className="probe-row" key={m.name}>
                <div><strong>{m.name}</strong><span className="mono muted">{m.url}</span></div>
                {m.reachable ? <Badge tone="green">up</Badge> : <Badge tone="gray">optional / down</Badge>}
              </div>
            ))}
          </div>
        </Panel>
      </div>

      <div className="grid-2">
        <Panel title="Guardrails" subtitle="Deterministic safety & validation limits">
          <div className="kv-list">
            {Object.entries(status.guardrails).map(([k, v]) => (
              <div className="kv" key={k}><span>{k}</span><code>{Array.isArray(v) ? v.join(', ') : String(v)}</code></div>
            ))}
          </div>
        </Panel>
        <Panel title="Adapters" subtitle="Editable target contracts in backend/targets">
          <div className="probe-list">
            {status.targets_catalog.map((a) => (
              <div className="probe-row" key={a.key}>
                <div><strong>{a.name}</strong><span className="muted">{a.description}</span></div>
                <span className="tag">{a.key}</span>
              </div>
            ))}
          </div>
        </Panel>
      </div>

      <Panel title="Agent & Tool Catalog" subtitle="Roles implemented in the LangGraph workflow" padded={false}>
        <div className="table-scroll">
          <table className="dtable">
            <thead><tr><th>AGENT / TOOL</th><th>ROLE</th><th>RESPONSIBILITY</th><th>INPUTS</th><th>OUTPUTS</th></tr></thead>
            <tbody>
              {agents.map((a) => (
                <tr key={a.id}>
                  <td><div className="cell-title">{a.name}</div><div className="cell-sub mono">{a.id} · {a.kind}</div></td>
                  <td><span className="tag">{a.role}</span></td>
                  <td className="cell-desc">{a.responsibility}</td>
                  <td className="mono muted">{a.inputs.join(', ')}</td>
                  <td className="mono muted">{a.outputs.join(', ')}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
    </div>
  )
}

/* ----------------------------------------------------------------------- App */

function parseHash() {
  const raw = (window.location.hash || '').replace(/^#\/?/, '')
  const [page, query] = raw.split('?')
  const params = new URLSearchParams(query || '')
  return { page: NAV.some((n) => n.id === page) ? page : 'dashboard', taskId: params.get('task') }
}

export default function App() {
  const initial = parseHash()
  const [page, setPage] = useState(initial.page)
  const [selectedTaskId, setSelectedTaskId] = useState(initial.taskId || null)
  const [status, setStatus] = useState(null)
  const [booting, setBooting] = useState(true)
  const [refreshKey, setRefreshKey] = useState(0)

  useEffect(() => {
    api.status().then(setStatus).catch(() => {}).finally(() => setBooting(false))
    const timer = setInterval(() => api.status().then(setStatus).catch(() => {}), 30000)
    return () => clearInterval(timer)
  }, [refreshKey])

  useEffect(() => {
    const onHash = () => {
      const parsed = parseHash()
      setPage(parsed.page)
      if (parsed.taskId) setSelectedTaskId(parsed.taskId)
    }
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  const navigate = useCallback((nextPage, taskId, newTab = false) => {
    const hash = `#/${nextPage}${taskId ? `?task=${taskId}` : ''}`
    if (newTab) {
      window.open(window.location.pathname + hash, '_blank')
      return
    }
    if (taskId) setSelectedTaskId(taskId)
    setPage(nextPage)
    if (window.location.hash !== hash) window.location.hash = hash
  }, [])

  const llm = status?.llm
  const ollamaOk = llm?.ollama?.reachable && llm?.ollama?.model_available
  const gva = status?.targets?.find((t) => t.key === 'gin_vue_admin')
  const modelLabel = llm ? `${llm.provider} · ${llm.model}` : 'connecting…'

  let content = null
  if (page === 'dashboard') content = <Dashboard navigate={navigate} onOpenTask={(id, p) => navigate(p, id)} />
  if (page === 'orchestrations') content = <Orchestrations selectedTaskId={selectedTaskId} setSelectedTaskId={setSelectedTaskId} refreshKey={refreshKey} />
  if (page === 'cases') content = <TestCases selectedTaskId={selectedTaskId} setSelectedTaskId={setSelectedTaskId} />
  if (page === 'reports') content = <Reports selectedTaskId={selectedTaskId} setSelectedTaskId={setSelectedTaskId} />
  if (page === 'knowledge') content = <Knowledge />
  if (page === 'system') content = <System />

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark"><Workflow size={18} /></div>
          <div>
            <div className="brand-name">TESTPILOT</div>
            <div className="brand-sub">API QUALITY CONTROL</div>
          </div>
        </div>
        <div className="nav-section">WORKSPACE</div>
        <nav className="nav">
          {NAV.map((item) => {
            const Icon = item.icon
            return (
              <button key={item.id} className={`nav-item ${page === item.id ? 'active' : ''}`} onClick={() => navigate(item.id)}>
                <Icon size={16} />
                <span>{item.label}</span>
                {item.id === 'orchestrations' && <span className="nav-count">·</span>}
              </button>
            )
          })}
        </nav>
        <div className="sidebar-spacer" />
        <div className="runtime-card">
          <div className="runtime-row">
            <span className={`dot ${ollamaOk ? 'green' : status ? 'red' : 'gray'}`} />
            <span className="runtime-title">LOCAL MODEL</span>
          </div>
          <div className="runtime-model mono" title={modelLabel}>{modelLabel}</div>
          <div className="runtime-meta mono">{booting ? 'probing runtime…' : ollamaOk ? 'ollama · online' : 'runtime offline'}</div>
          <div className="runtime-sep" />
          <div className="runtime-row">
            <span className={`dot ${gva?.reachable ? 'green' : 'gray'}`} />
            <span className="runtime-meta mono">target gin-vue-admin {gva?.reachable ? 'up' : 'down'}</span>
          </div>
        </div>
        <div className="sidebar-foot mono">v0.2.0 · LOCAL-FIRST</div>
      </aside>
      <div className="main">
        <header className="topbar">
          <div className="crumbs">
            <span className="mono muted">TestPilot</span>
            <ChevronRight size={13} className="muted" />
            <span>{NAV.find((n) => n.id === page)?.label}</span>
          </div>
          <div className="topbar-right">
            <span className="top-chip"><span className={`dot ${ollamaOk ? 'green' : 'amber'}`} /> {ollamaOk ? 'Model ready' : 'Model check'}</span>
            <span className="top-chip mono">{new Date().toLocaleDateString('zh-CN')}</span>
            <div className="avatar">TP</div>
          </div>
        </header>
        <main className="content">{content}</main>
      </div>
    </div>
  )
}