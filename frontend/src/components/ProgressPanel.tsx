import { formatDateTime, METHOD_LABEL, STATUS_LABEL, type CollectionJob, type JobEvent } from '../api'
import { Panel, Stat } from './common'

export interface ProgressSnapshot {
  collected: number
  target: number
  ok: number
  error: number
  elapsed_sec: number
}

export interface QuotaSnapshot {
  used: number
  calls: Record<string, number>
  unconfirmed: number
}

function describeEvent(event: JobEvent): string {
  const d = event.data
  switch (event.event) {
    case 'job_started':
      return `수집 시작 (방식: ${String(d.method ?? '')}, 목표 ${String(d.target ?? '')}건)`
    case 'item_collected':
      return `수집 성공 [${d.method === 'crawl' ? '크롤링' : 'API'}] ${String(d.video_id ?? '')}`
    case 'item_failed':
      return `수집 오류 [${d.method === 'crawl' ? '크롤링' : 'API'}] ${String(d.video_id ?? '')} — ${String(d.error_message ?? '')}`
    case 'quota_update':
      return d.confirmed
        ? `쿼터 사용 ${String(d.request_method)} +${String(d.request_cost)} (누적 ${String(d.api_quota_used)})`
        : `쿼터 미확인 ${String(d.request_method)} — 응답을 받지 못한 요청`
    case 'method_switched':
      if (d.api_key_to) {
        return `API 키 전환: ${d.api_key_from === 'main' ? '기본 키' : String(d.api_key_from)} → ${d.api_key_to === 'sub' ? '보조 키' : String(d.api_key_to)} (${String(d.reason ?? '')})`
      }
      if (d.to === null || d.to === undefined) {
        return `${d.from === 'crawl' ? '크롤링' : 'API'} 경로 중단 (${String(d.reason ?? '')})`
      }
      return `수집 경로 전환: ${String(d.from ?? '')} → ${String(d.to ?? '')} (${String(d.reason ?? '')})`
    case 'job_finished':
      return `수집 완료 — 성공 ${String(d.ok)} / 오류 ${String(d.error)}`
    case 'job_failed':
      return `수집 실패 — ${String(d.error_summary ?? '')}`
    case 'progress':
      return `진행 ${String(d.collected)}/${String(d.target)}`
  }
}

const EVENT_TONE: Partial<Record<JobEvent['event'], string>> = {
  item_failed: 'text-rose-700',
  job_failed: 'text-rose-700 font-semibold',
  method_switched: 'text-amber-700 font-semibold',
  job_finished: 'text-emerald-700 font-semibold',
}

