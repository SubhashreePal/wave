import { useEffect, useState } from 'react'
import {
  QueryClient,
  QueryClientProvider,
  useQuery,
  useQueryClient,
  useMutation,
} from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import {
  PanelLeft,
  LogOut,
  Plus,
  RotateCw,
  Trash2,
  Lock,
  GitBranch,
} from 'lucide-react'
import {
  probe,
  launch,
  Failure,
  request,
  submit,
  useList,
  useResource,
  uuid,
} from './api'
import { Logo, Tabs, modules, Code, label } from './ui'
import { Tools, More, Feedback } from './Tools'
import type {
  SessionInfo,
  JobInfo,
  Revoked,
  Accepted,
  RepositoryInfo,
} from './types'
import './workspace.css'

type IDs = Partial<
  Record<
    | 'repository_id'
    | 'conversation_id'
    | 'review_id'
    | 'patch_id'
    | 'test_id'
    | 'roadmap_id',
    string
  >
>
type State = {
  saved?: Record<string, string[]>
  repo?: string
  snapshot?: string
  job?: string
  history: Record<string, IDs>
}
export type Receipt = IDs & { job_id: string }
const storageKey = 'wave.ids.'
function restore(wid: string): State {
  const state: State = { history: {} }
  try {
    const item = JSON.parse(sessionStorage.getItem(storageKey + wid) || '{}')
    for (const key of ['repo', 'snapshot', 'job'] as const)
      if (uuid.test(item[key])) state[key] = item[key]
    state.saved = {}
    for (const [key, values] of Object.entries(item.saved || {})) {
      if (uuid.test(key.split(':')[0]) && Array.isArray(values))
        state.saved[key] = values.filter(
          (v) => typeof v === 'string' && uuid.test(v),
        )
    }
    for (const [sid, ids] of Object.entries(item.history || {})) {
      if (uuid.test(sid) && ids)
        state.history[sid] = Object.fromEntries(
          Object.entries(ids).filter(
            ([, v]) => typeof v === 'string' && uuid.test(v),
          ),
        )
    }
  } catch {
    return state
  }
  return state
}
function clearStored() {
  for (const key of Object.keys(sessionStorage))
    if (key.startsWith(storageKey)) sessionStorage.removeItem(key)
}
export default function Workspace() {
  const [client] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: { retry: false, refetchOnWindowFocus: false },
          mutations: { retry: false },
        },
      }),
  )
  const [ended, end] = useState(false)
  useEffect(() => {
    const onEnd = () => {
      end(true)
      client.clear()
      clearStored()
    }
    window.addEventListener('session-ended', onEnd)
    return () => window.removeEventListener('session-ended', onEnd)
  }, [client])
  return (
    <QueryClientProvider client={client}>
      {ended ? (
        <main className="gate">
          <Logo />
          <h1>Session ended</h1>
          <p>Your workspace is no longer accessible.</p>
          <button onClick={() => end(false)}>Start a new workspace</button>
        </main>
      ) : (
        <Session />
      )}
    </QueryClientProvider>
  )
}
function Session() {
  const client = useQueryClient()
  const q = useQuery({
    queryKey: ['session'],
    queryFn: async () => {
      const previous = client.getQueryData<SessionInfo>(['session'])
      if (!previous) return launch()
      try {
        const current = await request<SessionInfo>('/sessions/me')
        if (previous.workspace_id !== current.workspace_id)
          window.dispatchEvent(new Event('session-ended'))
        return current
      } catch (error) {
        if (error instanceof Failure && error.status === 401)
          window.dispatchEvent(new Event('session-ended'))
        throw error
      }
    },
    staleTime: Infinity,
  })
  if (!q.data)
    return (
      <main className="gate">
        <Logo />
        <h1>Workspace</h1>
        {q.isPending ? (
          <div role="status" className="skeleton">
            Restoring session…
          </div>
        ) : (
          <>
            <p role="alert">{q.error?.message}</p>
            <button onClick={() => q.refetch()}>Try again</button>
          </>
        )}
        <Link to="/demo">Explore Demo</Link>
      </main>
    )
  return <Dashboard key={q.data.workspace_id} session={q.data} />
}
const terminal = (status: string) =>
  ['failed', 'partial', 'succeeded'].includes(status)
