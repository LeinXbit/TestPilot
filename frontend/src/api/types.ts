/**
 * TestPilot API contract types.
 *
 * These types mirror the read/write HTTP surface exposed by the FastAPI backend.
 * No frontend component should call `fetch` directly: all network access flows
 * through `src/api/client.ts` and the resource helpers in `src/api/endpoints.ts`.
 */

export type TaskStatus = 'created' | 'running' | 'waiting_review' | 'completed' | 'failed' | 'cancelled' | 'interrupted';
export type NodeStatus = 'pending' | 'running' | 'done' | 'waiting' | 'error' | 'skipped';

export interface TaskStats {
  cases_total?: number;
  cases_approved?: number;
  executed?: number;
  passed?: number;
  failed?: number;
  error?: number;
  pass_rate?: number;
  defects?: number;
  defect_severity?: Record<string, number>;
  requirements_total?: number;
  requirements_covered?: number;
  requirement_coverage?: number;
  functional_requirements_total?: number;
  functional_requirements_covered?: number;
  nfr_requirements_total?: number;
  nfr_requirements_covered?: number;
  nfr_coverage?: number;
  business_analysis_available?: boolean;
  business_rules_total?: number;
  business_rules_verified?: number;
  business_scenarios_total?: number;
  business_scenarios_verified?: number;
  business_transitions_total?: number;
  business_transitions_verified?: number;
  business_apis_total?: number;
  business_apis_verified?: number;
  business_scenario_coverage?: number;
  business_rule_coverage?: number;
  [key: string]: unknown;
}

export interface TaskEvent {
  id: number;
  seq: number;
  node: string;
  event_type: string;
  payload: Record<string, unknown>;
  duration_ms: number | null;
  created_at: string;
}

export interface TaskSummary {
  id: string;
  title: string;
  status: TaskStatus;
  current_node?: string | null;
  target_key: string;
  target_id?: string | null;
  target_name?: string;
  model_name: string;
  trace_id?: string | null;
  created_at: string;
  updated_at: string;
  stats?: TaskStats;
}

export interface TaskDetail extends TaskSummary {
  requirement_text: string;
  target_base_url: string;
  model_override?: string | null;
  auto_approve: boolean;
  error?: string | null;
  report_path?: string | null;
  token_in: number;
  token_out: number;
  trace_url?: string | null;
  trace_provider?: string;
  document_id?: number | null;
  finished_at?: string | null;
  recent_events: TaskEvent[];
}

export interface TaskListResponse {
  items: TaskSummary[];
  total: number;
}

export interface TaskCreateInput {
  title: string;
  requirement_text?: string;
  document_id?: number;
  target_key?: string;
  target_id?: string;
  target_base_url?: string;
  model_override?: string;
  auto_approve?: boolean;
}

export interface ApproveInput {
  approved_case_ids?: string[];
  approve_all?: boolean;
}

export interface BackgroundJob {
  id: string;
  job_id?: string;
  task_id: string;
  kind: 'requirement_analysis' | 'design' | 'execution' | string;
  status: 'queued' | 'running' | 'completed' | 'failed' | 'cancelled' | 'interrupted' | string;
  error?: string;
  worker_pid?: number | null;
  cancel_requested?: boolean;
  cancel_reason?: string;
  timeout_s?: number;
  attempt?: number;
  task_status?: string;
  created_at?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
  heartbeat_at?: string | null;
  updated_at?: string | null;
}

export interface TaskJobsResponse {
  project_id: string;
  active_job: BackgroundJob | null;
  jobs: BackgroundJob[];
}

export interface DocumentUploadResponse {
  document_id: number;
  filename: string;
  chars: number;
}

export interface EndpointSpec {
  method: string;
  path: string;
  description?: string;
  auth?: string;
  request_body?: Record<string, unknown> | null;
  success?: string;
  errors?: Array<Record<string, unknown>>;
  safe_mutating?: boolean;
  response_kind?: string;
}

export interface FixtureSpec {
  placeholder: string;
  meaning: string;
}

export interface BuiltinTarget {
  key: string;
  name: string;
  description: string;
  default_base_url: string;
  auth_scheme: string;
  auth_header: string;
  endpoints: EndpointSpec[];
  error_codes?: Array<Record<string, unknown>>;
  fixtures?: FixtureSpec[];
  sample_requirement?: string;
  discovery?: Record<string, unknown>;
  discovery_summary?: Record<string, unknown>;
}

