import { apiPath, del, get, post, put, request } from './client';
import type {
  AgentsResponse,
  ApproveInput,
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
  ModelsResponse,
  ObservabilityInfo,
  Overview,
  ReportJson,
  ResultsResponse,
  RuntimesResponse,
  SystemStatus,
  TargetCreateInput,
  TargetUpdateInput,
  TargetsResponse,
  TaskCreateInput,
  TaskDetail,
  TaskEvent,
  TaskGraph,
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
    agents: (signal?: AbortSignal) => get<AgentsResponse>('/agents', { signal }),
    knowledge: (signal?: AbortSignal) => get<KnowledgeResponse>('/knowledge', { signal }),
    searchKnowledge: (body: { query: string; target_key?: string; top_k?: number }, signal?: AbortSignal) =>
      post<KnowledgeSearchResponse>('/knowledge/search', body, { signal }),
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
    run: (taskId: string) => post<{ task_id: string; status: string }>(`/tasks/${encodeURIComponent(taskId)}/run`),
    approve: (taskId: string, input: ApproveInput) =>
      post<{ task_id: string; status: string; approved_case_ids: string[] }>(`/tasks/${encodeURIComponent(taskId)}/approve`, input),
    events: (taskId: string, afterSeq = 0, signal?: AbortSignal) =>
      get<{ events: TaskEvent[] }>(`/tasks/${encodeURIComponent(taskId)}/events`, { query: { after_seq: afterSeq }, signal }),
    graph: (taskId: string, signal?: AbortSignal) => get<TaskGraph>(`/tasks/${encodeURIComponent(taskId)}/graph`, { signal }),
    cases: (taskId: string, signal?: AbortSignal) =>
      get<{ cases: TestCase[] }>(`/tasks/${encodeURIComponent(taskId)}/cases`, { signal }),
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