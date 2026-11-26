import type { ReactNode } from 'react'
import { SOURCE_LABEL, type SourceType } from '../api'

export function SourceBadge({
  sourceType,
  large = false,
}: {
  sourceType: SourceType
  large?: boolean
}) {
  const tone =
    sourceType === 'live'
      ? 'bg-emerald-600 text-white ring-emerald-700'
      : 'bg-amber-400 text-amber-950 ring-amber-500'
  const size = large ? 'px-4 py-1.5 text-base' : 'px-2.5 py-0.5 text-xs'
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full font-semibold ring-1 ${tone} ${size}`}
      data-source-type={sourceType}
    >
      <span
        className={`inline-block rounded-full bg-current ${large ? 'h-2 w-2' : 'h-1.5 w-1.5'}`}
        aria-hidden
      />
      {SOURCE_LABEL[sourceType]}
    </span>
  )
}

export function MethodTag({ method }: { method: 'api' | 'crawl' }) {
  const tone =
    method === 'api'
      ? 'bg-sky-100 text-sky-800 ring-sky-200'
      : 'bg-violet-100 text-violet-800 ring-violet-200'
  return (
    <span className={`rounded px-1.5 py-0.5 text-xs font-medium ring-1 ${tone}`}>
      {method === 'api' ? 'API' : '크롤링'}
    </span>
  )
}

export function Panel({
  title,
  actions,
  children,
}: {
  title: string
  actions?: ReactNode
  children: ReactNode
}) {
  return (
    <section className="rounded-xl border border-slate-200 bg-white shadow-sm">
      <header className="flex items-center justify-between gap-3 border-b border-slate-100 px-5 py-3">
        <h2 className="text-base font-semibold text-slate-800">{title}</h2>
        {actions}
      </header>
      <div className="p-5">{children}</div>
    </section>
  )
}

export function Stat({
  label,
  value,
  tone = 'text-slate-900',
}: {
  label: string
  value: ReactNode
  tone?: string
}) {
  return (
    <div className="rounded-lg bg-slate-50 px-4 py-3">
      <div className="text-xs text-slate-500">{label}</div>
      <div className={`mt-1 text-2xl font-semibold tabular-nums ${tone}`}>{value}</div>
    </div>
  )
}
