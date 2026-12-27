import type { APIRequestContext, Page } from '@playwright/test'
import { expect, open, showDemo, step, test as base, testTab } from './fixtures'
import { stubTextCall } from './text-call'

// What the screenshots can't show: keys, dismissing, undo, deletes and how one surface leads to another.
// Every test edits its own copy of an agent.

const test = base.extend<{ agent: string }>({
  agent: async ({ request, page }, use, info) => {
    const name = `Copy ${info.testId.slice(-6)}`
    const id = await copyOf(request, 'clinic_scheduler', name)
    await page.reload()
    await expect(page.getByRole('link', { name: `Open ${name}`, exact: true })).toBeVisible()
    await use(name)
    await request.delete(`/api/agents/${id}`)
  },
})

async function copyOf(request: APIRequestContext, from: string, name: string): Promise<string> {
  const r = await request.post('/api/agents', { data: { mode: 'duplicate', from_agent_id: from, name } })
  const { agent } = await r.json()
  await request.post(`/api/agents/${agent.id}/versions`)
  return agent.id
}

/** The editor beside the graph. */
const panel = (page: Page) => page.locator('.dock-side').filter({ visible: true })
const toast = (page: Page) => page.locator('.toast')
const chip = (page: Page, name: string) => page.locator('.edge-chip', { hasText: new RegExp(`^${name}$`) })
const row = (page: Page, name: string) => page.getByRole('link', { name: `Open ${name}`, exact: true })

test.describe('agents page @writes', () => {
  test('a first message that is not sent leaves no agent, and the words stay', async ({ page, agent }) => {
    const ids = async () => (await (await page.request.get('/api/agents')).json()).map((a: { id: string }) => a.id) as string[]
    let made = ''
    await page.route('**/api/agents/*/chats', (r) => {
      if (r.request().method() !== 'POST') return r.fallback()
      made = r.request().url().split('/').at(-2)!
      return r.fulfill({ status: 500, json: { detail: 'It is away.' } })
    })
    await expect(row(page, agent)).toBeVisible()
    const box = page.getByRole('textbox', { name: 'Message the copilot' })
    await box.fill('Books visits for a clinic.')
    await box.press('Enter')
    await expect(toast(page)).toContainText('Not sent.')
    await expect(box).toHaveValue('Books visits for a clinic.')
    expect(made).not.toBe('')
    await expect.poll(ids).not.toContain(made)
  })

  test('the row menu closes on Escape, outside clicks and choosing', async ({ page, agent }) => {
    const more = page.getByRole('button', { name: `More actions for ${agent}` })
    const menu = page.getByRole('menu')
    await row(page, agent).hover()
    await more.click()
    await expect(menu).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(menu).toBeHidden()
    await more.click()
    await expect(menu).toBeVisible()
    await page.getByRole('heading', { name: 'Agents' }).click()
    await expect(menu).toBeHidden()
    await row(page, agent).click({ button: 'right' })
    await page.getByRole('menuitem', { name: 'Rename' }).click()
    await expect(menu).toBeHidden()
    const field = page.getByRole('textbox', { name: 'Agent name' })
    await expect(field).toBeFocused()
    await field.fill(`${agent} two`)
    await field.press('Enter')
    await expect(row(page, `${agent} two`)).toBeVisible()
    // Still the list: none of this opened the agent.
    await expect(page.getByRole('heading', { name: 'Agents' })).toBeVisible()
  })

  test('the name is changed where it stands on the agent, and undone', async ({ page, agent }) => {
    await open(page, agent)
    const name = page.locator('.agent-name')
    const field = page.locator('.topbar').getByRole('textbox', { name: 'Agent name' })
    await name.dblclick()
    await expect(field).toBeFocused()
    await field.fill('Never mind')
    await field.press('Escape')
    await expect(name).toHaveText(agent)
    await name.dblclick()
    await field.fill('   ')
    await field.press('Enter')
    await expect(name).toHaveText(agent)
    await name.dblclick()
    await field.fill(`${agent} two`)
    await field.press('Enter')
    await expect(name).toHaveText(`${agent} two`)
    await page.getByRole('button', { name: 'Undo', exact: true }).click()
    await expect(name).toHaveText(agent)
    // Leaving the field keeps it, and the list and a reload know it.
    await name.dblclick()
    await field.fill(`${agent} three`)
    await page.locator('.react-flow__pane').click({ position: { x: 5, y: 300 } })
    await expect(name).toHaveText(`${agent} three`)
    await page.getByRole('button', { name: 'Back to agents' }).click()
    await expect(row(page, `${agent} three`)).toBeVisible()
    await page.reload()
    await expect(row(page, `${agent} three`)).toBeVisible()
  })

  test('duplicating an agent brings its test callers', async ({ page, agent, request }) => {
    const copy = `${agent} twin`
    await row(page, agent).hover()
    await page.getByRole('button', { name: `Duplicate ${agent}` }).click()
    const dialog = page.getByRole('dialog', { name: 'Duplicate an agent' })
    await expect(dialog.getByRole('button', { name: 'Duplicate agent' })).toHaveAttribute('title', 'Copies the graph, settings and test callers. Calls and versions start fresh.')
    await dialog.getByRole('textbox', { name: 'Name' }).fill(copy)
    await dialog.getByRole('button', { name: 'Duplicate agent' }).click()
    await expect(page.locator('.agent-name')).toHaveText(copy)
    await testTab(page).click()
    await expect(page.getByRole('region', { name: 'Test callers' }).getByRole('listitem').filter({ hasText: 'Books a new appointment' })).toContainText('Not called yet')
    const list = await (await request.get('/api/agents')).json()
    await request.delete(`/api/agents/${list.find((a: { name: string }) => a.name === copy).id}`)
  })

  test('dialogs close on Escape, the backdrop and Cancel, and not from inside', async ({ page, agent }) => {
    const dialog = page.getByRole('dialog', { name: 'Empty agent' })
    const openIt = async () => {
      await page.getByRole('button', { name: 'Create by hand' }).click()
      await page.getByRole('menuitem', { name: 'Empty agent' }).click()
    }
    await openIt()
    await dialog.getByRole('heading').click()
    await expect(dialog).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(dialog).toBeHidden()
    await openIt()
    await page.mouse.click(20, 500)
    await expect(dialog).toBeHidden()
    await openIt()
    await dialog.getByRole('button', { name: 'Cancel' }).click()
    await expect(dialog).toBeHidden()
    await row(page, agent).click({ button: 'right' })
    await page.getByRole('menuitem', { name: 'Delete' }).click()
    await page.getByRole('dialog', { name: 'Delete agent' }).getByRole('button', { name: 'Delete agent' }).click()
    await expect(toast(page)).toHaveText('Agent deleted')
    await expect(row(page, agent)).toBeHidden()
  })
})

