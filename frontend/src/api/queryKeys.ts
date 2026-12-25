/** Centralized TanStack Query keys so invalidations stay consistent across pages. */
export const queryKeys = {
  health: ['health'] as const,
  overview: ['overview'] as const,
  system: {
    status: ['system', 'status'] as const,
    models: ['system', 'models'] as const,
    runtimes: ['system', 'runtimes'] as const,
    settings: ['system', 'settings'] as const,
    mcp: ['system', 'mcp'] as const,
    observability: ['system', 'observability'] as const,
    agents: ['system', 'agents'] as const,
    knowledge: ['system', 'knowledge'] as const,
    search: (q: string) => ['system', 'knowledge', 'search', q] as const,
  },
  targets: {
    all: ['targets'] as const,
    detail: (id: string) => ['targets', 'detail', id] as const,
    inspect: (key: string) => ['targets', 'inspect', key] as const,
  },
  tasks: {
    all: ['tasks'] as const,
    list: (params: Record<string, unknown> = {}) => ['tasks', 'list', params] as const,
    detail: (id: string) => ['tasks', 'detail', id] as const,
    events: (id: string) => ['tasks', 'events', id] as const,
    graph: (id: string) => ['tasks', 'graph', id] as const,
    cases: (id: string) => ['tasks', 'cases', id] as const,
    results: (id: string) => ['tasks', 'results', id] as const,
    trace: (id: string) => ['tasks', 'trace', id] as const,
    localTrace: (id: string) => ['tasks', 'localTrace', id] as const,
    report: (id: string) => ['tasks', 'report', id] as const,
  },
  evaluations: {
    all: ['evaluations'] as const,
    list: ['evaluations', 'list'] as const,
    datasets: ['evaluations', 'datasets'] as const,
    detail: (id: string) => ['evaluations', 'detail', id] as const,
  },
};