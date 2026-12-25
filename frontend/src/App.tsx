import { Component, type ErrorInfo, type ReactNode } from 'react';
import { createHashRouter, RouterProvider } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { PageHeader, Button, ErrorState, ToastProvider } from './components/ui';
import { AppShell } from './components/layout/AppShell';
import { AuthGate } from './components/AuthGate';
import { ApiError } from './api/client';
import { DashboardPage } from './pages/DashboardPage';
import { ProjectsTargetsPage } from './pages/ProjectsTargetsPage';
import { RequirementsCasesPage } from './pages/RequirementsCasesPage';
import { TestRunsPage } from './pages/TestRunsPage';
import { RunDetailPage } from './pages/RunDetailPage';
import { WorkflowPage } from './pages/WorkflowPage';
import { DefectsReportsPage } from './pages/DefectsReportsPage';
import { EvaluationsPage } from './pages/EvaluationsPage';
import { AgentRuntimePage } from './pages/AgentRuntimePage';
import { McpIntegrationPage } from './pages/McpIntegrationPage';
import { ObservabilityPage } from './pages/ObservabilityPage';
import { KnowledgePage } from './pages/KnowledgePage';
import { SystemPage } from './pages/SystemPage';
import { NotFoundPage } from './pages/NotFoundPage';
import { RouteErrorPage } from './pages/NotFoundPage';

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 5_000,
      refetchOnWindowFocus: false,
      retry: (failureCount, error) => {
        if (error instanceof ApiError && error.status >= 400 && error.status < 500) return false;
        return failureCount < 1;
      },
    },
    mutations: {
      retry: false,
    },
  },
});

// Hash-based routing keeps deep links refresh-safe under FastAPI's /ui/ static mount
// without requiring an SPA fallback route on the backend.
const router = createHashRouter([
  {
    path: '/',
    element: <AppShell />,
    errorElement: <RouteErrorPage />,
    children: [
      { index: true, element: <DashboardPage /> },
      { path: 'projects', element: <ProjectsTargetsPage /> },
      { path: 'cases', element: <RequirementsCasesPage /> },
      { path: 'runs', element: <TestRunsPage /> },
      { path: 'runs/:runId', element: <RunDetailPage /> },
      { path: 'defects', element: <DefectsReportsPage /> },
      { path: 'evaluations', element: <EvaluationsPage /> },
      { path: 'workflow', element: <WorkflowPage /> },
      { path: 'runtimes', element: <AgentRuntimePage /> },
      { path: 'mcp', element: <McpIntegrationPage /> },
      { path: 'observability', element: <ObservabilityPage /> },
      { path: 'knowledge', element: <KnowledgePage /> },
      { path: 'system', element: <SystemPage /> },
      { path: '*', element: <NotFoundPage /> },
    ],
  },
]);

class AppErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    // Surface render errors in the browser console for operator diagnosis.
    console.error('TestPilot console render error', error, info.componentStack);
  }

  render() {
    if (this.state.error) {
      return (
        <div className="page" style={{ padding: 24 }}>
          <PageHeader title="界面渲染异常" description="前端渲染出现未捕获异常，后端服务与任务不受影响。" />
          <ErrorState title="页面渲染失败" error={this.state.error} onRetry={() => window.location.reload()} />
          <div>
            <Button icon={<RouteReloadIcon />} onClick={() => window.location.assign('/ui/')}>
              返回总览
            </Button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}

function RouteReloadIcon() {
  return <span aria-hidden>↺</span>;
}

export default function App() {
  return (
    <AppErrorBoundary>
      <QueryClientProvider client={queryClient}>
        <ToastProvider>
          <AuthGate onSessionReset={() => queryClient.clear()}>
            <RouterProvider router={router} />
          </AuthGate>
        </ToastProvider>
      </QueryClientProvider>
    </AppErrorBoundary>
  );
}