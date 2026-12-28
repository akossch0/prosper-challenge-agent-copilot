import { expect, test, type Page } from '@playwright/test'
import { showDemo, step } from './fixtures'

// The copilot's path on the real backend: endpoints, event stream, proposals, checks and apply. Only the model's words
// (recorded) and the simulated calls are given; see backend/tests/replay_server.py. One database, so one at a time.
test.describe.configure({ mode: 'serial' })

const CLINIC = 'clinic_scheduler'
const copilot = (page: Page) => page.getByRole('region', { name: 'Copilot' })
const card = (page: Page) => page.getByRole('region', { name: /^Change: / }).last()
const expectState = (page: Page, state: string) => expect(card(page)).toHaveAttribute('data-state', state, { timeout: 20_000 })
const button = (page: Page, name: string) => card(page).getByRole('button', { name, exact: true })
const showInGraph = (page: Page) => card(page).getByTitle('Show in the graph')
const agent = async (page: Page) => (await (await page.request.get(`/api/agents/${CLINIC}`)).json()) as { draft: { revision: number; config: { nodes: { name: string }[]; guidelines: { checks: unknown[] }[] } } }
const checks = (a: Awaited<ReturnType<typeof agent>>) => a.draft.config.guidelines.flatMap((g) => g.checks).length

let failed: string[] = []
test.beforeEach(async ({ page }) => {
  failed = []
  page.on('pageerror', (e) => failed.push(String(e)))
  page.on('response', (r) => r.status() >= 400 && failed.push(`${r.status()} ${r.url()}`))
  // It seeds 600 calls again: that takes a while on a busy machine.
  await page.request.post('/api/dev/reset', { timeout: 20_000 })
  await page.goto(`/?copilot=real#/agents/${CLINIC}`)
  await expect(page.locator('.react-flow__node').first()).toBeVisible()
  await page.getByRole('button', { name: 'Copilot', exact: true }).click()
})
test.afterEach(() => expect(failed).toEqual([]))

async function ask(page: Page, text: string) {
  const box = page.getByRole('textbox', { name: 'Message the copilot' })
  await box.fill(text)
  await box.press('Enter')
}

/** Every step is inside the canvas, left and right. */
const allInView = (page: Page) =>
  expect(async () => {
    const canvas = (await page.locator('.graph-wrap').boundingBox())!
    for (const node of await page.locator('.react-flow__node').all()) {
      const b = (await node.boundingBox())!
      expect(b.x >= canvas.x && b.x + b.width <= canvas.x + canvas.width).toBe(true)
    }
  }).toPass()

/** Nothing calls by itself: the card says what it takes, and waits. */
async function runCalls(page: Page) {
  await expectState(page, 'ready')
  await card(page).getByRole('button', { name: /^Test with calls/ }).click()
}

test('a question becomes an applied change, and one Undo takes it out', async ({ page }) => {
  const before = await agent(page)
  await ask(page, 'Look at call 099 and fix what went wrong.')
  // Its first reads go by fast: what stays is the one line for all of them.
  await expect(copilot(page).getByRole('button', { name: /^Looked into/ }).first()).toBeVisible({ timeout: 20_000 })
  await expectState(page, 'ready')
  await expect(card(page).getByRole('list', { name: 'Instructions' })).toBeVisible()
  await expect(card(page).getByRole('group', { name: 'Guidelines' })).toBeVisible()
  await expect(card(page)).toContainText('Breaks no guideline')
  await expect(page.locator('.preview-chip')).toContainText('Proposed change')
  // A reload comes back to the same chat and the same card.
  await page.reload()
  await expectState(page, 'ready')
  await button(page, 'Apply').click()
  await expectState(page, 'applied')
  // No calls were made, and that is on its record.
  await expect(card(page)).toContainText('Applied as v2')
  await expect(card(page)).toContainText('Not tested with calls')
  await expect(page.locator('.preview-chip')).toBeHidden()
  // The grown graph is all in view beside the panel.
  await allInView(page)
  const after = await agent(page)
  expect(after.draft.revision).toBe(before.draft.revision + 1)
  expect(checks(after)).toBe(checks(before) + 1)
  await page.locator('.topbar').getByRole('button', { name: 'Undo' }).click()
  await expect.poll(async () => (await agent(page)).draft.config).toEqual(before.draft.config)
  await expect(page.locator('.topbar').getByRole('button', { name: 'Undo' })).toBeDisabled()
  await expect(page.locator('.react-flow__node')).toHaveCount(before.draft.config.nodes.length)
  await allInView(page)
})

for (const edited of [false, true]) {
  test(`an applied change is undone from its card after a reload${edited ? ', and edits made since are saved first' : ''}`, async ({ page }) => {
    const before = (await agent(page)).draft.config
    await ask(page, 'Look at call 099 and fix what went wrong.')
    // Its guideline is ready first: wait for the change itself.
    await expect(page.locator('.preview-chip')).toBeVisible({ timeout: 20_000 })
    await expectState(page, 'ready')
    await button(page, 'Apply').click()
    await expect(button(page, 'Undo')).toBeVisible()
    await expect(page.locator('.ver-menu')).toHaveText('v2')
    if (edited) {
      const steps = async () => (await agent(page)).draft.config.nodes.length
      const applied = await steps()
      await page.getByRole('button', { name: 'Add a step', exact: true }).click()
      await expect.poll(steps).toBe(applied + 1)
    }
    await page.reload()
    await expectState(page, 'applied')
    await button(page, 'Undo').click()
    await expect(card(page)).toContainText('Applied as v2, no longer in the agent')
    await expect(button(page, 'Undo')).toHaveCount(0)
    await expect.poll(async () => (await agent(page)).draft.config).toEqual(before)
    await expect(page.locator('.ver-menu')).toHaveText(edited ? 'v4' : 'v3')
  })
}