test.describe('editing @writes', () => {
  test('add, rename, undo and redo a step from the keyboard', async ({ page, agent }) => {
    await open(page, agent)
    await step(page, 'Greeting').hover()
    await page.getByRole('button', { name: 'Add a step after Greeting' }).click()
    const name = page.getByRole('textbox', { name: 'Step name' })
    await expect(name).toBeFocused()
    await name.fill('Small talk')
    await name.press('Enter')
    await expect(step(page, 'Small talk')).toBeVisible()
    await expect(name).toHaveValue('Small talk')
    // Inside a text field the field keeps ⌘Z; from the canvas it undoes the document.
    await page.locator('.react-flow__pane').click({ position: { x: 300, y: 80 } })
    await expect(panel(page)).toBeHidden()
    await page.keyboard.press('ControlOrMeta+z')
    await expect(toast(page)).toHaveText('Undone: renamed New step to Small talk.')
    await page.keyboard.press('ControlOrMeta+z')
    await expect(step(page, 'New step')).toBeHidden()
    await page.keyboard.press('ControlOrMeta+Shift+z')
    await expect(toast(page)).toHaveText('Redone: added New step.')
  })

  test('a draft changed somewhere else is shown, never overwritten, and Undo brings ours back', async ({ page, agent }) => {
    await open(page, agent)
    const agents: { id: string; name: string }[] = await (await page.request.get('/api/agents')).json()
    const url = `/api/agents/${agents.find((a) => a.name === agent)!.id}`
    const { draft: theirs } = await (await page.request.get(url)).json()
    theirs.config.nodes[0].name = 'their_greeting'
    expect((await page.request.put(`${url}/draft`, { data: { config: theirs.config, base_revision: theirs.revision } })).ok()).toBe(true)
    await step(page, 'Pick slot').click()
    const name = page.getByRole('textbox', { name: 'Step name' })
    await name.fill('Our slot')
    await name.press('Enter')
    await expect(toast(page)).toContainText('This draft was changed somewhere else')
    await expect(step(page, 'Their greeting')).toBeVisible()
    await expect(step(page, 'Our slot')).toBeHidden()
    await toast(page).getByRole('button', { name: 'Undo' }).click()
    await expect(step(page, 'Our slot')).toBeVisible()
    // Undo is a normal edit on top of theirs, so it saves.
    await expect.poll(async () => (await (await page.request.get(url)).json()).draft.config.nodes.map((n: { name: string }) => n.name)).toContain('our_slot')
  })

  test('names keep the capitals you type', async ({ page, agent, request }) => {
    await open(page, agent)
    await step(page, 'Greeting').click()
    const name = page.getByRole('textbox', { name: 'Step name' })
    await name.fill('Greeting QA')
    await name.press('Enter')
    await expect(step(page, 'Greeting QA')).toBeVisible()
    await expect(name).toHaveValue('Greeting QA')
    await chip(page, 'Start verification').click()
    const tr = page.getByRole('textbox', { name: 'Transition name' })
    await tr.fill('Check DOB and NPI')
    await tr.press('Enter')
    await expect(chip(page, 'Check DOB and NPI')).toBeVisible()
    // The backend keeps it too, and the version it makes is runnable.
    await page.keyboard.press('ControlOrMeta+s')
    await expect(toast(page)).toHaveText('Saved as v2')
    await page.reload()
    await expect(step(page, 'Greeting QA')).toBeVisible()
    await expect(chip(page, 'Check DOB and NPI')).toBeVisible()
    const list = await (await request.get('/api/agents')).json()
    const doc = await (await request.get(`/api/agents/${list.find((a: { name: string }) => a.name === agent).id}/json`)).json()
    expect([doc.initial_node, doc.nodes[0].edges[0].function]).toEqual(['greeting_QA', 'check_DOB_and_NPI'])
  })

  test('a clashing name is refused with the reason', async ({ page, agent }) => {
    await open(page, agent)
    await step(page, 'Pick slot').click()
    const name = page.getByRole('textbox', { name: 'Step name' })
    await name.fill('Confirm')
    await name.press('Enter')
    await expect(toast(page)).toHaveText('Name not changed. A step called Confirm already exists.')
    await expect(name).toHaveValue('Pick slot')
  })

  test('Delete heals the graph, asks when it must, and its Undo brings it back', async ({ page, agent }) => {
    await open(page, agent)
    await step(page, 'Find slots').click()
    await page.keyboard.press('Delete')
    await expect(toast(page)).toContainText('Deleted Find slots. 2 transitions now go to Pick slot.')
    await toast(page).getByRole('button', { name: 'Undo' }).click()
    await expect(step(page, 'Find slots')).toBeVisible()
    await step(page, 'Ask intent').click()
    await page.keyboard.press('Delete')
    const picker = page.getByRole('dialog', { name: 'Delete Ask intent' })
    await expect(picker).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(picker).toBeHidden()
    // That Escape was the picker's: the step is still selected.
    await expect(page.getByRole('textbox', { name: 'Step name' })).toHaveValue('Ask intent')
    await page.getByRole('button', { name: 'Delete step' }).click()
    await picker.getByRole('combobox').selectOption('confirm')
    await picker.getByRole('button', { name: 'Delete step', exact: true }).click()
    await expect(toast(page)).toContainText('Deleted Ask intent. 3 transitions now go to Confirm.')
  })

  test('Delete never fires from a field, and removes a selected transition', async ({ page, agent }) => {
    await open(page, agent)
    await chip(page, 'Day preferred').click()
    await panel(page).getByRole('textbox', { name: 'When to take it' }).focus()
    await page.keyboard.press('End')
    await page.keyboard.press('Backspace')
    await expect(chip(page, 'Day preferred')).toBeVisible()
    await panel(page).getByRole('button', { name: 'Find slots' }).click()
    await chip(page, 'Day preferred').click()
    await page.keyboard.press('Backspace')
    await expect(toast(page)).toContainText('Deleted Day preferred.')
    await expect(page.getByRole('textbox', { name: 'Step name' })).toHaveValue('Find slots')
  })

  test('⌘S saves from inside the panel, and the version can be restored', async ({ page, agent }) => {
    await open(page, agent)
    await step(page, 'Confirm').click()
    await panel(page).getByRole('textbox', { name: 'Instruction 1' }).fill('Say goodbye.')
    await page.keyboard.press('ControlOrMeta+s')
    await expect(toast(page)).toHaveText('Saved as v2')
    await expect(panel(page).getByRole('textbox', { name: 'Instruction 1' })).toBeFocused()
    await page.keyboard.press('ControlOrMeta+s')
    await expect(toast(page)).toHaveText('Nothing new to save')
    const pop = page.getByRole('dialog', { name: 'Versions' })
    await page.locator('.ver-menu').click()
    await expect(pop.locator('.mv-pick')).toHaveCount(2)
    await page.keyboard.press('Escape')
    await expect(pop).toBeHidden()
    // Escape closed the popover only: the step stays open.
    await expect(page.getByRole('textbox', { name: 'Step name' })).toHaveValue('Confirm')
    await page.locator('.ver-menu').click()
    await page.locator('.ver-menu').click()
    await expect(pop).toBeHidden()
    await page.locator('.ver-menu').click()
    await page.locator('.agent-name').click()
    await expect(pop).toBeHidden()
    // A row leads to the version on its tab, and Restore makes a new one that is the same.
    await page.locator('.ver-menu').click()
    await pop.getByRole('button', { name: /^v1/ }).click()
    await expect(pop).toBeHidden()
    const rows = page.locator('.mvs .mv')
    await expect(rows.nth(1).locator('.mv-body')).toBeVisible()
    await rows.nth(1).getByRole('button', { name: 'Restore' }).click()
    await expect(toast(page)).toHaveText('Back to v1. Restore v2 to undo it.')
    await expect(rows).toHaveCount(3)
    await expect(rows.first()).toContainText('Back to v1')
    await expect(rows.first()).toContainText('Current')
  })

  test('dragging connects two steps, and an arrow tip redirects', async ({ page, agent }) => {
    await open(page, agent)
    const centre = async (l: ReturnType<typeof step>) => {
      const b = (await l.boundingBox())!
      return { x: b.x + b.width / 2, y: b.y + b.height / 2 }
    }
    const drag = async (from: { x: number; y: number }, to: { x: number; y: number }) => {
      await page.mouse.move(from.x, from.y)
      await page.mouse.down()
      await page.mouse.move(to.x, to.y, { steps: 8 })
      await page.mouse.up()
    }
    await step(page, 'Pick slot').hover()
    await drag(await centre(page.getByRole('button', { name: 'Add a step after Pick slot' })), await centre(step(page, 'Cancel reason')))
    await expect(chip(page, 'Go to cancel reason')).toHaveClass(/sel/)
    await expect(page.getByRole('textbox', { name: 'Transition name' })).toHaveValue('Go to cancel reason')
    await page.waitForTimeout(1200)
    // The selected arrow's tip, onto another step: a name the editor made up follows.
    await drag(await centre(page.locator('.edge-tip.sel')), await centre(step(page, 'Emergency')))
    await expect(page.getByRole('textbox', { name: 'Transition name' })).toHaveValue('Go to emergency')
  })

  test('an arrow led straight down keeps its label, also after a rename', async ({ page, agent }) => {
    await open(page, agent)
    await chip(page, 'Reason recorded').click()
    await panel(page).getByRole('combobox', { name: 'Goes to' }).selectOption('confirm')
    await step(page, 'Book reason').click()
    const name = panel(page).getByRole('textbox', { name: 'Step name' })
    await name.fill('Visit reason')
    await name.press('Enter')
    await expect(step(page, 'Visit reason')).toBeVisible()
    await expect(async () => {
      const mid = async (l: ReturnType<typeof chip>) => l.boundingBox().then((b) => b!.x + b!.width / 2)
      const [visit, pick] = [(await step(page, 'Visit reason').boundingBox())!, (await step(page, 'Pick slot').boundingBox())!]
      const [reason, slot] = [await mid(chip(page, 'Reason recorded')), await mid(chip(page, 'Slot selected'))]
      expect(reason > visit.x && reason < visit.x + visit.width).toBe(true)
      expect(Math.abs(slot - (pick.x + pick.width / 2))).toBeLessThan(Math.abs(reason - (pick.x + pick.width / 2)))
    }).toPass()
  })

  test('an arrow\'s label has its + and then its × at the right, and both can be reached', async ({ page, agent }) => {
    await open(page, agent)
    const label = page.locator('.edge-chip-row').filter({ hasText: 'Day preferred' })
    await label.hover()
    const x = async (l: ReturnType<typeof step>) => (await l.boundingBox())!.x
    const [words, plus, del] = [label.locator('.edge-chip'), label.locator('.edge-plus'), label.locator('.edge-del')]
    expect(await x(words)).toBeLessThan(await x(plus))
    expect(await x(plus)).toBeLessThan(await x(del))
    const [from, to] = [(await words.boundingBox())!, (await del.boundingBox())!]
    await page.mouse.move(from.x + from.width / 2, from.y + from.height / 2)
    await page.mouse.move(to.x + to.width / 2, to.y + to.height / 2, { steps: 25 })
    await expect(del).toHaveCSS('opacity', '1')
    await page.mouse.down()
    await page.mouse.up()
    await expect(label).toHaveCount(0)
  })

  test('at Outline a card with a problem still shows it', async ({ page, agent }) => {
    await open(page, agent)
    const label = page.locator('.edge-chip-row').filter({ hasText: 'Cancel reason recorded' })
    await label.hover()
    await label.locator('.edge-del').click()
    await page.getByRole('slider', { name: 'Level of detail' }).fill('0')
    await expect(step(page, 'Cancel reason').getByLabel('1 problem')).toBeVisible()
    await expect(step(page, 'Ask intent').locator('.step-tags')).toBeHidden()
  })

  test.describe('a way back up is a tag on its card', () => {
    const tag = (page: Page, from: string, to: string) => step(page, from).locator('.back-row').filter({ hasText: to })
    const drawn = (page: Page) => page.locator('.edge-labels.tucked')
    /** Where the camera and every card are. */
    const places = (page: Page) => page.evaluate(() => [...document.querySelectorAll<HTMLElement>('.react-flow__viewport, .react-flow__node')].map((n) => `${n.dataset.id ?? 'camera'} ${n.style.transform}`).sort())
    const middle = async (l: ReturnType<typeof step>) => {
      const b = (await l.boundingBox())!
      return { x: b.x + b.width / 2, y: b.y + b.height / 2 }
    }
    const fit = async (page: Page) => {
      await page.getByRole('button', { name: 'Show whole graph', exact: true }).click()
      await page.waitForTimeout(700)
    }
    const undo = (page: Page) => page.getByRole('button', { name: 'Undo', exact: true }).first().click()

    test('pointing at the tag or the card draws the arrow, and nothing moves', async ({ page, agent }) => {
      await open(page, agent)
      await fit(page)
      await expect(drawn(page)).toHaveCount(0)
      const before = await places(page)
      await tag(page, 'Find existing for reschedule', 'Ask intent').locator('.back-tag').hover()
      await expect(drawn(page)).toHaveText('No appointment to move')
      expect(await places(page)).toEqual(before)
      await page.mouse.move(5, 500)
      await expect(drawn(page)).toHaveCount(0)
      await step(page, 'Find existing for reschedule').locator('.step-name').hover()
      await expect(drawn(page)).toHaveCount(1)
      expect(await places(page)).toEqual(before)
      await page.mouse.move(5, 500)
      await expect(drawn(page)).toHaveCount(0)
      expect(await places(page)).toEqual(before)
    })

    test('it opens its transition with a click or the keyboard, and the arrow then stays', async ({ page, agent }) => {
      await open(page, agent)
      const loop = tag(page, 'Verify identity', 'Try again').locator('.back-tag')
      await loop.focus()
      await expect(drawn(page)).toHaveText('Retry verification')
      await loop.press('Enter')
      await expect(page.getByRole('textbox', { name: 'Transition name' })).toHaveValue('Retry verification')
      await tag(page, 'Find existing for reschedule', 'Ask intent').locator('.back-tag').click()
      await expect(page.getByRole('textbox', { name: 'Transition name' })).toHaveValue('No appointment to move')
      await page.mouse.move(5, 500)
      await page.waitForTimeout(1200)
      await expect(chip(page, 'No appointment to move')).toHaveClass(/sel/)
    })

    test('its + and × work, and undo gives the same graph back', async ({ page, agent }) => {
      await open(page, agent)
      await fit(page)
      // An undo may open the editor beside the graph, which moves the view: only the cards count here.
      const cards = () => places(page).then((all) => all.filter((p) => !p.startsWith('camera')))
      const before = await cards()
      const one = tag(page, 'Find existing for reschedule', 'Ask intent')
      await one.hover()
      await one.getByRole('button', { name: 'Insert a step on No appointment to move' }).click()
      await expect(step(page, 'New step')).toBeVisible()
      await undo(page)
      await expect(step(page, 'New step')).toBeHidden()
      await page.locator('.react-flow__pane').click({ position: { x: 20, y: 400 } })
      await expect.poll(cards).toEqual(before)
      await one.hover()
      await one.getByRole('button', { name: 'Delete No appointment to move' }).click()
      await expect(one).toHaveCount(0)
      await undo(page)
      await expect(one).toBeVisible()
      await expect.poll(cards).toEqual(before)
    })

    test('the arrow lasts until its tip is reached, over the cards between, and the tip redirects it', async ({ page, agent }) => {
      await open(page, agent)
      await fit(page)
      const one = tag(page, 'Find existing for reschedule', 'Ask intent')
      await one.locator('.back-tag').hover()
      const tip = page.locator('.edge-tip[data-lit]')
      const [from, to] = [await middle(one.locator('.back-tag')), await middle(tip)]
      // By hand: a good half second, over other cards.
      for (let i = 1; i <= 20; i++) {
        await page.mouse.move(from.x + ((to.x - from.x) * i) / 20, from.y + ((to.y - from.y) * i) / 20)
        await page.waitForTimeout(30)
      }
      await page.waitForTimeout(1200)
      // The rest of the card on the way draws its other arrows too: this one's tip is still where it was.
      expect(await page.evaluate(({ x, y }) => !!document.elementFromPoint(x, y)?.matches('.edge-tip'), to)).toBe(true)
      await page.mouse.down()
      const emergency = await middle(step(page, 'Emergency'))
      await page.mouse.move(emergency.x, emergency.y, { steps: 8 })
      await page.mouse.up()
      await expect(one).toHaveCount(0)
      await undo(page)
      await expect(one).toBeVisible()
    })

    test('several transitions share a tag: a click opens the first, each has its + and × on the arrow', async ({ page, agent, request }) => {
      const { id } = (await (await request.get('/api/agents')).json()).find((a: { name: string }) => a.name === agent)
      const { config, revision } = (await (await request.get(`/api/agents/${id}`)).json()).draft
      const from = config.nodes.find((n: { name: string }) => n.name === 'find_existing_for_reschedule')
      const first = from.edges.find((e: { target: string }) => e.target === 'ask_intent')
      from.edges.push({ ...first, id: 't_wrong_step', function: 'something_else_wrong' })
      expect((await request.put(`/api/agents/${id}/draft`, { data: { config, base_revision: revision } })).ok()).toBe(true)
      await page.reload()
      await open(page, agent)
      await fit(page)
      const one = tag(page, 'Find existing for reschedule', 'Ask intent')
      await expect(one.locator('.back-tag')).toHaveAttribute('title', 'No appointment to move, Something else wrong')
      await one.locator('.back-tag').hover()
      await expect(drawn(page).locator('.edge-chip')).toHaveText(['No appointment to move', 'Something else wrong'])
      // Over to the second one's ×.
      const row = drawn(page).locator('.edge-chip-row').filter({ hasText: 'Something else wrong' })
      await row.hover()
      await row.getByRole('button', { name: 'Insert a step on Something else wrong' }).click()
      await expect(step(page, 'New step')).toBeVisible()
      await expect(one.locator('.back-tag')).toHaveText('↩ Ask intent')
      await expect(one.locator('.back-tag')).toHaveAttribute('title', 'No appointment to move')
      await undo(page)
      await expect(one.locator('.back-tag')).toHaveAttribute('title', 'No appointment to move, Something else wrong')
      await page.locator('.react-flow__pane').click({ position: { x: 20, y: 400 } })
      await fit(page)
      await one.locator('.back-tag').hover()
      await row.hover()
      await row.getByRole('button', { name: 'Delete Something else wrong' }).click()
      await expect(one.locator('.back-tag')).toHaveText('↩ Ask intent')
      await expect(one.locator('.back-tag')).toHaveAttribute('title', 'No appointment to move')
      await undo(page)
      await one.locator('.back-tag').click()
      await expect(page.getByRole('textbox', { name: 'Transition name' })).toHaveValue('No appointment to move')
    })
  })

  test('the demo button is out of sight until the pointer is in the corner of the window', async ({ page, agent }) => {
    await open(page, agent)
    const button = page.getByRole('button', { name: 'Demo views' })
    await testTab(page).click()
    await expect(button).toHaveCSS('opacity', '0')
    // Near the corner a click still goes to the page, not to the hidden button.
    const { width, height } = page.viewportSize()!
    const under = (d: number) => page.evaluate(([x, y]) => !!document.elementFromPoint(x, y)?.closest('.demo'), [width - d, height - d])
    expect(await under(24)).toBe(false)
    await showDemo(page)
    await expect(button).toHaveCSS('opacity', '1')
    await button.click()
    await page.mouse.move(400, 300)
    // Its panel is open: it stays.
    await expect(button).toHaveCSS('opacity', '1')
    await page.keyboard.press('Escape')
    await expect(button).toHaveCSS('opacity', '0')
  })

  test('nothing covers the bar that asks about a deleted step, on a small screen', async ({ page, agent }) => {
    await page.setViewportSize({ width: 1280, height: 800 })
    await open(page, agent)
    await step(page, 'Ask intent').click()
    await page.keyboard.press('Delete')
    const bar = page.getByRole('dialog', { name: 'Delete Ask intent' })
    await expect(bar).toBeVisible()
    await bar.getByRole('button', { name: 'Cancel' }).click()
    await expect(bar).toHaveCount(0)
  })

  test('a model error in a text call is said in plain words', async ({ page, agent }) => {
    const raw = "Error during completion: Error code: 429 - {'error': {'message': 'You have no credits remaining. Add credits to continue using the API at https://platform.openai.com/settings/organization/billing/.', 'type': 'insufficient_quota', 'param': None, 'code': 'credit_balance_exhausted'}}"
    const msg = (seq: number, type: string, data: object) => ({ type: `prosper.${type}`, call_id: 'e2e-error', seq, at: '2026-12-22T12:00:00.000Z', step: 'greeting', ...data })
    const events = [
      msg(1, 'call_started', { version: 1, source: 'test', inputs: {} }),
      msg(2, 'step_entered', { end: false }),
      msg(3, 'error', { code: 'llm_error', message: raw }),
      msg(4, 'call_ended', { outcome: 'error', end_step: 'greeting', duration_s: 4, collected: {}, path: ['greeting'] }),
    ]
    await page.route('**/api/agents/*/text-calls', (r) => r.fulfill({ json: { call_id: 'e2e-error', agent_turns: [], events, ended: true, outcome: 'error' } }))
    await open(page, agent)
    await testTab(page).click()
    await page.getByRole('radio', { name: 'Text' }).click()
    await page.getByRole('button', { name: 'Start call' }).click()
    await expect(panel(page).getByRole('alert')).toHaveText("The call failed. The model didn't answer: the OpenAI account has no credits left. Add credits, then retry.")
  })

  test('a step ends the call or leads on, never both', async ({ page, agent }) => {
    await open(page, agent)
    const ends = page.getByRole('switch', { name: 'Ends the call' })
    const add = page.getByRole('button', { name: 'Add a transition' })
    const transitions = page.getByRole('button', { name: 'Transitions', exact: true })
    await step(page, 'Greeting').click()
    await expect(ends).toBeDisabled()
    await expect(ends).toHaveAttribute('title', 'Delete its transitions first')
    await step(page, 'Confirm').click()
    await transitions.click()
    await expect(page.getByText('Ends the call here.')).toBeVisible()
    await expect(add).toHaveCount(0)
    await ends.click()
    await expect(add).toBeVisible()
  })

  test('the checks of the graph are always there, and a problem leads to its step', async ({ page, agent }) => {
    await open(page, agent)
    const pop = page.getByRole('dialog', { name: 'Graph checks' })
    const all = page.locator('.topbar').getByRole('button', { name: 'All graph checks pass' })
    await all.hover()
    await expect(pop.locator('.gc.passed')).toHaveCount(4)
    await page.locator('.agent-name').hover()
    await expect(pop).toBeHidden()
    await page.getByRole('button', { name: 'Add a step', exact: true }).click()
    await page.locator('.topbar').getByRole('button', { name: /problem/ }).click()
    await expect(pop.locator('.gc.failed').first()).toContainText('Every step can be reached from the start')
    await page.locator('.agent-name').click()
    await expect(pop).toBeHidden()
    await page.locator('.topbar').getByRole('button', { name: /problem/ }).click()
    await pop.locator('.prob-row').first().click()
    await expect(pop).toBeHidden()
    await expect(page.getByRole('textbox', { name: 'Step name' })).toHaveValue('New step')
  })
})