export function ProgressPanel({
  job,
  progress,
  quota,
  events,
  streamNote,
}: {
  job: CollectionJob
  progress: ProgressSnapshot | null
  quota: QuotaSnapshot
  events: JobEvent[]
  streamNote: string | null
}) {
  const target = progress?.target ?? job.max_items
  const collected = progress?.collected ?? 0
  const ratio = target > 0 ? Math.min(1, collected / target) : 0
  let crawlPages: number | null = null
  let crawlPageLimit: number | null = null
  for (const event of events) {
    const pages = event.data.crawl_pages_used
    if (typeof pages === 'number' && (pages > 0 || event.data.method === 'crawl')) crawlPages = pages
    const limit = event.data.crawl_page_limit
    if (typeof limit === 'number') crawlPageLimit = limit
  }
  const logEvents = events.filter((event) => event.event !== 'progress').slice(-60).reverse()
  const statusTone =
    job.status === 'failed'
      ? 'bg-rose-100 text-rose-800'
      : job.status === 'done'
        ? 'bg-emerald-100 text-emerald-800'
        : 'bg-sky-100 text-sky-800'

  return (
    <Panel
      title="수집 진행 현황"
      actions={
        <span className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${statusTone}`}>
          {STATUS_LABEL[job.status]}
        </span>
      }
    >
      <div className="mb-4 flex flex-wrap gap-x-6 gap-y-1 text-sm text-slate-600">
        <span>
          수집 조건: <b className="text-slate-900">{job.query}</b>
        </span>
        <span>수집 방식: {METHOD_LABEL[job.methods]}</span>
        <span>시작: {formatDateTime(job.started_at)}</span>
        {job.finished_at && <span>종료: {formatDateTime(job.finished_at)}</span>}
      </div>

      <div className="mb-1 flex justify-between text-sm text-slate-600">
        <span>진행률</span>
        <span className="tabular-nums">
          {collected} / {target}건 ({Math.round(ratio * 100)}%)
        </span>
      </div>
      <div className="h-3 overflow-hidden rounded-full bg-slate-100">
        <div
          className={`h-full transition-all duration-300 ${job.status === 'failed' ? 'bg-rose-500' : 'bg-sky-500'}`}
          style={{ width: `${ratio * 100}%` }}
        />
      </div>

      <div className="mt-4 grid grid-cols-2 gap-3 md:grid-cols-5">
        <Stat label="수집 건수" value={collected} />
        <Stat label="성공" value={progress?.ok ?? 0} tone="text-emerald-700" />
        <Stat label="오류" value={progress?.error ?? 0} tone="text-rose-700" />
        <Stat label="소요 시간(초)" value={(progress?.elapsed_sec ?? 0).toFixed(1)} />
        <Stat label="API 요청 합계(단위)" value={Math.max(quota.used, job.api_quota_used)} />
      </div>

      <div className="mt-2 text-xs text-slate-400">
        응답을 받은 요청 수 × 공식 단가(각 1단위)로 계산한 합계입니다. 공식 한도는 search.list 하루 100회, 그 밖의 요청 하루 10,000단위로 서로 별도이며 API 키마다 따로 적용됩니다. 보조 키로 전환되면 합계에 기본 키와 보조 키 사용량이 함께 들어가고, 아래 요청 횟수는 키별로 나눠 표시합니다.
      </div>
      {(Object.keys(quota.calls).length > 0 || quota.unconfirmed > 0 || crawlPages !== null) && (
        <div className="mt-3 flex flex-wrap gap-2 text-xs text-slate-600">
          {crawlPages !== null && (
            <span className="rounded bg-violet-50 px-2 py-1 tabular-nums text-violet-800">
              크롤링 페이지 {crawlPages}{crawlPageLimit !== null ? ` / ${crawlPageLimit}` : ''}
            </span>
          )}
          {Object.entries(quota.calls).map(([method, count]) => (
            <span key={method} className="rounded bg-slate-100 px-2 py-1 tabular-nums">
              {method} {count}회{method.endsWith('search.list') ? ' (키별 하루 한도 100회)' : ''}
            </span>
          ))}
          {quota.unconfirmed > 0 && (
            <span className="rounded bg-amber-100 px-2 py-1 text-amber-800">
              응답 미수신 요청 {quota.unconfirmed}회 (사용량 미확인)
            </span>
          )}
        </div>
      )}

      {job.error_summary && (
        <div className="mt-4 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">
          {job.error_summary}
        </div>
      )}
      {streamNote && <div className="mt-3 text-xs text-slate-500">{streamNote}</div>}

      <div className="mt-5">
        <div className="mb-1.5 text-sm font-medium text-slate-700">이벤트 기록</div>
        <ol className="max-h-56 overflow-auto rounded-lg border border-slate-100 bg-slate-50 p-2 font-mono text-xs">
          {logEvents.length === 0 && (
            <li className="px-2 py-1 text-slate-400">
              {job.status === 'running' || job.status === 'queued' ? '이벤트 대기 중' : '저장된 작업에는 이벤트 기록이 없습니다.'}
            </li>
          )}
          {logEvents.map((event, index) => (
            <li key={`${event.occurred_at}-${index}`} className={`px-2 py-0.5 ${EVENT_TONE[event.event] ?? 'text-slate-700'}`}>
              <span className="mr-2 text-slate-400">
                {new Date(event.occurred_at).toLocaleTimeString('ko-KR', { hour12: false })}
              </span>
              {describeEvent(event)}
            </li>
          ))}
        </ol>
      </div>
    </Panel>
  )
}
