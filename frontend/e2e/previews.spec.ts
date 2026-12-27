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
  test('a change is shown in one place at a time, and its icon is lit only while it is on screen', async ({ page, agent: _ }) => {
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
    // A lit icon hides it again, and the settings are as they are.
    await icon(page, 'settings').click()
    await expect(page.getByText('Was Matilda')).toHaveCount(0)
    await expect(strip(page)).toHaveCount(0)
    await unlit(page, 'settings')
  })

  test('with the graph in front, the settings open beside it', async ({ page, agent: _ }) => {
    await chat(page, 'changes everything')
    await expect(page.locator('.preview-chip')).toBeVisible()
    await icon(page, 'settings').click()
    await expect(page.locator('.dv-tabs-container:visible')).toHaveCount(2)
    await expect(step(page, 'Cancel reason')).toBeVisible()
  })

  test('a closed graph comes back for the change, and Hide leaves nothing of it', async ({ page, agent: _ }) => {
    await chat(page, 'changes everything')
    await icon(page, 'guidelines').click()
    const tab = page.locator('.dv-tab').filter({ hasText: 'Graph' })
    await tab.click()
    await unlit(page, 'graph')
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

  test('a call shows on the draft it runs on, not on the change that is open', async ({ page, agent }) => {
    await stubTextCall(page, agent)
    await chat(page, 'changes everything')
    await expect(page.locator('.preview-chip')).toBeVisible()
    await testTab(page).click()
    await page.getByRole('radio', { name: 'Text' }).click()
    await page.getByRole('button', { name: 'Start call' }).click()
    await expect(step(page, 'Greeting')).toContainText('LIVE')
    await expect(page.locator('.preview-chip')).toHaveCount(0)
    await expect(step(page, 'Cancel reason')).not.toContainText('Removed')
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