function Job({
  wid,
  id,
  done,
  shownFailure,
}: {
  wid: string
  id: string
  done: () => void
  shownFailure?: string
}) {
  const client = useQueryClient()
  const q = useQuery({
    queryKey: ['job', wid, id],
    queryFn: ({ signal }) =>
      request<JobInfo>('/jobs/' + id, 'GET', undefined, undefined, signal),
    refetchInterval: (q) =>
      q.state.error || terminal(q.state.data?.status || '') ? false : 3000,
  })
  const job = q.data
  useEffect(() => {
    if (job && terminal(job.status)) {
      void client.invalidateQueries({ queryKey: [wid] })
      void client.invalidateQueries({ queryKey: ['session'] })
    }
  }, [client, wid, job])
  if (q.error)
    return (
      <div className="panel">
        <Feedback q={q} />
        <button onClick={done}>Dismiss tracking</button>
      </div>
    )
  if (!job) return <div className="skeleton">Checking job…</div>
  const p = job.progress
  return (
    <div role="status" className="panel">
      <strong>
        {label(job.type)} / {label(job.status)}
      </strong>{' '}
      {!terminal(job.status) && label(job.stage)}
      <details>
        <summary>Job details</summary>
        <code>
          {job.id} · {job.type} · {job.stage} · {job.status}
        </code>
      </details>
      {p && (
        <span>
          {p.completed} {p.total !== null ? 'of ' + p.total : ''} {p.unit}
        </span>
      )}
      {terminal(job.status) ? (
        <button onClick={done}>Dismiss</button>
      ) : (
        <progress
          max={p?.total || 1}
          value={p?.total ? p.completed : undefined}
        />
      )}
      {job.error && job.error.request_id !== shownFailure && (
        <p className="bad">
          {job.error.message} · {job.error.code}
        </p>
      )}
    </div>
  )
}
function Structure({
  data,
  tree,
}: {
  data: Record<string, unknown>
  tree: string[]
}) {
  const counts = (value: unknown) =>
    Object.entries(value ?? {})
      .filter(([, n]) => typeof n === 'number')
      .map(([kind, n]) => String(n) + ' ' + kind)
      .join(', ')
  const roots = [
    ...new Set(
      tree
        .filter((path) => path.includes('/'))
        .map((path) => path.split('/')[0]),
    ),
  ]
  if (!data.languages) return null
  return (
    <p>
      Files by language: {counts(data.languages)}. Symbols:{' '}
      {counts(data.symbols) || 'none detected'}.
      {roots.length
        ? ' Top-level folders: ' +
          roots.slice(0, 8).join(', ') +
          (roots.length > 8 ? '…' : '.')
        : ' Files are at the repository root.'}
      {Array.isArray(data.import_modules) && data.import_modules.length > 0 && (
        <> Imports include {data.import_modules.slice(0, 6).join(', ')}.</>
      )}
    </p>
  )
}
function Dashboard({ session }: { session: SessionInfo }) {
  const wid = session.workspace_id,
    client = useQueryClient()
  useEffect(() => {
    if (!session.live_until) return
    const timer = setTimeout(
      () =>
        client.setQueryData(['session'], {
          ...session,
          live_enabled: false,
          ingestion_allowed: !import.meta.env.PROD,
          live_until: null,
        }),
      Math.max(0, Date.parse(session.live_until) - Date.now()),
    )
    return () => clearTimeout(timer)
  }, [session, client])
  const unlock = useMutation({
    mutationFn: async (form: HTMLFormElement) => {
      const access_code = String(new FormData(form).get('access_code'))
      form.reset()
      return request<SessionInfo>('/sessions/unlock', 'POST', { access_code })
    },
    onSuccess: (data) => client.setQueryData(['session'], data),
  })
  const checks = useMutation({ mutationFn: probe })
  const [state, set] = useState(() => restore(wid))
  const [active, view] = useState(0),
    [compact, collapse] = useState(false)
  const locked = !(session.ingestion_allowed ?? !import.meta.env.PROD)
  const live = session.live_enabled && session.ai_requests_remaining !== 0
  function refresh() {
    void client.invalidateQueries({ queryKey: [wid] })
    void client.invalidateQueries({ queryKey: ['session'] })
  }
  const repos = useList(wid, '/repositories')
  const selected = state.repo || repos.items[0]?.id || ''
  const detail = useQuery({
    queryKey: [wid, 'repository', selected],
    enabled: !!selected,
    queryFn: ({ signal }) =>
      request<RepositoryInfo>(
        '/repositories/' + selected,
        'GET',
        undefined,
        undefined,
        signal,
      ),
  })
  const repo = detail.data
  const snapshots = useList(wid, `/repositories/${selected}/snapshots`, !!repo)
  const sid =
    state.snapshot ||
    repo?.active_snapshot?.id ||
    snapshots.items.reduce<(typeof snapshots.items)[number] | undefined>(
      (latest, item) =>
        !latest || item.created_at > latest.created_at ? item : latest,
      undefined,
    )?.id ||
    ''
  const snap = useResource(wid, `/snapshots/${sid}`, !!repo && !!sid)
  const source = snap.data
  useEffect(() => {
    clearStored()
    sessionStorage.setItem(storageKey + wid, JSON.stringify(state))
  }, [wid, state])
  const action = useMutation({
    mutationFn: (work: () => Promise<void>) => work(),
    onError: (e) => {
      if (
        e instanceof Failure &&
        e.code === 'LIVE_ACCESS_REQUIRED' &&
        session.live_enabled
      )
        client.setQueryData(['session'], {
          ...session,
          live_enabled: false,
          ingestion_allowed: !import.meta.env.PROD,
          live_until: null,
        })
      if (
        e instanceof Failure &&
        ['LIVE_ACCESS_REQUIRED', 'QUOTA_EXHAUSTED'].includes(e.code)
      )
        refresh()
      if (e instanceof Failure && e.status === 409)
        void client.invalidateQueries({ queryKey: [wid] })
    },
  })
  function run(work: () => Promise<void>) {
    if (!action.isPending) action.mutate(work)
  }
  function accepted(a: Accepted) {
    set({
      ...state,
      repo: a.repository_id,
      snapshot: a.snapshot_id,
      job: a.job_id,
    })
    void client.invalidateQueries({ queryKey: [wid] })
  }
  function record({ job_id, ...ids }: Receipt, next: number) {
    const saved = { ...state.saved }
    for (const [kind, id] of Object.entries(ids)) {
      const key = sid + ':' + kind
      saved[key] = [...new Set([id, ...(saved[key] || [])])]
    }
    set({
      ...state,
      saved,
      repo: selected,
      snapshot: sid,
      job: job_id,
      history: {
        ...state.history,
        [sid]: { ...state.history[sid], repository_id: selected, ...ids },
      },
    })
    view(next)
  }
  function choose(id: string) {
    action.reset()
    set({ ...state, repo: id, snapshot: undefined })
    view(0)
  }
  const storageFailure = [repos, detail, snapshots, snap].find(
    (item) => item.error instanceof Failure && item.error.status === 503,
  )
  const resourceKey = (
    [
      undefined,
      'conversation_id',
      undefined,
      'patch_id',
      'test_id',
      'roadmap_id',
    ] as const
  )[active]
  const picker = sid + ':' + resourceKey
  const pending = action.isPending
  return (
    <div className={'desk ' + (compact ? 'compact' : '')}>
      <aside className="rail">
        <Logo />
        <Tabs
          active={active}
          select={(i) => {
            if (!pending) {
              action.reset()
              view(i)
            }
          }}
        />
        <Link to="/demo">Explore Demo ↗</Link>
      </aside>
      <main>
        <header>
          <button
            aria-label="Toggle sidebar"
            aria-expanded={!compact}
            onClick={() => collapse(!compact)}
          >
            <PanelLeft />
          </button>
          <span>Workspace / </span>
          {modules[active]}
          <details className="account">
            <summary>
              <i /> Session
            </summary>
            <div className="panel">
              <code>{wid}</code>
              <p>Anonymous · 24h inactivity limit</p>
              <p>
                Live AI{' '}
                {live
                  ? 'enabled'
                  : session.live_enabled
                    ? 'budget exhausted'
                    : 'locked'}
              </p>
              <button
                onClick={() => checks.mutate()}
                disabled={checks.isPending}
              >
                Check services
              </button>
              {checks.error && <p role="alert">{checks.error.message}</p>}
              {checks.data && <p>{checks.data}</p>}
              <button
                disabled={pending}
                onClick={() => {
                  if (confirm('Delete this workspace and its stored data?'))
                    run(async () => {
                      await request<Revoked>('/sessions/me', 'DELETE')
                      window.dispatchEvent(new Event('session-ended'))
                    })
                }}
              >
                <LogOut /> Delete workspace
              </button>
            </div>
          </details>
        </header>
        <div className="content">
          <div className="flex flex-wrap gap-3 items-center">
            <select
              disabled={pending}
              aria-label="Repository"
              value={selected}
              onChange={(e) => choose(e.target.value)}
            >
              <option value="">Choose repository</option>
              {selected && !repos.items.some((r) => r.id === selected) && (
                <option value={selected}>{repo?.name || selected}</option>
              )}
              {repos.items.map((r) => (
                <option value={r.id} key={r.id}>
                  {r.owner}/{r.name}
                </option>
              ))}
            </select>
            <More q={repos} />
            {repo && (
              <>
                <select
                  disabled={pending}
                  aria-label="Snapshot"
                  value={sid}
                  onChange={(e) =>
                    set({ ...state, repo: selected, snapshot: e.target.value })
                  }
                >
                  {sid && !snapshots.items.some((s) => s.id === sid) && (
                    <option value={sid}>{sid.slice(0, 8)}</option>
                  )}
                  {snapshots.items.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.commit_sha?.slice(0, 9) || s.id.slice(0, 8)} ·{' '}
                      {label(s.status)}
                      {repo.active_snapshot?.id === s.id ? ' · Active' : ''}
                    </option>
                  ))}
                </select>
                <More q={snapshots} />
              </>
            )}
            <button aria-label="Refresh workspace" onClick={refresh}>
              <RotateCw />
            </button>
          </div>
          {storageFailure ? (
            <p role="alert" className="bad">
              {storageFailure.error?.message}{' '}
              <button onClick={refresh}>Refresh workspace data</button>
            </p>
          ) : (
            <>
              <Feedback q={repos} />
              {detail.error && (
                <button onClick={() => choose('')}>
                  Reset repository selection
                </button>
              )}
              {selected && <Feedback q={detail} />}
              {repo && <Feedback q={snapshots} />}
              {sid && repo && <Feedback q={snap} />}
            </>
          )}
          {state.job && (
            <Job
              key={state.job}
              shownFailure={
                active === 0 ? source?.failure?.request_id : undefined
              }
              wid={wid}
              id={state.job}
              done={() => set({ ...state, job: undefined })}
            />
          )}
          {action.error && (
            <p role="alert" className="bad">
              {action.error.message}
            </p>
          )}
          {pending && <p role="status">Sending request…</p>}
          <h1>{active === 0 ? 'Repository overview' : modules[active]}</h1>
          {session.live_enabled ? (
            <p className="notice">
              {live ? (
                <>
                  AI unlocked for this workspace. Selected source excerpts may
                  be sent to Groq.
                  {session.ai_requests_remaining != null && (
                    <>
                      {' '}
                      WAVE requests left today: {session.ai_requests_remaining}.
                      A review can use three.
                    </>
                  )}
                </>
              ) : (
                <>
                  Daily AI budget exhausted. Static review is available. Refresh
                  after 00:00 UTC.
                </>
              )}
            </p>
          ) : session.live_available ? (
            <>
              <form
                onSubmit={(e) => {
                  e.preventDefault()
                  unlock.mutate(e.currentTarget)
                }}
              >
                <label>
                  Demo access code
                  <input
                    required
                    type="password"
                    autoComplete="off"
                    maxLength={256}
                    name="access_code"
                  />
                </label>
                <button disabled={unlock.isPending}>Unlock AI</button>
                <p>
                  Optional. Unlocking allows selected source excerpts to be sent
                  to Groq for analysis. Static review works without a code.
                </p>
              </form>
              {unlock.error && (
                <p className="bad" role="alert">
                  {unlock.error instanceof Failure &&
                  unlock.error.status === 403
                    ? 'Code rejected or access unavailable.'
                    : unlock.error.message}
                </p>
              )}
            </>
          ) : (
            <p className="notice">
              <Lock /> Live AI is disabled on this server. Chat and generation
              require a server grant. Static review works on ready snapshots.{' '}
              <Link to="/demo">Explore sample data ↗</Link>
            </p>
          )}
          <fieldset disabled={pending}>
            {resourceKey && state.saved?.[picker]?.length && (
              <label>
                Saved in this tab{' '}
                <select
                  value={state.history[sid]?.[resourceKey] || ''}
                  onChange={(e) =>
                    set({
                      ...state,
                      history: {
                        ...state.history,
                        [sid]: {
                          ...state.history[sid],
                          [resourceKey]: e.target.value || undefined,
                        },
                      },
                    })
                  }
                >
                  {resourceKey === 'conversation_id' && (
                    <option value="">New conversation</option>
                  )}
                  {state.saved[picker].map((id) => (
                    <option key={id}>{id}</option>
                  ))}
                </select>
              </label>
            )}
            {active === 0 ? (
              <>
                {locked ? (
                  <p>
                    Repository submission and reindexing require a server grant.
                  </p>
                ) : (
                  <form
                    onSubmit={(e) => {
                      e.preventDefault()
                      const url = String(
                        new FormData(e.currentTarget).get('url'),
                      ).trim()
                      run(async () =>
                        accepted(await submit('/repositories', { url })),
                      )
                    }}
                  >
                    <label>
                      Public Python repository
                      <input
                        type="url"
                        name="url"
                        maxLength={256}
                        required
                        pattern="https://github\.com/[A-Za-z0-9_\-]+/[A-Za-z0-9._\-]+/?"
                        placeholder="https://github.com/owner/repository"
                      />
                    </label>
                    <button className="primary">
                      <Plus /> Add repository
                    </button>
                  </form>
                )}
                {!locked && !selected && repos.isSuccess && (
                  <p>No repositories yet. Add a public repository to begin.</p>
                )}
                {repo && (
                  <div className="panel">
                    <h3>
                      <GitBranch /> {repo.owner}/{repo.name}
                    </h3>
                    {source && (
                      <>
                        <code>
                          {source.branch && source.branch + ' · '}
                          {source.commit_sha} · {label(source.status)}
                        </code>
                        <p>
                          {source.semantic_indexed
                            ? 'Semantic index available'
                            : 'No semantic index'}{' '}
                          · {source.tree.length} retained{' '}
                          {source.tree.length === 1 ? 'path' : 'paths'}
                        </p>
                        {source.status === 'failed' && (
                          <p role="alert" className="bad">
                            {source.failure?.message ||
                              'Import failed before indexing completed.'}{' '}
                            Chat and review need a ready snapshot.{' '}
                            {source.failure?.code}
                          </p>
                        )}
                        {source.status === 'ready' && (
                          <>
                            <p>
                              This snapshot is a fixed copy of one commit. Its
                              index makes the source searchable.
                            </p>
                            <button onClick={() => view(2)}>Open review</button>
                            {live && (
                              <button onClick={() => view(1)}>
                                Ask about this code
                              </button>
                            )}
                          </>
                        )}
                        {repo.active_snapshot &&
                          repo.active_snapshot.id !== sid &&
                          source.status === 'ready' && (
                            <p>
                              Viewing a previous snapshot. Select the active
                              snapshot for current results.
                            </p>
                          )}
                        {source.summary && (
                          <Structure data={source.summary} tree={source.tree} />
                        )}
                        <details>
                          <summary>Summary and coverage</summary>
                          <Code
                            text={JSON.stringify(
                              {
                                summary: source.summary,
                                coverage: source.coverage,
                              },
                              null,
                              2,
                            )}
                          />
                        </details>
                        {!!source.summary?.symbol_preview?.length && (
                          <details>
                            <summary>
                              Indexed symbols
                              {source.summary.more_symbols
                                ? ' (first 200)'
                                : ''}
                            </summary>
                            <Code
                              text={source.summary.symbol_preview
                                .map(
                                  (s) => s.path + ' · ' + s.kind + ' ' + s.name,
                                )
                                .join('\n')}
                            />
                          </details>
                        )}
                        <details>
                          <summary>File tree</summary>
                          <Code text={source.tree.join('\n')} />
                        </details>
                      </>
                    )}
                    <div className="flex flex-wrap gap-3">
                      <button
                        disabled={locked}
                        onClick={() =>
                          run(async () =>
                            accepted(
                              await request<Accepted>(
                                '/repositories/' + repo.id + '/reindex',
                                'POST',
                                undefined,
                                crypto.randomUUID(),
                              ),
                            ),
                          )
                        }
                      >
                        Reindex
                      </button>
                      <button
                        className="bad"
                        onClick={() => {
                          if (
                            confirm(
                              'Delete this repository and all associated artifacts?',
                            )
                          )
                            run(async () => {
                              const result = await request<Revoked>(
                                '/repositories/' + repo.id,
                                'DELETE',
                              )
                              const history = Object.fromEntries(
                                Object.entries(state.history).filter(
                                  ([, ids]) =>
                                    ids.repository_id &&
                                    ids.repository_id !== repo.id,
                                ),
                              )
                              const saved = Object.fromEntries(
                                Object.entries(state.saved || {}).filter(
                                  ([key]) => history[key.split(':')[0]],
                                ),
                              )
                              client.removeQueries({ queryKey: [wid] })
                              set({ job: result.job_id, history, saved })
                              await repos.refetch()
                            })
                        }}
                      >
                        <Trash2 /> Delete repository
                      </button>
                    </div>
                  </div>
                )}
              </>
            ) : source ? (
              <Tools
                key={sid}
                {...{ wid, sid, active, record, run, view }}
                ids={state.history[sid] || {}}
                ready={source.status === 'ready'}
                live={live}
                symbols={source.summary?.symbol_preview ?? []}
                sha={source.commit_sha}
                repo={repo!}
              />
            ) : (
              <p>Select a snapshot in Repository to continue.</p>
            )}
          </fieldset>
        </div>
      </main>
    </div>
  )
}
