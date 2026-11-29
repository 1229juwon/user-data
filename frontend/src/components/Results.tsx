import { useEffect, useState } from 'react'
import { api, formatCount, formatDateTime, type ItemRecord, type SourceType, type VideoDownloadStatus } from '../api'
import { MethodTag, Panel, SourceBadge } from './common'

export interface VideoGroup {
  videoId: string
  records: ItemRecord[]
}

export function groupByVideo(items: ItemRecord[]): VideoGroup[] {
  const groups = new Map<string, ItemRecord[]>()
  for (const item of items) {
    const list = groups.get(item.video_id) ?? []
    list.push(item)
    groups.set(item.video_id, list)
  }
  return [...groups.entries()].map(([videoId, records]) => ({
    videoId,
    records: records.sort((a, b) => a.method.localeCompare(b.method)),
  }))
}

// 목록 요약은 한 경로(첫 레코드, 병행 시 API)의 값만 보여준다. 다른 경로 값으로 채우지 않는다.
function firstValue<K extends keyof ItemRecord>(group: VideoGroup, key: K): ItemRecord[K] | null {
  return group.records[0]?.[key] ?? null
}

function Thumbnail({ src }: { src: string | null }) {
  const [failed, setFailed] = useState(false)
  if (!src || failed) {
    return <div className="h-14 w-24 shrink-0 rounded bg-slate-100" />
  }
  return (
    <img
      src={src}
      alt=""
      loading="lazy"
      onError={() => setFailed(true)}
      className="h-14 w-24 shrink-0 rounded object-cover"
    />
  )
}

export function ResultsList({
  items,
  selectedVideoId,
  onSelect,
}: {
  items: ItemRecord[]
  selectedVideoId: string | null
  onSelect: (videoId: string) => void
}) {
  const groups = groupByVideo(items)
  const okCount = items.filter((item) => item.status === 'ok').length
  return (
    <Panel
      title="수집 결과 목록"
      actions={
        <span className="text-sm tabular-nums text-slate-500">
          영상 {groups.length}개 · 레코드 {items.length}건 (성공 {okCount} / 오류 {items.length - okCount})
        </span>
      }
    >
      {groups.length === 0 ? (
        <div className="py-8 text-center text-sm text-slate-400">수집된 항목이 없습니다.</div>
      ) : (
        <ul className="-mx-2 max-h-[34rem] divide-y divide-slate-100 overflow-auto">
          {groups.map((group) => {
            const hasError = group.records.some((record) => record.status === 'error')
            const selected = group.videoId === selectedVideoId
            return (
              <li key={group.videoId}>
                <button
                  type="button"
                  onClick={() => onSelect(group.videoId)}
                  className={`flex w-full gap-3 rounded-lg px-2 py-2.5 text-left ${
                    selected ? 'bg-sky-50 ring-1 ring-sky-200' : 'hover:bg-slate-50'
                  }`}
                >
                  <Thumbnail src={firstValue(group, 'thumbnail_url')} />
                  <div className="min-w-0 flex-1">
                    <div className="truncate font-medium text-slate-900">
                      {firstValue(group, 'title') ?? <span className="text-slate-400">(제목 없음)</span>}
                    </div>
                    <div className="mt-0.5 truncate text-xs text-slate-500">
                      {firstValue(group, 'channel_title') ?? '—'} · 게시 {formatDateTime(firstValue(group, 'published_at'))}
                    </div>
                    <div className="mt-1 flex flex-wrap items-center gap-1.5">
                      {group.records.map((record) => (
                        <MethodTag key={record.id} method={record.method} />
                      ))}
                      {hasError && (
                        <span className="rounded bg-rose-100 px-1.5 py-0.5 text-xs font-medium text-rose-700">오류 포함</span>
                      )}
                      {group.records.length > 1 && (
                        <span className="text-xs text-slate-400">
                          목록 값: {group.records[0].method === 'api' ? 'API' : '크롤링'}
                        </span>
                      )}
                      <span className="text-xs text-slate-400">{group.videoId}</span>
                    </div>
                  </div>
                </button>
              </li>
            )
          })}
        </ul>
      )}
    </Panel>
  )
}

