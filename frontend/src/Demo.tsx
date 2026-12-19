import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { motion, useReducedMotion } from 'motion/react'
import {
  ArrowRight,
  Check,
  CircleAlert,
  Download,
  FileCode2,
  FolderOpen,
  GitBranch,
  Pause,
  Play,
  ShieldCheck,
} from 'lucide-react'
import { Code, Launch, Logo, Tabs, modules, save } from './ui'

const source =
  'def mean(values):\n    total = sum(values)\n    return total / len(values)\n'
const diff =
  '--- a/stats.py\n+++ b/stats.py\n@@ -1,3 +1,5 @@\n def mean(values):\n+    if not values:\n+        raise ValueError("Empty input")\n     total = sum(values)\n     return total / len(values)\n'
const tests =
  'import pytest\nfrom stats import mean\n\ndef test_pair():\n    assert mean([2, 4]) == 3\n\ndef test_empty():\n    with pytest.raises(ValueError):\n        mean([])\n'
const files = {
  'stats.py': source,
  'README.md': '# Metrics\nCalculate the arithmetic mean of a list.',
}
const steps = ['Submit', 'Index', 'Analyze', 'Finding', 'Patch', 'Decision']
export function Sample({
  active,
  select,
  stage = 3,
}: {
  active: number
  select: (i: number) => void
  stage?: number
}) {
  const [file, setFile] = useState<keyof typeof files>('stats.py')
  const [asked, ask] = useState(false)
  const [decision, decide] = useState('')
  const [submitted, submit] = useState(stage !== 0)
  const start = stage === 0 && !submitted
  return (
    <motion.div
      key={active + '-' + stage}
      initial={{ opacity: 0, y: 5 }}
      animate={{ opacity: 1, y: 0 }}
      className="sample"
    >
      {active === 0 && (
        <>
          <h3>
            <FolderOpen /> Repository intelligence
          </h3>
          {start ? (
            <>
              <code>wave-labs/metrics</code>
              <button onClick={() => submit(true)}>
                Submit sample <ArrowRight />
              </button>
            </>
          ) : (
            <>
              <p>
                <Check />{' '}
                {stage === 1
                  ? 'Indexing sample source…'
                  : 'Indexed · 2 files · main'}
              </p>
              <div className="flex gap-2 flex-wrap">
                {(Object.keys(files) as Array<keyof typeof files>).map((f) => (
                  <button
                    key={f}
                    aria-pressed={file === f}
                    onClick={() => setFile(f)}
                  >
                    <FileCode2 />
                    {f}
                  </button>
                ))}
              </div>
              <Code text={files[file]} />
            </>
          )}
        </>
      )}
      {active === 1 && (
        <>
          <h3>Ask about metrics</h3>
          <button onClick={() => ask(true)}>
            What happens with an empty list? <ArrowRight />
          </button>
          {asked && (
            <>
              <p>
                The divisor is the length of the list. An empty list raises
                ZeroDivisionError.
              </p>
              <button onClick={() => select(0)}>
                stats.py · L1–3 <FileCode2 />
              </button>
            </>
          )}
        </>
      )}
      {active === 2 && (
        <>
          <h3>
            Code review{' '}
            <span className="tag good">
              {stage === 2 ? 'Analyzing' : 'Completed'}
            </span>
          </h3>
          <div className="flex flex-wrap gap-4">
            {['Bug', 'Security', 'Quality'].map((s) => (
              <small key={s}>
                <ShieldCheck className="good" /> {s} agent
              </small>
            ))}
          </div>
          {stage !== 2 && (
            <div className="finding">
              <strong>
                <CircleAlert className="bad" /> Division by zero on empty input
              </strong>
              <p>
                stats.py · L3 <span className="bad">High</span>
              </p>
              <Code text={'    return total / len(values)'} />
              <button onClick={() => select(3)}>
                Preview fix <ArrowRight />
              </button>
            </div>
          )}
        </>
      )}
      {active === 3 && (
        <>
          <h3>Guard empty input</h3>
          <Code text={diff} />
          <p>Assumes callers expect ValueError for an empty list.</p>
          {stage === 4 ? (
            <button onClick={() => select(4)}>
              Review decision <ArrowRight />
            </button>
          ) : decision ? (
            <p>{decision} in demo only.</p>
          ) : (
            <div className="flex gap-2">
              <button className="primary" onClick={() => decide('Approved')}>
                Approve sample
              </button>
              <button onClick={() => decide('Rejected')}>Reject</button>
            </div>
          )}
        </>
      )}
      {active === 4 && (
        <>
          <h3>
            test_stats.py <span className="tag">not_run</span>
          </h3>
          <p>Assumes the proposed guard is applied.</p>
          <Code text={tests} />
          <button
            onClick={() =>
              save(
                new Blob([tests], { type: 'text/plain' }),
                'test_stats_demo.py',
              )
            }
          >
            <Download /> Sample test
          </button>
        </>
      )}
      {active === 5 && (
        <>
          <h3>01 / Boundary conditions</h3>
          <p>
            Empty collections can turn a valid formula into division by zero.
            Define the precondition before calculating an average.
          </p>
          <button onClick={() => select(2)}>
            Finding · stats.py:3 <ArrowRight />
          </button>
          <details>
            <summary>Practice exercise</summary>Write down the expected outcome
            for zero, one and two elements. Compare exceptions with returning a
            sentinel.
          </details>
        </>
      )}
    </motion.div>
  )
}
export function Preview() {
  const reduce = useReducedMotion()
  const [stage, set] = useState(3)
  const [paused, pause] = useState(false)
  const active = [0, 0, 2, 2, 3, 3][stage]
  const choose = (i: number) => {
    pause(true)
    set(i)
  }
  useEffect(() => {
    if (reduce || paused) return
    const timer = setTimeout(
      () => set((stage + 1) % 6),
      stage === 3 ? 7600 : 3800,
    )
    return () => clearTimeout(timer)
  }, [stage, reduce, paused])
  return (
    <div
      className="window preview"
      onFocus={(e) => {
        if (e.target.matches(':focus-visible')) pause(true)
      }}
    >
      <div className="bar">
        <div className="lights">
          <i />
          <i />
          <i />
        </div>
        <strong>
          <GitBranch /> wave-labs / metrics
        </strong>
        <span className="tag">Demo data</span>
      </div>
      <div className="bodygrid">
        <nav>
          {steps.map((s, i) => (
            <button
              key={s}
              aria-pressed={stage === i}
              onClick={() => choose(i)}
            >
              0{i + 1}　{s}
            </button>
          ))}
        </nav>
        <div onClickCapture={() => pause(true)}>
          <Sample
            key={stage}
            select={(i) => choose(i === 3 ? 4 : i === 4 ? 5 : 3)}
            stage={stage}
            active={active}
          />
        </div>
        <aside>
          <small>WORKFLOW</small>
          {steps.map((s, i) => (
            <p key={s} className={stage === i ? 'accent' : ''}>
              {i < stage ? <Check className="good" /> : <span>○</span>} {s}
            </p>
          ))}
          {!reduce && (
            <button onClick={() => pause(!paused)}>
              {paused ? <Play /> : <Pause />}
              {paused ? 'Play' : 'Pause'}
            </button>
          )}
        </aside>
      </div>
    </div>
  )
}
export function Demo() {
  const [active, select] = useState(0)
  return (
    <div className="wrap">
      <header className="flex items-center justify-between py-6">
        <Logo />
        <Launch />
      </header>
      <main className="studio">
        <Link to="/">← Home</Link>
        <h1>Demo workspace</h1>
        <p>Local sample data · No session or external requests</p>
        <div className="window">
          <div className="bar">
            <GitBranch /> wave-labs / metrics{' '}
            <span className="tag">Demo only</span>
          </div>
          <div className="split">
            <Tabs active={active} select={select} />
            <Sample key={active} active={active} select={select} />
          </div>
        </div>
        <button onClick={() => select((active + 1) % 6)}>
          Next · {modules[(active + 1) % 6]} <ArrowRight />
        </button>
      </main>
    </div>
  )
}
