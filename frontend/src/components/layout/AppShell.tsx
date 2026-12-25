import { useEffect, useMemo, useState } from 'react';
import { NavLink, Outlet, useLocation } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Activity,
  BookOpen,
  Bug,
  Cpu,
  Crosshair,
  FileCheck2,
  FlaskConical,
  LayoutDashboard,
  Menu,
  Plug,
  PlayCircle,
  RefreshCw,
  Server,
  ShieldCheck,
  Workflow,
  X,
} from 'lucide-react';
import { api } from '../../api/endpoints';
import { queryKeys } from '../../api/queryKeys';
import { NAV_GROUPS } from '../../lib/constants';
import { cn, IconButton, StatusPill } from '../ui';

const ICONS: Record<string, typeof LayoutDashboard> = {
  dashboard: LayoutDashboard,
  target: Crosshair,
  cases: FileCheck2,
  runs: PlayCircle,
  defects: Bug,
  evaluations: FlaskConical,
  workflow: Workflow,
  runtime: Cpu,
  mcp: Plug,
  observability: Activity,
  knowledge: BookOpen,
  system: Server,
};

const CRUMB_LABELS: Record<string, string> = {
  '': 'Dashboard',
  projects: 'Projects & Targets',
  cases: 'Requirements & Test Cases',
  runs: 'Test Runs',
  defects: 'Defects & Reports',
  evaluations: 'Evaluations',
  workflow: 'Agent Workflow',
  runtimes: 'Agent Runtime',
  mcp: 'MCP Integration',
  observability: 'Observability',
  knowledge: 'Knowledge Base',
  system: 'System',
};

export function AppShell() {
  const location = useLocation();
  const queryClient = useQueryClient();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [refreshing, setRefreshing] = useState(false);

  const health = useQuery({
    queryKey: queryKeys.health,
    queryFn: ({ signal }) => api.health(signal),
    refetchInterval: 20_000,
    retry: false,
  });

  const status = useQuery({
    queryKey: queryKeys.system.status,
    queryFn: ({ signal }) => api.system.status(signal),
    refetchInterval: 60_000,
    retry: false,
    staleTime: 20_000,
  });

  useEffect(() => {
    setMobileOpen(false);
  }, [location.pathname]);

  const crumbs = useMemo(() => {
    const parts = location.pathname.split('/').filter(Boolean);
    if (parts.length === 0) return ['Dashboard'];
    const root = CRUMB_LABELS[parts[0]] ?? parts[0];
    if (parts.length === 1) return [root];
    return [root, parts[1] === 'detail' ? 'Detail' : parts[1].length > 18 ? `${parts[1].slice(0, 12)}…` : parts[1]];
  }, [location.pathname]);

  const refreshAll = async () => {
    setRefreshing(true);
    try {
      await queryClient.invalidateQueries();
    } finally {
      window.setTimeout(() => setRefreshing(false), 500);
    }
  };

  const online = health.isSuccess;
  const version = String(health.data?.version ?? status.data?.app?.version ?? '');
  const llm = status.data?.llm;

  return (
    <div className="app-shell">
      {mobileOpen && <div className="sidebar-scrim" onClick={() => setMobileOpen(false)} aria-hidden />}
      <aside className={cn('sidebar', mobileOpen && 'sidebar-open')}>
        <div className="brand">
          <div className="brand-mark" aria-hidden>
            <ShieldCheck size={18} />
          </div>
          <div className="brand-copy">
            <strong>TestPilot</strong>
            <span>Testing Platform</span>
          </div>
          <IconButton label="关闭导航" className="sidebar-close" onClick={() => setMobileOpen(false)}>
            <X size={16} />
          </IconButton>
        </div>

        <nav className="nav" aria-label="主导航">
          {NAV_GROUPS.map((group) => (
            <div className="nav-group" key={group.label}>
              <div className="nav-group-label">{group.label}</div>
              {group.items.map((item) => {
                const Icon = ICONS[item.icon] ?? LayoutDashboard;
                return (
                  <NavLink
                    key={item.to}
                    to={item.to}
                    end={item.end}
                    className={({ isActive }) => cn('nav-item', isActive && 'active')}
                  >
                    <Icon size={15} />
                    <span>{item.label}</span>
                  </NavLink>
                );
              })}
            </div>
          ))}
        </nav>

        <div className="sidebar-footer">
          <div className="sidebar-runtime">
            <div className="sidebar-runtime-row">
              <span>Console</span>
              <span className="mono">v0.8.0</span>
            </div>
            <div className="sidebar-runtime-row">
              <span>Backend</span>
              <span className="mono">{version ? `v${version}` : online ? 'online' : 'offline'}</span>
            </div>
            <div className="sidebar-runtime-row">
              <span>Default target</span>
              <span className="mono">gin_vue_admin</span>
            </div>
          </div>
        </div>
      </aside>

      <div className="main-col">
        <header className="topbar">
          <div className="topbar-left">
            <IconButton label="打开导航" className="menu-toggle" onClick={() => setMobileOpen(true)}>
              <Menu size={17} />
            </IconButton>
            <div className="breadcrumbs" aria-label="面包屑">
              <span className="crumb-root">TestPilot</span>
              {crumbs.map((crumb, index) => (
                <span className="crumb" key={`${crumb}-${index}`}>
                  <span className="crumb-sep">/</span>
                  {crumb}
                </span>
              ))}
            </div>
          </div>

          <div className="topbar-right">
            <div className="env-pills">
              <StatusPill tone={online ? 'success' : health.isError ? 'danger' : 'neutral'} pulse={!online && !health.isError}>
                API {online ? 'online' : health.isError ? 'offline' : '…'}
              </StatusPill>
              {llm && (
                <span className="env-pill" title={`${llm.provider} · ${llm.model}`}>
                  <span className="env-pill-k">LLM</span>
                  <span className="mono">{llm.provider}</span>
                  <span className="env-pill-model">{llm.model}</span>
                </span>
              )}
              {status.data && (
                <span className="env-pill" title={`Default target: ${status.data.targets?.[0]?.base_url ?? ''}`}>
                  <span className="env-pill-k">Targets</span>
                  <span className="mono">{status.data.targets?.filter((t) => t.reachable).length ?? 0}/{status.data.targets?.length ?? 0}</span>
                </span>
              )}
            </div>
            <IconButton label="刷新全部数据" onClick={refreshAll} disabled={refreshing}>
              <RefreshCw size={15} className={refreshing ? 'spin' : undefined} />
            </IconButton>
            <div className="topbar-avatar" title="Local operator">
              OP
            </div>
          </div>
        </header>

        <main className="content">
          <Outlet />
        </main>
      </div>
    </div>
  );
}