import { Code, Info, Pin, Save, Search, SlidersHorizontal, Sparkles, X } from 'lucide-react'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link, useSearchParams } from 'react-router'

import { isNetworkError } from '@/api/client'
import { useAsk, useAskExamples, useCreateReport, useRunQuery, type AskResponse } from '@/api/ask'
import type { QueryResult } from '@/api/reports'
import { Button } from '@/components/ui/button'
import { Card, EmptyState, Input, PageHeader } from '@/components/ui/field'
import { chartFor } from '@/features/analysis/result'
import { Kpis, ResultView } from '@/features/analysis/ResultView'
import { useSSD, useWorkspace } from '@/features/workspace/context'
import { canSaveReports } from '@/lib/roles'

import { QueryBuilder } from './QueryBuilder'
import { chips, type Ast } from './query'

type Answer = { question: string; interpretation: string; substitution?: string | null; title: string; chart: string; query: Ast; result: QueryResult }

function errorText(error: unknown): string {
  if (isNetworkError(error)) return 'Ask needs a connection. Try again when you are back online.'
  return error instanceof Error ? error.message : 'Something went wrong. Try again.'
}

/** The interpretation strip: exactly what was computed, as chips in AI teal. */
function Interpretation({ ast, onChange, onEdit }: { ast: Ast; onChange: (ast: Ast) => void; onEdit: () => void }) {
  const ssd = useSSD()
  return (
    <div className="flex flex-wrap items-center gap-2" aria-label="What we computed">
      <Sparkles className="size-4 text-ai" aria-hidden />
      {chips(ssd, ast).map((chip) => (
        <span key={chip.key} className="inline-flex items-center gap-1 rounded-full border border-ai/30 bg-ai-soft px-3 py-1 text-sm text-ink">
          {chip.label}
          {chip.remove && (
            <button type="button" aria-label={`Remove ${chip.label}`} className="text-text-secondary hover:text-ink" onClick={() => onChange(chip.remove!())}>
              <X className="size-3.5" />
            </button>
          )}
        </span>
      ))}
      <Button variant="ghost" size="sm" onClick={onEdit}>
        <SlidersHorizontal /> Change
      </Button>
    </div>
  )
}

function SaveActions({ answer }: { answer: Answer }) {
  const { workspace } = useWorkspace()
  const create = useCreateReport(workspace.id)
  const [title, setTitle] = useState(answer.title || answer.question)
  const [saved, setSaved] = useState<{ id: string; pinned: boolean } | null>(null)
  if (!canSaveReports(workspace.role)) return null
  const save = (pinned: boolean) =>
    create.mutate(
      { title: title.slice(0, 120) || 'My report', description: answer.question.slice(0, 300), query: answer.query, chart: answer.chart as never, pinned },
      { onSuccess: (report) => setSaved({ id: report.id, pinned }) },
    )
  if (saved) {
    return (
      <p className="text-sm text-text-secondary">
        Saved{saved.pinned ? ' and pinned to Home' : ''}.{' '}
        <Link to={`/w/${workspace.slug}/reports/${saved.id}`} className="font-medium text-primary hover:underline">
          Open the report
        </Link>
      </p>
    )
  }
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Input aria-label="Report title" value={title} onChange={(e) => setTitle(e.target.value)} className="max-w-xs" />
      <Button variant="outline" size="sm" disabled={create.isPending} onClick={() => save(false)}>
        <Save /> Save as report
      </Button>
      <Button variant="outline" size="sm" disabled={create.isPending} onClick={() => save(true)}>
        <Pin /> Pin to Home
      </Button>
      {create.error && <p className="text-sm text-danger">{errorText(create.error)}</p>}
    </div>
  )
}