test('Show in graph brings the graph to the front, Apply and Undo leave the tabs alone', async ({ page }) => {
  const graph = page.locator('.graph-wrap')
  const elsewhere = async () => {
    await page.locator('.dock-tab-name', { hasText: 'Calls' }).click()
    await expect(graph).toBeHidden()
  }
  await ask(page, 'Look at call 099 and fix what went wrong.')
  await expect(page.locator('.preview-chip')).toBeVisible({ timeout: 20_000 })
  await expectState(page, 'ready')
  await elsewhere()
  await expect(showInGraph(page)).toHaveAttribute('aria-pressed', 'false')
  await showInGraph(page).click()
  await expect(graph).toBeVisible()
  await expect(page.locator('.preview-chip')).toBeVisible()
  await elsewhere()
  await button(page, 'Apply').click()
  await expectState(page, 'applied')
  await expect(graph).toBeHidden()
  await button(page, 'Undo').click()
  await expect(card(page)).toContainText('no longer in the agent')
  await expect(graph).toBeHidden()
})

test('one line says what the copilot is at, without a blink, and then what it looked into', async ({ page }) => {
  await page.reload()
  await expect(page.getByRole('textbox', { name: 'Message the copilot' })).toBeVisible()
  // Every text the line shows, and for how long.
  await page.evaluate(() => {
    const seen: { text: string; from: number }[] = []
    Object.assign(window, { seen })
    const look = () => {
      const text = [...document.querySelectorAll('.cp-line.live .cp-tool-title')].map((e) => e.textContent).join(' + ')
      if (text !== (seen[seen.length - 1]?.text ?? '')) seen.push({ text, from: performance.now() })
      requestAnimationFrame(look)
    }
    look()
  })
  await ask(page, 'Look at call 099 and fix what went wrong.')
  await expectState(page, 'ready')
  await expect(copilot(page).locator('.cp-line').first()).toHaveText(/^Looked into/)
  const seen = await page.evaluate(() => (window as unknown as { seen: { text: string; from: number }[] }).seen)
  expect(seen.some((x) => x.text)).toBe(true)
  // One after the other, never two at once. The last one goes when the work ends, so it has no least time.
  expect(seen.filter((x) => x.text.includes(' + '))).toEqual([])
  const short = seen.slice(0, -1).filter((x, i) => x.text && seen[i + 1].text && seen[i + 1].from - x.from < 500)
  expect(short).toEqual([])
})

test('a check that needs an open change goes in with it, not alone', async ({ page }) => {
  await ask(page, 'Look at call 099 and fix what went wrong.')
  // Its guideline is ready first: wait for the change itself.
  await expect(page.locator('.preview-chip')).toBeVisible({ timeout: 20_000 })
  await expectState(page, 'ready')
  // The recording has no check that needs what its change adds, so one is put next to it.
  await page.route('**/api/agents/*/copilot', async (route) => {
    const res = await route.fetch()
    const snap = await res.json()
    const fix = snap.proposals.find((p: { kind: string }) => p.kind === 'graph')
    const ref = fix.ops.find((o: { op: string }) => o.op === 'add_transition').id
    snap.proposals.push({ ...fix, id: 'p_extra', kind: 'rules', title: 'Count the new way', depends_on: null, needs_proposal: fix.id, keeps: null, estimate: null, ops: [{ op: 'add_rule', rule: { id: 'rule_x', text: 'Count the new way', a: [{ kind: 'transition', ref }], b: [] } }] })
    await route.fulfill({ response: res, json: snap })
  })
  await page.route('**/api/proposals/p_extra', async (route) => {
    const config = (await agent(page)).draft.config
    await route.fulfill({ json: { base: config, config, problems: [] } })
  })
  await page.reload()
  const extra = page.getByRole('region', { name: 'Change: Count the new way' })
  await expect(extra).toContainText('Goes in with "')
  await expect(extra.getByRole('button', { name: /^Apply/ })).toHaveCount(0)
})

test('test calls that fail are named, and it can be asked to try again', async ({ page }) => {
  await ask(page, 'Look at call 099 and fix what went wrong. (it fails)')
  await runCalls(page)
  await expect(card(page)).toContainText(/\d of \d calls/, { timeout: 20_000 })
  await expect(button(page, 'Apply anyway')).toBeVisible()
  await button(page, 'Ask for a fix').click()
  await expect(copilot(page).locator('.cp-user')).toHaveCount(2)
  await expectState(page, 'ready')
  // The new change took the failed one's place.
  await expect(copilot(page).locator('.cc[data-state=replaced]')).toHaveCount(1)
  await expect(copilot(page).getByRole('button', { name: 'Send' })).toBeVisible()
})

test('after an edit the test calls are marked as older; run again, they are about the draft as it is', async ({ page }) => {
  await ask(page, 'Look at call 099 and fix what went wrong.')
  await runCalls(page)
  await expect(card(page)).toContainText(/9 of 9 calls, was 5 of 6/, { timeout: 20_000 })
  await step(page, 'Ask intent').click()
  await page.locator('.dock-side textarea').first().fill('Ask what they need.')
  await expect(card(page)).toContainText('The agent was edited after these calls')
  await card(page).getByRole('button', { name: /^Test with calls/ }).click()
  await expect(card(page)).not.toContainText('The agent was edited after these calls')
  await expectState(page, 'ready')
  await button(page, 'Apply').click()
  await expectState(page, 'applied')
  expect(JSON.stringify((await agent(page)).draft.config)).toContain('Ask what they need.')
  // The version says the same as the card, also with the copilot closed.
  await expect(card(page).locator('.ck.ok').first()).toContainText('9 of 9 calls')
  await page.locator('.ver-menu').click()
  await page.locator('.mv-pick').first().click()
  await page.getByRole('button', { name: 'Copilot', exact: true }).click()
  await expect(copilot(page)).toBeHidden()
  await page.reload()
  await page.locator('.ver-menu').click()
  await page.locator('.mv-pick').first().click()
  await expect(page.locator('.mv.open .ck')).toHaveText('Tested with calls, no problem found')
  await page.locator('.mv.open').getByRole('button', { name: 'Open the chat' }).click()
  await expect(card(page)).toBeVisible()
})

