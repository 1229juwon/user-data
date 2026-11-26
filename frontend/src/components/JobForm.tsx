import { useState, type FormEvent } from 'react'
import { METHOD_LABEL, type CollectionMethod } from '../api'

const METHODS: { value: CollectionMethod; hint: string }[] = [
  { value: 'api', hint: 'YouTube Data API v3 (공식 API)' },
  { value: 'crawl', hint: '검색 결과·시청 페이지 수집 + 페이지 캡처 (작업당 20페이지, 3초 간격)' },
  { value: 'both', hint: 'API로 찾은 영상을 크롤링으로도 수집해 경로별로 저장' },
]

export function JobForm({
  disabled,
  onSubmit,
}: {
  disabled: boolean
  onSubmit: (query: string, maxItems: number, methods: CollectionMethod) => void
}) {
  const [query, setQuery] = useState('')
  const [maxItems, setMaxItems] = useState(10)
  const [methods, setMethods] = useState<CollectionMethod>('api')

  const submit = (event: FormEvent) => {
    event.preventDefault()
    const trimmed = query.trim()
    if (!trimmed || maxItems < 1) return
    onSubmit(trimmed, maxItems, methods)
  }

  return (
    <form onSubmit={submit} className="grid gap-5">
      <label className="grid gap-1.5">
        <span className="text-sm font-medium text-slate-700">수집 조건 (검색어)</span>
        <input
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="검색어를 입력하세요"
          className="rounded-lg border border-slate-300 px-3 py-2 text-base outline-none focus:border-sky-500 focus:ring-2 focus:ring-sky-100"
          disabled={disabled}
        />
      </label>

      <fieldset className="grid gap-1.5">
        <legend className="mb-1.5 text-sm font-medium text-slate-700">수집 방식</legend>
        <div className="grid gap-2 sm:grid-cols-3">
          {METHODS.map((option) => (
            <label
              key={option.value}
              className={`cursor-pointer rounded-lg border px-3 py-2.5 ${
                methods === option.value
                  ? 'border-sky-500 bg-sky-50 ring-2 ring-sky-100'
                  : 'border-slate-200 hover:border-slate-300'
              }`}
            >
              <input
                type="radio"
                name="methods"
                value={option.value}
                checked={methods === option.value}
                onChange={() => setMethods(option.value)}
                className="sr-only"
                disabled={disabled}
              />
              <div className="font-semibold text-slate-800">{METHOD_LABEL[option.value]}</div>
              <div className="mt-0.5 text-xs text-slate-500">{option.hint}</div>
            </label>
          ))}
        </div>
      </fieldset>

      <label className="grid gap-1.5 sm:w-56">
        <span className="text-sm font-medium text-slate-700">수집 건수 상한</span>
        <input
          type="number"
          min={1}
          max={200}
          value={maxItems}
          onChange={(event) => setMaxItems(Number(event.target.value))}
          className="rounded-lg border border-slate-300 px-3 py-2 tabular-nums outline-none focus:border-sky-500 focus:ring-2 focus:ring-sky-100"
          disabled={disabled}
        />
      </label>

      {methods !== 'api' && maxItems > (methods === 'crawl' ? 19 : 20) && (
        <div className="rounded-lg bg-violet-50 px-3 py-2 text-sm text-violet-900">
          크롤링 경로는 작업당 페이지 상한(20페이지) 때문에 최대 {methods === 'crawl' ? '19건(검색 결과 1페이지 + 시청 페이지 19개)' : '20건(시청 페이지 20개)'}까지 수집합니다.
        </div>
      )}

      <div>
        <button
          type="submit"
          disabled={disabled || !query.trim() || maxItems < 1}
          className="rounded-lg bg-sky-600 px-5 py-2.5 font-semibold text-white shadow-sm hover:bg-sky-700 disabled:cursor-not-allowed disabled:bg-slate-300"
        >
          수집 시작
        </button>
      </div>
    </form>
  )
}