type FieldKey = keyof ItemRecord

const COMPARE_FIELDS: { key: FieldKey; label: string }[] = [
  { key: 'title', label: '제목' },
  { key: 'channel_title', label: '채널명' },
  { key: 'channel_id', label: '채널 ID' },
  { key: 'published_at', label: '게시 시점' },
  { key: 'view_count', label: '조회수' },
  { key: 'like_count', label: '좋아요 수' },
  { key: 'comment_count', label: '댓글 수' },
  { key: 'platform_ad_label', label: '플랫폼 제공 광고 표시(원본 값)' },
  { key: 'platform_ad_label_source', label: '광고 표시 값 출처' },
  { key: 'thumbnail_url', label: '썸네일 URL' },
  { key: 'description', label: '설명' },
]

function renderValue(key: FieldKey, value: unknown) {
  if (value === null || value === undefined) {
    return <span className="text-slate-400">null (확인 불가)</span>
  }
  if (key === 'platform_ad_label') {
    return <span className="font-mono">{String(value)}</span>
  }
  if (key === 'published_at') return formatDateTime(String(value))
  if (key === 'view_count' || key === 'like_count' || key === 'comment_count') {
    return <span className="tabular-nums">{formatCount(value as number)}</span>
  }
  if (key === 'description') {
    return <div className="max-h-40 overflow-auto whitespace-pre-wrap break-words text-xs">{String(value)}</div>
  }
  return <span className="break-all">{String(value)}</span>
}

function RawJson({ itemId }: { itemId: string }) {
  const [open, setOpen] = useState(false)
  const [state, setState] = useState<{ text: string | null; error: string | null }>({ text: null, error: null })

  useEffect(() => {
    if (!open || state.text !== null) return
    let active = true
    api
      .getRaw(itemId)
      .then((payload) => active && setState({ text: JSON.stringify(payload, null, 2), error: null }))
      .catch((error: Error) => active && setState({ text: null, error: error.message }))
    return () => {
      active = false
    }
  }, [open, itemId, state.text])

  return (
    <div>
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        className="text-sm font-medium text-sky-700 hover:underline"
      >
        {open ? '원본 JSON 닫기' : '원본 JSON 보기'}
      </button>
      {open && (
        <pre className="mt-2 max-h-96 overflow-auto rounded-lg bg-slate-900 p-3 text-xs text-slate-100">
          {state.error ? `불러오기 실패: ${state.error}` : (state.text ?? '불러오는 중…')}
        </pre>
      )}
    </div>
  )
}

