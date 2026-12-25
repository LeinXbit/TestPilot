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
  Monitor,
  Moon,
  Plug,
  PlayCircle,
  RefreshCw,
  Server,
  ShieldCheck,
  Sun,
  Workflow,
  X,
} from 'lucide-react';
import { api } from '../../api/endpoints';
import { queryKeys } from '../../api/queryKeys';
import { NAV_GROUPS } from '../../lib/constants';
import { useTheme, type ThemeMode } from '../../lib/theme';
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
  '': '总览',
  projects: '项目与测试目标',
  cases: '需求与测试用例',
  runs: '测试运行',
  defects: '缺陷与报告',
  evaluations: '评估结果',
  workflow: 'Agent 工作流',
  runtimes: '模型与运行时',
  mcp: 'MCP 集成',
  observability: '可观测性',
  knowledge: '知识库',
  system: '系统设置',
};

const THEME_OPTIONS: Array<{ value: ThemeMode; label: string; icon: typeof Sun }> = [
  { value: 'system', label: '跟随系统', icon: Monitor },
  { value: 'light', label: '浅色主题', icon: Sun },
  { value: 'dark', label: '深色主题', icon: Moon },
];

export function AppShell() {
  const location = useLocation();
  const queryClient = useQueryClient();
  const { mode, setMode } = useTheme();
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
    if (parts.length === 0) return ['总览'];
    const root = CRUMB_LABELS[parts[0]] ?? parts[0];
    if (parts.length === 1) return [root];
    return [root, parts[1] === 'detail' ? '详情' : parts[1].length > 18 ? `${parts[1].slice(0, 12)}…` : parts[1]];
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
            <span>API Testing Platform</span>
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
              <span>控制台</span>
              <span className="mono">v0.9.0</span>
            </div>
            <div className="sidebar-runtime-row">
              <span>后端服务</span>
              <span className="mono">{version ? `v${version}` : online ? '在线' : '离线'}</span>
            </div>
            <div className="sidebar-runtime-row">
              <span>已接入目标</span>
              <span className="mono">{status.data?.targets?.length ?? 0}</span>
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
                API {online ? '在线' : health.isError ? '离线' : '…'}
              </StatusPill>
              {llm && (
                <span
                  className={cn('env-pill', !llm.configured && 'env-pill-warn')}
                  title={`${llm.provider} · ${llm.model}${llm.configured ? '' : '（尚未完成配置）'}`}
                >
                  <span className="env-pill-k">模型</span>
                  <span className="mono">{llm.provider}</span>
                  <span className="env-pill-model">{llm.model}</span>
                </span>
              )}
              {status.data && (
                <span className="env-pill" title="已接入并授权的测试目标可达数量">
                  <span className="env-pill-k">目标</span>
                  <span className="mono">{status.data.targets?.filter((t) => t.reachable).length ?? 0}/{status.data.targets?.length ?? 0}</span>
                </span>
              )}
            </div>
            <div className="theme-switch" role="group" aria-label="界面主题">
              {THEME_OPTIONS.map((option) => {
                const Icon = option.icon;
                return (
                  <button
                    key={option.value}
                    type="button"
                    className={cn('theme-btn', mode === option.value && 'active')}
                    aria-label={option.label}
                    aria-pressed={mode === option.value}
                    title={option.label}
                    onClick={() => setMode(option.value)}
                  >
                    <Icon size={14} />
                  </button>
                );
              })}
            </div>
            <IconButton label="刷新全部数据" onClick={refreshAll} disabled={refreshing}>
              <RefreshCw size={15} className={refreshing ? 'spin' : undefined} />
            </IconButton>
            <div className="topbar-avatar" title="本地操作员">
              操作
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