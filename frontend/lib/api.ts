// MEMORA frontend API client.
//
// Every call goes to same-origin `/api/...`, which app/api/[...path]/route.ts proxies
// to the FastAPI backend (adding the server-only API key). Methods never throw: they
// resolve to { success, data, error, status } so pages can show real error states.

// ---------------------------------------------------------------------------
// Types (mirror backend responses)
// ---------------------------------------------------------------------------
export interface FactSide {
  id?: string;
  value?: string;
  object?: string;
  source?: string;
  source_id?: string;
  date?: string | null;
  observed_at?: string | null;
  confidence?: number;
  snippet?: string | null;
}

export interface Conflict {
  id: string;
  subject?: string;
  predicate?: string;
  value_a?: string;
  value_b?: string;
  fact_a: FactSide;
  fact_b: FactSide;
  resolution?: string;
  explanation?: string;
  status?: string;
  severity?: 'low' | 'medium' | 'high';
  created_at?: string | null;
}

export interface MemoryFact {
  id: string;
  content: string;
  subject: string;
  predicate: string;
  object: string;
  sourceId: string;
  source_id: string;
  confidence: number;
  status?: string;
  conflict_state?: string;
  observed_at: string | null;
  effective_at?: string | null;
  timestamp?: string | null;
  entities: string[];
}

export interface Source {
  id: string;
  filename: string;
  title: string;
  source_type: string;
  page_count?: number;
  upload_time: string;
  chunk_count?: number;
  fact_count?: number;
  entity_count?: number;
}

export interface CalendarEvent {
  id: string;
  title: string;
  date: string;
  time?: string | null;
  startTime?: string;
  endTime?: string;
  start_at: string;
  end_at?: string | null;
  location?: string | null;
  description?: string | null;
  participants?: string[];
  source?: string;
  filename?: string;
  type?: string;
  color?: string;
}

export type TimelineEvent = CalendarEvent;

export interface Entity {
  id: string;
  name: string;
  type: string;
  aliases: string[];
  sources: string[];
  confidence: number;
}

export interface GraphNode {
  id: string;
  label: string;
  type: string;
  confidence?: number;
  degree?: number;
}

export interface GraphLink {
  source: string;
  target: string;
  type: string;
}

export interface QuerySource {
  tag: string;
  id: string;
  chunk_id: string;
  filename: string;
  page?: number | null;
  snippet: string;
  score: number;
}

export interface QueryResult {
  request_id: string;
  query: string;
  intent: string;
  answer: string;
  confidence: number;
  status: 'answered' | 'conflicting' | 'insufficient_evidence' | 'extractive' | 'rejected';
  entities: string[];
  sources: QuerySource[];
  facts: Array<Omit<MemoryFact, 'content' | 'sourceId' | 'entities'> & { filename?: string; snippet?: string }>;
  conflicts: Conflict[];
  suggested_actions: Array<{ type: string; description: string }>;
  retrieval_duration_ms: number;
  cached: boolean;
}

export interface MemoryStats {
  total_documents: number;
  total_entities: number;
  total_facts: number;
  total_events: number;
  total_relationships: number;
  unresolved_conflicts: number;
  recent_facts: MemoryFact[];
}

export interface IngestResult {
  success: boolean;
  duplicate: boolean;
  document_id: string;
  filename?: string;
  chunks_created?: number;
  entities_found?: number;
  facts_extracted?: number;
  events_extracted?: number;
  conflicts_detected?: number;
  extraction_errors?: string[];
  message?: string;
}

export interface IngestJob {
  job_id: string;
  filename: string;
  source: string;
  status: 'queued' | 'processing' | 'done' | 'duplicate' | 'failed';
  document_id: string | null;
  result: IngestResult | null;
  error: string | null;
  created_at: string | null;
  finished_at: string | null;
}

export interface MemoryAction {
  id: string;
  type: 'create_reminder' | 'create_task' | 'draft_email' | 'generate_summary' | 'review_conflict';
  title: string;
  description: string;
  based_on?: string | null;
  evidence?: string | null;
  scheduled_for?: string | null;
  parameters: Record<string, unknown>;
  status: 'proposed' | 'approved' | 'executed' | 'rejected' | 'failed';
  result?: Record<string, any> | null;
  created_at: string | null;
  executed_at: string | null;
}

export interface ApiResult<T> {
  success: boolean;
  data: T;
  error?: string;
  status?: number;
}

// ---------------------------------------------------------------------------
// Transport
// ---------------------------------------------------------------------------
function errorMessage(body: any, status: number): string {
  const detail = body?.detail ?? body?.error;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) return detail.map((d: any) => d?.msg).filter(Boolean).join('; ') || `HTTP ${status}`;
  return `HTTP ${status}`;
}

