import type { Page } from '@playwright/test'
import { expect, open, step, test as base, testTab } from './fixtures'
import { CALL_ID, stubTextCall } from './text-call'

// Where a proposed change is shown, the versions, and the calls that run on the draft. On the scripted copilot, each
// test on its own copy of the agent.

const test = base.extend<{ agent: string }>({
  agent: async ({ request, page }, use, info) => {
    const name = `Preview ${info.testId.slice(-6)}`
    const { agent } = await (await request.post('/api/agents', { data: { mode: 'duplicate', from_agent_id: 'clinic_scheduler', name } })).json()
    await request.post(`/api/agents/${agent.id}/versions`)
    await page.goto('/?copilot=fake')
    await open(page, name)
    await use(agent.id)
    await request.delete(`/api/agents/${agent.id}`)
  },
})

const card = (page: Page) => page.getByRole('region', { name: /^Change: / }).last()
const icon = (page: Page, place: string) => card(page).getByTitle(new RegExp(`^Show in (the )?${place}$`))
const lit = (page: Page, place: string) => expect(icon(page, place)).toHaveAttribute('aria-pressed', 'true')
const unlit = (page: Page, place: string) => expect(icon(page, place)).toHaveAttribute('aria-pressed', 'false')
const strip = (page: Page) => page.locator('.proposed-strip:visible')
const chat = async (page: Page, name: string) => {
  await page.getByRole('button', { name: 'Copilot', exact: true }).click()
  await page.locator('.cp-title').click()
  await page.getByRole('dialog', { name: 'Chats' }).getByRole('button', { name: new RegExp(`^State: ${name}`) }).click()
  await expect(card(page)).toBeVisible()
}
const toast = (page: Page) => page.locator('.toast').last()