export interface ConfiguredTarget {
  id: string;
  adapter_key: string;
  name: string;
  adapter_type: 'openapi' | 'http' | string;
  base_url: string;
  spec_url?: string | null;
  auth_type: string;
  auth_config?: Record<string, unknown>;
  has_credentials?: boolean;
  headers?: Record<string, string>;
  variables?: Record<string, string>;
  variable_count?: number;
  endpoints?: EndpointSpec[];
  endpoint_count?: number;
  description?: string;
  environment: string;
  timeout_s: number;
  allow_write: boolean;
  authorized: boolean;
  created_at?: string;
  updated_at?: string;
  kind?: string;
}

export interface TargetsResponse {
  targets: BuiltinTarget[];
  builtin: BuiltinTarget[];
  configured: ConfiguredTarget[];
  default_target: string | null;
  explicit_target_required?: boolean;
  adapter_types: string[];
}

export interface TargetCreateInput {
  name: string;
  adapter_type: 'openapi' | 'postman' | 'http';
  base_url: string;
  spec_url?: string | null;
  auth_type?: 'none' | 'bearer' | 'basic' | 'api_key';
  auth_config?: Record<string, unknown>;
  headers?: Record<string, string>;
  variables?: Record<string, string>;
  endpoints?: EndpointSpec[];
  description?: string;
  environment?: 'development' | 'testing' | 'staging' | 'production';
  timeout_s?: number;
  allow_write?: boolean;
  authorized?: boolean;
}

export type TargetUpdateInput = Partial<TargetCreateInput>;

export interface InspectorCheck {
  id?: string;
  name?: string;
  label?: string;
  status?: 'pass' | 'warn' | 'fail' | string;
  blocking?: boolean;
  detail?: string;
  message?: string;
  [key: string]: unknown;
}

export interface InspectorReport {
  target_key: string;
  target_id?: string | null;
  name: string;
  base_url: string;
  ready: boolean;
  checks: InspectorCheck[];
  blocking_reasons: string[];
  checked_at?: string;
}

export interface OverviewKpis {
  total_tasks: number;
  completed_tasks: number;
  waiting_review: number;
  running_tasks: number;
  failed_tasks: number;
  total_cases: number;
  executed: number;
  passed: number;
  failed: number;
  error: number;
  defects: number;
  pass_rate: number;
  requirement_total: number;
  requirement_covered: number;
  requirement_coverage: number;
  avg_duration_ms: number;
  total_tokens: number;
}

export interface TrendPoint {
  date: string;
  passed: number;
  failed: number;
  error: number;
  defects: number;
  tasks: number;
}

export interface RecentRun {
  id: string;
  title: string;
  status: TaskStatus;
  current_node?: string | null;
  target_key: string;
  target_name: string;
  model_name: string;
  created_at: string;
  finished_at?: string | null;
  duration_ms?: number | null;
  token_in: number;
  token_out: number;
  stats: TaskStats;
}

export interface AgentStat {
  node: string;
  calls: number;
  failures: number;
  tokens_in: number;
  tokens_out: number;
  latency_ms: number;
  invocations: number;
  errors: number;
}

export interface Overview {
  generated_at: string;
  kpis: OverviewKpis;
  status_distribution: { passed: number; failed: number; error: number; pending: number };
  severity_distribution: { critical: number; high: number; medium: number; low: number };
  defect_categories: Record<string, number>;
  task_status: Record<string, number>;
  trend: TrendPoint[];
  recent_runs: RecentRun[];
  agent_stats: AgentStat[];
  runtime: {
    llm_mode: string;
    llm_provider: string;
    model: string;
    observed_modes: string[];
    embedding_provider: string;
    embedding_dim: number;
    vector_backend: string;
    knowledge_documents: number;
    knowledge_chunks: number;
    max_repair: number;
  };
}

export interface JsonAssertion {
  path: string;
  op: string;
  value?: unknown;
}

export interface CaseRequest {
  method: string;
  path: string;
  path_params?: Record<string, unknown> | null;
  headers?: Record<string, string>;
  params?: Record<string, unknown> | null;
  json?: unknown;
  body?: unknown;
}