test('an edit to the same thing is a clash: it is named, the redo replaces the change, and says what of ours it changes', async ({ page }) => {
  await ask(page, 'Look at call 099 and fix what went wrong.')
  // Its guideline is ready first: wait for the change itself.
  await expect(page.locator('.preview-chip')).toBeVisible({ timeout: 20_000 })
  await expectState(page, 'ready')
  // In the draft, not in the change.
  await page.locator('.preview-chip').getByRole('button', { name: 'Hide' }).click()
  await step(page, 'Pick slot').click()
  await page.locator('.dock-side textarea').first().fill('Offer one opening only.')
  await expectState(page, 'clash')
  await expect(card(page)).toContainText('This no longer fits your draft. You also changed the instructions of Pick slot.')
  await expect(page.locator('.preview-chip')).toBeHidden()
  await expect(card(page).getByRole('button', { name: /^(Apply|Test)/ })).toHaveCount(0)
  // Taking the edit back makes the change current again.
  await page.locator('.topbar').getByRole('button', { name: 'Undo' }).click()
  await expectState(page, 'ready')
  await page.locator('.topbar').getByRole('button', { name: 'Redo' }).click()
  await expectState(page, 'clash')

  await button(page, 'Redo on my draft').click()
  await expect(copilot(page).locator('.cc[data-state=replaced]')).toHaveCount(1, { timeout: 20_000 })
  await expectState(page, 'ready')
  // The recording knows nothing of the edit, so it changes it again. The card says so.
  await expect(card(page).locator('.cc-sec').first()).toContainText('which you just edited')
  await button(page, 'Apply').click()
  await expectState(page, 'applied')
})

test('the redo leaves the arrow where we moved it, and applying keeps both', async ({ page }) => {
  await ask(page, 'Some moved appointments still have the old one booked. (I will edit it)')
  await expectState(page, 'ready')
  await expect(copilot(page).getByRole('button', { name: 'Send' })).toBeVisible()
  // Off the preview, our own edit: the arrow the change needs goes somewhere else.
  await page.locator('.preview-chip').getByRole('button', { name: 'Hide' }).click()
  await page.locator('.edge-chip', { hasText: /^Appointment found$/ }).click()
  await page.getByRole('combobox', { name: 'Goes to' }).selectOption('pick_slot')
  await expectState(page, 'clash')
  await expect(card(page)).toContainText('Appointment found')
  await button(page, 'Redo on my draft').click()
  await expect(copilot(page).locator('.cc[data-state=replaced]')).toHaveCount(1, { timeout: 20_000 })
  await expectState(page, 'ready')
  await expect(card(page)).not.toContainText('which you just edited')
  await button(page, 'Apply').click()
  await expectState(page, 'applied')
  type Doc = { nodes: { name: string; edges: { function: string; target: string }[] }[] }
  const doc = (await agent(page)).draft.config as unknown as Doc
  expect(doc.nodes.flatMap((n) => n.edges).find((e) => e.function === 'appointment_found')!.target).toBe('pick_slot')
})

test('applied anyway after failed test calls: the version keeps how its calls went, and one click goes back', async ({ page }) => {
  const before = await agent(page)
  await ask(page, 'Look at call 099 and fix what went wrong. (it fails)')
  await runCalls(page)
  await button(page, 'Apply anyway').click({ timeout: 20_000 })
  await expectState(page, 'applied')
  await expect(card(page)).toContainText('Applied as v2 with a known problem')

  await page.locator('.ver-menu').click()
  await page.locator('.mv-pick').first().click()
  const v = (n: number) => page.locator('.mvs .mv').filter({ has: page.locator('.mv-n', { hasText: new RegExp(`^v${n}$`) }) })
  await expect(v(2)).toContainText('Copilot, ')
  await expect(v(2)).toContainText('Problem: ')
  await expect(v(2).getByRole('button', { name: 'Open the chat' })).toBeVisible()
  await v(1).hover()
  await v(1).getByRole('button', { name: 'Restore' }).click()
  await expect(v(3)).toContainText('Back to v1')
  await expect.poll(async () => (await agent(page)).draft.config.nodes).toEqual(before.draft.config.nodes)
})

