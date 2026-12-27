import type { Page } from '@playwright/test'
import { expect, open, showDemo, step, test, testTab } from './fixtures'
import { stubTextCall } from './text-call'

// The key states of the app, pinned pixel for pixel. A refactor must not move any of them.
// Update on purpose only: `make e2e-update`.

/** Fonts in, camera and edit motion over: two identical frames in a row (toHaveScreenshot checks that too). */
async function shot(page: Page, name: string, options?: { maxDiffPixels: number }) {
  await page.mouse.move(0, 0)
  await page.evaluate(() => Promise.all(['400 14px Manrope', '500 14px Manrope', '600 14px Manrope', '700 14px Manrope', '500 20px Newsreader'].map((f) => document.fonts.load(f))))
  await page.waitForTimeout(700)
  // Repaint from scratch: text rasterised while the camera moved keeps slightly different edge pixels.
  await page.evaluate(async () => {
    const root = document.body // popups live next to #root
    const focused = document.activeElement as HTMLElement | null
    const ring = !!focused?.matches(':focus-visible')
    root.style.visibility = 'hidden'
    await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))
    root.style.visibility = ''
    // Hiding the page drops focus: put it back, ring and all.
    focused?.focus({ preventScroll: true, focusVisible: ring } as FocusOptions)
  })
  await expect(page).toHaveScreenshot(`${name}.png`, options)
}

test('agents list', async ({ page }) => {
  await shot(page, 'agents-list')
})

test('agents row menu', async ({ page }) => {
  await page.getByRole('link', { name: 'Open Claim Status Caller' }).click({ button: 'right' })
  await shot(page, 'agents-row-menu')
})

test('new agent dialog', async ({ page }) => {
  await page.getByRole('button', { name: 'Create by hand' }).click()
  await page.getByRole('menuitem', { name: 'Empty agent' }).click()
  await shot(page, 'new-agent-dialog')
})

test('the agents in the box', async ({ page }) => {
  await expect(page.getByRole('button', { name: 'GPT-6.2 Sol' })).toBeVisible()
  await page.getByRole('button', { name: 'Agent: New agent' }).click()
  await shot(page, 'agent-picker')
})

test('delete agent dialog', async ({ page }) => {
  await page.getByRole('link', { name: 'Open Claim Status Caller' }).click({ button: 'right' })
  await page.getByRole('menuitem', { name: 'Delete' }).click()
  await shot(page, 'delete-agent-dialog')
})

test('demo panel', async ({ page }) => {
  await showDemo(page)
  await page.getByRole('button', { name: 'Demo views' }).click()
  await shot(page, 'demo-panel')
})

test('graph', async ({ page }) => {
  await open(page)
  await shot(page, 'graph')
})

test('versions popover', async ({ page }) => {
  await open(page)
  await page.locator('.ver-menu').click()
  await expect(page.locator('.mv-pick')).toHaveCount(1)
  await shot(page, 'versions-popover')
})

test('step panel', async ({ page }) => {
  await open(page)
  await step(page, 'Verify identity').click()
  await shot(page, 'step-panel')
})

test('transition panel', async ({ page }) => {
  await open(page)
  await page.locator('.edge-chip', { hasText: 'Identity verified' }).click()
  await shot(page, 'transition-panel')
})

test('agent settings', async ({ page }) => {
  await open(page)
  await page.getByRole('button', { name: 'Agent settings' }).click()
  await shot(page, 'agent-settings')
})

test('delete picker', async ({ page }) => {
  await open(page)
  await step(page, 'Ask intent').click()
  await page.keyboard.press('Delete')
  await expect(page.locator('.del-picker')).toBeVisible()
  await shot(page, 'delete-picker')
})

test('test setup', async ({ page }) => {
  await open(page, 'Appointment Reminder')
  await testTab(page).click()
  await expect(page.getByRole('region', { name: 'Test callers' }).getByRole('listitem').first()).toBeVisible()
  await shot(page, 'test-setup')
})

test('text call live, then ended', async ({ page }) => {
  await stubTextCall(page)
  await open(page)
  await testTab(page).click()
  await page.getByRole('radio', { name: 'Text' }).click()
  await page.getByRole('button', { name: 'Start call' }).click()
  await page.getByLabel('What the caller says').fill('I would like to book an appointment.')
  await page.getByRole('button', { name: 'Send' }).click()
  await expect(page.getByText('Can I have your full name')).toBeVisible()
  await shot(page, 'text-call-live')
  await page.getByRole('button', { name: 'End call' }).click()
  await expect(page.getByRole('button', { name: 'Run again' })).toBeVisible()
  // Once the call's glow is gone, the corners of the floating bars flicker by 1 in 255: a few more pixels than elsewhere.
  await shot(page, 'text-call-ended', { maxDiffPixels: 30 })
})

test('calls tab', async ({ page }) => {
  await open(page)
  await page.getByRole('tab', { name: 'Calls' }).click()
  await expect(page.locator('.cl-title')).toHaveCount(20)
  await shot(page, 'calls-tab')
  await page.locator('.cl-title').first().click()
  await expect(page.locator('.call-main .bubble').first()).toBeVisible()
  await shot(page, 'call-page')
})

test('dark: the list, the graph and a step, and a reload keeps it', async ({ page }) => {
  await page.getByRole('button', { name: 'Dark mode' }).click()
  await shot(page, 'dark-agents-list')
  await open(page)
  await step(page, 'Verify identity').click()
  await shot(page, 'dark-step-panel')
  await page.reload()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  await page.getByRole('button', { name: 'Light mode' }).click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
})

test('without a choice it is dark when the system is', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'dark' })
  await page.reload()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
})

// It adds an agent to the shared database, so it runs after the read-only states (see playwright.config.ts).
test('problems popover @writes', async ({ page, request }) => {
  const r = await request.post('/api/agents', { data: { mode: 'blank', name: 'Broken agent' } })
  const { agent } = await r.json()
  const config = { name: 'Broken agent', initial_node: 'start', nodes: [{ name: 'start', task_messages: [{ role: 'developer', content: 'Say hello.' }], edges: [] }, { name: 'orphan', task_messages: [], edges: [] }] }
  expect((await request.put(`/api/agents/${agent.id}/draft`, { data: { config } })).ok()).toBe(true)
  await page.reload()
  await open(page, 'Broken agent')
  await page.locator('.topbar').getByRole('button', { name: /problem/ }).click()
  await shot(page, 'problems-popover')
  await request.delete(`/api/agents/${agent.id}`)
})
