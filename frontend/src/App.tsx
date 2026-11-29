import { useCallback, useEffect, useRef, useState } from 'react'
import {
  api,
  formatDateTime,
  JOB_EVENT_TYPES,
  METHOD_LABEL,
  SOURCE_LABEL,
  STATUS_LABEL,
  type CollectionJob,
  type CollectionMethod,
  type ItemRecord,
  type JobEvent,
  type SourceType,
} from './api'
import { Panel, SourceBadge } from './components/common'
import { JobForm } from './components/JobForm'
import { ProgressPanel, type ProgressSnapshot, type QuotaSnapshot } from './components/ProgressPanel'
import { groupByVideo, ItemDetail, ResultsList } from './components/Results'

function isToday(value: string): boolean {
  const date = new Date(value)
  const now = new Date()
  return (
    date.getFullYear() === now.getFullYear() &&
    date.getMonth() === now.getMonth() &&
    date.getDate() === now.getDate()
  )
}

const EMPTY_QUOTA: QuotaSnapshot = { used: 0, calls: {}, unconfirmed: 0 }

function snapshotFromStored(job: CollectionJob, items: ItemRecord[]): ProgressSnapshot {
  const ok = items.filter((item) => item.status === 'ok').length
  const started = job.started_at ? new Date(job.started_at).getTime() : null
  const finished = job.finished_at ? new Date(job.finished_at).getTime() : null
  return {
    collected: items.length,
    target: job.max_items * (job.methods === 'both' ? 2 : 1),
    ok,
    error: items.length - ok,
    elapsed_sec: started !== null && finished !== null ? Math.max(0, (finished - started) / 1000) : 0,
  }
}

