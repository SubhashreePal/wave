import { Link } from 'react-router-dom'
import {
  ArrowUpRight,
  BookOpen,
  Braces,
  FolderGit2,
  MessagesSquare,
  ScanLine,
  FlaskConical,
} from 'lucide-react'
export const modules = [
  'Repository',
  'Chat',
  'Review',
  'Fixes',
  'Tests',
  'Learning',
]
export const icons = [
  FolderGit2,
  MessagesSquare,
  ScanLine,
  Braces,
  FlaskConical,
  BookOpen,
]
export function Logo() {
  return (
    <Link to="/" className="brand">
      <img src="/wave.svg" alt="" />
      WAVE
    </Link>
  )
}
export function Launch() {
  return (
    <Link className="primary" to="/app">
      Launch WAVE <ArrowUpRight />
    </Link>
  )
}
const labels: Record<string, string> = {
  queued: 'Waiting to start',
  running: 'In progress',
  partial: 'Completed with limited coverage',
  failed: 'Failed',
  succeeded: 'Completed',
  ready: 'Ready',
  ingest: 'Repository import',
  index: 'Source indexing',
  tests: 'Test generation',
  roadmap: 'Learning roadmap',
  review: 'Code review',
  chat: 'Repository chat',
  fix: 'Patch proposal',
  tool_supported: 'Supported by a static check',
  evidence_supported: 'Supported by source evidence',
  insufficient_evidence: 'Insufficient evidence',
  pending: 'Awaiting your decision',
  valid: 'Validated',
  invalid_structured_response: 'The AI response did not match the required format.',
  invalid_exception_fields: 'The generated exception case had inconsistent values.',
  invalid_result_fields: 'The generated test had no usable expected result.',
  invalid_arguments: 'The generated arguments do not match the selected function.',
  case_count: 'The AI returned an unexpected number of test cases.',
  duplicate_input: 'The AI repeated a test input. No file was created.',
  QUOTA_EXHAUSTED: 'The request budget has been reached.',
  PROVIDER_UNAVAILABLE: 'The AI provider could not complete the request.',
  VALIDATION_ERROR: 'The result did not pass validation.',
  RATE_LIMITED: 'The provider rate limit was reached.',
  indexing: 'Building the search index',
  live_ai_disabled: 'Only static checks ran. AI review was locked.',
}
export function label(value: string | null) {
  if (!value) return ''
  return (
    labels[value] ??
    value.replaceAll('_', ' ').replace(/^./, (s) => s.toUpperCase())
  )
}
export function Code({ text }: { text: string }) {
  return (
    <pre tabIndex={0}>
      {text.split('\n').map((line, i) => (
        <span
          key={i}
          className={
            line.startsWith('+') ? 'add' : line.startsWith('-') ? 'remove' : ''
          }
        >
          {line}
          {'\n'}
        </span>
      ))}
    </pre>
  )
}
export function save(data: Blob, name: string) {
  const a = document.createElement('a')
  a.href = URL.createObjectURL(data)
  a.download = name
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 30000)
}
export function Tabs({
  active,
  select,
}: {
  active: number
  select: (i: number) => void
}) {
  return (
    <nav className="tabs" aria-label="Engineering modules">
      {modules.map((item, i) => {
        const Icon = icons[i]
        return (
          <button
            title={item}
            aria-label={item}
            aria-current={active === i ? 'page' : undefined}
            key={item}
            onClick={() => select(i)}
          >
            <Icon />
            <span>{item}</span>
          </button>
        )
      })}
    </nav>
  )
}