/** Ask (spec section 19): a question box, the interpretation strip, the answer and the builder. */
export function AskPage() {
  const { workspace, tables } = useWorkspace()
  const ssd = useSSD()
  const [params, setParams] = useSearchParams()
  const [question, setQuestion] = useState(params.get('q') ?? '')
  const [response, setResponse] = useState<AskResponse | null>(null)
  const [answer, setAnswer] = useState<Answer | null>(null)
  const [building, setBuilding] = useState(false)
  const [draft, setDraft] = useState<Ast>({ table: tables[0]?.id ?? ssd.tables[0].id, measures: [{ agg: 'count' }] })
  const [technical, setTechnical] = useState(false)
  const ask = useAsk(workspace.id)
  const run = useRunQuery(workspace.id)
  const examples = useAskExamples(workspace.id)
  // A question from the top bar arrives as ?q=...&go=1 and is asked straight away.
  const asked = useRef('')
  useEffect(() => {
    const q = params.get('q')
    if (params.get('go') && q && asked.current !== q) {
      asked.current = q
      submit(q)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [params])

  function submit(text: string) {
    const q = text.trim()
    if (!q) return
    setQuestion(q)
    setParams({ q }, { replace: true })
    setBuilding(false)
    ask.mutate(q, {
      onSuccess: (res) => {
        setResponse(res)
        if (res.outcome === 'answer' && res.query && res.result) {
          setAnswer({ question: q, interpretation: res.interpretation, substitution: res.substitution, title: res.title, chart: res.chart, query: res.query as Ast, result: res.result })
          setDraft(res.query as Ast)
        } else {
          setAnswer(null)
        }
      },
    })
  }

  function rerun(ast: Ast) {
    setDraft(ast)
    run.mutate(ast, {
      onSuccess: (result) =>
        setAnswer((prev) => ({
          question: prev?.question ?? 'Built with the query builder',
          interpretation: '',
          title: prev?.title ?? 'My report',
          chart: prev?.chart ?? 'auto',
          query: ast,
          result,
        })),
    })
  }

  const onSubmit = (e: FormEvent) => {
    e.preventDefault()
    submit(question)
  }

  return (
    <div className="flex flex-col gap-6">
      <PageHeader title="Ask" description="Ask about your business in plain words. We show exactly what we computed." />
      <form onSubmit={onSubmit} className="flex gap-2" role="search">
        <Input
          aria-label="Your question"
          placeholder="Who owes me the most?"
          value={question}
          maxLength={300}
          onChange={(e) => setQuestion(e.target.value)}
          className="h-11 flex-1 text-base"
        />
        <Button type="submit" className="h-11" disabled={ask.isPending || !question.trim()}>
          <Search /> {ask.isPending ? 'Working it out…' : 'Ask'}
        </Button>
      </form>

      {!response && !answer && !ask.isPending && (
        <div className="flex flex-wrap gap-2" aria-label="Example questions">
          {(examples.data?.examples ?? []).map((ex) => (
            <button key={ex} type="button" onClick={() => submit(ex)} className="rounded-full border bg-surface px-3 py-1.5 text-sm hover:border-ai hover:text-ai">
              {ex}
            </button>
          ))}
          <Button variant="ghost" size="sm" onClick={() => setBuilding(true)}>
            <SlidersHorizontal /> Or build a question
          </Button>
        </div>
      )}

      {ask.error && <EmptyState title="We couldn't answer that">{errorText(ask.error)}</EmptyState>}

      {response?.outcome === 'clarify' && !answer && (
        <Card className="flex flex-col gap-3 border-l-4 border-l-ai p-4">
          <p className="font-medium">{response.clarify_question}</p>
          <div className="flex flex-wrap gap-2">
            {response.options.map((o) => (
              <Button key={o} variant="outline" onClick={() => submit(o)}>
                {o}
              </Button>
            ))}
          </div>
        </Card>
      )}

      {response?.outcome === 'cannot_answer' && !answer && (
        <Card className="flex flex-col gap-2 p-4">
          <p className="font-medium">{response.message}</p>
          <p className="text-sm text-text-secondary">
            Ask about your {tables.map((t) => t.label.toLowerCase()).join(', ')}, or{' '}
            <button type="button" className="text-primary underline" onClick={() => setBuilding(true)}>
              build the question yourself
            </button>
            .
          </p>
        </Card>
      )}

      {answer && (
        <section aria-label="Answer" className="flex flex-col gap-4">
          {answer.interpretation && <p className="text-text-secondary">{answer.interpretation}</p>}
          {answer.substitution && (
            <p role="note" className="flex items-start gap-2 rounded-md border border-warning/40 bg-warning/10 p-3 text-sm text-warning-text">
              <Info className="mt-0.5 size-4 shrink-0" aria-hidden="true" /> {answer.substitution}
            </p>
          )}
          <Interpretation ast={answer.query} onChange={rerun} onEdit={() => setBuilding(!building)} />
          {run.error && <p className="text-sm text-danger">{errorText(run.error)}</p>}
          {chartFor(answer.result, answer.chart) === 'number' ? (
            <Kpis totals={answer.result} />
          ) : (
            <ResultView result={answer.result} chart={answer.chart} ast={answer.query} />
          )}
          <SaveActions key={JSON.stringify(answer.query)} answer={answer} />
          <div>
            <Button variant="ghost" size="sm" aria-expanded={technical} onClick={() => setTechnical(!technical)}>
              <Code /> {technical ? 'Hide the query' : 'Show the query'}
            </Button>
            {technical && <pre className="mt-2 overflow-x-auto rounded-md bg-canvas p-3 text-xs">{JSON.stringify(answer.query, null, 2)}</pre>}
          </div>
        </section>
      )}

      {building && (
        <section aria-label="Query builder" className="flex flex-col gap-3">
          <QueryBuilder ssd={ssd} tables={tables} value={draft} onChange={setDraft} />
          <Button className="self-start" disabled={run.isPending} onClick={() => rerun(draft)}>
            {run.isPending ? 'Running…' : 'Show the answer'}
          </Button>
        </section>
      )}
    </div>
  )
}