function JobHistory({
  jobs,
  selectedId,
  onSelect,
  title,
}: {
  jobs: CollectionJob[]
  selectedId: string | null
  onSelect: (job: CollectionJob) => void
  title: string
}) {
  return (
    <Panel title={title}>
      {jobs.length === 0 ? (
        <div className="py-4 text-center text-sm text-slate-400">저장된 작업이 없습니다.</div>
      ) : (
        <ul className="-mx-2 max-h-80 divide-y divide-slate-100 overflow-auto">
          {jobs.map((job) => (
            <li key={job.id}>
              <button
                type="button"
                onClick={() => onSelect(job)}
                className={`w-full rounded-lg px-2 py-2 text-left text-sm ${
                  job.id === selectedId ? 'bg-sky-50 ring-1 ring-sky-200' : 'hover:bg-slate-50'
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate font-medium text-slate-900">{job.query}</span>
                  <span className="shrink-0 text-xs text-slate-500">{STATUS_LABEL[job.status]}</span>
                </div>
                <div className="mt-0.5 text-xs text-slate-500">
                  {METHOD_LABEL[job.methods]} · 상한 {job.max_items}건 · {formatDateTime(job.created_at)}
                </div>
              </button>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  )
}

export default function App() {
  const [mode, setMode] = useState<SourceType>('live')
  const [jobs, setJobs] = useState<CollectionJob[]>([])
  const [job, setJob] = useState<CollectionJob | null>(null)
  const [items, setItems] = useState<ItemRecord[]>([])
  const [events, setEvents] = useState<JobEvent[]>([])
  const [progress, setProgress] = useState<ProgressSnapshot | null>(null)
  const [quota, setQuota] = useState<QuotaSnapshot>(EMPTY_QUOTA)
  const [streamNote, setStreamNote] = useState<string | null>(null)
  const [selectedVideoId, setSelectedVideoId] = useState<string | null>(null)
  const [submitError, setSubmitError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const sourceRef = useRef<EventSource | null>(null)
  const itemsTimer = useRef<number | null>(null)

  const closeStream = () => {
    sourceRef.current?.close()
    sourceRef.current = null
    if (itemsTimer.current !== null) {
      window.clearTimeout(itemsTimer.current)
      itemsTimer.current = null
    }
  }

  const refreshJobs = useCallback((sourceType: SourceType) => {
    api
      .listJobs(sourceType)
      // 실시간 탭에는 오늘 실행한 작업만 보여준다. 이전 날짜 live 작업이
      // '실시간 실행' 배지로 표시되지 않도록 한다 (CLAUDE.md 3장).
      .then((list) => setJobs(sourceType === 'live' ? list.filter((job) => isToday(job.created_at)) : list))
      .catch(() => setJobs([]))
  }, [])

  const resetView = () => {
    closeStream()
    setJob(null)
    setItems([])
    setEvents([])
    setProgress(null)
    setQuota(EMPTY_QUOTA)
    setStreamNote(null)
    setSelectedVideoId(null)
  }

  useEffect(() => {
    resetView()
    refreshJobs(mode)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode])

  useEffect(() => () => closeStream(), [])

  const loadStoredJob = async (selected: CollectionJob) => {
    resetView()
    try {
      const [fresh, storedItems] = await Promise.all([api.getJob(selected.id), api.listItems(selected.id)])
      setJob(fresh)
      setItems(storedItems)
      setProgress(snapshotFromStored(fresh, storedItems))
      setQuota({ used: fresh.api_quota_used, calls: {}, unconfirmed: 0 })
      setStreamNote('저장된 작업입니다. 수치는 저장된 레코드 기준이며, 실시간 이벤트 기록은 서버에 보관하지 않습니다.')
      if (storedItems.length > 0) setSelectedVideoId(storedItems[0].video_id)
    } catch (error) {
      setStreamNote(`작업을 불러오지 못했습니다: ${(error as Error).message}`)
    }
  }

  const startStream = (jobId: string) => {
    closeStream()
    const source = new EventSource(api.eventsUrl(jobId))
    sourceRef.current = source

    const scheduleItems = () => {
      if (itemsTimer.current !== null) return
      itemsTimer.current = window.setTimeout(() => {
        itemsTimer.current = null
        api.listItems(jobId).then(setItems).catch(() => undefined)
      }, 400)
    }

    const finish = async () => {
      closeStream()
      try {
        const [fresh, storedItems] = await Promise.all([api.getJob(jobId), api.listItems(jobId)])
        setJob(fresh)
        setItems(storedItems)
      } catch {
        /* 마지막 조회 실패 시 화면의 현재 값을 유지 */
      }
      refreshJobs('live')
    }

    for (const type of JOB_EVENT_TYPES) {
      source.addEventListener(type, (message) => {
        const event = JSON.parse((message as MessageEvent<string>).data) as JobEvent
        setEvents((previous) => [...previous, event])
        const data = event.data
        if (event.event === 'progress') {
          setProgress(data as unknown as ProgressSnapshot)
        } else if (event.event === 'quota_update') {
          setQuota((previous) => {
            const method =
              data.api_key === 'sub' ? `보조 키 · ${String(data.request_method)}` : String(data.request_method)
            if (!data.confirmed) {
              return { ...previous, unconfirmed: previous.unconfirmed + 1 }
            }
            return {
              used: Number(data.api_quota_used),
              calls: { ...previous.calls, [method]: (previous.calls[method] ?? 0) + 1 },
              unconfirmed: previous.unconfirmed,
            }
          })
        } else if (event.event === 'item_collected' || event.event === 'item_failed') {
          scheduleItems()
        } else if (event.event === 'job_finished' || event.event === 'job_failed') {
          void finish()
        }
      })
    }

    source.onerror = () => {
      if (source.readyState === EventSource.CLOSED) {
        setStreamNote('실시간 스트림 연결이 끊겼습니다. 저장된 상태를 다시 조회합니다.')
        void finish()
      } else {
        setStreamNote('실시간 스트림 재연결 중…')
      }
    }
    source.onopen = () => setStreamNote(null)
  }

  const submit = async (query: string, maxItems: number, methods: CollectionMethod) => {
    setSubmitError(null)
    setSubmitting(true)
    resetView()
    try {
      const created = await api.createJob(query, maxItems, methods)
      setJob(created)
      setProgress({ collected: 0, target: created.max_items, ok: 0, error: 0, elapsed_sec: 0 })
      startStream(created.id)
      refreshJobs('live')
    } catch (error) {
      setSubmitError((error as Error).message)
    } finally {
      setSubmitting(false)
    }
  }

  const running = job?.status === 'running' || job?.status === 'queued'
  const groups = groupByVideo(items)
  const selectedGroup = groups.find((group) => group.videoId === selectedVideoId) ?? null

  return (
    <div className="min-h-screen bg-slate-100 text-slate-900">
      <header className="sticky top-0 z-10 border-b border-slate-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <div className="flex items-center gap-3">
            <h1 className="text-lg font-bold">YouTube 정보 수집</h1>
            <SourceBadge sourceType={job?.source_type ?? mode} large />
            {job && (
              <span className="text-sm text-slate-600">
                수집 시점 <b className="tabular-nums">{formatDateTime(job.collected_at ?? job.created_at)}</b>
              </span>
            )}
          </div>
          <div className="flex rounded-lg bg-slate-100 p-1 text-sm font-medium" role="tablist">
            {(['live', 'prefetched'] as SourceType[]).map((value) => (
              <button
                key={value}
                type="button"
                role="tab"
                aria-selected={mode === value}
                onClick={() => setMode(value)}
                disabled={running && value !== mode}
                className={`rounded-md px-3 py-1.5 ${
                  mode === value ? 'bg-white shadow-sm' : 'text-slate-600 hover:text-slate-900'
                } disabled:cursor-not-allowed disabled:opacity-50`}
              >
                {SOURCE_LABEL[value]}
              </button>
            ))}
          </div>
        </div>
      </header>

      <main className="mx-auto grid max-w-7xl gap-5 px-4 py-5 sm:px-6">
        {mode === 'live' ? (
          <div className="grid gap-5 lg:grid-cols-[2fr_1fr]">
            <Panel title="수집 조건 설정">
              <JobForm disabled={submitting || running} onSubmit={submit} />
              {submitError && (
                <div className="mt-4 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">
                  수집을 시작하지 못했습니다: {submitError}
                </div>
              )}
            </Panel>
            <JobHistory
              title="오늘 실시간 수집 기록"
              jobs={jobs}
              selectedId={job?.id ?? null}
              onSelect={(selected) => void loadStoredJob(selected)}
            />
          </div>
        ) : (
          <JobHistory
            title="사전 수집 작업 (실제 데이터 시연)"
            jobs={jobs}
            selectedId={job?.id ?? null}
            onSelect={(selected) => void loadStoredJob(selected)}
          />
        )}

        {job && (
          <>
            <ProgressPanel job={job} progress={progress} quota={quota} events={events} streamNote={streamNote} />
            {job.status === 'failed' && mode === 'live' && (
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-300 bg-amber-50 px-5 py-3">
                <span className="text-sm text-amber-900">
                  실시간 수집이 실패했습니다. 사전에 실제로 수집해 둔 데이터로 전환할 수 있습니다.
                </span>
                <button
                  type="button"
                  onClick={() => setMode('prefetched')}
                  className="rounded-lg bg-amber-500 px-4 py-2 text-sm font-semibold text-amber-950 hover:bg-amber-400"
                >
                  실제 데이터 시연으로 전환
                </button>
              </div>
            )}
            <div className="grid gap-5 xl:grid-cols-[minmax(0,1fr)_minmax(0,1.3fr)]">
              <ResultsList items={items} selectedVideoId={selectedVideoId} onSelect={setSelectedVideoId} />
              {selectedGroup ? (
                <ItemDetail group={selectedGroup} />
              ) : (
                <Panel title="항목 상세">
                  <div className="py-8 text-center text-sm text-slate-400">목록에서 항목을 선택하세요.</div>
                </Panel>
              )}
            </div>
          </>
        )}
      </main>
    </div>
  )
}
