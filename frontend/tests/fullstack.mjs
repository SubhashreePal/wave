// Explicit Neon integration only. No browser request interception or generated code execution.
import { spawn } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { once } from 'node:events'
import { readFile } from 'node:fs/promises'
import { setTimeout as delay } from 'node:timers/promises'
import { chromium, expect } from '@playwright/test'
import { createServer } from 'vite'
const origin = 'http://127.0.0.1:5183'
const key = randomBytes(32).toString('hex'),
  code = randomBytes(24).toString('hex')
const child = spawn(
  new URL('../../.venv/Scripts/python.exe', import.meta.url).pathname.slice(1),
  ['-m', 'evaluation.browser_fixture'],
  {
    cwd: '..',
    env: {
      ...process.env,
      HF_HUB_OFFLINE: '1',
      WAVE_FIXTURE_KEY: key,
      WAVE_FIXTURE_CODE: code,
    },
    stdio: ['pipe', 'pipe', 'inherit'],
  },
)
const closed = once(child, 'close')
let logs = ''
child.stdout.on('data', (d) => {
  logs += d
  process.stdout.write(d)
})
let server,
  browser,
  stage = 'server startup'
try {
  for (let i = 0; i < 100; i++) {
    if (child.exitCode !== null) throw Error()
    try {
      if (
        (
          await fetch('http://127.0.0.1:8018/health', {
            headers: { 'x-fixture': key },
          })
        ).ok
      )
        break
    } catch {
      /* waiting on cold imports */
    }
    await delay(1000)
  }
  server = await createServer({
    server: {
      port: 5183,
      strictPort: true,
      proxy: {
        '^/(api/v1/|health$|ready$)': {
          target: 'http://127.0.0.1:8018',
          headers: { 'X-Fixture': key },
        },
      },
    },
  })
  await server.listen()
  browser = await chromium.launch({
    channel: process.env.WAVE_BROWSER || 'msedge',
  })
  const page = await browser.newPage()
  page.setDefaultTimeout(60000)
  const button = (name) => page.getByRole('button', { name, exact: true })
  let snapshot, reviewId, jobId
  page.on('response', async (res) => {
    const path = new URL(res.url()).pathname
    if (!path.startsWith('/api/')) return
    if (res.status() >= 400)
      console.log('API', res.status(), path.split('/')[3])
    if (res.status() === 202) {
      const data = await res.json()
      jobId = data.job_id
      if (data.snapshot_id) snapshot = data.snapshot_id
      if (data.review_id) reviewId = data.review_id
    }
    if (path.includes('/jobs/') && res.ok()) {
      const job = await res.json()
      if (['failed', 'partial', 'succeeded'].includes(job.status))
        console.log(job.type, job.status, job.error?.code || '')
    }
  })
  stage = 'session'
  await page.goto(origin + '/app')
  await page.getByLabel('Demo access code').fill('wrong')
  await button('Unlock AI').click()
  await page.getByText(/Code rejected/).waitFor()
  await page.getByLabel('Demo access code').fill(code)
  await button('Unlock AI').click()
  await page.getByText(/AI unlocked/).waitFor()
  await page.reload()
  await page.getByText(/AI unlocked/).waitFor()
  console.log('PASS unlock denial, grant and restoration')
  stage = 'index'
  await page
    .getByPlaceholder('https://github.com/owner/repository')
    .fill('https://github.com/wave-fixture/specialists')
  await button('Add repository').click()
  await button('Ask about this code').waitFor({ timeout: 150000 })
  const other = await browser.newPage()
  await other.goto(origin + '/app')
  await other.getByLabel('Demo access code').waitFor()
  for (const path of ['/snapshots/' + snapshot, '/jobs/' + jobId]) {
    expect((await other.request.get(origin + '/api/v1' + path)).status()).toBe(
      404,
    )
  }
  console.log('PASS indexed, foreign snapshot and job denied')
  stage = 'chat'
  await button('Ask about this code').click()
  await page
    .locator('textarea')
    .fill('How does parse_integer convert text to an integer?')
  await button('Ask WAVE').click()
  await page.locator('article summary').first().click({ timeout: 75000 })
  await expect(page.getByText(/Pinned source/).first()).toHaveAttribute(
    'href',
    /^https:\/\/github.com\/wave-fixture\/specialists\/blob\/[a-f0-9]{40}\/expressions.py#L/,
    { timeout: 10000 },
  )
  console.log('PASS cited chat')
  stage = 'review'
  await button('Review').click()
  await button('Start review').click()
  await page
    .locator('summary')
    .filter({ hasText: 'high' })
    .first()
    .click({ timeout: 120000 })
  const report = await (
    await page.request.get(origin + '/api/v1/reviews/' + reviewId)
  ).json()
  expect(report.findings_count).toBe(3)
  expect(Object.keys(report.execution.agents).sort()).toEqual([
    'bug',
    'quality',
    'security',
  ])
  console.log('PASS review', report.findings_count)
  stage = 'patch'
  await page.getByText('Propose fix').filter({ visible: true }).first().click()
  await button('Approve exact patch').waitFor()
  expect(await button('Download patch').count()).toBe(0)
  await button('Approve exact patch').click()
  stage = 'patch download'
  async function download(name, pattern) {
    const file = page.waitForEvent('download')
    const delivered = page.waitForResponse(
      (r) =>
        r.url().startsWith(origin + '/api/v1/') &&
        r.url().endsWith('/download'),
    )
    await button(name).click()
    const d = await file
    expect(await readFile(await d.path(), 'utf8')).toMatch(pattern)
    const artifact = await delivered
    expect(artifact.status()).toBe(200)
    expect((await other.request.get(artifact.url())).status()).toBe(404)
  }
  await download('Download patch', /ast\.literal_eval/)
  console.log('PASS approval and scoped patch download')
  stage = 'tests'
  await button('Tests').click()
  await page.getByLabel('File path').fill('expressions.py')
  await page.getByLabel('Function or Class.method').fill('parse_integer')
  await button('Generate Pytest').click()
  await download('Download test', /pytest\.raises\(ValueError\)/)
  await page.getByText(/Execution not_run/).waitFor()
  console.log('PASS unexecuted test download')
  stage = 'roadmap'
  await button('Review').click()
  await button('Generate roadmap').click()
  await page.getByText('Secure coding', { exact: true }).waitFor()
  const facts = await (
    await page.request.get(
      origin + '/api/v1/reviews/' + reviewId + '/findings?category=security',
    )
  ).json()
  await expect(page.locator('article code').first()).toContainText(
    facts.items[0].id,
  )
  await button('View supporting review').first().click()
  await page
    .getByText(/3 findings/)
    .first()
    .waitFor()
  console.log('PASS linked roadmap')
  stage = 'budget guard'
  await button('Tests').click()
  await page.getByLabel('File path').fill('expressions.py')
  await page.getByLabel('Function or Class.method').fill('parse_integer')
  await page.getByText(/Daily AI budget exhausted/).waitFor()
  await expect(button('Generate Pytest')).toBeDisabled()
  console.log('PASS exhausted budget visible, eighth request disabled')
  stage = 'deletion'
  for (const tab of [other, page]) {
    tab.on('dialog', (d) => d.accept())
    await tab.locator('.account summary').click()
    await tab.getByText('Delete workspace').click()
    await tab.getByText('Session ended').waitFor()
  }
  stage = 'cleanup'
} catch {
  console.error('Full-stack verification failed at', stage)
  process.exitCode = 1
} finally {
  child.stdin.end('stop\n')
  await browser?.close()
  await server?.close()

  await closed
  if (
    !logs.includes('Removed private verification schema') ||
    !logs.includes('Scoped cleanup verified') ||
    !logs.includes('Simulated SQL totals 7 700')
  )
    process.exitCode = 1
}