test.describe('previews @writes', () => {
  test('a change is shown in every place it changes, and an icon is lit only while that place is on screen', async ({ page, agent: _ }) => {
    await chat(page, 'changes everything')
    const chip = page.locator('.preview-chip')
    await expect(chip).toBeVisible()
    await lit(page, 'graph')
    await expect(step(page, 'Cancel reason')).toContainText('Removed')

    await icon(page, 'guidelines').click()
    await expect(page.getByRole('tab', { name: 'Guidelines' })).toHaveAttribute('aria-selected', 'true')
    await expect(strip(page)).toContainText('Proposed change')
    await lit(page, 'guidelines')
    await unlit(page, 'graph')
    await expect(page.getByText('Never ask them why.').last()).toBeInViewport()

    await icon(page, 'settings').click()
    await lit(page, 'settings')
    await unlit(page, 'guidelines')
    await expect(page.getByText('Was Matilda')).toBeInViewport()
    await expect(strip(page)).toHaveCount(1)
    // One more tab beside Guidelines, no split: the graph wasn't showing.
    await expect(page.locator('.dv-tabs-container:visible')).toHaveCount(1)
    // Pressed again it stays. Hide takes it off everywhere, and the settings are as they are.
    await icon(page, 'settings').click()
    await expect(page.getByText('Was Matilda')).toBeVisible()
    await strip(page).getByRole('button', { name: 'Hide' }).click()
    await expect(page.getByText('Was Matilda')).toHaveCount(0)
    await expect(strip(page)).toHaveCount(0)
    await unlit(page, 'settings')
    await page.getByRole('tab', { name: 'Guidelines' }).click()
    await expect(page.locator('.gls:visible')).toBeVisible()
    await expect(page.locator('.gls.proposed')).toHaveCount(0)
  })

  test('settings and guidelines can be edited in a change, and Apply takes the edits in', async ({ page, agent }) => {
    await chat(page, 'changes everything')
    await icon(page, 'settings').click()
    await page.getByLabel('Persona').fill('You are brief.')
    await page.getByLabel('Voice').selectOption({ index: 0 })
    const saved = page.locator('.ag-prop', { hasText: 'Persona' })
    await expect(saved).toContainText('Changed')

    await icon(page, 'guidelines').click()
    const lines = page.locator('.gls.proposed .gl')
    const first = lines.first()
    await expect(first).not.toHaveAttribute('data-proposed')
    await first.hover()
    await first.getByRole('button', { name: 'Edit' }).click()
    await page.getByRole('textbox', { name: 'Guideline' }).fill('Know who is calling first.')
    await page.keyboard.press('Enter')
    await expect(first).toHaveAttribute('data-proposed', 'changed')
    await expect(first.locator('ins')).toContainText('Know who')
    await expect(first.locator('.gl-gate')).toBeVisible() // its check is drawn as on the agent itself
    const count = await lines.count()
    await page.getByRole('button', { name: 'Add a guideline' }).click()
    await page.getByRole('textbox', { name: 'Guideline' }).fill('Say goodbye.')
    await page.keyboard.press('Enter')
    await expect(lines).toHaveCount(count + 1)
    await expect(lines.last()).toContainText('New')
    // The agent has none of it before Apply.
    const draft = async () => (await (await page.request.get(`/api/agents/${agent}`)).json()).draft.config
    expect((await draft()).persona).not.toBe('You are brief.')
    await card(page).getByRole('button', { name: /^Apply/ }).click()
    await expect.poll(async () => (await draft()).persona).toBe('You are brief.')
    const texts = (await draft()).guidelines.map((g: { text: string }) => g.text)
    expect(texts).toContain('Know who is calling first.')
    expect(texts).toContain('Say goodbye.')
  })

  test('with the graph in front, the others open beside it and both show the change', async ({ page, agent: _ }) => {
    await chat(page, 'changes everything')
    await expect(page.locator('.preview-chip')).toBeVisible()
    await icon(page, 'settings').click()
    await expect(page.locator('.dv-tabs-container:visible')).toHaveCount(2)
    await expect(step(page, 'Cancel reason')).toContainText('Removed')
    await expect(page.getByText('Was Matilda')).toBeInViewport()
    await lit(page, 'graph')
    await lit(page, 'settings')
    // The guidelines come up over the graph, and can be put beside it.
    await icon(page, 'guidelines').click()
    await page.locator('.dv-tab').filter({ hasText: 'Guidelines' }).click({ button: 'right' })
    await page.getByRole('menuitem', { name: 'Open to the side' }).click()
    await page.locator('.dv-tab').filter({ hasText: 'Graph' }).click()
    await expect(page.getByText('Never ask them why.').last()).toBeInViewport()
    await expect(step(page, 'Cancel reason')).toBeInViewport()
    await expect(step(page, 'Cancel reason')).toContainText('Removed')
    await lit(page, 'graph')
    await lit(page, 'guidelines')
    // One Hide is enough for both.
    await page.locator('.preview-chip').getByRole('button', { name: 'Hide' }).click()
    await expect(step(page, 'Cancel reason')).not.toContainText('Removed')
    await expect(page.locator('.gls.proposed')).toHaveCount(0)
    await unlit(page, 'guidelines')
  })

  test('a closed graph comes back for the change, and Hide leaves nothing of it', async ({ page, agent: _ }) => {
    await chat(page, 'changes everything')
    await icon(page, 'guidelines').click()
    const tab = page.locator('.dv-tab').filter({ hasText: 'Graph' })
    await tab.click()
    await lit(page, 'graph')
    await tab.getByRole('button').click()
    await expect(page.locator('.react-flow__node')).toHaveCount(0)
    await icon(page, 'graph').click()
    await expect(page.locator('.preview-chip')).toBeVisible()
    await lit(page, 'graph')
    await page.locator('.preview-chip').getByRole('button', { name: 'Hide' }).click()
    await expect(page.locator('.preview-chip')).toHaveCount(0)
    await unlit(page, 'graph')
    await expect(page.locator('.react-flow__node').filter({ hasText: 'Removed' })).toHaveCount(0)
  })

  test('discarding ends the preview wherever it is', async ({ page, agent: _ }) => {
    await chat(page, 'changes everything')
    await icon(page, 'guidelines').click()
    await expect(strip(page)).toBeVisible()
    await card(page).getByRole('button', { name: 'Discard' }).click()
    await expect(strip(page)).toHaveCount(0)
    await expect(page.getByText('Never ask them why.')).toHaveCount(0)
  })
})

test.describe('versions @writes', () => {
  test('the draft is on top with what it changes, and a message can be reworded', async ({ page, agent, request }) => {
    const { draft } = await (await request.get(`/api/agents/${agent}`)).json()
    draft.config.nodes.find((s: { name: string }) => s.name === 'greeting').task_messages[0].content = 'Say hi.'
    await request.put(`/api/agents/${agent}/draft`, { data: { config: draft.config, base_revision: draft.revision } })
    await page.reload()
    await page.locator('.ver-menu').click()
    await page.locator('.mv-pick').first().click()
    const rows = page.locator('.mvs .mv')
    await expect(rows.first()).toContainText('1 unsaved edit')
    await expect(page.locator('.topbar')).toContainText('Unsaved edits')
    await rows.first().getByRole('button', { name: '1 unsaved edit' }).click()
    await expect(rows.first().locator('.mv-body')).toContainText('Say hi.')
    await rows.first().getByRole('button', { name: 'Save v2' }).click()
    await expect(rows.first().locator('.mv-n')).toHaveText('v2')
    await expect(rows.first()).toContainText('Current')
    await rows.first().locator('.mv-msg').click()
    await rows.first().getByRole('button', { name: 'Reword the message' }).click()
    await page.getByRole('textbox', { name: 'Message of v2' }).fill('A shorter hello')
    await page.keyboard.press('Enter')
    await expect(rows.first().locator('.mv-msg')).toHaveText('A shorter hello')
    await expect.poll(async () => JSON.stringify(await (await request.get(`/api/agents/${agent}/versions`)).json())).toContain('A shorter hello')
  })
})

