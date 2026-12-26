/** UI vocabulary and status → tone mappings. 中文为主，专业术语保留英文。 */

export type Tone = 'neutral' | 'info' | 'success' | 'warning' | 'danger' | 'violet' | 'muted';

export const TASK_STATUS_TONE: Record<string, Tone> = {
  created: 'neutral',
  running: 'info',
  waiting_review: 'warning',
  completed: 'success',
  failed: 'danger',
  cancelled: 'muted',
  interrupted: 'warning',
};

export const TASK_STATUS_LABEL: Record<string, string> = {
  created: '已创建',
  running: '运行中',
  waiting_review: '待审批',
  completed: '已完成',
  failed: '失败',
  cancelled: '已取消',
  interrupted: '已中断',
};

export const JOB_KIND_LABEL: Record<string, string> = {
  requirement_analysis: '需求分析',
  design: '用例设计',
  execution: '测试执行',
};

export const JOB_STATUS_LABEL: Record<string, string> = {
  queued: '排队中',
  running: '运行中',
  completed: '已完成',
  failed: '失败',
  cancelled: '已取消',
  interrupted: '已中断',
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
  pending: '等待',
  running: '运行中',
  done: '已完成',
  waiting: '等待中',
  error: '错误',
  skipped: '已跳过',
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
  positive: '正向场景',
  negative: '异常场景',
  boundary: '边界场景',
  security: '安全场景',
  authorization: '权限场景',
  validation: '校验场景',
  regression: '回归场景',
};

export const DEFECT_CATEGORY_LABEL: Record<string, string> = {
  target_bug: '目标系统缺陷',
  product_defect: '平台问题',
  test_case_issue: '用例问题',
  env_issue: '环境问题',
};

export const NODE_LABEL: Record<string, string> = {
  load_context: '加载上下文',
  api_discovery_agent: '接口发现',
  requirement_agent: '需求分析',
  knowledge_agent: '知识检索',
  test_design_agent: '测试设计',
  post_validate: '护栏校验',
  review_agent: '测试评审',
  supervisor_gate: 'Supervisor 门禁',
  human_review: '人工审批',
  execute_tests: '执行测试',
  defect_analysis_agent: '缺陷分析',
  report_generator: '报告生成',
};

export const NAV_GROUPS: Array<{
  label: string;
  items: Array<{ to: string; label: string; icon: string; end?: boolean }>;
}> = [
  {
    label: '工作区',
    items: [
      { to: '/', label: '总览', icon: 'dashboard', end: true },
      { to: '/projects', label: '项目与测试目标', icon: 'target' },
      { to: '/cases', label: '需求与测试用例', icon: 'cases' },
      { to: '/runs', label: '测试运行', icon: 'runs' },
    ],
  },
  {
    label: '质量',
    items: [
      { to: '/defects', label: '缺陷与报告', icon: 'defects' },
      { to: '/evaluations', label: '评估结果', icon: 'evaluations' },
    ],
  },
  {
    label: '平台',
    items: [
      { to: '/workflow', label: 'Agent 工作流', icon: 'workflow' },
      { to: '/runtimes', label: '模型与运行时', icon: 'runtime' },
      { to: '/mcp', label: 'MCP 集成', icon: 'mcp' },
      { to: '/observability', label: '可观测性', icon: 'observability' },
      { to: '/knowledge', label: '知识库', icon: 'knowledge' },
      { to: '/system', label: '系统设置', icon: 'system' },
    ],
  },
];