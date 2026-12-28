import type { Page } from '@playwright/test'
import { expect, open, step, test as base } from './fixtures'

// The copilot's path, from a question to a changed draft, on the scripted copilot (src/copilot/fake.ts). Each test
// edits its own copy of the agent: applying a change writes its real draft.

const test = base.extend<{ agent: string }>({
  agent: async ({ request, page }, use, info) => {
    const name = `Copilot ${info.testId.slice(-6)}`
    const { agent } = await (await request.post('/api/agents', { data: { mode: 'duplicate', from_agent_id: 'clinic_scheduler', name } })).json()
    await request.post(`/api/agents/${agent.id}/versions`)
    await page.addInitScript(() => localStorage.setItem('prosper.copilot.pace', '0.05'))
    await page.goto('/?copilot=fake')
    await open(page, name)
    await page.getByRole('button', { name: 'Copilot', exact: true }).click()
    await expect(copilot(page)).toBeVisible()
    await use(agent.id)
    await request.delete(`/api/agents/${agent.id}`)
  },
})

const copilot = (page: Page) => page.getByRole('region', { name: 'Copilot' })
const box = (page: Page) => page.getByRole('textbox', { name: 'Message the copilot' })
const card = (page: Page) => page.getByRole('region', { name: /^Change: / }).last()
/** What the card waits for: its `data-state`. */
const expectState = (page: Page, state: string) => expect(card(page)).toHaveAttribute('data-state', state)
const button = (page: Page, name: string) => card(page).getByRole('button', { name, exact: true })
/** The button that shows the change in a place. */
const showIn = (page: Page, place: 'the graph' | 'settings' | 'guidelines') => card(page).getByTitle(`Show in ${place}`)
const ask = async (page: Page, text: string) => {
  await box(page).fill(text)
  await box(page).press('Enter')
}
const chat = async (page: Page, name: string) => {
  await copilot(page).locator('.cp-title').click()
  await page.getByRole('dialog', { name: 'Chats' }).getByRole('button', { name: new RegExp(`^State: ${name}`) }).click()
}
const draft = async (page: Page, id: string) => (await (await page.request.get(`/api/agents/${id}`)).json()).draft.config
const names = async (page: Page, id: string) => (await draft(page, id)).nodes.map((n: { name: string }) => n.name)
const instructions = async (page: Page, name: string, text: string) => {
  await step(page, name).click()
  await page.locator('.dock-side textarea').first().fill(text)
}