test.describe('calls on the draft @writes', () => {
  test('a text call runs on the draft and makes no version', async ({ page, agent, request }) => {
    await stubTextCall(page, agent)
    await testTab(page).click()
    await page.getByRole('radio', { name: 'Text' }).click()
    const asked = page.waitForRequest('**/text-calls')
    await page.getByRole('button', { name: 'Start call' }).click()
    expect((await asked).postDataJSON()).toMatchObject({ draft: true })
    expect(await (await request.get(`/api/agents/${agent}/versions`)).json()).toHaveLength(1)
  })

  test('a call runs on the change that is showing and lights there; after Hide, on the draft', async ({ page, agent }) => {
    await stubTextCall(page, agent)
    await chat(page, 'changes everything')
    const chip = page.locator('.preview-chip')
    await expect(chip).toBeVisible()
    await testTab(page).click()
    const setup = page.getByRole('region', { name: 'New call' })
    await expect(setup).toContainText('Calls the proposed change.')
    await page.getByRole('radio', { name: 'Text' }).click()
    const asked = page.waitForRequest('**/text-calls')
    await page.getByRole('button', { name: 'Start call' }).click()
    const sent = (await asked).postDataJSON()
    expect(sent.proposal_id).toBeTruthy()
    expect(sent.draft).toBeUndefined()
    await expect(step(page, 'Greeting')).toContainText('LIVE')
    await expect(chip).toBeVisible()
    // Hidden, the draft doesn't show a way the call never went.
    await chip.getByRole('button', { name: 'Hide' }).click()
    await expect(step(page, 'Greeting')).not.toContainText('LIVE')
    await page.getByRole('button', { name: 'End call' }).click()
    await expect(page.locator('.tc-meta')).toContainText('Proposed change')
    await page.getByRole('button', { name: 'Back to Test' }).click()
    await expect(setup).not.toContainText('Calls the proposed change.')
    const again = page.waitForRequest('**/text-calls')
    await page.getByRole('button', { name: 'Start call' }).click()
    expect((await again).postDataJSON()).toMatchObject({ draft: true })
    await expect(step(page, 'Greeting')).toContainText('LIVE')
    await expect(chip).toHaveCount(0)
  })

  test('an arrow that leads somewhere else since the call is not lit', async ({ page, agent, request }) => {
    await stubTextCall(page, agent)
    const { draft } = await (await request.get(`/api/agents/${agent}`)).json()
    const greeting = draft.config.nodes.find((s: { name: string }) => s.name === 'greeting')
    const show = async () => {
      await page.goto(`/?copilot=fake#/agents/${agent}/calls/${CALL_ID}`)
      await page.reload()
      await page.getByRole('button', { name: 'Show on graph' }).click()
      await expect(page.locator('.last-call-chip')).toBeVisible()
    }
    await show()
    await expect(page.locator('.edge-chip.lit')).toHaveText('Start verification')
    greeting.edges[0].target = 'ask_intent'
    await request.put(`/api/agents/${agent}/draft`, { data: { config: draft.config, base_revision: draft.revision } })
    await show()
    await expect(page.locator('.last-call-chip')).toContainText('Ran on v1')
    await expect(page.locator('.edge-chip.lit')).toHaveCount(0)
  })
})

base('a test call opens at the line where it went wrong', async ({ page }) => {
  // What a judge said about every call: its last line was wrong, its first is only a remark.
  await page.route(/\/api\/agents\/clinic_scheduler\/calls/, async (r) => {
    const json = await (await r.fetch()).json()
    for (const call of json) call.meta.judged = { passed: false, read: true, problems: [{ text: 'Said it was done before it was', at: 1000 }], remarks: [{ text: 'A long hello', at: 3 }] }
    await r.fulfill({ json })
  })
  await page.goto('/?copilot=fake#/agents/clinic_scheduler')
  await chat(page, 'a problem in the test calls')
  await card(page).getByRole('button', { name: /^Fixes the problem/ }).click()
  const calls = page.locator('.calls-page')
  await calls.locator('.cl.by-caller').filter({ hasText: 'Moves an appointment' }).getByRole('button').click()
  const wrong = page.locator('.noted.bad')
  await expect(wrong).toHaveCount(1)
  await expect(wrong).toContainText('Said it was done before it was')
  await expect(wrong).toBeInViewport()
  await expect(page.locator('.noted:not(.bad)')).toContainText('A long hello')
  await calls.locator('.cl-back').click()
  await expect(calls.locator('.cl.by-caller').first()).toBeVisible()
  await page.unrouteAll({ behavior: 'ignoreErrors' })
})