export interface CaseExpected {
  status_code?: number;
  json_assertions?: JsonAssertion[];
  headers?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface CaseReview {
  score?: number;
  verdict?: string;
  issues?: unknown[];
  [key: string]: unknown;
}

export interface StepExtract {
  name: string;
  path: string;
}

export interface TestStep {
  step_id: string;
  title?: string;
  depends_on?: string[] | null;
  request: CaseRequest;
  expected: CaseExpected;
  extract?: StepExtract[];
}

export interface TestCase {
  id: number;
  case_key: string;
  task_id: string;
  title: string;
  requirement_ids: string[];
  category: string;
  priority: string;
  request?: CaseRequest | null;
  expected?: CaseExpected | null;
  steps?: TestStep[];
  rationale: string;
  preconditions?: string[];
  business_scenario_ids?: string[];
  knowledge_refs: string[];
  review?: CaseReview | null;
  status: 'proposed' | 'approved' | 'rejected' | string;
}

export type BusinessItemStage = 'verified' | 'executed' | 'approved' | 'generated' | 'uncovered' | string;

export interface BusinessCoverageItem {
  id: string;
  title: string;
  generated: boolean;
  approved: boolean;
  executed: boolean;
  verified: boolean;
  status: BusinessItemStage;
  case_keys: string[];
  kind?: string;
  requirement_ids?: string[];
  rule_ids?: string[];
  transition_ids?: string[];
  api_operations?: string[];
  source?: string;
  provenance?: string;
  source_ref?: string;
  confidence?: number | null;
  confirmed?: boolean;
  preconditions?: string[];
  postconditions?: string[];
  entity?: string;
  from_state?: string;
  action?: string;
  to_state?: string;
  transition_kind?: string;
  expected_outcome?: string;
  api_operation?: string;
}

export interface BusinessCoverageDimension {
  total: number;
  generated: number;
  approved: number;
  executed: number;
  verified: number;
  generated_rate: number;
  approved_rate: number;
  executed_rate: number;
  verified_rate: number;
  items: BusinessCoverageItem[];
}

export interface BusinessCoverage {
  computed_at?: string;
  dimensions: {
    requirements: BusinessCoverageDimension;
    rules: BusinessCoverageDimension;
    transitions: BusinessCoverageDimension;
    scenarios: BusinessCoverageDimension;
    apis: BusinessCoverageDimension;
  };
  summary: Record<string, Omit<BusinessCoverageDimension, 'items'>>;
}

export interface BusinessRule {
  id: string;
  statement: string;
  kind: string;
  requirement_ids: string[];
  entity_ids?: string[];
  preconditions?: string[];
  postconditions?: string[];
  source_ref?: string;
  provenance?: string;
  confidence?: number | null;
  confirmed?: boolean;
  confirmed_at?: string | null;
  confirmed_by?: string;
}

export interface BusinessTransition {
  id: string;
  entity: string;
  from_state: string;
  action: string;
  to_state: string;
  transition_kind: 'normal' | 'illegal' | string;
  guard?: string;
  expected_outcome?: string;
  api_operation?: string;
  rule_ids?: string[];
  requirement_ids?: string[];
  confidence?: number | null;
  confirmed?: boolean;
  confirmed_at?: string | null;
  confirmed_by?: string;
}

export interface BusinessScenario {
  id: string;
  title: string;
  kind: string;
  requirement_ids: string[];
  rule_ids?: string[];
  transition_ids?: string[];
  api_operations?: string[];
  preconditions?: string[];
  expected_outcomes?: string[];
  source?: string;
  source_ref?: string;
  confidence?: number | null;
  confirmed?: boolean;
  confirmed_at?: string | null;
  confirmed_by?: string;
}

export interface BusinessConfirmationSummary {
  rules_confirmed: number;
  rules_total: number;
  transitions_confirmed: number;
  transitions_total: number;
  scenarios_confirmed: number;
  scenarios_total: number;
  all_confirmed: boolean;
}

export interface BusinessAnalysis {
  available: boolean;
  task_id: string;
  summary: string;
  source?: string;
  model?: string;
  created_at?: string;
  updated_at?: string;
  entities: Array<{ id: string; name?: string; description?: string; [key: string]: unknown }>;
  relations: Array<{ source?: string; target?: string; kind?: string; [key: string]: unknown }>;
  rules: BusinessRule[];
  transitions: BusinessTransition[];
  actions: Array<{ id?: string; name?: string; api_operation?: string; requirement_ids?: string[]; [key: string]: unknown }>;
  scenarios: BusinessScenario[];
  unmapped_requirements: string[];
  gaps: string[];
  coverage: BusinessCoverage;
  confirmation_summary: BusinessConfirmationSummary;
  next_actions?: string[];
}

export interface BusinessConfirmInput {
  rule_ids?: string[];
  transition_ids?: string[];
  scenario_ids?: string[];
  confirm_all?: boolean;
  confirmed?: boolean;
  note?: string;
}

export interface StepExecution {
  step_id: string;
  title?: string;
  status: 'passed' | 'failed' | 'error' | 'skipped' | string;
  depends_on?: string[];
  http_status?: number | null;
  duration_ms?: number | null;
  attempt?: number;
  request_state?: string;
  result_unknown?: boolean;
  idempotency_key?: string;
  request_excerpt?: string;
  response_excerpt?: string;
  assertion_message?: string | null;
  extracted_variables?: string[];
}

export interface Execution {
  id: number;
  case_key: string;
  status: string;
  http_status?: number | null;
  duration_ms?: number | null;
  attempt?: number;
  request_state?: 'not_sent' | 'response_received' | 'unknown' | string;
  result_unknown?: boolean;
  idempotency_key?: string;
  request_excerpt?: string | null;
  response_excerpt?: string | null;
  assertion_message?: string | null;
  steps?: StepExecution[];
}

export interface Defect {
  id: number;
  case_key: string;
  category: string;
  severity: string;
  title: string;
  evidence?: Record<string, unknown> | string | null;
  root_cause?: string | null;
  suggestion?: string | null;
  confidence?: number | null;
}

export interface ResultsResponse {
  executions: Execution[];
  defects: Defect[];
}

export interface ReportJson {
  task_id: string;
  md_path?: string;
  html_path?: string;
  markdown: string;
  html: string;
}

export interface GraphNode {
  id: string;
  name: string;
  kind: string;
  role: string;
  description: string;
  status: NodeStatus;
  duration_ms: number;
  calls: number;
  tool_calls: number;
  tokens_in: number;
  tokens_out: number;
  attempts: number;
  summary: string;
  error: string;
  decisions?: Array<{ seq: number; payload: Record<string, unknown>; created_at?: string }>;
  retrieval?: {
    plan?: Record<string, unknown> | null;
    rounds?: Array<Record<string, unknown>>;
    grades?: Array<Record<string, unknown>>;
  };
  discovery?: Record<string, unknown>;
}

export interface GraphEdge {
  from: string;
  to: string;
  type: string;
}

export interface TaskGraph {
  task: TaskDetail;
  stats: TaskStats;
  nodes: GraphNode[];
  edges: GraphEdge[];
  review: { score?: number; verdict?: string; [key: string]: unknown };
  tasks: { total_events: number };
}

export interface TraceInfo {
  task_id: string;
  provider: string;
  enabled: boolean;
  mode: string;
  effective_mode: string;
  degraded: boolean;
  degraded_reason?: string | null;
  trace_id?: string | null;
  trace_url?: string | null;
  local_trace_available: boolean;
  local_trace_url?: string | null;
}

export interface LocalTraceEvent {
  type?: string;
  event_type?: string;
  name?: string;
  span_id?: string;
  parent_span_id?: string;
  started_at?: string;
  ended_at?: string;
  duration_ms?: number | null;
  status?: string;
  status_message?: string;
  input?: unknown;
  output?: unknown;
  metadata?: Record<string, unknown>;
  model?: string;
  model_parameters?: Record<string, unknown>;
  usage?: { input?: number; output?: number; total?: number; [key: string]: unknown } | null;
  [key: string]: unknown;
}

export interface LocalTraceResponse {
  task_id: string;
  trace_id?: string | null;
  provider: string;
  events: LocalTraceEvent[];
}

export interface AgentInfo {
  id: string;
  name: string;
  kind: string;
  role: string;
  responsibility: string;
  inputs: string[];
  outputs: string[];
}

export interface AgentsResponse {
  agents: AgentInfo[];
}

export interface KnowledgeChunk {
  chunk_key: string;
  heading?: string;
  content: string;
  dim?: number | null;
  embedded?: boolean;
  doc_id?: number;
}

export interface KnowledgeDocument {
  id: number;
  name: string;
  title?: string;
  source?: string;
  source_path?: string;
  origin?: 'custom' | 'bundled' | string;
  editable?: boolean;
  chars?: number | null;
  chunks: number;
  sha256?: string;
}

export interface KnowledgeResponse {
  documents: KnowledgeDocument[];
  chunks: KnowledgeChunk[];
  stats: {
    documents: number;
    chunks: number;
    embedded_chunks: number;
    embedding_provider: string;
    embedding_dim: number;
    vector_backend: string;
    retriever: string;
    top_k: number;
    min_score: number;
    max_rounds: number;
  };
}

export interface KnowledgeSearchResponse {
  query: string;
  target_key?: string | null;
  hits: Array<{
    chunk_key?: string;
    heading?: string;
    content?: string;
    score?: number;
    source?: string;
    [key: string]: unknown;
  }>;
}

export interface ConfigVersion {
  namespace?: string;
  version: number;
  summary: string;
  active?: boolean;
  created_at?: string | null;
}

export interface ModelProfile {
  name?: string;
  label?: string;
  type?: string;
  model?: string;
  base_url?: string;
  api_key_configured?: boolean;
  is_default?: boolean;
  temperature?: number;
  timeout_s?: number;
  num_ctx?: number;
  num_predict?: number;
  keep_alive?: string;
  capabilities?: string[] | Record<string, unknown>;
  [key: string]: unknown;
}

export interface ModelProfileInput {
  name: string;
  type: 'openai' | 'ollama' | 'stub';
  label?: string;
  model: string;
  base_url: string;
  api_key?: string | null;
  temperature?: number;
  timeout_s?: number;
  num_ctx?: number;
  num_predict?: number;
  keep_alive?: string;
}

export interface ModelConnectionResult {
  ok: boolean;
  profile?: string;
  provider?: string;
  model?: string;
  latency_ms: number;
  detail: string;
  model_found?: boolean | null;
  available_models?: string[];
}

export interface RoleModel {
  provider: string;
  model: string;
  source?: string;
  profile?: string;
  temperature?: number;
  num_ctx?: number;
  capabilities?: string[] | Record<string, unknown>;
  configured?: boolean;
  [key: string]: unknown;
}

export interface ModelsResponse {
  default_profile: string;
  default_ref?: string;
  persisted?: boolean;
  config_version?: number;
  profiles: ModelProfile[];
  roles: Record<string, RoleModel>;
  routing?: { default_ref: string; roles: Record<string, string> };
  agent_role_labels?: Record<string, string>;
  versions?: ConfigVersion[];
  agent_overrides?: Record<string, unknown>;
  override_format?: string;
}

export interface RuntimeProfile {
  name: string;
  kind: 'builtin' | 'command' | string;
  description: string;
  enabled: boolean;
  command?: string[];
  args?: string[];
  timeout_s?: number;
  env?: Record<string, string>;
  env_keys?: string[];
  working_dir?: string | null;
  append_task_file?: boolean;
}

export interface RuntimeProfileInput {
  name: string;
  kind: 'builtin' | 'command';
  description?: string;
  enabled?: boolean;
  command?: string[];
  args?: string[];
  timeout_s?: number;
  env?: Record<string, string>;
  working_dir?: string | null;
  append_task_file?: boolean;
}

export interface RuntimeTestResult {
  ok: boolean;
  profile: string;
  kind: string;
  latency_ms: number;
  detail: string;
  probe?: string;
  contract?: string;
  details?: Record<string, unknown>;
  record?: RuntimeTestRecord;
}

export interface RuntimeTestRecord {
  id?: number;
  profile: string;
  kind?: string;
  ok: boolean;
  latency_ms: number;
  message: string;
  created_at?: string | null;
}

export interface RuntimeRole {
  role: string;
  configured: boolean;
  source: string;
  type: 'builtin' | 'command' | string;
  name?: string;
  provider?: string;
  model?: string;
  profile?: string;
  capabilities?: Record<string, unknown>;
  executable?: string;
  arg_count?: number;
  timeout_s?: number;
  append_task_file?: boolean;
  working_dir_configured?: boolean;
  env_keys?: string[];
  contract?: string;
  fallback_reason?: string | null;
  error?: string | null;
}

export interface RuntimesResponse {
  override_env: string;
  contract: string;
  persisted?: boolean;
  config_version?: number;
  roles: Record<string, RuntimeRole>;
  profiles?: RuntimeProfile[];
  bindings?: Record<string, string>;
  fallback?: 'builtin' | 'fail' | string;
  versions?: ConfigVersion[];
  test_records?: RuntimeTestRecord[];
  role_labels?: Record<string, string>;
  deterministic_components: string[];
  notes: string[];
  config_error?: string | null;
}

export interface SystemSettingsResponse {
  allowed_target_hosts: string[];
  env_default_hosts: string[];
  persisted: boolean;
  version: number;
  versions: ConfigVersion[];
  note?: string;
}

export interface McpConfigResponse {
  server_name: string;
  transport: string;
  contract: string;
  client_config: {
    mcpServers: Record<string, { command: string; args: string[]; cwd: string }>;
    clients?: Record<string, Record<string, unknown>>;
  };
}

export interface McpDiagnosticsResponse {
  ok: boolean;
  transport: string;
  server_name: string;
  contract: string;
  tool_count: number;
  tools: Array<{ name: string; description: string; input_fields: string[] }>;
  error?: string | null;
  client_config: McpConfigResponse['client_config'];
  python: string;
  cwd: string;
  safety: Record<string, boolean>;
  checked_at: string;
  finished_at?: string;
}

export interface ObservabilityInfo {
  provider: string;
  enabled: boolean;
  configured: boolean;
  host?: string;
  environment?: string;
  release?: string;
  sample_rate?: number;
  public_key_hint?: string;
  trace_id_strategy?: string;
  sdk?: string;
  mapping?: Record<string, unknown>;
  sdk_version?: string;
  mode: string;
  requested_mode?: string;
  effective_mode: string;
  degraded: boolean;
  degraded_reason?: string | null;
  local_trace_enabled: boolean;
  local_trace?: string;
  local_mirror_enabled?: boolean;
  local_fallback?: boolean;
  [key: string]: unknown;
}

export interface SystemStatus {
  app: { name: string; version: string };
  llm: {
    mode: string;
    provider: string;
    model: string;
    configured: boolean;
    profile?: string;
    source?: string;
    required_ready?: boolean;
    ollama: {
      url: string;
      model: string;
      reachable: boolean | null;
      models: string[];
      model_available: boolean | null;
      enabled?: boolean;
      optional?: boolean;
      detail?: string;
      error?: string;
    };
    fallback_note?: string;
  };
  embedding: { provider: string; dim: number; configured: boolean };
  vector: { backend: string; qdrant_url?: string; collection?: string; enabled?: boolean };
  middleware: Array<{ name: string; url: string; reachable: boolean; detail?: string; enabled?: boolean }>;
  targets: Array<{ key: string; id?: string | null; name: string; base_url: string; authorized?: boolean; reachable: boolean; detail?: string }>;
  targets_configured?: number;
  builtin_examples?: unknown[];
  knowledge: { documents: number; chunks: number; embedded_chunks: number };
  guardrails: Record<string, unknown>;
  targets_catalog?: unknown[];
  model_layer?: ModelsResponse;
  configured_targets?: ConfiguredTarget[];
  [key: string]: unknown;
}

export interface HealthResponse {
  status?: string;
  version?: string;
  app_version?: string;
  observability_effective_mode?: string;
  degraded?: boolean;
  [key: string]: unknown;
}

export interface EvaluationSummary {
  evaluation_id: string;
  label?: string;
  generated_at?: string;
  system_version?: string;
  dataset?: string;
  model?: string;
  passed?: boolean;
  thresholds?: Record<string, unknown>;
  metrics?: Record<string, unknown>;
  failed_checks?: string[];
  scenario_ids?: string[];
  path?: string;
  [key: string]: unknown;
}

export interface EvaluationDetail extends EvaluationSummary {
  checks?: unknown;
  aggregate_checks?: unknown;
  scenarios?: unknown;
  reported_defects?: unknown[];
  [key: string]: unknown;
}

export interface EvaluationDataset {
  id: string;
  version?: string;
  name?: string;
  description?: string;
  target_key?: string;
  scenarios?: number | unknown[];
  expected_defects?: unknown[];
  requirement_sha256?: string;
  thresholds?: Record<string, unknown>;
  scenarios_detail?: Array<Record<string, unknown>>;
}

export interface EvaluationCompare {
  [key: string]: unknown;
}