test('test callers call the draft, one or all; one can be opened and one removed', async ({ page }) => {
  await page.locator('.topbar').getByRole('button', { name: 'Test', exact: true }).click()
  const callers = page.getByRole('region', { name: 'Test callers' })
  const row = (name: string) => callers.getByRole('listitem').filter({ hasText: name })
  await expect(callers.getByRole('listitem')).toHaveCount(6)
  await expect(row('Books a new appointment')).toContainText('Not called yet')
  // Run opens the call: what is said and the way on the graph, as they happen. Nothing is locked meanwhile.
  await row('Books a new appointment').hover()
  await callers.getByRole('button', { name: 'Run Books a new appointment' }).click()
  await expect(page.getByRole('heading', { name: 'Books a new appointment' })).toBeVisible()
  await expect(step(page, 'Verify identity').locator('.is-live')).toBeVisible({ timeout: 10_000 })
  await expect(page.locator('.call-scroll .bubble').first()).toBeVisible()
  await expect(page.getByRole('button', { name: 'End call' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Add a step', exact: true })).toBeVisible()
  await expect(page.locator('.tc-meta')).toContainText('Went well', { timeout: 20_000 })
  await expect(page.locator('.last-call-open')).toContainText('Books a new appointment')
  await page.getByRole('button', { name: 'Back to Test' }).click()
  await expect(row('Books a new appointment')).toContainText('Went well')
  await expect(row('Moves an appointment')).toContainText('Not called yet')
  await callers.getByRole('button', { name: 'Run all' }).click()
  // All of them stay on the list. One can be watched from there, and left again.
  await row('Moves an appointment').hover()
  await callers.getByRole('button', { name: 'Watch Moves an appointment' }).click()
  await expect(page.getByRole('heading', { name: 'Moves an appointment' })).toBeVisible()
  await page.getByRole('button', { name: 'Back to Test' }).click()
  await expect(callers.getByText(/^Went well$|^Went wrong$/)).toHaveCount(6, { timeout: 20_000 })
  // An edit: those calls were about the draft before it.
  await step(page, 'Ask intent').click()
  await page.locator('.dock-side textarea').first().fill('Ask what they need.')
  await page.locator('.topbar').getByRole('button', { name: 'Test', exact: true }).click()
  await expect(row('Books a new appointment')).toContainText('older draft', { timeout: 10_000 })
  await row('Books a new appointment').getByRole('button', { name: 'Books a new appointment', exact: true }).click()
  // Its call is over, so it opens in Calls, as one of the test calls. The callers stay beside it.
  const calls = page.locator('.calls-page')
  await expect(calls.getByRole('heading', { name: 'Books a new appointment' })).toBeVisible()
  await calls.locator('.cl-back').click()
  await expect(calls.locator('.cl.test').filter({ hasText: 'Test caller' })).not.toHaveCount(0)
  await row('Books a new appointment').hover()
  await callers.getByRole('button', { name: 'Remove Books a new appointment' }).click()
  await row('Books a new appointment').getByRole('button', { name: 'Remove', exact: true }).click()
  await expect(callers.getByRole('listitem')).toHaveCount(5)
})

test('a clinic\'s notes become an agent: paste, answer, apply', async ({ page }) => {
  await page.goto('/#/')
  await expect(page.getByRole('heading', { name: 'What should your next agent do?' })).toBeVisible()
  // A long text pasted in is a note of its own; a removed one doesn't go along.
  const box = page.getByRole('textbox', { name: 'Message the copilot' })
  await box.evaluate((el) => {
    const data = new DataTransfer()
    data.setData('text', `Subject: Re: opening hours\n\n${'We open at eight. '.repeat(40)}`)
    el.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }))
  })
  await expect(box).toHaveValue('')
  await page.getByRole('button', { name: 'Remove opening hours' }).click()
  // Files, because the recording is of another clinic than the sample's.
  await page.locator('input[type=file]').setInputFiles(['1-kickoff-email', '2-front-desk-chat', '3-call-summary'].map((f) => `../data/clinic-notes/cedar-grove/${f}.txt`))
  await expect(page.getByRole('button', { name: /^Remove / })).toHaveCount(3)
  await page.getByRole('button', { name: 'Send' }).click()

  // What went along can be read back, word for word.
  const said = copilot(page).locator('.cp-user').first()
  await said.getByRole('button', { name: /Kickoff email/ }).click()
  await expect(said).toContainText('Marlene Ostrowski')
  await said.getByRole('button', { name: /Kickoff email/ }).click()

  // The graph comes in before the draft is finished, and the copilot asks instead of guessing.
  await expectState(page, 'building')
  await expect(copilot(page).getByRole('button', { name: /Transfer to the front desk/ })).toBeVisible({ timeout: 20_000 })
  await expect(card(page)).toContainText('It waits for your answer.')
  await expect(page.getByRole('region', { name: /^Change: / })).toHaveCount(1)
  await expect(page.getByRole('radio', { name: 'Chat and tabs' })).toHaveAttribute('aria-checked', 'true')
  await page.waitForTimeout(600)
  await expect(page.locator('.react-flow__node').first()).toBeVisible()
  // The start page says that it waits, under the name the draft gives it.
  await page.getByRole('button', { name: 'Back to agents' }).click()
  const row = page.getByRole('link', { name: /^Open Cedar Grove/ })
  await expect(row).toContainText('First draft')
  await expect(row).toContainText('Waits for your answer')
  await row.getByRole('button', { name: 'Open the chat' }).click()
  await copilot(page).getByRole('button', { name: /Transfer to the front desk/ }).click()
  await expectState(page, 'ready')
  await expect(copilot(page).getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 20_000 })
  await expect(page.locator('.preview-chip')).toContainText('Proposed first draft')
  await button(page, 'Apply').click()
  await expectState(page, 'applied')
  await expect(page.locator('.react-flow__node')).not.toHaveCount(0)
  await page.waitForTimeout(600)

  // A new agent's many guidelines are read in their tab.
  await expect(card(page).getByRole('group', { name: 'Guidelines' })).toHaveCount(0)

  // The lines it made, under the notes they came from.
  await page.getByRole('button', { name: 'Open a tab' }).first().click()
  await page.getByRole('menuitem', { name: /Guidelines/ }).click()
  await expect(page.locator('.gl').first()).toBeVisible()
  await page.getByRole('button', { name: 'Front desk chat', exact: true }).click()
  await expect(page.getByRole('dialog', { name: 'Front desk chat' })).toBeVisible()
  await page.keyboard.press('Escape')
  // Taken out again they are nowhere else, so the card lists them. One that is cut opens, one that fits in its two lines
  // has nothing to open.
  await button(page, 'Undo').click()
  await expect(card(page)).toContainText('no longer in the agent')
  await card(page).getByRole('button', { name: 'Show all 17 guidelines' }).click()
  await expect(card(page).locator('.ed-gl', { hasText: 'Send billing and prescription refill' }).getByRole('button')).toHaveCount(0)
  const longOne = card(page).getByRole('button', { name: 'New guideline in full' }).first()
  await longOne.click()
  await expect(longOne).toHaveAttribute('aria-expanded', 'true')
})