async function call<T>(path: string, init: RequestInit = {}): Promise<ApiResult<T>> {
  try {
    const isForm = typeof FormData !== 'undefined' && init.body instanceof FormData;
    const res = await fetch(`/api${path}`, {
      ...init,
      headers: isForm || !init.body ? init.headers : { 'Content-Type': 'application/json', ...init.headers },
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      return { success: false, data: {} as T, error: errorMessage(body, res.status), status: res.status };
    }
    return { success: true, data: body as T, status: res.status };
  } catch (error: any) {
    return { success: false, data: {} as T, error: error?.message || 'Network error' };
  }
}

const get = <T>(path: string) => call<T>(path);
const send = <T>(method: string, path: string, body?: unknown) =>
  call<T>(path, { method, body: body === undefined ? undefined : JSON.stringify(body) });

// ---------------------------------------------------------------------------
// API
// ---------------------------------------------------------------------------
const api = {
  health: () => get<{ status: string; demo_mode?: boolean }>('/health'),

  // Memory
  getMemoryStats: () => get<MemoryStats>('/v1/memory'),
  getDashboardData: (days = 30) =>
    get<{
      stats: MemoryStats;
      activities: CalendarEvent[];
      events: CalendarEvent[];
      conflicts: Conflict[];
      recent_documents: Source[];
    }>(`/v1/memory/dashboard?days=${days}`),
  getFacts: (limit = 200) => get<{ facts: MemoryFact[]; count: number }>(`/v1/memory/facts?limit=${limit}`),
  getEntities: (limit = 200) => get<{ entities: Entity[]; count: number }>(`/v1/memory/entities?limit=${limit}`),
  getGraph: () => get<{ nodes: GraphNode[]; links: GraphLink[] }>('/v1/memory/graph'),

  // Ask
  query: (query: string) => send<QueryResult>('POST', '/v1/query', { query }),

  // Timeline / calendar
  getTimeline: (days = 30) => get<{ events: CalendarEvent[]; count: number }>(`/v1/timeline?days=${days}`),
  createEvent: (event: Partial<CalendarEvent>) => send<CalendarEvent>('POST', '/v1/events', event),
  updateEvent: (id: string, event: Partial<CalendarEvent>) =>
    send<CalendarEvent>('PUT', `/v1/events/${encodeURIComponent(id)}`, event),
  deleteEvent: (id: string) => send<{ success: boolean }>('DELETE', `/v1/events/${encodeURIComponent(id)}`),

  // Conflicts
  getConflicts: (status: 'unresolved' | 'resolved' | 'all' = 'unresolved') =>
    get<{ conflicts: Conflict[]; count: number }>(`/v1/conflicts?status=${status}`),
  resolveConflict: (id: string, resolution: 'keep_a' | 'keep_b' | 'both_valid' | 'dismissed', explanation = '') =>
    send<{ success: boolean }>('POST', `/v1/conflicts/${encodeURIComponent(id)}/resolve`, { resolution, explanation }),

  // Sources
  getSources: (limit = 100) => get<{ sources: Source[]; count: number; total: number }>(`/v1/sources?limit=${limit}`),
  getSource: (id: string) => get<any>(`/v1/sources/${encodeURIComponent(id)}`),

  // Ingest — raw FormData, never JSON. Returns a queued job (202) or, for duplicates, a finished one.
  ingestFile: (file: File, options?: { title?: string }) => {
    const form = new FormData();
    form.append('file', file);
    if (options?.title) form.append('title', options.title);
    return call<IngestJob>('/v1/ingest/file', { method: 'POST', body: form });
  },
  ingestText: (text: string, title?: string) => send<IngestJob>('POST', '/v1/ingest/text', { text, title }),
  getIngestJob: (jobId: string) => get<IngestJob>(`/v1/ingest/jobs/${encodeURIComponent(jobId)}`),

  /** Poll a job until it finishes (or `timeoutMs` passes). */
  waitForJob: async (jobId: string, onUpdate?: (job: IngestJob) => void, timeoutMs = 600_000): Promise<ApiResult<IngestJob>> => {
    const deadline = Date.now() + timeoutMs;
    let delay = 500;
    while (Date.now() < deadline) {
      const res = await get<IngestJob>(`/v1/ingest/jobs/${encodeURIComponent(jobId)}`);
      if (!res.success) return res;
      onUpdate?.(res.data);
      if (['done', 'duplicate', 'failed'].includes(res.data.status)) return res;
      await new Promise((r) => setTimeout(r, delay));
      delay = Math.min(delay * 1.5, 3000);
    }
    return { success: false, data: {} as IngestJob, error: 'Timed out waiting for ingestion' };
  },

  // Connectors (Gmail credentials are used once by the backend and not stored)
  syncConnectors: (body: {
    gmail?: { email: string; app_password: string; limit?: number };
    calendar?: Record<string, never>;
    notes?: Record<string, never>;
  }) =>
    send<{
      success: boolean;
      queued: number;
      duplicates: number;
      errors: string[];
      job_ids: string[];
      connector_results: Record<string, { items: number; status: string }>;
    }>('POST', '/v1/connectors/ingest', body),

  // Actions
  getActions: (status?: string) =>
    get<{ actions: MemoryAction[]; count: number }>(`/v1/actions${status ? `?status=${encodeURIComponent(status)}` : ''}`),
  suggestActions: () => send<{ created: MemoryAction[]; count: number }>('POST', '/v1/actions/suggest'),
  approveAction: (id: string) => send<{ action: MemoryAction }>('POST', `/v1/actions/${encodeURIComponent(id)}/approve`),
  rejectAction: (id: string) => send<{ action: MemoryAction }>('POST', `/v1/actions/${encodeURIComponent(id)}/reject`),
  executeAction: (id: string) =>
    send<{ success: boolean; action: MemoryAction }>('POST', `/v1/actions/${encodeURIComponent(id)}/execute`),
};

export { api };
