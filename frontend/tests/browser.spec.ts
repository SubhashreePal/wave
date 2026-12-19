import { test, expect, type Page } from '@playwright/test'
const wid = '12345678-1234-1234-1234-123456789abc'
const sha = 'a'.repeat(40)
const session = { workspace_id: wid, live_enabled: false }
const snapshot = {
  id: wid,
  status: 'ready',
  commit_sha: sha,
  tree: ['stats.py'],
  semantic_indexed: true,
}
const repo = {
  id: wid,
  owner: 'sample',
  name: 'metrics',
  active_snapshot: snapshot,
}
const list = (...items: unknown[]) => ({ items, next_cursor: null })
test('quota refresh and snapshot symbol suggestions', async ({ page }) => {
  let slots = 0
  const detail = {
    ...snapshot,
    summary: {
      languages: { Python: 1 },
      symbols: { function: 1 },
      symbol_preview: [{ path: 'stats.py', kind: 'function', name: 'mean' }],
    },
  }
  await page.route('**/api/**', (route) => {
    const path = new URL(route.request().url()).pathname.slice(7)
    return route.fulfill({
      json:
        path === '/sessions/me'
          ? {
              ...session,
              live_enabled: true,
              ai_requests_remaining: slots,
              ingestion_allowed: true,
            }
          : path === '/repositories'
            ? list(repo)
            : path.endsWith('/snapshots')
              ? list(snapshot)
              : path.startsWith('/snapshots/')
                ? detail
                : repo,
    })
  })
  await page.goto('/app')
  await expect(page.getByText(/Daily AI budget exhausted/)).toBeVisible()
  await page.getByText('Indexed symbols').click()
  await expect(page.getByText('stats.py · function mean')).toBeVisible()
  await page.getByRole('button', { name: 'Tests', exact: true }).click()
  const generate = page.getByRole('button', { name: 'Generate Pytest' })
  await expect(generate).toBeDisabled()
  slots = 2
  await page.getByLabel('Refresh workspace').click()
  await expect(generate).toBeEnabled()
  await page.getByLabel('File path').fill('stats.py')
  await expect(page.locator('#functions option')).toHaveAttribute(
    'value',
    'mean',
  )
})
async function check(page: Page) {
  await expect
    .poll(() =>
      page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
    )
    .toBeLessThanOrEqual(0)
}
for (const width of [375, 768, 1024, 1440]) {
  test('responsive demo and workspace ' + width, async ({ page }) => {
    await page.setViewportSize({ width, height: 940 })
    await page.emulateMedia({ reducedMotion: 'reduce' })
    let calls = 0
    await page.route('**/api/**', (route) => {
      calls++
      const path = new URL(route.request().url()).pathname.slice(7)
      return route.fulfill({
        json:
          path === '/sessions/me'
            ? session
            : path === '/repositories'
              ? list(repo)
              : path.endsWith('/snapshots')
                ? list(snapshot)
                : path.startsWith('/snapshots/')
                  ? snapshot
                  : repo,
      })
    })
    await page.goto('/')
    await page.evaluate(() => document.fonts.ready)
    await page.waitForTimeout(700)
    await check(page)
    await page.screenshot({ path: 'test-results/home-' + width + '.png' })
    if (width <= 800) {
      await page.getByLabel('Navigation').focus()
      await page.keyboard.press('Enter')
      await expect(
        page.getByText('How it works', { exact: true }),
      ).toBeVisible()
      await page.keyboard.press('Escape')
    }
    await page.locator('.actions').getByText('Explore Demo').click()
    await page.getByRole('button', { name: 'Chat', exact: true }).click()
    await page.getByText('What happens', { exact: false }).click()
    await page.getByText('stats.py · L1–3').click()
    await expect(page.locator('pre')).toContainText('def mean')
    for (const name of ['Review', 'Fixes', 'Tests', 'Learning']) {
      await page.getByRole('button', { name, exact: true }).click()
      await check(page)
    }
    expect(calls).toBe(0)
    await page.getByText('Launch WAVE').click()
    await expect(page.getByText(/1 retained path/)).toBeVisible()
    await check(page)
    if (width > 800)
      expect(
        await page
          .getByRole('button', { name: 'Learning' })
          .evaluate(
            (b) =>
              b.getBoundingClientRect().right <=
              b.closest('aside')!.getBoundingClientRect().right,
          ),
      ).toBeTruthy()
    await page.screenshot({ path: 'test-results/app-' + width + '.png' })
    await page.getByRole('button', { name: 'Tests', exact: true }).click()
    await expect(page.getByText('Generate Pytest')).toBeDisabled()
    await check(page)
  })
}
test('anonymous restore, creation, admission and expiry', async ({ page }) => {
  let started = false,
    job = 0
  await page.route('**/api/**', async (route) => {
    const req = route.request(),
      path = new URL(req.url()).pathname.slice(7)
    const error = (code: string) =>
      route.fulfill({ status: 401, json: { error: { code, message: code } } })
    if (path === '/sessions/me')
      return started
        ? route.fulfill({ json: session })
        : error('SESSION_REQUIRED')
    if (path === '/sessions') {
      expect(req.postData()).toBeNull()
      expect(req.headers().origin).toBe('http://127.0.0.1:5173')
      started = true
      return route.fulfill({
        status: 201,
        json: session,
        headers: {
          'Set-Cookie':
            'wave_session=synthetic; Path=/api/v1; HttpOnly; SameSite=Lax',
        },
      })
    }
    if (path === '/repositories' && req.method() === 'POST') {
      expect(req.headers()['idempotency-key']).toHaveLength(36)
      expect(await req.headerValue('cookie')).toContain(
        'wave_session=synthetic',
      )
      expect(req.postDataJSON().url).toBe('https://github.com/sample/metrics')
      return route.fulfill({
        status: 202,
        json: { repository_id: wid, snapshot_id: wid, job_id: wid },
      })
    }
    if (path.startsWith('/jobs/'))
      return ++job === 1
        ? route.fulfill({ json: { status: 'running', stage: 'indexing' } })
        : error('SESSION_EXPIRED')
    return route.fulfill({
      json:
        path === '/repositories'
          ? list()
          : path.endsWith('/snapshots')
            ? list(snapshot)
            : path.startsWith('/snapshots/')
              ? snapshot
              : repo,
    })
  })
  await page.goto('/app')
  await expect(page.getByText(/No repositories yet/)).toBeVisible()
  await page.getByRole('textbox').fill('https://github.com/sample/metrics')
  await page.getByText('Add repository').click()
  await expect(
    page.getByRole('status').filter({ hasText: 'indexing' }),
  ).toBeVisible()
  await expect(page.getByText('Session ended')).toBeVisible({ timeout: 8000 })
  expect(await page.evaluate(() => sessionStorage.length)).toBe(0)
})
test('backend error is visible and retry restores', async ({ page }) => {
  let ok = false
  await page.route('**/api/**', async (route) => {
    if (!ok) {
      await new Promise((r) => setTimeout(r, 400))
      return route.fulfill({
        status: 503,
        json: { error: { message: 'Storage unavailable' } },
      })
    }
    return route.fulfill({
      json: route.request().url().endsWith('/me') ? session : list(),
    })
  })
  await page.goto('/app')
  await expect(page.getByRole('status')).toBeVisible()
  await expect(page.getByRole('alert')).toHaveText('Storage unavailable')
  ok = true
  await page.getByText('Try again').click()
  await expect(page.getByText(/No repositories yet/)).toBeVisible()
})