type Listed = { id: string; name: string }
const agents = async (page: Page) => (await (await page.request.get('/api/agents')).json()) as Listed[]

test('the first message on the start page makes the agent', async ({ page }) => {
  const before = await agents(page)
  await page.goto('/#/')
  const calls = page.getByRole('radiogroup', { name: 'Calls' })
  await expect(calls.getByRole('radio', { name: 'Incoming' })).toHaveAttribute('aria-checked', 'true')
  const box = page.getByRole('textbox', { name: 'Message the copilot' })
  await expect(box).toBeFocused()
  // Written, and not sent: no agent. A reload keeps it, above all the direction, which can't be changed later.
  await box.fill('Never mind.')
  await calls.getByRole('radio', { name: 'Outgoing' }).click()
  await page.getByRole('button', { name: 'Try a sample' }).click()
  await expect(page.getByRole('button', { name: /^Remove / })).toHaveCount(2)
  await page.reload()
  await expect(box).toHaveValue('Never mind.')
  await expect(calls.getByRole('radio', { name: 'Outgoing' })).toHaveAttribute('aria-checked', 'true')
  for (const left of [1, 0]) {
    await page.getByRole('button', { name: /^Remove / }).first().click()
    await expect(page.getByRole('button', { name: /^Remove / })).toHaveCount(left)
  }
  // In an empty box the sample brings its question along.
  await box.fill('')
  await page.getByRole('button', { name: 'Try a sample' }).click()
  await expect(box).toHaveValue(/about 8 steps/)
  for (const left of [1, 0]) {
    await page.getByRole('button', { name: /^Remove / }).first().click()
    await expect(page.getByRole('button', { name: /^Remove / })).toHaveCount(left)
  }
  expect(await agents(page)).toHaveLength(before.length)

  await box.fill('Remind patients of their visit the day before, and offer to move it.')
  await box.press('Enter')
  await expect(copilot(page).locator('.cp-user')).toHaveText('Remind patients of their visit the day before, and offer to move it.')
  const made = (await agents(page)).filter((a) => !before.some((b) => b.id === a.id))
  expect(made).toHaveLength(1)
  await expect(page).toHaveURL(new RegExp(`#/agents/${made[0].id}$`))
  expect((await (await page.request.get(`/api/agents/${made[0].id}`)).json()).draft.config.direction).toBe('outgoing')
  await expect(copilot(page).getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 20_000 })
  // Back at the start: the agent is in the list, and the box is empty again.
  await page.goBack()
  await expect(page.getByRole('link', { name: /^Open / })).toHaveCount(before.length + 1)
  await expect(box).toHaveValue('')
  await expect(calls.getByRole('radio', { name: 'Incoming' })).toHaveAttribute('aria-checked', 'true')
})

test('picking an agent in the box opens it with a new chat, and what is typed goes along both ways', async ({ page }) => {
  await ask(page, 'Look at call 099 and fix what went wrong.')
  await expectState(page, 'ready')
  await page.goto('/#/')
  const box = page.getByRole('textbox', { name: 'Message the copilot' })
  await box.fill('Say that parking is free.')
  await page.getByRole('button', { name: 'Agent: New agent' }).click()
  await page.getByRole('dialog', { name: 'Agent' }).getByRole('button', { name: 'Clinic Scheduler' }).click()
  await expect(page).toHaveURL(new RegExp(`#/agents/${CLINIC}$`))
  await expect(page.locator('.react-flow__node').first()).toBeVisible()
  await expect(page.getByRole('radio', { name: 'Chat and tabs' })).toHaveAttribute('aria-checked', 'true')
  // The chat from before is in the list, not on screen.
  await expect(copilot(page).locator('.cp-user')).toHaveCount(0)
  await expect(box).toHaveValue('Say that parking is free.')
  await page.getByRole('button', { name: 'Agent: Clinic Scheduler' }).click()
  await page.getByRole('dialog', { name: 'Agent' }).getByRole('button', { name: 'New agent' }).click()
  await expect(page).toHaveURL(/#\/$/)
  await expect(box).toHaveValue('Say that parking is free.')
  await expect(box).toBeFocused()
  // Opened from the list, the agent has nothing waiting in its box.
  await page.getByRole('link', { name: 'Open Clinic Scheduler' }).click()
  await expect(box).toHaveValue('')
})

test('the start page says what is new about an agent, and leads there', async ({ page }) => {
  const mine = page.getByRole('link', { name: 'Open Clinic Scheduler' })
  await page.goto('/#/')
  await expect(mine).toContainText(/\d+ calls not checked yet/)
  await page.request.post(`/api/agents/${CLINIC}/findings/run`)
  await page.reload()
  await expect(page.locator('.a-news.hot')).toHaveCount(1)
  await expect(mine.locator('.a-news.hot')).toBeVisible()
  await mine.getByRole('button', { name: 'Investigate' }).click()
  await expect(copilot(page).locator('.cp-user')).toBeVisible()
  await expectState(page, 'ready')
  await expect(copilot(page).getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 20_000 })
  await page.getByRole('button', { name: 'Back to agents' }).click()
  await mine.getByRole('button', { name: 'Review' }).click()
  await expectState(page, 'ready')
})