test.describe('copilot @writes', () => {
  const checks = (page: Page) => card(page).getByRole('list', { name: 'Checks' })
  const result = (page: Page, text: string | RegExp) => checks(page).getByRole('listitem').filter({ hasText: text })
  const top = (page: Page) => page.locator('.topbar')

  test('ask, watch it work, see what changes, apply as a version, undo as a version', async ({ page, agent }) => {
    await box(page).fill('Callers who move')
    await box(page).press('Shift+Enter')
    await box(page).pressSequentially('end up with two')
    await expect(box(page)).toHaveValue('Callers who move\nend up with two')
    await box(page).press('Enter')
    await expectState(page, 'ready')
    // What it did is one line, then one per kind, then each thing. That it proposed something is the card's to say.
    await expect(copilot(page).getByText('Write the change')).toHaveCount(0)
    await copilot(page).getByRole('button', { name: /^Looked into 1 call and 1 step/ }).click()
    await expect(copilot(page).getByRole('button', { name: /^Searched the calls/ })).toBeVisible()
    await copilot(page).getByRole('button', { name: /^Read call 099/ }).click()
    await expect(copilot(page).getByText('Got back')).toBeVisible()
    // The words that come after it don't push it up: the open card is the last thing in the chat.
    await expect(copilot(page).getByText('I also wrote the guideline down')).toBeVisible()
    expect(await copilot(page).locator('.cp-scroll').evaluate((el) => [...el.querySelectorAll('.cp-text, .cc')].at(-1)!.classList.contains('cc'))).toBe(true)

    await expect(card(page)).toContainText('Callers who move an appointment keep only the new one.')
    // Where the arrows go is for the graph to show. The card has the words.
    await expect(showIn(page, 'the graph')).toHaveText('2 steps, 2 transitions')
    await expect(showIn(page, 'guidelines')).toHaveText('1 guideline')
    await expect(card(page).getByRole('list', { name: 'Instructions' }).getByRole('listitem')).toHaveText(['Pick slotinstructions, tools', 'Move appointmentnew step'])
    await expect(card(page).getByRole('group', { name: 'Guidelines' })).toContainText('the old one is cancelled in the same call')
    await expect(result(page, 'Breaks no guideline')).toBeVisible()
    await expect(result(page, 'Not tested with calls')).toBeVisible()
    // Again if it missed: the card still moves while the last words above it arrive.
    await expect(async () => {
      await page.mouse.move(0, 0)
      await button(page, 'Test with calls ~$0.29').hover()
      await expect(page.locator('.hint-text')).toHaveText('9 calls by 5 simulated callers, about 2 min. 1 of them has to do with this change, the other 4 check that nothing else broke.', { timeout: 1500 })
    }).toPass()
    // Previewed, not applied.
    await expect(step(page, 'Move appointment')).toContainText('Added')
    await expect(step(page, 'Pick slot')).toContainText('Changed')
    expect(await names(page, agent)).not.toContain('move_appointment')

    await button(page, 'Apply').click()
    await expectState(page, 'applied')
    await expect(card(page)).toContainText('Applied as v2')
    await expect(card(page)).toContainText('Not tested with calls')
    await expect(page.locator('.ver-menu')).toHaveText('v2')
    await expect(page.locator('.preview-chip')).toBeHidden()
    await expect(step(page, 'Move appointment')).not.toContainText('Added')
    // What was changed stays on it, and nothing is shown as proposed any more.
    await expect(card(page).getByRole('list', { name: 'Instructions' })).toBeVisible()
    await expect(showIn(page, 'the graph')).toHaveAttribute('aria-pressed', 'false')
    const doc = await draft(page, agent)
    expect(doc.guidelines.map((g: { id: string }) => g.id)).toContain('gl_move_same_call')
    expect(doc.nodes.map((n: { name: string }) => n.name)).toContain('move_appointment')

    await button(page, 'Undo').click()
    await expect(step(page, 'Move appointment')).toBeHidden()
    await expect(card(page)).toContainText('Applied as v2, no longer in the agent')
    await expect(button(page, 'Undo')).toHaveCount(0)
    await expect(page.locator('.ver-menu')).toHaveText('v3')
    expect(await names(page, agent)).not.toContain('move_appointment')
  })

  test('what changed inside a step opens, and the chat rests at the buttons', async ({ page, agent: _ }) => {
    await page.setViewportSize({ width: 1280, height: 700 })
    await page.evaluate(() => localStorage.setItem('prosper.copilot.pace', '0.2'))
    await ask(page, 'Callers end up with two')
    await expectState(page, 'ready')
    await expect(copilot(page).getByText('I also wrote the guideline down')).toHaveCount(1)
    const edits = card(page).getByRole('list', { name: 'Instructions' })
    // A new guideline has no number in today's list.
    await expect(card(page).getByRole('group', { name: 'Guidelines' }).getByRole('listitem')).toHaveText(/^\+When a caller moves/)
    const atButtons = () => expect(button(page, 'Discard')).toBeInViewport({ ratio: 1 })
    await atButtons()
    // The results that come in don't push the buttons out.
    await button(page, 'Test with calls ~$0.29').click()
    await expect(checks(page)).toContainText(/of 3 done/)
    await expect(button(page, 'Stop')).toBeInViewport({ ratio: 1 })
    await expectState(page, 'ready')
    await atButtons()

    const pick = edits.getByRole('button', { name: 'Pick slot instructions, tools' })
    await pick.click()
    await expect(pick).toHaveAttribute('aria-expanded', 'true')
    await expect(edits.getByRole('listitem').first()).toContainText(/also cancel the old one.*Tools.*Cancel appointment/)
    await expect(pick).toBeInViewport()
    await pick.click()
    await expect(edits).not.toContainText('also cancel the old one')
  })

  test('undo in the top bar takes the whole change out of the draft, and redo brings it back', async ({ page, agent }) => {
    await chat(page, 'not tested yet')
    await button(page, 'Apply').click()
    await expectState(page, 'applied')
    await top(page).getByRole('button', { name: 'Undo' }).click()
    await expect(step(page, 'Move appointment')).toBeHidden()
    await expect.poll(() => names(page, agent)).not.toContain('move_appointment')
    await expect(card(page)).toContainText('no longer in the agent')
    await top(page).getByRole('button', { name: 'Redo' }).click()
    await expect(step(page, 'Move appointment')).toBeVisible()
    await expect(card(page)).not.toContainText('no longer in the agent')
  })

  test('test calls run when asked for, their results come in where they stay, and Apply stays open', async ({ page, agent: _ }) => {
    await chat(page, 'not tested yet')
    await page.evaluate(() => localStorage.setItem('prosper.copilot.pace', '0.3'))
    await button(page, 'Test with calls ~$0.29').click()
    await expectState(page, 'checking')
    await expect(card(page)).toContainText(/min left/)
    await expect(result(page, 'Does it fix the problem?')).toContainText(/\d of 3 done/)
    await expect(result(page, 'Are other callers still fine?')).toContainText(/\d of 4 done/)
    await expect(button(page, 'Apply')).toBeEnabled()
    await expect(button(page, 'Stop')).toBeVisible()
    await expectState(page, 'ready')
    await expect(result(page, 'Fixes the problem')).toContainText('3 of 3 calls, was 0 of 2')
    await expect(result(page, 'Other callers still fine')).toContainText('4 of 4')
    await expect(checks(page)).not.toContainText('Not tested with calls')
    // Nothing is left to find out.
    await expect(card(page).getByRole('button', { name: /^Test/ })).toHaveCount(0)
    await page.setViewportSize({ width: 1440, height: 640 })
    // The words for a screen reader stay in the chat's own scrolling: below it they made the whole page scroll.
    expect(await page.evaluate(() => document.documentElement.scrollHeight - innerHeight)).toBe(0)
    await button(page, 'Apply').click()
    await expect(result(page, 'Fixes the problem')).toBeVisible()
  })

  test('a result opens the call that went wrong, and the others the test calls of the change', async ({ page, agent: _ }) => {
    await chat(page, 'a problem in the test calls')
    const problem = result(page, 'A patient who gets their birthday wrong').getByRole('button')
    await problem.click()
    await expect(page).toHaveURL(/calls\/clinic_scheduler-024\?change=/)
    await expect(problem).toHaveAttribute('aria-current', 'true')
    const fixed = result(page, 'Fixes the problem').getByRole('button')
    await expect(fixed).not.toHaveAttribute('aria-current', 'true')
    // Up from the call are all the calls of the change, one line per caller, and up from those the test calls.
    const calls = page.locator('.calls-page')
    await calls.locator('.cl-back').click()
    await expect(calls.locator('.cl.by-caller').filter({ hasText: 'Gets their birthday wrong first' }).locator('.cl-mark.bad')).toBeVisible()
    await calls.locator('.cl.by-caller').filter({ hasText: 'Moves an appointment' }).getByRole('button').click()
    await expect(page).toHaveURL(/calls\/clinic_scheduler-\d+\?change=/)
    await fixed.click()
    await expect(page).toHaveURL(/calls\?change=[^&]+$/)
    await calls.locator('.cl-back').click()
    await expect(calls.locator('.cl.test').first()).toContainText('Change')
    await calls.locator('.cl.test button').first().click()
    await calls.getByRole('button', { name: 'Show change' }).click()
    await expect(card(page)).toBeInViewport()
  })

  test('test calls can be stopped, and what was skipped is on the card', async ({ page, agent: _ }) => {
    await chat(page, 'not tested yet')
    await page.evaluate(() => localStorage.setItem('prosper.copilot.pace', '0.3'))
    await button(page, 'Test with calls ~$0.29').click()
    await expect(checks(page)).toContainText(/of 3 done/)
    await button(page, 'Stop').click()
    await expectState(page, 'ready')
    await expect(result(page, 'The test calls were stopped before they were done')).toBeVisible()
    await expect(button(page, 'Test with calls ~$0.29')).toBeVisible()
    await button(page, 'Apply').click()
    await expect(card(page)).toContainText('The test calls were stopped before they were done')
  })

  test('a problem comes first and blocks nothing: ask for a fix, or apply with it known', async ({ page, agent }) => {
    await ask(page, 'Make it fail')
    await expectState(page, 'ready')
    await expect(checks(page).getByRole('listitem').first()).toContainText('In Pick slot the agent can still confirm without cancelling the old appointment')
    // The code has said no already: calls would only cost.
    await expect(card(page).getByRole('button', { name: /^Test/ })).toHaveCount(0)
    await button(page, 'Ask for a fix').click()
    await expect(copilot(page).locator('.cp-user').last()).toHaveText('Fix this problem: In Pick slot the agent can still confirm without cancelling the old appointment.')
    await expect(copilot(page).locator('.cc.closed')).toContainText('Revised: Tell the agent to cancel the old appointment')
    await expectState(page, 'ready')
    await expect(checks(page).locator('.ck.problem')).toHaveCount(0)

    await chat(page, 'a problem in the test calls')
    await expect(checks(page).getByRole('listitem').first()).toContainText('2 of 3 calls, was 0 of 3')
    await expect(checks(page).getByRole('listitem').last()).toContainText('Also happened before the change')
    await button(page, 'Apply anyway').click()
    await expectState(page, 'applied')
    await expect(card(page)).toContainText('Applied as v2 with a known problem')
    await expect(card(page)).toContainText('A patient who gets their birthday wrong')
    expect(await names(page, agent)).toContain('move_appointment')
    await button(page, 'Ask for a fix').click()
    await expect(copilot(page).locator('.cp-user').last()).toContainText('was applied with it.')
    // The applied one stays where it is, and the new one comes last.
    await expectState(page, 'ready')
    await expect(copilot(page).getByRole('region', { name: /^Change: / })).toHaveCount(2)
  })

  test('an edit that touches the same step is a clash: named, never merged, redone on the current draft', async ({ page, agent }) => {
    await ask(page, 'Callers end up with two')
    await expectState(page, 'ready')
    // While the change shows, its steps are edited in the change. The draft's own are behind Hide.
    await page.locator('.preview-chip').getByRole('button', { name: 'Hide' }).click()
    await instructions(page, 'Pick slot', 'Offer one opening only.')
    await expectState(page, 'clash')
    await expect(card(page)).toContainText('This no longer fits your draft. You also changed the instructions of Pick slot.')
    await expect(page.locator('.preview-chip')).toBeHidden()
    await expect(card(page).getByRole('button', { name: /^(Apply|Test|\d)/ })).toHaveCount(0)
    // Reading further up when asking: the answer still comes into view.
    await copilot(page).locator('.cp-scroll').evaluate((el) => el.scrollBy(0, -200))
    await button(page, 'Redo on my draft').click()
    await expectState(page, 'ready')
    await expect(card(page).getByRole('heading')).toBeInViewport()
    await expect.poll(async () => JSON.stringify(await draft(page, agent))).toContain('Offer one opening only.')
  })

  test('a proposed step is edited in the change, and Apply takes it in', async ({ page, agent }) => {
    await chat(page, 'test calls passed')
    const before = await draft(page, agent)
    await step(page, 'Pick slot').click()
    const panel = page.locator('.dock-side')
    await expect(panel).toContainText('Proposed, not applied')
    await panel.getByLabel('Proposed instructions').fill('Offer one opening only.')
    await expect(step(page, 'Pick slot')).toContainText('Offer one opening only.')
    await expect(result(page, 'The agent was edited after these calls')).toBeVisible()
    // A step that is only in the change.
    await step(page, 'Move appointment').click()
    await panel.getByLabel('When to take Appointment moved').fill('Both are done.')
    await panel.getByLabel('Appointment moved goes to').selectOption({ label: 'Transfer' })
    await expect(panel.getByLabel('Appointment moved goes to')).toHaveValue(before.nodes.find((n: { name: string }) => n.name === 'transfer').id)
    await panel.getByRole('button', { name: 'Find open slots' }).click()
    await expect(panel.getByRole('button', { name: 'Find open slots' })).toHaveAttribute('aria-pressed', 'false')
    expect(await draft(page, agent)).toEqual(before)
    // The last words are in, however fast Apply comes after them.
    await panel.getByLabel('Proposed instructions').fill('Move it, then say so.')
    await button(page, 'Apply').click()
    await expectState(page, 'applied')
    const now = await draft(page, agent)
    const at = (name: string) => now.nodes.find((n: { name: string }) => n.name === name)
    expect(at('pick_slot').task_messages[0].content).toBe('Offer one opening only.')
    expect(at('move_appointment')).toMatchObject({ task_messages: [{ content: 'Move it, then say so.' }], tools: ['book_appointment', 'cancel_appointment'], edges: [{ description: 'Both are done.', target: 'transfer' }] })
  })

  test('a proposed step waits while its test calls run', async ({ page, agent: _ }) => {
    await chat(page, 'test calls running')
    await step(page, 'Move appointment').click()
    await expect(page.locator('.dock-side')).toContainText('You can edit this once the test calls are done.')
    await expect(page.getByLabel('Proposed instructions')).toBeDisabled()
  })

  test('an edit somewhere else: the test calls are marked as older, Apply stays open and both are in', async ({ page, agent }) => {
    await chat(page, 'test calls passed')
    await instructions(page, 'Ask intent', 'Ask what they need.')
    await expect(result(page, 'The agent was edited after these calls')).toBeVisible()
    await expectState(page, 'ready')
    // The change stays on the graph, now on the edited draft: the edit itself isn't marked as proposed.
    await expect(step(page, 'Move appointment')).toContainText('Added')
    await expect(step(page, 'Ask intent')).toContainText('Ask what they need.')
    await expect(step(page, 'Ask intent')).not.toContainText('Changed')
    await expect(button(page, 'Test with calls ~$0.29')).toBeVisible()
    await button(page, 'Apply').click()
    await expectState(page, 'applied')
    await expect(card(page)).toContainText('The agent was edited after these calls')
    expect(await names(page, agent)).toContain('move_appointment')
    expect(JSON.stringify(await draft(page, agent))).toContain('Ask what they need.')
  })

  test('discarding puts the graph back and leaves the draft alone', async ({ page, agent }) => {
    await chat(page, 'not tested yet')
    const graph = showIn(page, 'the graph')
    await expect(step(page, 'Move appointment')).toBeVisible()
    await expect(graph).toHaveAttribute('aria-pressed', 'true')
    await page.locator('.preview-chip').getByRole('button', { name: 'Hide' }).click()
    await expect(step(page, 'Move appointment')).toBeHidden()
    await expect(graph).toHaveAttribute('aria-pressed', 'false')
    await graph.click()
    await expect(step(page, 'Move appointment')).toBeVisible()
    await button(page, 'Discard').click()
    await expectState(page, 'discarded')
    await expect(card(page)).toContainText('Discarded: Cancel the old appointment')
    await expect(step(page, 'Move appointment')).toBeHidden()
    expect(await names(page, agent)).not.toContain('move_appointment')
  })

  test('one change edits the graph, the guidelines and the settings, and going back is a card like any other', async ({ page, agent }) => {
    await chat(page, 'changes everything')
    await expect(card(page)).toContainText(/Voice.*Matilda.*Sarah/)
    await expect(card(page).locator('.cc-place')).toHaveText(['1 step, 1 transition', '2 guidelines', 'Settings'])
    const before = (await draft(page, agent)).nodes
    await chat(page, 'back to a version')
    await expect(card(page).getByRole('heading')).toHaveText('Back to version 1')
    await expect(card(page)).toContainText('Only the instructions of Pick slot differ.')
    await button(page, 'Apply').click()
    await expect(card(page)).toContainText('Applied as v2')
    expect((await draft(page, agent)).nodes).not.toEqual(before)
  })

  test('a change is close enough to read, and Fit shows everything again', async ({ page, agent: _ }) => {
    await chat(page, 'not tested yet')
    const zoom = () => page.locator('.react-flow__viewport').evaluate((e) => new DOMMatrix(getComputedStyle(e).transform).a)
    await expect(step(page, 'Move appointment')).toBeInViewport({ ratio: 1 })
    await expect.poll(zoom).toBeGreaterThanOrEqual(0.6)
    await page.getByRole('button', { name: 'Show whole graph', exact: true }).click()
    await expect(step(page, 'Greeting')).toBeInViewport()
  })

  test('calls read side by side are one line, opened to who called, what was asked and what was found', async ({ page, agent: _ }) => {
    await page.evaluate(() => localStorage.setItem('prosper.copilot.pace', '0.4'))
    await ask(page, 'Read the last calls')
    const line = copilot(page).getByRole('button', { name: /Reading 8 calls/ })
    await expect(line).toContainText(/\d done/)
    await line.click()
    const row = (name: string | RegExp) => copilot(page).locator('.sa-row').filter({ hasText: name })
    await expect(row(/./)).toHaveCount(8)
    const done = copilot(page).getByRole('button', { name: /^Read 8 calls/ })
    await expect(done).toContainText('2 kept two appointments', { timeout: 10_000 })
    // It stays open, the unremarkable ones together.
    await expect(row('6 other callers')).toContainText('Moved')
    await row('Linda Alvarez').getByRole('button').first().click()
    await expect(copilot(page).getByText('Does the caller still have the old appointment at the end of the call?')).toBeVisible()
    const quote = copilot(page).getByRole('button', { name: /Tuesday, December 15, at 11 in the morning/ })
    await quote.click()
    await expect(page).toHaveURL(/calls\/clinic_scheduler-018$/)
    // No word about who did it.
    await expect(copilot(page).locator('.cp-scroll')).not.toContainText(/subagent|token|terra/i)
  })

  test('in the background they keep their line while the copilot goes on, and Stop ends them too', async ({ page, agent: _ }) => {
    await page.evaluate(() => localStorage.setItem('prosper.copilot.pace', '0.6'))
    await ask(page, 'Read the last calls in the background')
    await expect(copilot(page).getByText('Reading the step Pick slot')).toBeVisible()
    await expect(copilot(page).getByRole('button', { name: /^Reading 8 calls/ })).toBeVisible()
    await expect(copilot(page).getByRole('img', { name: 'The copilot is working' })).toHaveCount(1)
    await copilot(page).getByRole('button', { name: 'Stop' }).click()
    await expect(copilot(page).getByRole('button', { name: /^Read \d of 8 calls/ })).toBeVisible()
    await expect(copilot(page).getByText('Stopped by you. Nothing was changed.')).toBeVisible()
  })

  test('Stop ends the run, and the chat goes on', async ({ page, agent: _ }) => {
    await page.evaluate(() => localStorage.setItem('prosper.copilot.pace', '1'))
    // Its icon in the top bar turns meanwhile, but not for somebody who asked for less motion.
    const turning = () => page.getByRole('button', { name: 'Copilot', exact: true }).locator('svg').evaluate((e) => e.getAnimations().length > 0)
    expect(await turning()).toBe(false)
    await ask(page, 'Callers end up with two')
    await expect.poll(turning).toBe(true)
    // The same sign turns at the end of the chat, in place of words.
    const working = copilot(page).getByRole('img', { name: 'The copilot is working' })
    await expect(working).toBeVisible()
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await expect.poll(turning).toBe(false)
    await page.emulateMedia({ reducedMotion: null })
    await expect.poll(turning).toBe(true)
    await copilot(page).getByRole('button', { name: 'Stop' }).click()
    await expect(copilot(page).getByText('Stopped by you. Nothing was changed.')).toBeVisible()
    await expect.poll(turning).toBe(false)
    await expect(working).toHaveCount(0)
    await expect(copilot(page).getByRole('button', { name: 'Send' })).toBeVisible()
  })

  test('a question with choices is answered with one click', async ({ page, agent: _ }) => {
    await chat(page, 'your edit says')
    await copilot(page).getByRole('button', { name: /Leave it for the front desk/ }).click()
    await expect(copilot(page).locator('.cp-user').last()).toHaveText('Leave it for the front desk')
  })

  test('beside an open editor the chip of a change is one line', async ({ page, agent: _ }) => {
    await chat(page, 'not tested yet')
    // With the list of chats open too, the graph is at its narrowest.
    await page.getByRole('button', { name: 'Open side panel' }).click()
    for (const width of [1440, 1280]) {
      await page.setViewportSize({ width, height: 900 })
      await step(page, 'Ask intent').click()
      await expect(page.getByRole('textbox', { name: 'Step name' }).filter({ visible: true })).toBeVisible()
      await expect
        .poll(() =>
          page.locator('.preview-chip').evaluate((chip) => {
            const [c, bar, graph] = [chip, document.querySelector('.tool-pill')!, document.querySelector('.graph-wrap')!].map((el) => el.getBoundingClientRect())
            const inside = [...chip.querySelectorAll('strong, button')].every((el) => {
              const r = el.getBoundingClientRect()
              return r.left >= c.left && r.right <= c.right && r.top >= c.top && r.bottom <= c.bottom && r.height < 30
            })
            return inside && c.right <= graph.right && c.left >= bar.right && c.top === bar.top && c.height === bar.height
          }),
        )
        .toBe(true)
    }
  })

  test('closing the panel ends the preview; the editor keeps working while the copilot does', async ({ page, agent }) => {
    await chat(page, 'not tested yet')
    await expect(page.locator('.preview-chip')).toBeVisible()
    await copilot(page).getByRole('button', { name: 'Close copilot' }).click()
    await expect(page.locator('.preview-chip')).toBeHidden()
    await page.getByRole('button', { name: 'Copilot', exact: true }).click()
    await page.evaluate(() => localStorage.setItem('prosper.copilot.pace', '1'))
    await copilot(page).getByRole('button', { name: 'New chat' }).last().click()
    await ask(page, 'Callers end up with two')
    await expect(copilot(page).getByRole('button', { name: 'Stop' })).toBeVisible()
    await instructions(page, 'Ask intent', 'Ask what they need while it works.')
    await expect.poll(async () => JSON.stringify(await draft(page, agent))).toContain('while it works.')
    await expect(copilot(page).getByRole('button', { name: 'Stop' })).toBeVisible()
  })
})

