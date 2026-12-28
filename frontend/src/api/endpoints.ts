import { apiPath, del, get, post, put, request } from './client';
import type {
  AgentsResponse,
  ApproveInput,
  BackgroundJob,
  BusinessAnalysis,
  BusinessConfirmInput,
  ConfiguredTarget,
  DocumentUploadResponse,
  EvaluationCompare,
  EvaluationDataset,
  EvaluationDetail,
  EvaluationSummary,
  HealthResponse,
  InspectorReport,
  KnowledgeResponse,
  KnowledgeSearchResponse,
  LocalTraceResponse,
  McpConfigResponse,
  McpDiagnosticsResponse,
  ModelConnectionResult,
  ModelProfileInput,
  ModelsResponse,
  ObservabilityInfo,
  Overview,
  ReportJson,
  ResultsResponse,
  RuntimeProfileInput,
  RuntimeTestResult,
  RuntimesResponse,
  SystemSettingsResponse,
  SystemStatus,
  TargetCreateInput,
  TargetUpdateInput,
  TargetsResponse,
  TaskCreateInput,
  TaskDetail,
  TaskEvent,
  TaskGraph,
  TaskJobsResponse,
  TaskListResponse,
  TestCase,
  TraceInfo,
} from './types';

/** Typed facade over every backend resource used by the console. */
export const api = {
  health: (signal?: AbortSignal) => get<HealthResponse>('/health', { signal, root: true }),

  overview: (signal?: AbortSignal) => get<Overview>('/overview', { signal }),

  system: {
    status: (signal?: AbortSignal) => get<SystemStatus>('/system/status', { signal }),
    models: (signal?: AbortSignal) => get<ModelsResponse>('/system/models', { signal }),
    runtimes: (signal?: AbortSignal) => get<RuntimesResponse>('/system/runtimes', { signal }),
    observability: (signal?: AbortSignal) => get<ObservabilityInfo>('/system/observability', { signal }),
    settings: (signal?: AbortSignal) => get<SystemSettingsResponse>('/system/settings', { signal }),
    updateSettings: (input: { allowed_target_hosts: string[]; note?: string }) =>
      put<{ status: string; version: number }>('/system/settings', input),
    rollbackSettings: (input: { version: number; note?: string }) =>
      post<{ status: string; version: number }>('/system/settings/rollback', input),
    mcpConfig: (signal?: AbortSignal) => get<McpConfigResponse>('/system/mcp', { signal }),
    testMcp: () => post<McpDiagnosticsResponse>('/system/mcp/test', undefined, { timeoutMs: 30_000 }),
    saveModelProfile: (input: ModelProfileInput) =>
      post<{ status: string; version: number }>('/system/models/profiles', input),
    updateModelProfile: (name: string, input: ModelProfileInput) =>
      put<{ status: string; version: number }>(`/system/models/profiles/${encodeURIComponent(name)}`, input),
    deleteModelProfile: (name: string) =>
      del<{ status: string; version: number }>(`/system/models/profiles/${encodeURIComponent(name)}`),
    testModelProfile: (name: string) =>
      post<ModelConnectionResult>(`/system/models/profiles/${encodeURIComponent(name)}/test`, undefined, { timeoutMs: 35_000 }),
    testModelInline: (input: ModelProfileInput) =>
      post<ModelConnectionResult>('/system/models/test', input, { timeoutMs: 35_000 }),
    saveModelRouting: (input: { default_ref: string; roles: Record<string, string>; note?: string }) =>
      put<{ status: string; version: number }>('/system/models/routing', input),
    rollbackModels: (input: { version: number; note?: string }) =>
      post<{ status: string; version: number }>('/system/models/rollback', input),
    saveRuntimeProfile: (input: RuntimeProfileInput) =>
      post<{ status: string; version: number }>('/system/runtimes/profiles', input),
    updateRuntimeProfile: (name: string, input: RuntimeProfileInput) =>
      put<{ status: string; version: number }>(`/system/runtimes/profiles/${encodeURIComponent(name)}`, input),
    deleteRuntimeProfile: (name: string) =>
      del<{ status: string; version: number }>(`/system/runtimes/profiles/${encodeURIComponent(name)}`),
    testRuntimeProfile: (name: string) =>
      post<RuntimeTestResult>(`/system/runtimes/profiles/${encodeURIComponent(name)}/test`, undefined, { timeoutMs: 190_000 }),
    testRuntimeInline: (input: RuntimeProfileInput) =>
      post<RuntimeTestResult>('/system/runtimes/test', input, { timeoutMs: 190_000 }),
    saveRuntimeConfig: (input: { bindings: Record<string, string>; fallback: 'builtin' | 'fail'; note?: string }) =>
      put<{ status: string; version: number }>('/system/runtimes/config', input),
    rollbackRuntimes: (input: { version: number; note?: string }) =>
      post<{ status: string; version: number }>('/system/runtimes/rollback', input),
    agents: (signal?: AbortSignal) => get<AgentsResponse>('/agents', { signal }),
    knowledge: (signal?: AbortSignal) => get<KnowledgeResponse>('/knowledge', { signal }),
    searchKnowledge: (body: { query: string; target_key?: string; top_k?: number }, signal?: AbortSignal) =>
      post<KnowledgeSearchResponse>('/knowledge/search', body, { signal }),
    createKnowledge: (input: { title: string; content: string; scope?: string }) =>
      post<{ status: string; document: unknown; stats: unknown }>('/knowledge/documents', input, { timeoutMs: 60_000 }),
    deleteKnowledge: (docId: number) =>
      del<{ status: string; deleted: boolean }>(`/knowledge/documents/${docId}`),
    reindexKnowledge: () => post<{ status: string; documents: number; chunks: number }>('/knowledge/reindex', undefined, { timeoutMs: 120_000 }),
  },

  targets: {
    list: (signal?: AbortSignal) => get<TargetsResponse>('/targets', { signal }),
    get: (targetId: string, signal?: AbortSignal) => get<ConfiguredTarget>(`/targets/${encodeURIComponent(targetId)}`, { signal }),
    create: (input: TargetCreateInput) => post<ConfiguredTarget>('/targets', input, { timeoutMs: 45_000 }),
    update: (targetId: string, input: TargetUpdateInput) =>
      put<ConfiguredTarget>(`/targets/${encodeURIComponent(targetId)}`, input, { timeoutMs: 45_000 }),
    remove: (targetId: string) => del<{ deleted: boolean; id: string }>(`/targets/${encodeURIComponent(targetId)}`),
    inspect: (targetKey: string) =>
      post<InspectorReport>(`/targets/${encodeURIComponent(targetKey)}/check`, undefined, { timeoutMs: 45_000 }),
  },

  tasks: {
    list: (params: { limit?: number; offset?: number; with_stats?: boolean } = {}, signal?: AbortSignal) =>
      get<TaskListResponse>('/tasks', { query: params, signal }),
    get: (taskId: string, signal?: AbortSignal) => get<TaskDetail>(`/tasks/${encodeURIComponent(taskId)}`, { signal }),
    create: (input: TaskCreateInput) => post<TaskDetail>('/tasks', input),
    run: (taskId: string) => post<{ task_id: string; status: string; job_id?: string }>(`/tasks/${encodeURIComponent(taskId)}/run`),
    cancel: (taskId: string) =>
      post<{ task_id: string; status: string; task_status?: string; job?: BackgroundJob | null }>(`/tasks/${encodeURIComponent(taskId)}/cancel`),
    retry: (taskId: string) =>
      post<{ task_id: string; status: string; job_id?: string }>(`/tasks/${encodeURIComponent(taskId)}/retry`),
    jobs: (taskId: string, signal?: AbortSignal) =>
      get<TaskJobsResponse>(`/tasks/${encodeURIComponent(taskId)}/jobs`, { signal }),
    approve: (taskId: string, input: ApproveInput) =>
      post<{ task_id: string; status: string; approved_case_ids: string[]; job_id?: string }>(`/tasks/${encodeURIComponent(taskId)}/approve`, input),
    events: (taskId: string, afterSeq = 0, signal?: AbortSignal) =>
      get<{ events: TaskEvent[] }>(`/tasks/${encodeURIComponent(taskId)}/events`, { query: { after_seq: afterSeq }, signal }),
    graph: (taskId: string, signal?: AbortSignal) => get<TaskGraph>(`/tasks/${encodeURIComponent(taskId)}/graph`, { signal }),
    cases: (taskId: string, signal?: AbortSignal) =>
      get<{ cases: TestCase[] }>(`/tasks/${encodeURIComponent(taskId)}/cases`, { signal }),
    businessAnalysis: (taskId: string, signal?: AbortSignal) =>
      get<BusinessAnalysis>(`/tasks/${encodeURIComponent(taskId)}/business-analysis`, { signal }),
    confirmBusiness: (taskId: string, input: BusinessConfirmInput) =>
      post<BusinessAnalysis>(`/tasks/${encodeURIComponent(taskId)}/business-analysis/confirm`, input),
    results: (taskId: string, signal?: AbortSignal) =>
      get<ResultsResponse>(`/tasks/${encodeURIComponent(taskId)}/results`, { signal }),
    trace: (taskId: string, signal?: AbortSignal) => get<TraceInfo>(`/tasks/${encodeURIComponent(taskId)}/trace`, { signal }),
    localTrace: (taskId: string, signal?: AbortSignal) =>
      get<LocalTraceResponse>(`/tasks/${encodeURIComponent(taskId)}/trace/local`, { signal }),
    reportJson: (taskId: string, signal?: AbortSignal) =>
      get<ReportJson>(`/tasks/${encodeURIComponent(taskId)}/report`, { query: { format: 'json' }, signal }),
    reportUrl: (taskId: string, format: 'md' | 'html') =>
      apiPath(`/tasks/${encodeURIComponent(taskId)}/report?format=${format}`),
    streamUrl: (taskId: string, afterSeq = 0) =>
      apiPath(`/tasks/${encodeURIComponent(taskId)}/events/stream?after_seq=${afterSeq}`),
  },

  documents: {
    upload: (file: File, signal?: AbortSignal) => {
      const form = new FormData();
      form.append('file', file);
      return request<DocumentUploadResponse>('/documents', {
        method: 'POST',
        formData: form,
        timeoutMs: 60_000,
        signal,
      });
    },
  },

  evaluations: {
    list: (limit = 20, signal?: AbortSignal) =>
      get<{ items: EvaluationSummary[]; total: number }>('/evaluations', { query: { limit }, signal }),
    datasets: (signal?: AbortSignal) =>
      get<{ items: EvaluationDataset[]; total: number }>('/evaluations/datasets', { signal }),
    get: (evaluationId: string, signal?: AbortSignal) =>
      get<EvaluationDetail>(`/evaluations/${encodeURIComponent(evaluationId)}`, { signal }),
    compare: (oldId: string, newId?: string, signal?: AbortSignal) =>
      get<EvaluationCompare>('/evaluations/compare', { query: { old: oldId, new: newId }, signal }),
  },
};