test('a finding is looked into, fixed and then watched', async ({ page }) => {
  await page.getByRole('button', { name: 'Open a tab' }).first().click()
  await page.getByRole('menuitem', { name: /Findings/ }).click()
  await page.getByRole('button', { name: 'Check the calls' }).click()
  const found = page.locator('.fd')
  await expect(found.first()).toBeVisible()
  const title = (await found.first().locator('.fd-title').innerText()).trim()
  const mine = found.filter({ hasText: title })
  await mine.hover()
  await mine.getByRole('button', { name: 'Investigate' }).click()
  // Its chat opens and works by itself; the finding says so.
  await expect(copilot(page).locator('.cp-user')).toBeVisible()
  await expectState(page, 'ready')
  await expect(copilot(page).getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 20_000 })
  await expect(mine.getByRole('button', { name: 'Review' })).toBeVisible()
  await expect(mine).toContainText('Fix not tested yet')
  await button(page, 'Apply').click()
  await expectState(page, 'applied')
  await expect(mine).toContainText('Waiting for new calls')
  // Undo takes the fix out of the draft, and the finding goes back with it. Redo has it watched again.
  await page.getByRole('button', { name: 'Undo', exact: true }).first().click()
  await expect(mine).toContainText('The fix is no longer in your draft')
  await page.getByRole('button', { name: 'Redo', exact: true }).first().click()
  await expect(mine).toContainText('Waiting for new calls')
  // Both brought the graph up.
  await expect(page.locator('.react-flow__node').first()).toBeVisible()
  await page.locator('.dock-tab', { hasText: 'Findings' }).click()
  await mine.getByRole('checkbox').click()
  await page.getByText(/^Resolved 1/).click()
  await mine.getByRole('checkbox', { checked: true }).click()
  await expect(mine).toContainText('Waiting for new calls')
})

test('an edit by hand that takes out part of a fix: the card says so, and undoing that edit has it in again', async ({ page }) => {
  type Doc = { nodes: { edges: { id: string; target: string }[] }[] }
  const draft = async () => (await (await page.request.get(`/api/agents/${CLINIC}`)).json()).draft as { revision: number; config: Doc }
  const arrows = (d: Doc) => d.nodes.flatMap((n) => n.edges)
  const old = new Map(arrows((await draft()).config).map((e) => [e.id, e.target]))
  await ask(page, 'Look at call 099 and fix what went wrong.')
  // Its guideline is ready first: wait for the change itself.
  await expect(page.locator('.preview-chip')).toBeVisible({ timeout: 20_000 })
  await expectState(page, 'ready')
  await button(page, 'Apply').click()
  await expect(card(page)).toContainText('Applied as v2')
  // The arrows it moved go back to where they led. The step it added stays.
  const { config, revision } = await draft()
  for (const e of arrows(config)) e.target = old.get(e.id) ?? e.target
  expect((await page.request.put(`/api/agents/${CLINIC}/draft`, { data: { config, base_revision: revision } })).ok()).toBe(true)
  await expect(card(page)).toContainText('no longer in the agent')
  const undo = page.locator('.topbar').getByRole('button', { name: 'Undo' })
  await undo.click()
  await expect(card(page)).not.toContainText('no longer in the agent')
  await undo.click()
  await expect(card(page)).toContainText('no longer in the agent')
})

// ---- the demo menu (the flask) ----

const menu = async (page: Page) => {
  await showDemo(page)
  await page.getByRole('button', { name: 'Demo views' }).click()
  await expect(page.locator('.demo-panel .nt-chip')).toHaveCount(3)
  return page.locator('.demo-panel')
}
const tabs = (page: Page) => page.locator('.dock-tab-name')

test('the menu opens each demo at its start', async ({ page }) => {
  await (await menu(page)).getByRole('button', { name: '1. Create with the copilot' }).click()
  await expect(page).toHaveURL(/#\/$/)
  await expect(page.getByRole('textbox', { name: 'Message the copilot' })).toBeFocused()
  // From another agent: Findings opens on Clinic Scheduler, not on the one being left.
  await page.goto('/#/agents/appointment_reminder')
  await expect(page.locator('.agent-name')).toHaveText('Appointment Reminder')
  await expect(tabs(page)).toHaveText(['Graph', 'Calls'])
  await (await menu(page)).getByRole('button', { name: '5. Improve with the copilot' }).click()
  await expect(page.locator('.agent-name')).toHaveText('Clinic Scheduler')
  await expect(page.getByRole('button', { name: 'Check the calls' })).toBeVisible()
  await page.goto('/#/agents/appointment_reminder')
  await expect(page.locator('.agent-name')).toHaveText('Appointment Reminder')
  await expect(tabs(page)).toHaveText(['Graph', 'Calls'])
})

test('the menu copies what the clinic sent, and each text pastes as a note of its own', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  await (await menu(page)).getByRole('button', { name: '1. Create with the copilot' }).click()
  const box = page.getByRole('textbox', { name: 'Message the copilot' })
  for (const name of ['Notes', 'Email', 'Prompt']) {
    const chip = (await menu(page)).getByRole('button', { name, exact: true })
    await chip.click()
    await page.keyboard.press('Escape')
    await box.click()
    await box.press('ControlOrMeta+v')
  }
  await expect(page.locator('.nt-going .nt-chip')).toHaveText(['Lakeside kickoff, notes', 'Two questions after our meeting'])
  await expect(box).toHaveValue('Please create an agent for this clinic. Keep it simple, about 8 steps.')
  // Over a note its text comes up; it can be scrolled, and goes away with the pointer.
  await page.locator('.nt-name').first().hover()
  const text = page.locator('.nt-card')
  await expect(text).toContainText('The phone rings all morning')
  await text.getByText('what happens to the old one, and when?').hover()
  await page.mouse.move(5, 5)
  await expect(text).toHaveCount(0)
})

