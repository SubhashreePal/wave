export type Accepted = {
  repository_id: string
  snapshot_id: string
  job_id: string
  status: string
}
export type ChatReceipt = {
  job_id: string
  conversation_id: string
}
export type ChatRequest = {
  snapshot_id: string
  question: string
  conversation_id?: string | null
}
export type DecisionBody = {
  patch_digest: string
}
export type DecisionResult = {
  patch_id: string
  status: 'approved' | 'rejected'
}
export type ErrorResponse = {
  error: ErrorInfo
}
export type ErrorInfo = {
  code: string
  message: string
  retryable: boolean
  request_id: string
  details?: Record<string, unknown>
}
export type FindingPage = {
  items: FindingInfo[]
  next_cursor: string | null
}
export type FindingInfo = {
  id: string
  review_id: string
  snapshot_id: string
  commit_sha: string
  source_file_id: string
  created_at: string
  priority: number
  category: string
  agent: string | null
  title: string
  explanation: string
  impact: string | null
  recommendation: string
  severity: string
  confidence: string
  verification_status: string
  file_path: string
  start_line: number
  end_line: number
  evidence: string
  static_rule_ids: string[]
  provenance: Record<string, unknown>[]
}
export type FixRequest = {
  finding_id: string
}
export type GenerateTests = {
  snapshot_id: string
  file_path: string
  symbol_name: string
}
export type GeneratedResult = {
  snapshot_id: string
  file_path: string
  symbol_name: string
  job_id: string
  test_id: string
  status: string
  commit_sha: string
  source_file_id: string
  source_hash: string
  blob_sha: string
  start_line: number
  end_line: number
  suggested_filename: string
  code: string | null
  syntax_status: string
  execution_status: 'not_run'
  assumptions: string[]
  warnings: string[]
  validation: Record<string, unknown>
}
export type JobInfo = {
  id: string
  created_at: string
  snapshot_id: string | null
  type: string
  status: string
  stage: string | null
  progress: Progress | null
  result: JobResult | null
  error: ErrorInfo | null
}
export type JobResult = {
  type: string
  id: string
}
export type LearnReceipt = {
  job_id: string
  roadmap_id: string
}
export type LearnRequest = {
  review_id: string
}
export type MessagePage = {
  items: ChatMessage[]
  next_cursor: string | null
}
export type ChatMessage = {
  id: string
  created_at: string
  snapshot_id: string
  role: 'user' | 'assistant'
  answer: string
  grounding_status: 'cited' | 'insufficient_evidence' | null
  citations: Citation[]
  warnings: string[]
}
export type Citation = {
  chunk_id: string
  snapshot_id: string
  commit_sha: string
  file_path: string
  symbol: string | null
  start_line: number
  end_line: number
  start_offset: number
  end_offset: number
  url: string
}
export type PatchPreview = {
  id: string
  job_id: string
  finding_id: string
  snapshot_id: string
  commit_sha: string
  source_hash: string
  diff: string | null
  patch_digest: string | null
  explanation: string | null
  approval_status: 'unavailable' | 'pending' | 'approved' | 'rejected'
  applicability_status: 'generating' | 'validating' | 'invalid' | 'valid'
  created_at: string
  validated_at: string | null
  decided_at: string | null
  details: Record<string, unknown>
  validation: Record<string, unknown>
  warnings: string[]
}
export type PatchReceipt = {
  patch_id: string
  job_id: string
}
export type Progress = {
  completed: number
  total: number | null
  unit: string
}
export type Readiness = {
  status: 'ready' | 'unavailable'
  checks: Record<string, unknown>
}
export type RepositoryInfo = {
  id: string
  created_at: string
  owner: string
  name: string
  active_snapshot: SnapshotSummary | null
  coverage: Record<string, unknown> | null
  summary: Record<string, unknown> | null
}
export type RepositoryPage = {
  items: RepositoryInfo[]
  next_cursor: string | null
}
export type ReviewInfo = {
  id: string
  job_id: string
  repository_id: string
  snapshot_id: string
  commit_sha: string
  status: string
  created_at: string
  started_at: string | null
  finished_at: string | null
  findings_count: number
  coverage: Record<string, unknown>
  summary: Record<string, unknown>
  execution: Record<string, unknown>
  warnings: string[]
}
export type ReviewPage = {
  items: ReviewInfo[]
  next_cursor: string | null
}
export type ReviewReceipt = {
  review_id: string
  job_id: string
}
export type ReviewRequest = {
  snapshot_id: string
}
export type Revoked = {
  job_id: string
  status: 'queued'
}
export type RoadmapResult = {
  review_id: string
  id: string
  snapshot_id: string
  job_id: string
  commit_sha: string
  status: string
  partial_review: boolean
  topics: Topic[]
  warnings: string[]
}
export type SessionCreated = {
  workspace_id: string
  expires_at: string
}
export type SessionInfo = {
  workspace_id: string
  expires_at: string
  live_enabled: boolean
  live_available?: boolean
  ai_requests_remaining?: number | null
  ingestion_allowed?: boolean
  live_until?: string | null
}
export type SymbolPreview = { path: string; name: string; kind: string }
export type SnapshotInfo = {
  failure?: ErrorInfo | null
  id: string
  created_at: string
  commit_sha: string | null
  branch: string | null
  semantic_indexed?: boolean
  status: string
  repository_id: string
  coverage: Record<string, unknown> | null
  summary:
    | (Record<string, unknown> & {
        symbol_preview?: SymbolPreview[]
        more_symbols?: boolean
      })
    | null
  tree: string[]
}
export type SnapshotPage = {
  items: SnapshotSummary[]
  next_cursor: string | null
}
export type SnapshotSummary = {
  id: string
  created_at: string
  commit_sha: string | null
  branch: string | null
  semantic_indexed?: boolean
  status: string
}
export type Submission = {
  url: string
}
export type TestsReceipt = {
  job_id: string
  test_id: string
}
export type Topic = {
  category: string
  topic_name: string
  priority: number
  count: number
  supporting_finding_ids: string[]
  concerns: Record<string, unknown>
  recurring: string[]
  explanation: string
  concept: string
  exercise: string
  learning_objective: string
  resource_url: string | null
}
export type Unlock = {
  access_code: string
}