function formatBytes(value: number | null): string {
  if (value === null) return '—'
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`
  return `${(value / 1024 / 1024).toFixed(1)} MB`
}

function isToday(value: string): boolean {
  const date = new Date(value)
  const now = new Date()
  return (
    date.getFullYear() === now.getFullYear() &&
    date.getMonth() === now.getMonth() &&
    date.getDate() === now.getDate()
  )
}

// 오늘 받은 파일만 '실시간 실행'으로 보인다. 이전 날짜에 받아 둔 파일(리허설 등)은
// 사전에 실제로 받아 둔 자료이므로 '실제 데이터 시연'으로 보인다 (CLAUDE.md 3장).
function displaySourceType(status: VideoDownloadStatus): SourceType | null {
  if (!status.source_type) return null
  if (status.status === 'done' && status.downloaded_at && !isToday(status.downloaded_at)) return 'prefetched'
  return status.source_type
}

// 영상 파일 다운로드(yt-dlp). 사용자가 버튼을 누를 때만 실행한다.
function VideoDownload({ itemId, videoId }: { itemId: string; videoId: string }) {
  const [status, setStatus] = useState<VideoDownloadStatus | null>(null)
  const [requestError, setRequestError] = useState<string | null>(null)

  useEffect(() => {
    let active = true
    setStatus(null)
    setRequestError(null)
    api
      .getVideoStatus(itemId)
      .then((value) => active && setStatus(value))
      .catch((error: Error) => active && setRequestError(error.message))
    return () => {
      active = false
    }
  }, [itemId])

  useEffect(() => {
    if (status?.status !== 'downloading') return
    const timer = window.setInterval(() => {
      api
        .getVideoStatus(itemId)
        .then(setStatus)
        .catch((error: Error) => setRequestError(error.message))
    }, 2000)
    return () => window.clearInterval(timer)
  }, [itemId, status?.status])

  const start = () => {
    setRequestError(null)
    api
      .startVideoDownload(itemId)
      .then(setStatus)
      .catch((error: Error) => setRequestError(error.message))
  }

  const downloading = status?.status === 'downloading'
  return (
    <div className="rounded-lg border border-slate-200 p-4">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <h4 className="text-sm font-semibold text-slate-800">영상 파일</h4>
        <span className="text-xs text-slate-400">yt-dlp · {videoId}</span>
        {status && displaySourceType(status) ? (
          <SourceBadge sourceType={displaySourceType(status) as SourceType} />
        ) : status?.status === 'done' ? (
          <span className="text-xs text-slate-400">출처 미기록</span>
        ) : null}
        {status?.status !== 'done' && (
          <button
            type="button"
            onClick={start}
            disabled={downloading || status === null}
            className="ml-auto rounded-md bg-sky-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-700 disabled:cursor-not-allowed disabled:bg-slate-300"
          >
            {downloading ? '다운로드 중…' : status?.status === 'error' ? '다시 다운로드' : '영상 다운로드'}
          </button>
        )}
      </div>
      {status?.status === 'none' && (
        <div className="text-sm text-slate-500">
          버튼을 누르면 지금 네트워크로 받아옵니다(실시간 실행). 사전 수집 자료가 아닙니다.
        </div>
      )}
      {downloading && (
        <div className="text-sm tabular-nums text-slate-600">
          다운로드 중 · 경과 {(status?.elapsed_sec ?? 0).toFixed(1)}초
        </div>
      )}
      {status?.status === 'error' && <div className="text-sm text-rose-700">다운로드 실패: {status.error_message}</div>}
      {requestError && <div className="text-sm text-rose-700">요청 실패: {requestError}</div>}
      {status?.status === 'done' && (
        <>
          <dl className="grid grid-cols-[8rem_1fr] gap-x-3 gap-y-1.5 text-sm">
            <dt className="text-slate-500">다운로드 시점</dt>
            <dd className="tabular-nums">
              {formatDateTime(status.downloaded_at)}
              {status.downloaded_at && !isToday(status.downloaded_at) && (
                <span className="ml-2 text-xs font-medium text-amber-700">이전 날짜에 받아 둔 파일</span>
              )}
            </dd>
            <dt className="text-slate-500">파일</dt>
            <dd className="break-all font-mono text-xs">data/videos/{status.file_name}</dd>
            <dt className="text-slate-500">크기 · 포맷</dt>
            <dd className="tabular-nums">
              {formatBytes(status.file_size)} · format {status.format_id ?? '—'}
            </dd>
            <dt className="text-slate-500">소요 시간</dt>
            <dd className="tabular-nums">{status.elapsed_sec !== null ? `${status.elapsed_sec.toFixed(1)}초` : '—'}</dd>
          </dl>
          <video controls preload="metadata" src={api.videoUrl(itemId)} className="mt-3 max-h-80 w-full rounded bg-black" />
          <a href={api.videoUrl(itemId)} download className="mt-2 inline-block text-sm font-medium text-sky-700 hover:underline">
            파일 저장
          </a>
        </>
      )}
    </div>
  )
}

function CollectionRecord({ record }: { record: ItemRecord }) {
  const [captureFailed, setCaptureFailed] = useState(false)
  return (
    <div className="rounded-lg border border-slate-200 p-4">
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <MethodTag method={record.method} />
        <SourceBadge sourceType={record.source_type} />
        <span
          className={`rounded px-1.5 py-0.5 text-xs font-medium ${
            record.status === 'ok' ? 'bg-emerald-100 text-emerald-800' : 'bg-rose-100 text-rose-800'
          }`}
        >
          {record.status === 'ok' ? '성공' : '오류'}
        </span>
      </div>
      <dl className="grid grid-cols-[8rem_1fr] gap-x-3 gap-y-1.5 text-sm">
        <dt className="text-slate-500">URL</dt>
        <dd className="break-all">
          <a href={record.url} target="_blank" rel="noreferrer" className="text-sky-700 hover:underline">
            {record.url}
          </a>
        </dd>
        <dt className="text-slate-500">수집 시점</dt>
        <dd className="tabular-nums">{formatDateTime(record.collected_at)}</dd>
        <dt className="text-slate-500">수집 방식</dt>
        <dd>{record.method === 'api' ? 'YouTube Data API v3' : '크롤링 (Playwright)'}</dd>
        <dt className="text-slate-500">원본 파일</dt>
        <dd className="break-all font-mono text-xs">{record.raw_path ?? '—'}</dd>
        {record.error_message && (
          <>
            <dt className="text-slate-500">오류 내용</dt>
            <dd className="text-rose-700">{record.error_message}</dd>
          </>
        )}
      </dl>
      {record.capture_path && (
        <div className="mt-3">
          <div className="mb-1 text-sm text-slate-500">페이지 캡처</div>
          {captureFailed ? (
            <div className="text-sm text-rose-700">캡처 파일을 불러오지 못했습니다.</div>
          ) : (
            <a href={api.captureUrl(record.id)} target="_blank" rel="noreferrer">
              <img
                src={api.captureUrl(record.id)}
                alt="페이지 캡처"
                onError={() => setCaptureFailed(true)}
                className="max-h-80 rounded border border-slate-200"
              />
            </a>
          )}
        </div>
      )}
      <div className="mt-3">{record.raw_path ? <RawJson itemId={record.id} /> : null}</div>
    </div>
  )
}

export function ItemDetail({ group }: { group: VideoGroup }) {
  const records = group.records
  const sourceTypes = [...new Set(records.map((record) => record.source_type))]
  return (
    <Panel
      title="항목 상세"
      actions={
        <div className="flex gap-1.5">
          {sourceTypes.map((sourceType) => (
            <SourceBadge key={sourceType} sourceType={sourceType} large />
          ))}
        </div>
      }
    >
      <div className="mb-4 text-xs text-slate-500">video_id: <span className="font-mono">{group.videoId}</span></div>
      <div className="overflow-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-slate-200 text-left text-xs text-slate-500">
              <th className="w-44 py-2 pr-3 font-medium">항목</th>
              {records.map((record) => (
                <th key={record.id} className="py-2 pr-3 font-medium">
                  <MethodTag method={record.method} /> 수집 값
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {COMPARE_FIELDS.map(({ key, label }) => {
              const values = records.map((record) => record[key])
              const differs =
                records.length > 1 && new Set(values.map((value) => JSON.stringify(value))).size > 1
              return (
                <tr key={key} className={`border-b border-slate-100 align-top ${differs ? 'bg-amber-50' : ''}`}>
                  <th className="py-2 pr-3 text-left font-normal text-slate-600">
                    {label}
                    {differs && <div className="text-xs font-medium text-amber-700">경로별 값 다름</div>}
                  </th>
                  {records.map((record) => (
                    <td key={record.id} className="py-2 pr-3">
                      {renderValue(key, record[key])}
                    </td>
                  ))}
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>

      <div className="mt-6">
        <VideoDownload itemId={records[0].id} videoId={group.videoId} />
      </div>

      <h3 className="mb-2 mt-6 text-sm font-semibold text-slate-800">수집 기록</h3>
      <div className="grid gap-3">
        {records.map((record) => (
          <CollectionRecord key={record.id} record={record} />
        ))}
      </div>
    </Panel>
  )
}