test('patch approval binds the digest and stale exports fail closed', async ({
  page,
}) => {
  let approved = false,
    downloads = 0
  await page.addInitScript(
    (id) =>
      sessionStorage.setItem(
        'wave.ids.' + id,
        JSON.stringify({
          repo: id,
          snapshot: id,
          history: { [id]: { patch_id: id } },
        }),
      ),
    wid,
  )
  await page.route('**/api/**', async (route) => {
    const req = route.request(),
      path = new URL(req.url()).pathname.slice(7)
    if (path.endsWith('/approve')) {
      expect(req.postDataJSON()).toEqual({ patch_digest: 'c'.repeat(64) })
      approved = true
      return route.fulfill({ json: { patch_id: wid, status: 'approved' } })
    }
    if (path.endsWith('/download')) {
      downloads++
      return route.fulfill({
        status: 409,
        json: { error: { code: 'SNAPSHOT_STALE', message: 'Stale source' } },
      })
    }
    if (path.startsWith('/fixes/'))
      return route.fulfill({
        json: {
          patch_digest: 'c'.repeat(64),
          snapshot_id: wid,
          commit_sha: sha,
          approval_status: approved ? 'approved' : 'pending',
          applicability_status: 'valid',
          diff: '+ proposed',
          warnings: [],
        },
      })
    return route.fulfill({
      json:
        path === '/sessions/me'
          ? session
          : path === '/repositories'
            ? list(repo)
            : path.endsWith('/snapshots')
              ? list(snapshot)
              : path.startsWith('/snapshots/')
                ? snapshot
                : repo,
    })
  })
  await page.goto('/app')
  await page.getByRole('button', { name: 'Fixes' }).click()
  await expect(page.getByText('+ proposed')).toBeVisible()
  await expect(page.getByText('Download patch')).toHaveCount(0)
  await page.getByText('Approve exact patch').click()
  await page.getByText('Download patch').click()
  await expect(page.getByRole('alert')).toContainText('Stale source')
  expect(downloads).toBe(1)
})