test.describe('Save @writes', () => {
  test('names the guideline a new version breaks, leads to it, and says it once', async ({ page, agent, request }) => {
    const id = (await (await request.get('/api/agents')).json()).find((a: { name: string }) => a.name === agent).id
    await request.post(`/api/agents/${id}/versions`)
    // Straight from the greeting to what they want: nobody is looked up.
    const { draft } = await (await request.get(`/api/agents/${id}`)).json()
    const at = (name: string) => draft.config.nodes.find((n: { name: string }) => n.name === name)
    at('greeting').edges[0].target = 'ask_intent'
    await request.put(`/api/agents/${id}/draft`, { data: { config: draft.config, base_revision: draft.revision } })
    await open(page, agent)
    await page.getByRole('button', { name: /^Save v/ }).click()
    await expect(toast(page)).toContainText(/Saved as v\d+\. It breaks (a guideline:|\d guidelines, first) “/)
    await toast(page).getByRole('button', { name: 'See it' }).click()
    await expect(page.getByRole('tab', { name: 'Guidelines' })).toHaveAttribute('aria-selected', 'true')
    await expect(page.locator('.gl-text[aria-expanded=true]')).toHaveCount(1)
    await expect(page.locator('.gl-more')).toBeInViewport()
    // It was broken already: the next version is only saved.
    await page.getByRole('tab', { name: 'Graph' }).click()
    await page.getByRole('button', { name: 'Add a step', exact: true }).click()
    await page.getByRole('button', { name: /^Save v/ }).click()
    await expect(toast(page)).toHaveText(/^Saved as v\d+$/)
    await page.waitForTimeout(600)
    await expect(toast(page)).toHaveText(/^Saved as v\d+$/)
  })
})

