import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Download } from 'lucide-react'
import type { Receipt } from './Workspace'
import { request, submit, useResource, useList, uuid } from './api'
import { Code, save, label } from './ui'
import type {
  RepositoryInfo,
  SymbolPreview,
  DecisionResult,
  ReviewInfo,
  Citation,
} from './types'

type Props = {
  wid: string
  sid: string
  active: number
  record: (r: Receipt, next: number) => void
  run: (work: () => Promise<void>) => void
  view: (n: number) => void
  ids: Omit<Receipt, 'job_id'>
  ready: boolean
  live: boolean
  sha: string | null
  repo: RepositoryInfo
  symbols: SymbolPreview[]
}
export function Feedback({
  q,
}: {
  q: { error: Error | null; isLoading: boolean; refetch: () => unknown }
}) {
  if (q.error)
    return (
      <p role="alert" className="bad">
        {q.error.message} <button onClick={() => q.refetch()}>Retry</button>
      </p>
    )
  return q.isLoading ? (
    <div role="status" className="skeleton">
      Loading…
    </div>
  ) : null
}
export function More({
  q,
}: {
  q: { hasNextPage: boolean; isFetching: boolean; fetchNextPage: () => unknown }
}) {
  return q.hasNextPage ? (
    <button disabled={q.isFetching} onClick={() => q.fetchNextPage()}>
      Load more
    </button>
  ) : null
}
function citation(c: Citation, p: Props) {
  const url =
    'https://github.com/' +
    p.repo.owner +
    '/' +
    p.repo.name +
    '/blob/' +
    p.sha +
    '/' +
    c.file_path.split('/').map(encodeURIComponent).join('/') +
    '#L' +
    c.start_line +
    '-L' +
    c.end_line
  return c.snapshot_id === p.sid && c.commit_sha === p.sha && c.url === url
    ? url
    : undefined
}
function Chat(p: Props) {
  const { wid, sid, ids, live, ready, record, run } = p
  const id = ids.conversation_id
  const q = useList(wid, `/conversations/${id}/messages`, !!id)
  return (
    <>
      <Feedback q={q} />
      {q.items.map((m) => (
        <article key={m.id} className="panel">
          <strong>
            {m.role === 'user' ? 'You' : 'WAVE'} {label(m.grounding_status)}
          </strong>
          <p className="whitespace-pre-wrap">{m.answer}</p>
          {m.citations.map((c) => (
            <details key={c.chunk_id}>
              <summary>
                {c.file_path} · L{c.start_line}–{c.end_line}
              </summary>
              <code>
                {c.symbol} · {c.commit_sha}
              </code>{' '}
              <a href={citation(c, p)} target="_blank" rel="noreferrer">
                Pinned source ↗
              </a>
            </details>
          ))}
          <p>{m.warnings.join(' · ')}</p>
        </article>
      ))}
      <More q={q} />
      <form
        onSubmit={(e) => {
          e.preventDefault()
          const form = e.currentTarget,
            question = String(new FormData(form).get('question')).trim()
          if (question)
            run(async () => {
              record(
                await submit('/chat', {
                  snapshot_id: sid,
                  question,
                  conversation_id: id,
                }),
                1,
              )
              form.reset()
            })
        }}
      >
        <label>
          Question about this snapshot
          <textarea
            required
            maxLength={2000}
            name="question"
            disabled={!live || !ready}
          />
        </label>
        <button disabled={!live || !ready}>Ask WAVE</button>
      </form>
    </>
  )
}
function Findings({ p, id }: { p: Props; id: string }) {
  const [severity, filter] = useState(''),
    [category, change] = useState('')
  const q = useList(p.wid, `/reviews/${id}/findings`, true, {
    ...(severity ? { severity } : {}),
    ...(category ? { category } : {}),
  })
  const detail = useQuery({
    queryKey: [p.wid, 'review', id],
    queryFn: ({ signal }) =>
      request<ReviewInfo>(
        '/reviews/' + id,
        'GET',
        undefined,
        undefined,
        signal,
      ),
  })
  const r = detail.data
  return (
    <>
      <Feedback q={detail} />
      {r && (
        <div className="panel">
          <h3>
            {label(r.status)} · {r.findings_count} {r.findings_count === 1 ? 'finding' : 'findings'}
          </h3>
          <p>{r.warnings.map(label).join(' · ')}</p>
          <code>{r.commit_sha}</code>
          <details>
            <summary>Coverage and execution</summary>
            <p>
              Open a finding below to check its source and request a fix for
              supported evidence.
            </p>
            <Code
              text={JSON.stringify(
                {
                  coverage: r.coverage,
                  execution: r.execution,
                  summary: r.summary,
                },
                null,
                2,
              )}
            />
          </details>
          <button
            disabled={
              !['succeeded', 'partial'].includes(r.status) ||
              (!p.live && r.findings_count > 0)
            }
            onClick={() =>
              p.run(async () =>
                p.record(
                  await submit('/learning/roadmaps', { review_id: r.id }),
                  5,
                ),
              )
            }
          >
            Generate roadmap
          </button>
        </div>
      )}
      <select
        aria-label="Severity"
        value={severity}
        onChange={(e) => filter(e.target.value)}
      >
        <option value="">All severities</option>
        {['high', 'medium', 'low', 'info'].map((s) => (
          <option key={s}>{s}</option>
        ))}
      </select>
      <select
        aria-label="Category"
        value={category}
        onChange={(e) => change(e.target.value)}
      >
        <option value="">All categories</option>
        {['bug', 'security', 'quality'].map((s) => (
          <option key={s}>{s}</option>
        ))}
      </select>
      <Feedback q={q} />
      {q.isSuccess && !q.items.length && <p>No matching findings.</p>}
      {q.items.map((f) => (
        <details className="panel" key={f.id}>
          <summary>
            <span className={f.severity}>{f.severity}</span> · {f.title}
          </summary>
          <code>
            {f.id} · {f.file_path}:{f.start_line}–{f.end_line}
          </code>
          <p>
            {f.category} · {f.agent} · {f.confidence} confidence ·{' '}
            {label(f.verification_status)}
          </p>
          <p>
            {f.explanation} {f.impact}
          </p>
          <Code text={f.evidence} />
          <p>{f.recommendation}</p>
          <details>
            <summary>Provenance</summary>
            <Code
              text={JSON.stringify([f.static_rule_ids, f.provenance], null, 2)}
            />
          </details>
          <button
            disabled={
              !p.live ||
              !p.ready ||
              !['evidence_supported', 'tool_supported'].includes(
                f.verification_status,
              )
            }
            onClick={() =>
              p.run(async () =>
                p.record(await submit('/fixes', { finding_id: f.id }), 3),
              )
            }
          >
            Propose fix
          </button>
        </details>
      ))}
      <More q={q} />
    </>
  )
}
function Reviews({
  p,
  selected,
  choose,
}: {
  p: Props
  selected: string
  choose: (id: string) => void
}) {
  const q = useList(p.wid, '/reviews', true, { snapshot_id: p.sid })
  const id = selected || p.ids.review_id || q.items[0]?.id
  return (
    <>
      <button
        disabled={!p.ready}
        onClick={() =>
          p.run(async () => {
            const r = await submit('/reviews', { snapshot_id: p.sid })
            choose(r.review_id)
            p.record(r, 2)
          })
        }
      >
        Start {p.live ? '' : 'static '}review
      </button>
      <Feedback q={q} />
      {q.items.map((r) => (
        <button
          key={r.id}
          aria-pressed={id === r.id}
          onClick={() => choose(r.id)}
        >
          {new Date(r.created_at).toLocaleString()} · {label(r.status)}
        </button>
      ))}
      <More q={q} />
      {id ? (
        <Findings key={id} id={id} p={p} />
      ) : (
        <p>
          Start a review to inspect potential problems. Expand a finding to see
          its evidence and available fixes.
        </p>
      )}
    </>
  )
}
function Patch(p: Props) {
  const id = p.ids.patch_id,
    client = useQueryClient()
  const path = `/fixes/${id}` as const
  const q = useResource(p.wid, path, !!id),
    a = q.data
  if (!id) return <p>Propose a patch from a supported finding in Review.</p>
  if (!a || q.error) return <Feedback q={q} />
  const digest = a.patch_digest
  const valid =
    a.applicability_status === 'valid' &&
    !!digest &&
    /^[a-f0-9]{64}$/.test(digest) &&
    a.snapshot_id === p.sid &&
    a.commit_sha === p.sha &&
    !q.isFetching
  return (
    <div className="panel">
      <h3>
        {label(a.approval_status)} · {label(a.applicability_status)}
      </h3>
      <code>
        Commit {a.commit_sha} · Source {a.source_hash}
      </code>
      <p>{a.explanation}</p>
      <Code text={a.diff || 'No diff available'} />
      <p>{a.warnings.map(label).join(' · ')}</p>
      <Code
        text={JSON.stringify(
          { details: a.details, validation: a.validation },
          null,
          2,
        )}
      />
      <code>SHA-256 {digest}</code>
      {valid &&
        a.approval_status === 'pending' &&
        ['approve', 'reject'].map((action) => (
          <button
            key={action}
            onClick={() =>
              p.run(async () => {
                await request<DecisionResult>(path + '/' + action, 'POST', {
                  patch_digest: digest,
                })
                await client.invalidateQueries({ queryKey: [p.wid, path] })
              })
            }
          >
            {action === 'approve' ? 'Approve exact patch' : 'Reject patch'}
          </button>
        ))}
      {valid && a.approval_status === 'approved' && (
        <button
          onClick={() =>
            p.run(async () =>
              save(
                await request<Blob>(path + '/download'),
                'wave-' + id + '.patch',
              ),
            )
          }
        >
          <Download /> Download patch
        </button>
      )}
    </div>
  )
}
function Tests(p: Props) {
  const [file, setFile] = useState('')
  const candidates = p.symbols.filter(
    (s) => s.path.endsWith('.py') && ['function', 'method'].includes(s.kind),
  )
  const id = p.ids.test_id,
    path = `/tests/${id}` as const
  const q = useResource(p.wid, path, !!id),
    a = q.data
  return (
    <>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          const data = new FormData(e.currentTarget)
          p.run(async () =>
            p.record(
              await submit('/tests', {
                snapshot_id: p.sid,
                file_path: String(data.get('file')),
                symbol_name: String(data.get('symbol')),
              }),
              4,
            ),
          )
        }}
      >
        <label>
          File path
          <input
            required
            maxLength={4096}
            name="file"
            list="paths"
            onChange={(e) => setFile(e.target.value)}
            placeholder="src/stats.py"
          />
        </label>
        <label>
          Function or Class.method
          <input
            key={file}
            required
            list="functions"
            maxLength={512}
            name="symbol"
            placeholder="mean"
          />
        </label>
        <datalist id="paths">
          {[...new Set(candidates.map((s) => s.path))].map((path) => (
            <option key={path} value={path} />
          ))}
        </datalist>
        <datalist id="functions">
          {candidates
            .filter((s) => s.path === file)
            .map((s) => (
              <option key={s.name} value={s.name} />
            ))}
        </datalist>
        <button disabled={!p.live || !p.ready}>Generate Pytest</button>
        {!p.ready && <p>Select a ready snapshot to generate tests.</p>}
      </form>
      <Feedback q={q} />
      {a && (
        <div className="panel">
          <code>
            {a.file_path} · {a.symbol_name} · {a.commit_sha}
          </code>
          <p>
            {label(a.status)} · Syntax {label(a.syntax_status)} · Never executed
            here. Execution {a.execution_status}
          </p>
          <p>Assumptions · {a.assumptions.join(' · ')}</p>
          <p>{a.warnings.map(label).join(' · ')}</p>
          <details>
            <summary>Validation and source</summary>
            <code>
              {a.source_hash} · L{a.start_line}–{a.end_line}
            </code>
            <Code
              text={
                JSON.stringify(a.validation, null, 2) ??
                'Validation unavailable'
              }
            />
          </details>
          <Code text={a.code || 'No code generated'} />
          {a.status === 'generated' &&
            a.syntax_status === 'valid' &&
            a.execution_status === 'not_run' &&
            a.validation &&
            a.snapshot_id === p.sid &&
            a.commit_sha === p.sha &&
            a.test_id === id &&
            a.code && (
              <button
                onClick={() =>
                  p.run(async () =>
                    save(
                      await request<Blob>(path + '/download'),
                      'test_wave_' + id + '.py',
                    ),
                  )
                }
              >
                <Download /> Download test
              </button>
            )}
        </div>
      )}
    </>
  )
}
function Learning({ p, open }: { p: Props; open: (id: string) => void }) {
  const id = p.ids.roadmap_id,
    q = useResource(p.wid, `/learning/roadmaps/${id}`, !!id),
    r = q.data
  if (!id) return <p>Generate a roadmap from a completed review.</p>
  return (
    <>
      <Feedback q={q} />
      {r && (
        <>
          <p>
            {r.status === 'empty'
              ? 'Insufficient supported evidence'
              : label(r.status)}{' '}
            {r.partial_review ? '· Partial review' : ''}{' '}
            {r.warnings.map(label).join(' · ')}
          </p>
          {r.topics.map((t) => (
            <article className="panel" key={t.category}>
              <h3>{t.topic_name}</h3>
              <p>
                Priority {t.priority} · {t.count} {t.count === 1 ? 'finding' : 'findings'}
                {t.recurring.length > 0 && ' · Recurring: ' + t.recurring.join(', ')}
              </p>
              <p>{Object.keys(t.concerns).join(', ')}</p>
              <p>{t.explanation}</p>
              <p>{t.concept}</p>
              <strong>Objective</strong>
              <p>{t.learning_objective}</p>
              <strong>Exercise</strong>
              <p>{t.exercise}</p>
              {t.resource_url?.startsWith('https://') && (
                <a href={t.resource_url} target="_blank" rel="noreferrer">
                  Documentation ↗
                </a>
              )}
              <button onClick={() => open(r.review_id)}>
                View supporting review
              </button>
              <code>{t.supporting_finding_ids.join(', ')}</code>
            </article>
          ))}
        </>
      )}
    </>
  )
}
export function Tools(p: Props) {
  const [selected, choose] = useState('')
  if (!p.ready && p.active < 3)
    return (
      <p>
        This snapshot has no usable search index. Check the import result in
        Repository or select a ready snapshot.
      </p>
    )
  return (
    <>
      {p.active === 1 ? (
        <Chat {...p} />
      ) : p.active === 2 ? (
        <Reviews p={p} selected={selected} choose={choose} />
      ) : p.active === 3 ? (
        <Patch {...p} />
      ) : p.active === 4 ? (
        <Tests {...p} />
      ) : (
        <Learning
          p={p}
          open={(id) => {
            if (uuid.test(id)) {
              choose(id)
              p.view(2)
            }
          }}
        />
      )}
    </>
  )
}