base('a call shown on the graph and a proposed change take turns', async ({ page }) => {
  await page.goto('/?copilot=fake#/agents/clinic_scheduler')
  await page.getByRole('button', { name: 'Copilot', exact: true }).click()
  await chat(page, 'not tested yet')
  const [change, call, lit] = [page.locator('.preview-chip'), page.locator('.last-call-chip'), page.locator('.edge-chip.lit')]
  await expect(change).toBeVisible()
  // Asked for the call: the change makes way.
  await page.goto('/?copilot=fake#/agents/clinic_scheduler/calls/clinic_scheduler-099')
  await page.locator('.calls-page').getByRole('button', { name: 'Show on graph' }).click()
  await expect(call).toBeVisible()
  await expect(lit).not.toHaveCount(0)
  await expect(change).toBeHidden()
  // And the other way round: the call never went the way the change would send it.
  await showIn(page, 'the graph').click()
  await expect(change).toBeVisible()
  await expect(call).toBeHidden()
  await expect(lit).toHaveCount(0)
  await change.getByRole('button', { name: 'Hide' }).click()
  await expect(call).toBeVisible()
  await expect(lit).not.toHaveCount(0)
})

base('a suggestion is one Enter away, the whole graph is in view beside the panel, then the change', async ({ page }) => {
  const failed: string[] = []
  page.on('response', (r) => r.status() >= 400 && failed.push(`${r.status()} ${r.url()}`))
  page.on('pageerror', (e) => failed.push(String(e)))
  const inView = async () => {
    const canvas = (await page.locator('.graph-wrap').boundingBox())!
    for (const node of await page.locator('.react-flow__node').all()) {
      const b = (await node.boundingBox())!
      expect(b.x >= canvas.x && b.x + b.width <= canvas.x + canvas.width && b.y >= canvas.y && b.y + b.height <= canvas.y + canvas.height).toBe(true)
    }
  }
  await page.setViewportSize({ width: 1512, height: 900 })
  await page.addInitScript(() => localStorage.setItem('prosper.copilot.pace', '0.05'))
  await page.goto('/?copilot=fake#/agents/clinic_scheduler')
  await expect(page.locator('.react-flow__node').first()).toBeVisible()
  await page.getByRole('button', { name: 'Copilot', exact: true }).click()
  await expect(inView).toPass()
  await copilot(page).getByRole('button', { name: /^Find what goes wrong/ }).click()
  await expect(box(page)).toBeFocused()
  await page.keyboard.press('Enter')
  await expectState(page, 'ready')
  await expect(step(page, 'Move appointment')).toBeInViewport({ ratio: 1 })
  // Without the change it is the whole graph again.
  await page.locator('.preview-chip').getByRole('button', { name: 'Hide' }).click()
  await expect(inView).toPass()
  // The card says how the checks went; the chat doesn't repeat it.
  await expect(copilot(page).getByText(/checks are running/)).toHaveCount(0)
  expect(failed).toEqual([])
})

base('a call named in a step opens that call', async ({ page }) => {
  await page.goto('/?copilot=fake#/agents/clinic_scheduler')
  await page.getByRole('button', { name: 'Copilot', exact: true }).click()
  await chat(page, 'not tested yet')
  await copilot(page).getByRole('button', { name: /^Looked into/ }).click()
  await copilot(page).getByRole('button', { name: 'Open call', exact: true }).click()
  await expect(page).toHaveURL(/calls\/clinic_scheduler-099$/)
  await expect(page.locator('.calls-page')).toContainText('James Okafor')
  await copilot(page).getByRole('button', { name: 'Open 6 calls' }).click()
  await expect(page.locator('.calls-page .cl-title')).toHaveCount(6)
  // The group stays when one of its calls is open.
  await page.locator('.calls-page .cl-title').first().click()
  await page.locator('.cl-back').click()
  await expect(page.locator('.calls-page .cl-title')).toHaveCount(6)
})