test('Start over takes the changes back and keeps the chats', async ({ page }) => {
  const before = await agent(page)
  await ask(page, 'Look at call 099 and fix what went wrong.')
  // Its guideline is ready first: wait for the change itself.
  await expect(page.locator('.preview-chip')).toBeVisible({ timeout: 20_000 })
  await expectState(page, 'ready')
  await button(page, 'Apply').click()
  await expectState(page, 'applied')
  await expect(page.locator('.ver-menu')).toHaveText('v2')
  await (await menu(page)).getByRole('button', { name: 'Start over' }).click()
  const reloaded = page.waitForEvent('load')
  await page.getByRole('dialog').getByRole('button', { name: 'Start over' }).click()
  await reloaded
  await expect(page.locator('.ver-menu')).toHaveText('v1')
  await expect(page.locator('.saved-word')).toHaveText('Saved')
  await expect(page.locator('.topbar').getByRole('button', { name: 'Undo' })).toBeDisabled()
  expect((await agent(page)).draft.config).toEqual(before.draft.config)
  // A new chat is on screen, and the old one is in the list with its change.
  await expect(page.locator('.cp-title')).toHaveText('New chat')
  await page.locator('.cp-title').click()
  await page.locator('.cp-chat-open', { hasText: 'Look at call 099' }).click()
  await expectState(page, 'applied')
  await expect(card(page)).toContainText('no longer in the agent')
})

test('the middle of the menu is about the agent made last', async ({ page }) => {
  // One of its own to be about: none, and the parts can't be clicked.
  for (const a of await agents(page)) if (!['clinic_scheduler', 'claim_status_caller', 'appointment_reminder'].includes(a.id)) await page.request.delete(`/api/agents/${a.id}`)
  await page.goto('/#/')
  const parts = ['2. Guidelines, checks, findings', '3. Test it with a call', '4. Edit by hand']
  const panel = await menu(page)
  for (const name of parts) await expect(panel.getByRole('button', { name })).toBeDisabled()
  await panel.getByRole('button', { name: 'Open a finished build' }).first().click()
  await button(page, 'Apply').click()
  await expectState(page, 'applied')
  // Also from another agent.
  await page.goto('/#/agents/clinic_scheduler')
  await expect(page.locator('.agent-name')).toHaveText('Clinic Scheduler')
  await (await menu(page)).getByRole('button', { name: parts[0] }).click()
  await expect(page.locator('.agent-name')).toHaveText('Lakeside Family Clinic')
  await expect(page.locator('.gl').first()).toBeVisible()
  await (await menu(page)).getByRole('button', { name: parts[1] }).click()
  await expect(page.getByRole('button', { name: 'Start call' })).toBeVisible()
  await (await menu(page)).getByRole('button', { name: parts[2] }).click()
  await expect(page.locator('.step').first()).toBeVisible()
})

test('a step of a new agent is edited before the change is applied', async ({ page }) => {
  await (await menu(page)).getByRole('button', { name: 'Open a finished build' }).first().click()
  await expectState(page, 'ready')
  await page.locator('.react-flow__node .step').first().click()
  const panel = page.locator('.dock-side')
  await expect(panel).toContainText('Proposed, not applied')
  const text = panel.getByLabel('Proposed instructions')
  await text.fill('Greet the caller as the Lakeside front desk.')
  await expect(page.locator('.react-flow__node .step').first()).toContainText('Greet the caller as the Lakeside front desk.')
  // A reload finds it as it was left, still open.
  await page.reload()
  await expectState(page, 'ready')
  await expect(page.locator('.react-flow__node .step').first()).toContainText('Greet the caller as the Lakeside front desk.')
  await button(page, 'Apply').click()
  await expectState(page, 'applied')
  await expect(page.locator('.react-flow__node .step').first()).toContainText('Greet the caller as the Lakeside front desk.')
})

test('the menu opens a finished build, ready to apply', async ({ page }) => {
  await (await menu(page)).getByRole('button', { name: 'Open a finished build' }).first().click()
  // Everything in it is new, so nothing is marked: it looks like any agent, and follows the level of detail.
  await expect(page.locator('.preview-chip')).toContainText('Proposed first draft')
  await expect(page.locator('.step').first()).toBeVisible()
  await expect(page.locator('.step.added, .edge-path.added')).toHaveCount(0)
  await expectState(page, 'ready')
  await expect(card(page)).toContainText('Not tested with calls')
  const used = page.url()
  await button(page, 'Apply').click()
  await expect(page.locator('.agent-name')).toHaveText('Lakeside Family Clinic')
  // Used now: the next one is fresh.
  await (await menu(page)).getByRole('button', { name: 'Open a finished build' }).first().click()
  await expect(page).not.toHaveURL(used)
  await expect(page.locator('.agent-name')).toHaveText('Lakeside Family Clinic')
  await expectState(page, 'ready')
})