test('review filters, receipt recovery, test preview and download', async ({
  page,
}) => {
  await page.addInitScript(
    (id) =>
      sessionStorage.setItem(
        'wave.ids.' + id,
        JSON.stringify({
          repo: id,
          snapshot: id,
          history: { [id]: { test_id: id } },
        }),
      ),
    wid,
  )
  const review = {
    id: wid,
    status: 'partial',
    warnings: ['live_ai_disabled'],
    findings_count: 1,
    created_at: '2026-12-18T00:00:00Z',
  }
  let filtered = false
  await page.route('**/api/**', (route) => {
    const url = new URL(route.request().url()),
      path = url.pathname.slice(7)
    if (path.endsWith('/findings')) {
      filtered = url.searchParams.get('severity') === 'high'
      return route.fulfill({
        json: list({
          id: wid,
          severity: 'high',
          title: 'Synthetic finding',
          file_path: 'stats.py',
          evidence: 'example',
          verification_status: 'tool_supported',
        }),
      })
    }
    if (path.startsWith('/reviews'))
      return route.fulfill({
        json: path === '/reviews' ? list(review) : review,
      })
    if (path.endsWith('/download'))
      return route.fulfill({
        contentType: 'text/plain',
        body: '# synthetic only',
      })
    if (path.startsWith('/tests/'))
      return route.fulfill({
        json: {
          status: 'generated',
          test_id: wid,
          snapshot_id: wid,
          commit_sha: sha,
          file_path: 'stats.py',
          symbol_name: 'mean',
          validation: { syntax: 'valid' },
          execution_status: 'not_run',
          syntax_status: 'valid',
          code: '# synthetic only',
          assumptions: [],
          warnings: [],
        },
      })
    return route.fulfill({
      json:
        path === '/sessions/me'
          ? session
          : path === '/repositories'
            ? list(repo)
            : path.endsWith('/snapshots')
              ? list(snapshot)
              : path.startsWith('/snapshots/')
                ? snapshot
                : repo,
    })
  })
  await page.goto('/app')
  await page.getByRole('button', { name: 'Review', exact: true }).click()
  await page.getByLabel('Severity').selectOption('high')
  await page.getByText(/Synthetic finding/).click()
  expect(filtered).toBe(true)
  await expect(page.getByText('Propose fix')).toBeDisabled()
  await page.getByRole('button', { name: 'Tests', exact: true }).click()
  await expect(page.getByText(/Execution not_run/)).toBeVisible()
  const downloaded = page.waitForEvent('download')
  await page.getByText('Download test').click()
  expect((await downloaded).suggestedFilename()).toBe(
    'test_wave_' + wid + '.py',
  )
})
