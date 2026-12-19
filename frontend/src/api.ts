import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import type * as T from './types'

export class Failure extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public retryAfter: number = 0,
  ) {
    super(message)
  }
}
export const uuid = /^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i
type Paths = {
  '/sessions/me': T.SessionInfo
  '/repositories': T.RepositoryPage
  '/reviews': T.ReviewPage
  [path: `/repositories/${string}/snapshots`]: T.SnapshotPage
  [path: `/snapshots/${string}`]: T.SnapshotInfo
  [path: `/jobs/${string}`]: T.JobInfo
  [path: `/conversations/${string}/messages`]: T.MessagePage
  [path: `/reviews/${string}/findings`]: T.FindingPage
  [path: `/fixes/${string}`]: T.PatchPreview
  [path: `/tests/${string}`]: T.GeneratedResult
  [path: `/learning/roadmaps/${string}`]: T.RoadmapResult
}
type Actions = {
  '/repositories': [T.Submission, T.Accepted]
  '/reviews': [T.ReviewRequest, T.ReviewReceipt]
  '/chat': [T.ChatRequest, T.ChatReceipt]
  '/fixes': [T.FixRequest, T.PatchReceipt]
  '/tests': [T.GenerateTests, T.TestsReceipt]
  '/learning/roadmaps': [T.LearnRequest, T.LearnReceipt]
}
// Authenticated reads refresh the same locked session row. Queue them here
// instead of occupying both database connections while waiting for that row.
let reads = Promise.resolve()
export async function request<T>(
  path: string,
  method = 'GET',
  body?: unknown,
  key?: string,
  signal?: AbortSignal,
): Promise<T> {
  if (method !== 'GET' || path.endsWith('/download'))
    return send<T>(path, method, body, key, signal)
  const pending = reads.then(() => {
    signal?.throwIfAborted()
    return send<T>(path, method, body, key, signal)
  })
  reads = pending.then(
    () => undefined,
    () => undefined,
  )
  return pending
}
async function send<T>(
  path: string,
  method = 'GET',
  body?: unknown,
  key?: string,
  signal?: AbortSignal,
): Promise<T> {
  const headers = new Headers()
  if (body !== undefined) headers.set('Content-Type', 'application/json')
  if (key) headers.set('Idempotency-Key', key)
  const res = await fetch('/api/v1' + path, {
    method,
    headers,
    signal,
    body: JSON.stringify(body),
    credentials: 'include',
    cache: 'no-store',
    redirect: 'error',
  })
  const type = res.headers.get('content-type') || ''
  if (!res.ok) {
    const err: T.ErrorInfo | undefined = await res
      .json()
      .then((v) => v.error)
      .catch(() => undefined)
    const retry = Number(res.headers.get('Retry-After')) || 0
    if (
      res.status === 401 &&
      (path !== '/sessions/me' ||
        method === 'DELETE' ||
        err?.code === 'SESSION_EXPIRED')
    )
      window.dispatchEvent(new Event('session-ended'))
    throw new Failure(
      res.status,
      err?.code || 'HTTP',
      (err?.message || 'Service unavailable (' + res.status + ')') +
        (retry ? ' Retry after ' + retry + ' seconds.' : '') +
        (err?.request_id ? ' Reference ' + err.request_id : ''),
      retry,
    )
  }
  if (path.endsWith('/download')) {
    if (
      !type.startsWith(
        path.startsWith('/tests/') ? 'text/plain' : 'text/x-diff',
      )
    )
      throw Error('Unexpected file format')
    return (await res.blob()) as T
  }
  if (!type.includes('application/json'))
    throw Error('Unexpected response. Check the backend proxy.')
  return res.json()
}
export const submit = <P extends keyof Actions>(
  path: P,
  body: Actions[P][0],
  key = crypto.randomUUID(),
) => request<Actions[P][1]>(path, 'POST', body, key)
export function useResource<P extends keyof Paths>(
  wid: string,
  path: P,
  enabled = true,
) {
  return useQuery({
    queryKey: [wid, path],
    enabled,
    queryFn: ({ signal }) =>
      request<Paths[P]>(path, 'GET', undefined, undefined, signal),
  })
}
type ListPath =
  | '/repositories'
  | '/reviews'
  | `/repositories/${string}/snapshots`
  | `/reviews/${string}/findings`
  | `/conversations/${string}/messages`
export function useList<P extends ListPath>(
  wid: string,
  path: P,
  enabled = true,
  params: Record<string, string> = {},
) {
  const result = useInfiniteQuery({
    queryKey: [wid, path, params],
    enabled,
    initialPageParam: '',
    queryFn: ({ pageParam, signal }) => {
      const search = new URLSearchParams(params)
      if (pageParam) search.set('cursor', pageParam)
      return request<Paths[P]>(
        path + (search.size ? '?' + search : ''),
        'GET',
        undefined,
        undefined,
        signal,
      )
    },
    getNextPageParam: (last) => last.next_cursor,
  })
  return {
    ...result,
    items:
      result.data?.pages.flatMap(
        (p) => p.items as Paths[P]['items'][number][],
      ) || [],
  }
}
export async function probe() {
  const [health, ready] = await Promise.all(
    ['/health', '/ready'].map((path) =>
      fetch(path, { cache: 'no-store', redirect: 'error' }),
    ),
  )
  if (!health.ok || ![200, 503].includes(ready.status))
    throw Error('Unable to check services')
  const data: T.Readiness = await ready.json()
  return [
    'API: ' + (await health.json()).status,
    ...Object.entries(data.checks).map(
      ([name, status]) => name + ': ' + status,
    ),
  ].join(' · ')
}
export async function launch() {
  try {
    return await request<T.SessionInfo>('/sessions/me')
  } catch (e) {
    if (!(
      e instanceof Failure &&
      e.status === 401 &&
      e.code === 'SESSION_REQUIRED'
    ))
      throw e
    await request<T.SessionCreated>('/sessions', 'POST')
    return request<T.SessionInfo>('/sessions/me')
  }
}