test('a new agent can be read, called and followed before it is applied', async ({ page }) => {
  await (await menu(page)).getByRole('button', { name: 'Open a finished build' }).first().click()
  await expectState(page, 'ready')
  const chip = page.locator('.preview-chip')
  // Who will call it, on the card under its steps.
  await card(page).getByRole('button', { name: /^4 test callers/ }).click()
  await card(page).getByRole('button', { name: /^Moves an appointment/ }).click()
  await expect(card(page).locator('.cc-told').last()).not.toBeEmpty()
  // The same four in the Test tab. Your own call goes to the proposed agent, and so do theirs.
  await page.locator('.topbar').getByRole('button', { name: 'Test', exact: true }).click()
  const callers = page.getByRole('region', { name: 'Test callers' })
  await expect(callers.getByRole('listitem')).toHaveCount(4)
  await expect(callers.getByRole('button', { name: 'Run all' })).toBeEnabled()
  const start = page.getByRole('button', { name: 'Start call' })
  await expect(start).toBeEnabled()
  // Hidden, there is only the empty draft: the way back is there.
  await chip.getByRole('button', { name: 'Hide' }).click()
  await expect(start).toBeDisabled()
  await page.getByRole('button', { name: 'Show it to call it' }).click()
  await expect(chip).toBeVisible()
  await expect(start).toBeEnabled()

  await runCalls(page)
  await expect(card(page).getByRole('button', { name: /^Test with calls/ })).toBeHidden()
  // The given calls know nothing of this agent's steps: how they went doesn't matter here.
  await expect(callers.getByText('Went wrong')).toHaveCount(4, { timeout: 20_000 })
  // Any of them can call again, as often as one likes.
  const ran = page.waitForRequest((r) => r.url().endsWith('/seed-runs'))
  await callers.getByRole('listitem').filter({ hasText: 'Books a visit' }).hover()
  await callers.getByRole('button', { name: 'Run Books a visit' }).click()
  expect((await ran).postDataJSON().proposal_id).toBeTruthy()
  await expect(chip).toBeVisible()
  await page.getByRole('button', { name: 'Run again' }).click()
  await expect(page.getByRole('button', { name: 'Run again' })).toBeVisible({ timeout: 20_000 })
  await expect(page.locator('.call-panel')).toContainText('Proposed change')
  await page.getByRole('button', { name: 'Back to Test' }).click()
  await expect(callers.getByRole('listitem')).toHaveCount(4)
  await card(page).getByRole('list', { name: 'Checks' }).getByRole('button').first().click()
  const calls = page.locator('.calls-page')
  await calls.locator('.cl-back').click()
  await calls.getByRole('button', { name: 'Moves an appointment' }).click()
  await calls.getByRole('button', { name: 'Show on graph' }).click()
  await expect(page.locator('.last-call-open')).toContainText('Moves an appointment')
  await expect(chip).toContainText('Proposed first draft')
  await expect(page.locator('.react-flow__node').first()).toBeVisible()
  // From its calls back to the change, also after it was hidden.
  await chip.getByRole('button', { name: 'Hide' }).click()
  await page.goBack()
  await calls.locator('.cl-back').click()
  await calls.getByRole('button', { name: 'Show change' }).click()
  await expect(chip).toBeVisible()
  await expect(page.locator('.react-flow__node').first()).toBeVisible()
})

test('a test call of a change is shown on what it ran on: after on the change, before on the draft', async ({ page }) => {
  await ask(page, 'Look at call 099 and fix what went wrong.')
  await runCalls(page)
  await card(page).getByRole('list', { name: 'Checks' }).getByRole('button').first().click()
  const calls = page.locator('.calls-page')
  const [chip, lit] = [page.locator('.preview-chip'), page.locator('.last-call-open')]
  // One that is still on the phone is followed.
  await calls.getByRole('button', { name: 'Moves an appointment' }).click()
  await expect(calls.locator('.call-live')).toBeVisible()
  await calls.getByRole('button', { name: 'Show on graph' }).click()
  await expect(lit).toContainText('On the phone')
  await expect(page.locator('.is-live')).toHaveCount(1)
  await expect(lit).toContainText('Ended in', { timeout: 20_000 })
  await expect(page.locator('.is-live')).toHaveCount(0)
  await expect(chip).toBeVisible()
  // One made before the change ran on the draft, so the change makes way for it.
  await page.goBack()
  await expect(calls).toBeVisible()
  for (let i = 0; i < 6 && !(await calls.getByText(/^Before, /).isVisible()); i++) await calls.getByRole('button', { name: 'Previous call' }).click()
  await expect(calls.getByText(/^Before, /)).toBeVisible()
  await calls.getByRole('button', { name: 'Show on graph' }).click()
  await expect(lit).toBeVisible()
  await expect(chip).toBeHidden()
})

test('a test caller calls the change that is showing, from the Test tab, and is followed on it', async ({ page }) => {
  await ask(page, 'Look at call 099 and fix what went wrong.')
  await expectState(page, 'ready')
  await page.locator('.topbar').getByRole('button', { name: 'Test', exact: true }).click()
  const callers = page.getByRole('region', { name: 'Test callers' })
  const row = callers.getByRole('listitem').filter({ hasText: 'Moves an appointment' })
  await row.hover()
  await row.getByRole('button', { name: /^Run / }).click()
  await expect(page.locator('.is-live')).toHaveCount(1)
  await expect(page.locator('.preview-chip')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Run again' })).toBeVisible({ timeout: 30_000 })
  await page.getByRole('button', { name: 'Back to Test' }).click()
  await expect(row.locator('.sr-only').first()).toHaveText(/^Went/)
  await expect(card(page)).toContainText('Not tested with calls')
  // The draft has its own list, where nobody has called.
  await page.locator('.preview-chip').getByRole('button', { name: 'Hide' }).click()
  await expect(row.locator('.sr-only').first()).toHaveText('Not called yet')
})
