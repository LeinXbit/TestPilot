import { Link, isRouteErrorResponse, useRouteError } from 'react-router-dom';
import { Compass } from 'lucide-react';
import { Button, EmptyState, PageHeader, Panel } from '../components/ui';

export function NotFoundPage() {
  return (
    <div className="page">
      <PageHeader title="Not found" description="该路径不存在或尚未实现" />
      <Panel>
        <EmptyState
          icon={<Compass size={20} />}
          title="404 · Page not found"
          description="请从左侧导航进入 Dashboard、Projects & Targets、Requirements & Test Cases 或 Test Runs。"
          action={
            <Link className="btn btn-primary" to="/">
              Back to Dashboard
            </Link>
          }
        />
      </Panel>
    </div>
  );
}

export function RouteErrorPage() {
  const error = useRouteError();
  const message = isRouteErrorResponse(error)
    ? `${error.status} ${error.statusText}`
    : error instanceof Error
      ? error.message
      : String(error);

  return (
    <div className="page" style={{ padding: 24 }}>
      <PageHeader title="Navigation error" description="路由加载失败。你可以刷新页面或返回 Dashboard。" />
      <Panel>
        <EmptyState
          icon={<Compass size={20} />}
          title="无法加载该页面"
          description={message}
          action={
            <Button variant="primary" onClick={() => window.location.assign('/ui/')}>
              Return to Dashboard
            </Button>
          }
        />
      </Panel>
    </div>
  );
}