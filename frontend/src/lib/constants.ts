/** UI vocabulary and status → tone mappings. */

export type Tone = 'neutral' | 'info' | 'success' | 'warning' | 'danger' | 'violet' | 'muted';

export const TASK_STATUS_TONE: Record<string, Tone> = {
  created: 'neutral',
  running: 'info',
  waiting_review: 'warning',
  completed: 'success',
  failed: 'danger',
};

export const TASK_STATUS_LABEL: Record<string, string> = {
  created: 'Created',
  running: 'Running',
  waiting_review: 'Waiting review',
  completed: 'Completed',
  failed: 'Failed',
};

export const NODE_STATUS_TONE: Record<string, Tone> = {
  pending: 'muted',
  running: 'info',
  done: 'success',
  waiting: 'warning',
  error: 'danger',
  skipped: 'muted',
};

export const NODE_STATUS_LABEL: Record<string, string> = {
  pending: 'Pending',
  running: 'Running',
  done: 'Done',
  waiting: 'Waiting',
  error: 'Error',
  skipped: 'Skipped',
};

export const EXEC_STATUS_TONE: Record<string, Tone> = {
  passed: 'success',
  failed: 'danger',
  error: 'danger',
  pending: 'muted',
  skipped: 'muted',
};

export const SEVERITY_TONE: Record<string, Tone> = {
  critical: 'danger',
  high: 'warning',
  medium: 'info',
  low: 'neutral',
};

export const CATEGORY_TONE: Record<string, Tone> = {
  target_bug: 'danger',
  product_defect: 'danger',
  test_case_issue: 'warning',
  env_issue: 'violet',
};

export const CASE_STATUS_TONE: Record<string, Tone> = {
  proposed: 'warning',
  approved: 'success',
  rejected: 'muted',
};

export const CASE_CATEGORY_LABEL: Record<string, string> = {
  positive: 'Positive',
  negative: 'Negative',
  boundary: 'Boundary',
  security: 'Security',
  authorization: 'Authorization',
  validation: 'Validation',
  regression: 'Regression',
};

export const DEFECT_CATEGORY_LABEL: Record<string, string> = {
  target_bug: 'Target bug',
  product_defect: 'Product defect',
  test_case_issue: 'Test case issue',
  env_issue: 'Environment issue',
};

export const NODE_LABEL: Record<string, string> = {
  load_context: 'Context Loader',
  api_discovery_agent: 'API Discovery',
  requirement_agent: 'Requirement Analyst',
  knowledge_agent: 'Knowledge Agent',
  test_design_agent: 'Test Designer',
  post_validate: 'Guardrail Validator',
  review_agent: 'Test Reviewer',
  supervisor_gate: 'Supervisor',
  human_review: 'Human Approval',
  execute_tests: 'Pytest Executor',
  defect_analysis_agent: 'Defect Analyst',
  report_generator: 'Report Agent',
};

export const NAV_GROUPS: Array<{
  label: string;
  items: Array<{ to: string; label: string; icon: string; end?: boolean }>;
}> = [
  {
    label: 'Workspace',
    items: [
      { to: '/', label: 'Dashboard', icon: 'dashboard', end: true },
      { to: '/projects', label: 'Projects & Targets', icon: 'target' },
      { to: '/cases', label: 'Requirements & Cases', icon: 'cases' },
      { to: '/runs', label: 'Test Runs', icon: 'runs' },
    ],
  },
  {
    label: 'Quality',
    items: [
      { to: '/defects', label: 'Defects & Reports', icon: 'defects' },
      { to: '/evaluations', label: 'Evaluations', icon: 'evaluations' },
    ],
  },
  {
    label: 'Platform',
    items: [
      { to: '/workflow', label: 'Agent Workflow', icon: 'workflow' },
      { to: '/runtimes', label: 'Agent Runtime', icon: 'runtime' },
      { to: '/mcp', label: 'MCP Integration', icon: 'mcp' },
      { to: '/observability', label: 'Observability', icon: 'observability' },
      { to: '/knowledge', label: 'Knowledge Base', icon: 'knowledge' },
      { to: '/system', label: 'System', icon: 'system' },
    ],
  },
];