test.describe('the URL @writes', () => {
  test('reload, back and forward keep your place', async ({ page }) => {
    await open(page)
    await page.getByRole('tab', { name: 'Calls' }).click()
    await expect(page).toHaveURL(/#\/agents\/clinic_scheduler\/calls$/)
    await page.locator('.cl-title').nth(3).click()
    await expect(page).toHaveURL(/\/calls\/clinic_scheduler-\d+$/)
    const url = page.url()
    const said = page.locator('.call-main .transcript:not(.call-wait) .bubble').nth(1)
    const line = await said.innerText()
    await page.reload()
    await expect(said).toHaveText(line)
    await page.goBack()
    await expect(page.getByRole('button', { name: 'Real calls' })).toHaveAttribute('aria-pressed', 'true')
    await page.goBack()
    await expect(page.locator('.react-flow__node').first()).toBeVisible()
    await page.goBack()
    await expect(page.getByRole('heading', { name: 'Agents' })).toBeVisible()
    for (let i = 0; i < 3; i++) await page.goForward()
    await expect(page).toHaveURL(url)
    await expect(said).toHaveText(line)
  })

  test('an unknown agent leads to the list, an unknown call says so', async ({ page }) => {
    // Typed into an open page, then opened fresh.
    for (const fresh of [false, true]) {
      if (fresh) await page.goto('about:blank')
      await page.goto('/#/agents/nope')
      await expect(toast(page)).toHaveText("That agent doesn't exist.")
      await expect(row(page, 'Clinic Scheduler')).toBeVisible()
      await expect(page).toHaveURL(/#\/$/)
    }
    await page.goto('/#/agents/clinic_scheduler/calls/nope')
    await page.reload()
    await expect(page.getByRole('heading', { name: "This call doesn't exist" })).toBeVisible()
    await page.goto('/#/agents/claim_status_caller/calls/clinic_scheduler-074')
    await page.reload()
    await expect(page.getByRole('heading', { name: "This call doesn't exist" })).toBeVisible()
  })
})

test.describe('calls @writes', () => {
  test('a text call locks editing, and its result leads to Calls and back to the graph', async ({ page, agent, request }) => {
    const list = await (await request.get('/api/agents')).json()
    const id = list.find((a: { name: string }) => a.name === agent).id
    await stubTextCall(page, id)
    await open(page, agent)
    await step(page, 'Confirm').click()
    await testTab(page).click()
    await page.getByRole('radio', { name: 'Text' }).click()
    await page.keyboard.press('ControlOrMeta+Enter')
    await page.getByLabel('What the caller says').fill('I would like to book an appointment.')
    await page.getByLabel('What the caller says').press('Enter')
    await expect(page.getByText('Can I have your full name')).toBeVisible()
    // Locked: no toolbar "+", a disabled form, and Delete does nothing.
    await expect(page.getByRole('button', { name: 'Add a step', exact: true })).toBeHidden()
    await step(page, 'Pick slot').click()
    await expect(page.getByText('Editing is locked until the call ends.')).toBeVisible()
    await expect(page.getByRole('textbox', { name: 'Step name' })).toBeDisabled()
    await page.keyboard.press('Delete')
    await expect(step(page, 'Pick slot')).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(page.getByRole('button', { name: 'End call' })).toBeVisible()
    await page.keyboard.press('ControlOrMeta+Enter')
    await expect(page.getByRole('button', { name: 'Run again' })).toBeVisible()
    await expect(page.locator('.last-call-open')).toContainText('Last call')
    // An edit clears the lit path.
    await page.getByRole('button', { name: 'Add a step', exact: true }).click()
    await expect(page.locator('.last-call-open')).toBeHidden()
  })

  test('back during a call leads to the list, and the call goes on', async ({ page, agent, request }) => {
    const list = await (await request.get('/api/agents')).json()
    await stubTextCall(page, list.find((a: { name: string }) => a.name === agent).id)
    await open(page, agent)
    await testTab(page).click()
    await page.getByRole('radio', { name: 'Text' }).click()
    await page.getByRole('button', { name: 'Start call' }).click()
    await expect(page.getByText('thanks for calling the clinic').first()).toBeVisible()
    await page.getByRole('button', { name: 'Back to Test' }).click()
    const strip = page.getByRole('button', { name: /Test call.*Open/ })
    await expect(strip).toContainText('at Greeting')
    await expect(page.getByRole('button', { name: 'Start call' })).toBeHidden()
    await expect(step(page, 'Greeting').locator('.is-live')).toBeVisible()
    await strip.click()
    await page.getByLabel('What the caller says').fill('I would like to book an appointment.')
    await page.getByLabel('What the caller says').press('Enter')
    await expect(page.getByText('Can I have your full name')).toBeVisible()
    // Ended from the list, it doesn't take the list away.
    await page.getByRole('button', { name: 'Back to Test' }).click()
    await page.keyboard.press('ControlOrMeta+Enter')
    await expect(toast(page)).toContainText('The call has ended')
    await expect(page.getByRole('button', { name: 'Start call' })).toBeVisible()
    await toast(page).getByRole('button', { name: 'View' }).click()
    await expect(page.locator('.calls-page').getByText('thanks for calling the clinic')).toBeVisible()
  })

  test('Open in Calls shows that call, which lies in Test calls', async ({ page, agent, request }) => {
    const list = await (await request.get('/api/agents')).json()
    await stubTextCall(page, list.find((a: { name: string }) => a.name === agent).id)
    await open(page, agent)
    await testTab(page).click()
    await page.getByRole('radio', { name: 'Text' }).click()
    await page.getByRole('button', { name: 'Start call' }).click()
    // Hung up before it has opened, a call is never stored, and there is nothing to open.
    await expect(page.getByText('thanks for calling the clinic').first()).toBeVisible()
    await page.getByRole('button', { name: 'End call' }).click()
    await page.getByRole('button', { name: 'Open in Calls' }).click()
    await expect(page.locator('.call-main').getByText('thanks for calling the clinic')).toBeVisible()
    await expect(page.locator('.cl-aside')).toContainText('v1')
    // One on edits that weren't saved says so.
    const id = page.url().match(/calls\/([^?]+)/)![1]
    const stored = await page.evaluate(async (u) => (await fetch(u)).json(), `/api/calls/${id}`)
    await page.route(`**/api/calls/${id}`, (r) => r.fulfill({ json: { ...stored, call: { ...stored.call, version_number: null } } }))
    await page.reload()
    await expect(page.locator('.cl-aside')).toContainText('Draft')
    await page.locator('.cl-back').click()
    await expect(page.getByRole('button', { name: 'Test calls' })).toHaveAttribute('aria-pressed', 'true')
  })

  test('real and test calls are two lists, and the search finds a call by what is known of it', async ({ page }) => {
    await open(page)
    await page.getByRole('tab', { name: 'Calls' }).click()
    const rows = page.locator('.cl-title')
    await expect(rows).toHaveCount(20)
    await page.getByRole('button', { name: 'Show more' }).click()
    await expect(rows).toHaveCount(70)
    await page.getByRole('button', { name: 'Search calls' }).click()
    const search = page.getByRole('searchbox', { name: 'Search calls' })
    await expect(search).toBeFocused()
    // By id, by a caller and a detail together, and by what happened.
    await search.fill('clinic_scheduler-074')
    await expect(rows).toHaveText(['Moved an appointment'])
    await search.fill('alvarez thursday')
    await expect(page.locator('.cl').first()).toContainText('Linda Alvarez')
    // What happened, or a detail with the same word (one caller's reason).
    await search.fill('moved')
    await expect(rows).toHaveCount(17)
    // It is still there after a call, and after a reload.
    await rows.nth(2).click()
    await page.locator('.cl-back').click()
    await expect(rows).toHaveCount(17)
    await page.reload()
    await expect(rows).toHaveCount(17)
    await search.fill('no such call')
    await expect(page.getByText('No calls match')).toBeVisible()
    await page.getByRole('button', { name: 'Clear the search' }).click()
    await expect(rows).toHaveCount(20)
    await page.getByRole('button', { name: 'Test calls' }).click()
    await expect(page).toHaveURL(/calls\?kind=test$/)
    await page.getByRole('button', { name: 'Real calls' }).click()
    await expect(page).toHaveURL(/calls$/)
  })

  test('from call to call with the arrows, back to the place in the list, and up with the tab', async ({ page }) => {
    await open(page)
    await page.getByRole('tab', { name: 'Calls' }).click()
    const scroller = page.locator('.calls-page')
    await page.getByRole('button', { name: 'Show more' }).click()
    await page.locator('.cl-title').nth(40).scrollIntoViewIfNeeded()
    const top = await scroller.evaluate((e) => e.scrollTop)
    expect(top).toBeGreaterThan(300)
    await page.locator('.cl-title').nth(40).click()
    const first = page.url()
    await page.getByRole('button', { name: 'Next call' }).click()
    await expect(page).not.toHaveURL(first)
    await page.getByRole('button', { name: 'Previous call' }).click()
    await expect(page).toHaveURL(first)
    // Back is the list, not the calls between.
    await page.goBack()
    await expect(page.locator('.cl-title')).toHaveCount(70)
    await expect.poll(() => scroller.evaluate((e) => e.scrollTop)).toBe(top)
    await page.locator('.cl-title').first().click()
    await expect(page.locator('.call-main')).toBeVisible()
    await page.getByRole('tab', { name: 'Calls' }).click()
    await expect(page.locator('.cl-title').first()).toBeVisible()
  })

  test("a step's JSON opens and closes, and the page is still there", async ({ page }) => {
    await open(page)
    await step(page, 'Verify identity').click()
    await page.getByRole('button', { name: 'Step JSON' }).click()
    await expect(page.getByLabel('Step JSON', { exact: true }).last()).toContainText('verify')
    await page.getByRole('button', { name: 'Hide step JSON' }).click()
    await step(page, 'Ask intent').click()
    await expect(page.getByRole('textbox', { name: 'Step name' })).toHaveValue('Ask intent')
  })

  test('from a stored call to the graph and its steps', async ({ page }) => {
    await open(page)
    await page.getByRole('tab', { name: 'Calls' }).click()
    await page.locator('.cl-title').nth(3).click()
    await page.locator('.step-div').nth(1).click()
    await expect(page.getByRole('tab', { name: 'Graph' })).toHaveAttribute('aria-selected', 'true')
    await expect(page.getByRole('textbox', { name: 'Step name' })).toHaveValue('Verify identity')
    await page.getByRole('tab', { name: 'Calls' }).click()
    await page.getByRole('button', { name: 'Show on graph' }).click()
    await expect(page.locator('.last-call-open')).toContainText('Real call')
    await page.locator('.last-call-open').click()
    await expect(page.getByRole('tab', { name: 'Calls' })).toHaveAttribute('aria-selected', 'true')
  })
})
