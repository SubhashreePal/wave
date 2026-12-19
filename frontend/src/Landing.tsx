import { useState } from 'react'
import { Link } from 'react-router-dom'
import { motion } from 'motion/react'
import { ChevronDown, Menu, X, Play, ArrowDownRight } from 'lucide-react'
import Wave from './Wave'
import { Logo, Launch, modules, icons } from './ui'
import { Preview, Sample } from './Demo'

const copy = [
  [
    'Repository intelligence',
    'Navigate a commit-pinned file tree and inspect the code behind a calculation.',
  ],
  [
    'Repository chat',
    'Ask about a specific edge case and follow the answer back to the exact lines.',
  ],
  [
    'Multi-agent review',
    'Compare specialist coverage and inspect the evidence behind each finding.',
  ],
  [
    'Fix generation',
    'Read a focused diff and decide what to accept. Export stays under your control.',
  ],
  [
    'Test generation',
    'Inspect Pytest cases and their assumptions before downloading. WAVE never runs them.',
  ],
  [
    'Learning intelligence',
    'Turn a recurring concern into a practical exercise tied to the original review.',
  ],
]
const process = [
  'Submit a public Python repository.',
  'Index a screened, immutable snapshot.',
  'Explore a symbol and its citations.',
  'Inspect review evidence and coverage.',
  'Consider a patch and its tests.',
  'Practice the underlying concept.',
]
const trust = [
  [
    'Source provenance',
    'Trace evidence to a commit, file and line range. Screening can omit files and reviews can be partial.',
  ],
  [
    'Human approval',
    'Only the exact approved patch can be exported after freshness checks. WAVE never writes to GitHub.',
  ],
  [
    'Workspace isolation',
    'An anonymous HttpOnly cookie scopes workspace access. Sessions expire after 24 hours of inactivity.',
  ],
  [
    'Execution limits',
    'WAVE parses source without executing it. Generated tests are never run here. Review downloads before using them.',
  ],
]
export default function Landing() {
  const [menu, open] = useState(false),
    [drop, toggle] = useState(false),
    [active, select] = useState(0)
  const close = () => {
    open(false)
    toggle(false)
  }
  return (
    <>
      <header
        className="top"
        onKeyDown={(e) => {
          if (e.key === 'Escape') close()
        }}
        onBlur={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget)) close()
        }}
      >
        <div className="wrap">
          <Logo />
          <nav className={menu ? 'links show' : 'links'}>
            <button aria-expanded={drop} onClick={() => toggle(!drop)}>
              Features <ChevronDown size={14} />
            </button>
            {drop && (
              <div className="fly">
                {copy.map(([title], i) => (
                  <a
                    key={title}
                    href="#features"
                    onClick={() => {
                      select(i)
                      close()
                    }}
                  >
                    {title}
                  </a>
                ))}
              </div>
            )}
            <a href="#how" onClick={close}>
              How it works
            </a>
            <a href="#security" onClick={close}>
              Security
            </a>
            <Link to="/demo">Explore Demo</Link>
          </nav>
          <Launch />
          <button
            className="hamb"
            aria-label="Navigation"
            aria-expanded={menu}
            onClick={() => open(!menu)}
          >
            {menu ? <X /> : <Menu />}
          </button>
        </div>
      </header>
      <main>
        <section className="hero">
          <Wave />
          <div className="intro">
            <div className="eyebrow">
              <i /> AI SOFTWARE ENGINEERING AGENT
            </div>
            <h1>
              {['Understand your code.', 'Become a better engineer.'].map(
                (line, i) => (
                  <span key={line}>
                    <motion.b
                      initial={{ y: '100%' }}
                      animate={{ y: 0 }}
                      transition={{
                        duration: 0.64,
                        delay: i * 0.1,
                        ease: [0.22, 1, 0.36, 1],
                      }}
                    >
                      {line}
                    </motion.b>
                  </span>
                ),
              )}
            </h1>
            <p>
              An AI engineering workspace that reviews, explains,
              <br className="desktop" /> fixes and tests your repositories.
            </p>
            <div className="actions">
              <Launch />
              <Link className="secondary" to="/demo">
                <Play size={15} /> Explore Demo
              </Link>
            </div>
          </div>
        </section>
        <div className="wrap">
          <Preview />
          <motion.section
            className="block"
            id="features"
            initial={{ opacity: 0, y: 18 }}
            whileInView={{ opacity: 1, y: 0 }}
            viewport={{ once: true }}
          >
            <small>01 / FEATURES</small>
            <h2>From source to skill.</h2>
            <div className="features">
              <div>
                {copy.map(([title, desc], i) => {
                  const Icon = icons[i]
                  return (
                    <div key={title}>
                      <button
                        aria-expanded={i === active}
                        onClick={() => select(i)}
                      >
                        <Icon />
                        {title}
                      </button>
                      {i === active && <p>{desc}</p>}
                    </div>
                  )
                })}
              </div>
              <div className="window">
                <div className="bar">
                  {modules[active]}
                  <span className="tag">Interactive demo</span>
                </div>
                <Sample key={active} active={active} select={select} />
              </div>
            </div>
          </motion.section>
          <section id="how" className="block">
            <small>02 / HOW IT WORKS</small>
            <h2>One connected workflow.</h2>
            <div className="flow">
              {process.map((s, i) => (
                <motion.div
                  key={s}
                  initial={{ opacity: 0, y: 20 }}
                  whileInView={{ opacity: 1, y: 0 }}
                  transition={{ delay: i * 0.07 }}
                  viewport={{ once: true }}
                >
                  <small>
                    0{i + 1} <ArrowDownRight />
                  </small>
                  {s}
                </motion.div>
              ))}
            </div>
          </section>
          <section id="security" className="block features">
            <div>
              <small>03 / SECURITY</small>
              <h2>
                You stay
                <br /> in control.
              </h2>
            </div>
            <div>
              {trust.map(([title, desc]) => (
                <details key={title}>
                  <summary>{title}</summary>
                  <p>{desc}</p>
                </details>
              ))}
            </div>
          </section>
        </div>
        <section className="close">
          <Wave />
          <div className="relative">
            <h2>Know your code.</h2>
            <Launch />
          </div>
        </section>
      </main>
      <footer className="wrap">
        <Logo />
        <Link to="/demo">Explore Demo</Link>
        <a href="#">Back to top ↑</a>
      </footer>
    </>
  )
}
