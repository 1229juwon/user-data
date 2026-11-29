export type CollectionMethod = 'api' | 'crawl' | 'both'
export type ItemMethod = 'api' | 'crawl'
export type SourceType = 'live' | 'prefetched'
export type JobStatus = 'queued' | 'running' | 'done' | 'failed' | 'cancelled'

export interface CollectionJob {
  id: string
  query: string
  max_items: number
  methods: CollectionMethod
  status: JobStatus
  source_type: SourceType
  created_at: string
  collected_at: string | null
  started_at: string | null
  finished_at: string | null
  api_quota_used: number
  error_summary: string | null
}

export interface ItemRecord {
  id: string
  job_id: string
  video_id: string
  method: ItemMethod
  source_type: SourceType
  collected_at: string
  url: string
  title: string | null
  description: string | null
  channel_id: string | null
  channel_title: string | null
  published_at: string | null
  view_count: number | null
  like_count: number | null
  comment_count: number | null
  thumbnail_url: string | null
  platform_ad_label: boolean | null
  platform_ad_label_source: string | null
  raw_path: string | null
  capture_path: string | null
  status: 'ok' | 'error'
  error_message: string | null
}

export interface VideoDownloadStatus {
  video_id: string
  status: 'none' | 'downloading' | 'done' | 'error'
  file_name: string | null
  file_size: number | null
  format_id: string | null
  started_at: string | null
  downloaded_at: string | null
  elapsed_sec: number | null
  error_message: string | null
  source_type: SourceType | null
}

export type JobEventType =
  | 'job_started'
  | 'item_collected'
  | 'item_failed'
  | 'progress'
  | 'quota_update'
  | 'method_switched'
  | 'job_finished'
  | 'job_failed'

export const JOB_EVENT_TYPES: JobEventType[] = [
  'job_started',
  'item_collected',
  'item_failed',
  'progress',
  'quota_update',
  'method_switched',
  'job_finished',
  'job_failed',
]

export interface JobEvent {
  event: JobEventType
  job_id: string
  occurred_at: string
  data: Record<string, unknown>
}

const BASE = '/api'

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${BASE}${path}`, init)
  if (!response.ok) {
    let detail = `HTTP ${response.status}`
    try {
      const body = await response.json()
      if (body && typeof body.detail === 'string') detail = body.detail
      else if (body && body.detail) detail = JSON.stringify(body.detail)
    } catch {
      /* 응답 본문이 JSON이 아니면 상태 코드만 표시 */
    }
    throw new Error(detail)
  }
  return response.json() as Promise<T>
}

export const api = {
  createJob: (query: string, maxItems: number, methods: CollectionMethod) =>
    request<CollectionJob>('/jobs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query, max_items: maxItems, methods }),
    }),
  listJobs: (sourceType: SourceType) =>
    request<CollectionJob[]>(`/jobs?source_type=${sourceType}`),
  getJob: (jobId: string) => request<CollectionJob>(`/jobs/${jobId}`),
  listItems: (jobId: string) => request<ItemRecord[]>(`/jobs/${jobId}/items`),
  getRaw: (itemId: string) => request<unknown>(`/items/${itemId}/raw`),
  eventsUrl: (jobId: string) => `${BASE}/jobs/${jobId}/events`,
  captureUrl: (itemId: string) => `${BASE}/items/${itemId}/capture`,
  getVideoStatus: (itemId: string) => request<VideoDownloadStatus>(`/items/${itemId}/video/status`),
  startVideoDownload: (itemId: string) =>
    request<VideoDownloadStatus>(`/items/${itemId}/video`, { method: 'POST' }),
  videoUrl: (itemId: string) => `${BASE}/items/${itemId}/video`,
}

export const SOURCE_LABEL: Record<SourceType, string> = {
  live: '실시간 실행',
  prefetched: '실제 데이터 시연',
}

export const METHOD_LABEL: Record<CollectionMethod, string> = {
  api: 'API',
  crawl: '크롤링',
  both: '병행',
}

export const STATUS_LABEL: Record<JobStatus, string> = {
  queued: '대기',
  running: '수집 중',
  done: '완료',
  failed: '실패',
  cancelled: '취소',
}

export function formatDateTime(value: string | null): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('ko-KR', { hour12: false })
}

export function formatCount(value: number | null): string {
  return value === null ? '—' : value.toLocaleString('ko-KR')
}
