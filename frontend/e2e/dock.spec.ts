import { test as plain, type Page } from '@playwright/test'
import { expect, open, step, test as base, testTab } from './fixtures'
import { stubTextCall } from './text-call'

// The tabs on the right: opening, splitting, moving, expanding and hiding them, and what must survive it.

const test = base
const tab = (page: Page, name: string | RegExp) => page.getByRole('tab', { name }).filter({ visible: true })
const groups = (page: Page) => page.locator('.dv-groupview').filter({ visible: true })
const plus = (page: Page, group = 0) => page.getByRole('button', { name: 'Open a tab' }).nth(group)
const openFrom = async (page: Page, name: string | RegExp, group = 0) => {
  await plus(page, group).click()
  await page.getByRole('menuitem', { name }).click()
}
const right = async (page: Page, name: string, item: string) => {
  await tab(page, name).click({ button: 'right' })
  await page.getByRole('menuitem', { name: item }).click()
}
/** The canvas' pan and zoom, as drawn. */
const camera = (page: Page) => page.locator('.react-flow__viewport').evaluate((el) => (el as HTMLElement).style.transform)
const box = async (page: Page, sel: string) => (await page.locator(sel).filter({ visible: true }).first().boundingBox())!

/** Drag a tab to a point, the way a mouse does. */
async function dragTab(page: Page, name: string, to: { x: number; y: number }) {
  const from = (await tab(page, name).boundingBox())!
  await page.mouse.move(from.x + 30, from.y + from.height / 2)
  await page.mouse.down()
  await page.mouse.move(from.x + 60, from.y + from.height / 2 + 6, { steps: 4 })
  // Let go once it shows where the tab would land, as a person does. It can miss a move on a busy machine.
  await expect(async () => {
    await page.mouse.move(to.x - 3, to.y)
    await page.mouse.move(to.x, to.y, { steps: 5 })
    await expect(page.locator('.dv-drop-target-selection').first()).toBeAttached({ timeout: 300 })
  }).toPass()
  // A frame into the drag, what is under the pointer changes (dockview uncovers the tab's content). A browser keeps reporting the
  // drag to it, also when the mouse is still; Playwright only when it moves, and a drop on something not told of the drag is lost.
  await page.waitForTimeout(150)
  for (const d of [1, 0, 1, 0]) await page.mouse.move(to.x + d, to.y)
  await page.mouse.up()
}

test('an editor opens beside the graph, follows the selection, and goes with it', async ({ page }) => {
  await open(page)
  await expect(groups(page)).toHaveCount(1)
  await step(page, 'Pick slot').click()
  await expect(groups(page)).toHaveCount(2)
  await expect(tab(page, 'Pick slot')).toHaveAttribute('aria-selected', 'true')
  await step(page, 'Ask intent').click()
  await expect(tab(page, 'Ask intent')).toBeVisible()
  await expect(tab(page, 'Pick slot')).toHaveCount(0)
  await page.keyboard.press('Escape')
  await expect(groups(page)).toHaveCount(1)
  // Closing the tab clears the selection too.
  await step(page, 'Pick slot').click()
  await page.getByRole('button', { name: 'Close Pick slot' }).click()
  await expect(groups(page)).toHaveCount(1)
  await expect(step(page, 'Pick slot').locator('.step')).not.toHaveClass(/is-sel/)
})

test('a tab kept open stays when another step is selected, and the graph follows it', async ({ page }) => {
  await open(page)
  await step(page, 'Pick slot').click()
  await tab(page, 'Pick slot').dblclick()
  await step(page, 'Ask intent').click()
  await expect(tab(page, 'Pick slot')).toBeVisible()
  await expect(tab(page, 'Ask intent')).toHaveAttribute('aria-selected', 'true')
  await tab(page, 'Pick slot').click()
  await expect(step(page, 'Pick slot').locator('.step')).toHaveClass(/is-sel/)
  await expect(page.getByRole('textbox', { name: 'Step name' }).filter({ visible: true })).toHaveValue('Pick slot')
  // Selecting it on the graph goes to that tab instead of opening a second one.
  await step(page, 'Ask intent').click()
  await step(page, 'Pick slot').click()
  await expect(tab(page, 'Pick slot')).toHaveCount(1)
  await expect(tab(page, 'Pick slot')).toHaveAttribute('aria-selected', 'true')
})

test('the + menu opens every tab, in the group it belongs to', async ({ page }) => {
  await open(page)
  for (const name of ['Guidelines', 'Findings', 'Tools', 'Versions', 'Agent settings', 'Test']) {
    await openFrom(page, new RegExp(`^${name}`))
    await expect(tab(page, name)).toHaveAttribute('aria-selected', 'true')
  }
  await expect(groups(page)).toHaveCount(1)
  // One that is open is found, not doubled.
  await openFrom(page, /^Graph/)
  await expect(tab(page, 'Graph')).toHaveCount(1)
  await expect(step(page, 'Greeting')).toBeVisible()
  // All closed: the same list, to start again.
  for (const name of ['Guidelines', 'Findings', 'Tools', 'Versions', 'Agent settings', 'Test', 'Calls', 'Graph']) await page.getByRole('button', { name: `Close ${name}` }).click()
  await page.getByRole('group', { name: 'Open a tab' }).getByRole('button', { name: 'Graph' }).click()
  await expect(step(page, 'Greeting')).toBeVisible()
})

test('at its narrowest, an editor keeps its labels apart', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 })
  await open(page)
  await page.getByRole('button', { name: 'Copilot', exact: true }).click()
  await step(page, 'Pick slot').click()
  const side = await box(page, '.dock-side')
  expect(side.width).toBeGreaterThanOrEqual(355)
  const title = await box(page, '.psec-title:text-is("Tools")')
  const sum = (await page.locator('.psec', { hasText: 'Tools' }).locator('.psec-sum').first().boundingBox())!
  expect(sum.x).toBeGreaterThanOrEqual(title.x + title.width)
})

test('streamed text redraws neither the graph nor the tab strip', async ({ page }) => {
  await page.goto('/?copilot=fake#/agents/clinic_scheduler')
  await page.getByRole('button', { name: 'Copilot', exact: true }).click()
  await page.getByRole('textbox', { name: 'Message the copilot' }).fill('Callers end up with two')
  await page.keyboard.press('Enter')
  await expect(page.locator('.cp-user')).toBeVisible()
  await page.waitForTimeout(500)
  // The tab strip is done with the copilot opening beside it.
  await expect(page.locator('.dv-scrollable-resizing')).toHaveCount(0)
  await page.evaluate(() => {
    const w = window as unknown as { changes: number }
    w.changes = 0
    const seen = new MutationObserver((m) => (w.changes += m.length))
    for (const el of document.querySelectorAll('.graph-wrap, .dv-tabs-and-actions-container')) seen.observe(el, { subtree: true, childList: true, attributes: true, characterData: true })
  })
  await expect(page.locator('.cp-md').first()).toContainText('see how many others went the same way.')
  expect(await page.evaluate(() => (window as unknown as { changes: number }).changes)).toBe(0)
})

test('behind another tab nothing of the graph shows or can be clicked', async ({ page }) => {
  await open(page)
  await testTab(page).click()
  // Test alone, then the graph after it in the same group: the graph is drawn on top of what it hides behind.
  for (const name of ['Calls', 'Graph']) {
    await tab(page, name).click()
    await tab(page, name).getByRole('button', { name: /^Close/ }).click()
  }
  await openFrom(page, /^Graph/)
  await expect(step(page, 'Greeting')).toBeVisible()
  const shown = () => page.locator('.react-flow__node').evaluateAll((ns) => ns.filter((n) => getComputedStyle(n).visibility === 'visible').length)
  await tab(page, 'Test').click()
  await expect(page.getByRole('region', { name: 'Test callers' })).toBeVisible()
  await expect.poll(shown).toBe(0)
  await tab(page, 'Graph').click()
  await expect(step(page, 'Greeting')).toBeVisible()
})

test('Open to the side, Expand and Hide panel', async ({ page }) => {
  await open(page)
  await right(page, 'Calls', 'Open to the side')
  await expect(groups(page)).toHaveCount(2)
  await expect(page.getByRole('button', { name: 'Hide panel' })).toHaveCount(1)
  await page.getByRole('button', { name: 'Expand' }).first().click()
  await expect(groups(page)).toHaveCount(1)
  await expect(step(page, 'Greeting')).toBeVisible()
  // Something in a hidden group is asked for: the groups come back.
  await openFrom(page, /^Calls/)
  await expect(groups(page)).toHaveCount(2)
  await page.getByRole('button', { name: 'Expand' }).first().click()
  await page.getByRole('button', { name: 'Show all groups' }).click()
  await expect(groups(page)).toHaveCount(2)
  await page.getByRole('button', { name: 'Hide panel' }).click()
  await expect(page.getByRole('region', { name: 'Copilot' })).toBeVisible()
  await expect(page.getByRole('radio', { name: 'Chat only' })).toHaveAttribute('aria-checked', 'true')
  await page.getByRole('radio', { name: 'Chat and tabs' }).click()
  await expect(groups(page)).toHaveCount(2)
  await page.getByRole('radio', { name: 'Tabs only' }).click()
  await expect(page.getByRole('region', { name: 'Copilot' })).toBeHidden()
})

test('the tab in front is never cut off, however many are open', async ({ page }) => {
  await open(page)
  await step(page, 'Find existing for reschedule').click()
  await page.locator('.topbar').getByRole('button', { name: 'Test', exact: true }).click()
  await step(page, 'Find existing for reschedule').click()
  await tab(page, 'Find existing for reschedule').locator('.dock-tab').dblclick()
  await step(page, 'Find slots').click()
  for (const name of ['Find slots', 'Find existing for reschedule']) {
    if (name !== 'Find slots') await step(page, name).click()
    await expect(tab(page, name)).toHaveAttribute('aria-selected', 'true')
    await expect
      .poll(() =>
        tab(page, name).evaluate((t) => {
          const [a, s] = [t.getBoundingClientRect(), t.closest('.dv-tabs-container')!.getBoundingClientRect()]
          return a.left >= s.left - 1 && a.right <= s.right + 1 ? 'whole' : `${a.left}-${a.right} in ${s.left}-${s.right}`
        }),
      )
      .toBe('whole')
  }
})

// With a running clock: dockview times its drags, and the other tests stand still at one moment.
plain('dragging a tab to an edge splits, and into another group moves it', async ({ page }) => {
  await page.goto('/#/agents/clinic_scheduler')
  await expect(step(page, 'Greeting')).toBeVisible()
  const area = await box(page, '.dock-wrap')
  await dragTab(page, 'Calls', { x: area.x + area.width - 40, y: area.y + area.height / 2 })
  await expect(groups(page)).toHaveCount(2)
  await expect(step(page, 'Greeting')).toBeVisible()
  const graphTab = (await tab(page, 'Graph').boundingBox())!
  await dragTab(page, 'Calls', { x: graphTab.x + graphTab.width - 6, y: graphTab.y + 15 })
  await expect(groups(page)).toHaveCount(1)
  await expect(tab(page, 'Calls')).toHaveCount(1)
})

test('three groups fit beside the copilot, also when the window shrinks or a wide layout comes back', async ({ page }) => {
  const fits = () =>
    expect
      .poll(async () => {
        const w = page.viewportSize()!.width
        const gs = await groups(page).evaluateAll((all) => all.map((g) => [g.getBoundingClientRect().left, g.getBoundingClientRect().right, g.scrollWidth - g.clientWidth]))
        return gs.length === 3 && gs.every(([l, r, over]) => l >= 0 && r <= w + 1 && r - l > 240 && over <= 1)
      })
      .toBe(true)
  await page.setViewportSize({ width: 1920, height: 1080 })
  await open(page)
  await page.getByRole('button', { name: 'Copilot', exact: true }).click()
  await testTab(page).click()
  await right(page, 'Calls', 'Open to the side')
  await fits()
  await page.setViewportSize({ width: 1280, height: 800 })
  await fits()
  await page.setViewportSize({ width: 1920, height: 1080 })
  await fits()
  await page.waitForTimeout(400)
  await page.setViewportSize({ width: 1280, height: 800 })
  await page.reload()
  await fits()
  // Squeezed as far as it goes with the mouse, the others keep room too.
  const sash = (await page.locator('.dv-sash').filter({ visible: true }).last().boundingBox())!
  await page.mouse.move(sash.x + 2, 400)
  await page.mouse.down()
  await page.mouse.move(420, 400, { steps: 6 })
  await page.mouse.up()
  await fits()
})

test('every tab can be closed and opened again, and nothing is left behind', async ({ page }) => {
  await open(page)
  for (const name of ['Graph', 'Calls', 'Test', 'Guidelines', 'Findings', 'Tools', 'Agent settings', 'Versions']) {
    if (!(await tab(page, name).count())) await openFrom(page, new RegExp(`^${name}`))
    await right(page, name, 'Open to the side')
    await expect(tab(page, name)).toHaveAttribute('aria-selected', 'true')
    await tab(page, name).hover()
    await page.getByRole('button', { name: `Close ${name}` }).click()
    await expect(tab(page, name)).toHaveCount(0)
    await openFrom(page, new RegExp(`^${name}`))
    await expect(tab(page, name)).toHaveAttribute('aria-selected', 'true')
  }
  await openFrom(page, /^Graph/)
  await expect(step(page, 'Greeting')).toBeVisible()
})

test('near a corner, a dragged tab goes to the closest edge', async ({ page }) => {
  await page.setViewportSize({ width: 1512, height: 900 })
  await open(page)
  const area = (await page.locator('.dock-wrap').boundingBox())!
  await dragTab(page, 'Calls', { x: area.x + 205, y: area.y + area.height - 60 })
  await expect(groups(page)).toHaveCount(2)
  const [graph, calls] = await Promise.all(['Graph', 'Calls'].map((n) => tab(page, n).boundingBox()))
  expect(calls!.y).toBeGreaterThan(graph!.y + 100)
})

/** Each group's tabs, left to right, with the one in front in brackets. */
const arrangement = (page: Page) =>
  groups(page).evaluateAll((gs) =>
    gs
      .map((g) => ({ x: g.getBoundingClientRect().x, tabs: [...g.querySelectorAll('[role=tab]')].map((t) => (t.getAttribute('aria-selected') === 'true' ? `[${t.querySelector('.dock-tab-name')!.textContent}]` : t.querySelector('.dock-tab-name')!.textContent)).join(' ') }))
      .sort((a, b) => a.x - b.x)
      .map((g) => g.tabs),
  )
/** The widths of the groups, left to right. */
const widths = (page: Page) => groups(page).evaluateAll((gs) => gs.map((g) => Math.round(g.getBoundingClientRect().width)))

test('a reload brings back every tab, where it was and as wide', async ({ page }) => {
  await open(page)
  await step(page, 'Pick slot').click()
  await tab(page, 'Pick slot').dblclick()
  await step(page, 'Ask intent').click()
  await tab(page, 'Ask intent').dblclick()
  await openFrom(page, /^Findings/, 1)
  await tab(page, 'Ask intent').click()
  await right(page, 'Findings', 'Open to the side')
  await openFrom(page, /^Versions/)
  await expect.poll(() => arrangement(page)).toEqual(['Graph Calls [Versions]', 'Pick slot [Ask intent]', '[Findings]'])
  const sash = page.locator('.dv-sash').filter({ visible: true }).last()
  const at = (await sash.boundingBox())!
  await page.mouse.move(at.x + at.width / 2, at.y + 200)
  await page.mouse.down()
  await page.mouse.move(at.x - 60, at.y + 200, { steps: 5 })
  await page.mouse.up()
  const before = await widths(page)
  await page.reload()
  await expect.poll(() => arrangement(page)).toEqual(['Graph Calls [Versions]', 'Pick slot [Ask intent]', '[Findings]'])
  expect(await widths(page)).toEqual(before)
  await expect(page.getByRole('textbox', { name: 'Step name' }).filter({ visible: true })).toHaveValue('Ask intent')
  await tab(page, 'Graph').click()
  await expect(step(page, 'Ask intent').locator('.step')).toHaveClass(/is-sel/)
  // An expanded group and hidden tabs too.
  await page.getByRole('button', { name: 'Expand' }).first().click()
  await expect(groups(page)).toHaveCount(1)
  await page.reload()
  await expect(step(page, 'Greeting')).toBeVisible()
  await expect(groups(page)).toHaveCount(1)
  await page.getByRole('button', { name: 'Show all groups' }).click()
  await expect(groups(page)).toHaveCount(3)
  await page.getByRole('button', { name: 'Hide panel' }).click()
  await page.reload()
  await expect(page.getByRole('radio', { name: 'Chat only' })).toHaveAttribute('aria-checked', 'true')
  await page.getByRole('radio', { name: 'Chat and tabs' }).click()
  await expect(groups(page)).toHaveCount(3)
})

test('after a reload, a tab in front of Calls stays there, and a call opened by its link comes first', async ({ page }) => {
  await open(page)
  await tab(page, 'Calls').click()
  await openFrom(page, /^Versions/)
  await expect(tab(page, 'Versions')).toHaveAttribute('aria-selected', 'true')
  await page.waitForTimeout(400)
  await page.reload()
  await expect(tab(page, 'Versions')).toHaveAttribute('aria-selected', 'true')
  await page.goto('/#/agents')
  await page.goto('/?link=1#/agents/clinic_scheduler/calls/clinic_scheduler-099')
  await expect(tab(page, 'Calls')).toHaveAttribute('aria-selected', 'true')
})

test('the editor of what was selected is still there after a look at another agent', async ({ page }) => {
  await open(page)
  await step(page, 'Pick slot').click()
  await expect.poll(() => arrangement(page)).toEqual(['[Graph] Calls', '[Pick slot]'])
  await page.getByRole('button', { name: 'Back to agents' }).click()
  await page.getByText('Claim Status Caller').first().click()
  await expect.poll(() => arrangement(page)).toEqual(['[Graph] Calls'])
  await page.getByRole('button', { name: 'Back to agents' }).click()
  await page.getByText('Clinic Scheduler').first().click()
  await expect.poll(() => arrangement(page)).toEqual(['[Graph] Calls', '[Pick slot]'])
  await expect(step(page, 'Pick slot').locator('.step')).toHaveClass(/is-sel/)
  await expect(page.getByRole('textbox', { name: 'Step name' }).filter({ visible: true })).toHaveValue('Pick slot')
})

test('a tab whose step was deleted since is left out, and tabs nobody can read start afresh', async ({ page }) => {
  await open(page)
  await step(page, 'Pick slot').click()
  await tab(page, 'Pick slot').dblclick()
  await step(page, 'Ask intent').click()
  await page.waitForTimeout(400)
  const change = (from: string, to: string) => page.evaluate(([a, b]) => localStorage.setItem('prosper.dock.clinic_scheduler', localStorage.getItem('prosper.dock.clinic_scheduler')!.replaceAll(a, b)), [from, to])
  const id = await page.evaluate(() => localStorage.getItem('prosper.dock.clinic_scheduler')!.match(/"(step:[^"]+)":\{"id"/)![1])
  await page.goto('about:blank')
  await page.goto('/#/agents')
  await change(id, 'step:gone')
  await page.goto('/?again=1#/agents/clinic_scheduler')
  await expect.poll(() => arrangement(page)).toEqual(['[Graph] Calls', '[Ask intent]'])
  await page.goto('/?list=1#/agents')
  await page.evaluate(() => localStorage.setItem('prosper.dock.clinic_scheduler', '{"layout":{"grid":{"root":7},"panels":{"graph":1}}}'))
  await page.goto('/?again=2#/agents/clinic_scheduler')
  await expect.poll(() => arrangement(page)).toEqual(['[Graph] Calls'])
})

test('the graph keeps its camera behind another tab and when it moves', async ({ page }) => {
  await open(page)
  await page.locator('.react-flow__pane').hover({ position: { x: 300, y: 500 } })
  await page.mouse.wheel(0, 180)
  await page.waitForTimeout(300)
  const before = await camera(page)
  await tab(page, 'Calls').click()
  await expect(page.locator('.react-flow__pane')).toBeHidden()
  await tab(page, 'Graph').click()
  await expect(step(page, 'Ask intent')).toBeVisible()
  expect(await camera(page)).toBe(before)
  await right(page, 'Graph', 'Open to the side')
  await expect(groups(page)).toHaveCount(2)
  await expect(step(page, 'Ask intent')).toBeVisible()
  expect(await camera(page)).toBe(before)
})

test('a live call and typed text survive moving, hiding and splitting', async ({ page }) => {
  await stubTextCall(page)
  await open(page)
  await testTab(page).click()
  await page.getByRole('radio', { name: 'Text' }).click()
  await page.getByRole('button', { name: 'Start call' }).click()
  const say = page.getByLabel('What the caller says')
  await say.fill('I would like to')
  await openFrom(page, /^Versions/, 1)
  await expect(say).toBeHidden()
  await tab(page, 'Test').click()
  await expect(say).toHaveValue('I would like to')
  await right(page, 'Test', 'Open to the side')
  await expect(groups(page)).toHaveCount(3)
  await expect(say).toHaveValue('I would like to')
  await page.getByRole('button', { name: 'Hide panel' }).click()
  await page.getByRole('radio', { name: 'Tabs only' }).click()
  await expect(say).toHaveValue('I would like to')
  await say.press('Enter')
  await expect(page.getByText('Can I have your full name')).toBeVisible()
  // The graph follows the call: the step it is in shows whole.
  await expect(async () => {
    const canvas = await box(page, '.graph-wrap')
    const live = (await step(page, 'Verify identity').boundingBox())!
    expect(live.x >= canvas.x && live.x + live.width <= canvas.x + canvas.width).toBe(true)
  }).toPass()
  // Closing its tab doesn't end the call.
  await page.getByRole('button', { name: 'Close Test' }).click()
  await expect(page.locator('.topbar .live-dot')).toBeVisible()
  await testTab(page).click()
  await expect(page.getByText('Can I have your full name')).toBeVisible()
  await page.getByRole('button', { name: 'End call' }).click()
})

test('what was typed to the copilot is still there after hiding it', async ({ page }) => {
  await page.goto('/?copilot=fake#/agents/clinic_scheduler')
  await page.getByRole('button', { name: 'Copilot', exact: true }).click()
  const box = page.getByRole('textbox', { name: 'Message the copilot' })
  await box.fill('Half a thought')
  await page.getByRole('radio', { name: 'Tabs only' }).click()
  await expect(box).toBeHidden()
  await page.getByRole('radio', { name: 'Chat only' }).click()
  await expect(box).toHaveValue('Half a thought')
  // The side panel: chats by day, a search, and the two pages it leads to.
  await page.getByRole('button', { name: 'Open side panel' }).click()
  const nav = page.getByRole('navigation', { name: 'Copilot side panel' })
  await nav.getByRole('button', { name: 'Search' }).click()
  await nav.getByRole('searchbox').fill('clashes')
  await expect(nav.locator('.cp-chat')).toHaveCount(1)
  await nav.getByRole('button', { name: /^Guidelines/ }).click()
  // It was hidden with the tabs: asking for it brings them back.
  await expect(tab(page, 'Guidelines')).toHaveAttribute('aria-selected', 'true')
  await expect(page.locator('.gl')).toHaveCount(9)
})

test('guidelines are added, reworded and deleted by hand @writes', async ({ page }) => {
  await open(page)
  await openFrom(page, /^Guidelines/)
  const lines = page.locator('ol.gls > .gl')
  const field = page.getByRole('textbox', { name: 'Guideline' })
  await expect(lines.first()).toBeVisible()
  const count = await lines.count()

  await page.getByRole('button', { name: 'Add a guideline' }).click()
  await expect(page.getByRole('button', { name: 'Add', exact: true }).first()).toBeDisabled()
  await field.fill('Offer the waiting list when no time suits.')
  await field.press('Enter')
  await expect(lines).toHaveCount(count + 1)
  await expect(lines.last()).toContainText('Offer the waiting list')
  await expect(lines.last().getByRole('button', { name: 'Write a check with the copilot' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Add a guideline' })).toBeFocused()

  // Its check was written for the old words, so the line asks. Escape changes nothing.
  const booked = lines.filter({ hasText: 'Appointment booked' }).first()
  const old = await booked.locator('.gl-text').innerText()
  await booked.hover()
  await booked.getByRole('button', { name: 'Edit' }).click()
  await field.fill('Something else')
  await field.press('Escape')
  await expect(booked.locator('.gl-text')).toHaveText(old)
  await booked.hover()
  await booked.getByRole('button', { name: 'Edit' }).click()
  await field.fill('Say it is booked only once it is.')
  const saved = page.waitForResponse((r) => r.request().method() === 'PUT' && r.url().endsWith('/draft'))
  await booked.getByRole('button', { name: 'Save' }).click()
  await expect(booked).toContainText('Does the check still fit?')
  await saved
  await page.reload()
  await expect(booked).toContainText('Does the check still fit?')
  await booked.getByRole('button', { name: 'It fits' }).click()
  await expect(booked).not.toContainText('Does the check still fit?')

  await lines.last().hover()
  await lines.last().getByRole('button', { name: 'Delete' }).click()
  await expect(lines.last()).toContainText('Delete this guideline?')
  await lines.last().getByRole('button', { name: 'Keep' }).click()
  await expect(lines).toHaveCount(count + 1)
  const reworded = lines.filter({ hasText: 'Say it is booked only once it is.' })
  await reworded.hover()
  await reworded.getByRole('button', { name: 'Delete' }).click()
  await expect(reworded).toContainText('Delete this guideline and its check?')
  await reworded.getByRole('button', { name: 'Delete' }).click()
  await expect(lines).toHaveCount(count)
  await page.getByRole('button', { name: 'Undo' }).last().click()
  await expect(lines).toHaveCount(count + 1)
  await expect(reworded.locator('.gl-path')).toBeVisible()
})

test('a guideline that can be broken shows how on the graph, until that is hidden', async ({ page }) => {
  await open(page)
  await openFrom(page, /^Guidelines/)
  const show = page.locator('.gl').filter({ hasText: 'Look the patient up at most three times' }).getByRole('button', { name: 'Show how it breaks' })
  await show.click()
  await expect(tab(page, 'Graph')).toHaveAttribute('aria-selected', 'true')
  const chip = page.locator('.preview-chip')
  await expect(chip).toContainText('Look the patient up at most three times')
  await expect(page.locator('.step.is-wrong')).toContainText('Once too often')
  await expect(page.locator('.step.is-wrong')).toContainText('Verify identity')
  await chip.getByRole('button', { name: 'Hide' }).click()
  await expect(chip).toBeHidden()
  await expect(page.locator('.step.is-wrong')).toBeHidden()
})

test('guidelines and findings come from the stored calls @writes', async ({ page }) => {
  await open(page)
  await openFrom(page, /^Guidelines/)
  const line = page.locator('.gl').filter({ hasText: 'Look the patient up at most three times' })
  // Its check, drawn, and whether this agent can break it. What calls did is on Findings.
  await expect(line.locator('.gl-path')).toHaveText(/^Retry verificationcan go over 2 times ?Can be broken ?Show how it breaks$/)
  await expect(line.locator('.gl-gate')).toHaveClass(/warn/)
  await line.getByRole('button').first().click()
  await expect(line).toContainText('can happen more than 2 times')
  await expect(line).not.toContainText('finding')
  // Pointing at a line offers what can be done with it.
  await line.hover()
  await expect(line.locator('.gl-acts')).toHaveCSS('opacity', '1')
  await openFrom(page, /^Findings/)
  await page.getByRole('button', { name: 'Check the calls' }).click()
  await expect(page.locator('.fd').first()).toBeVisible()
  await tab(page, 'Guidelines').click()
  await line.getByRole('button', { name: '1 finding' }).click()
  await expect(tab(page, 'Findings')).toHaveAttribute('aria-selected', 'true')
  await expect(page.locator('.fd-title').first()).toBeVisible()
  const first = await page.locator('.fd-title').first().innerText()
  // The title opens the finding's calls. From one of them it is back to those, then to all real calls.
  await page.getByRole('button', { name: first, exact: true }).first().click()
  const calls = page.locator('.calls-page')
  await expect(calls.getByRole('heading')).toHaveText(first)
  await calls.locator('.cl-title').first().click()
  await expect(calls.locator('.call-main')).toBeVisible()
  await calls.locator('.cl-back').click()
  await calls.getByRole('button', { name: 'Show finding' }).click()
  await expect(tab(page, 'Findings')).toHaveAttribute('aria-selected', 'true')
  await page.getByRole('button', { name: first, exact: true }).first().click()
  await expect(calls.getByRole('heading')).toHaveText(first)
  await page.goBack()
  await expect(tab(page, 'Findings')).toHaveAttribute('aria-selected', 'true')
  // Calls is where it was left, and pressed once more it goes up to the list.
  await tab(page, 'Calls').click()
  await expect(calls.getByRole('heading')).toHaveText(first)
  await tab(page, 'Calls').click()
  await expect(calls.locator('.cl-title')).toHaveCount(20)
  await tab(page, 'Findings').click()
  // Done with a tick, and taken back with Undo or by unticking it.
  const row = page.locator('.fd').filter({ hasText: first })
  const shown = page.locator('section .fd').filter({ hasText: first })
  await row.getByRole('checkbox').click()
  await expect(shown).toHaveCount(0)
  await page.locator('.toast').getByRole('button', { name: 'Undo' }).click()
  await expect(shown).toHaveCount(1)
  await row.getByRole('checkbox').click()
  await page.getByText(/^Resolved 1/).click()
  await expect(row).toContainText('You marked it done')
  await row.getByRole('checkbox', { checked: true }).click()
  await expect(shown).toHaveCount(1)
  // The count gives way to what can be done. The keyboard gets to all of it.
  await row.getByRole('checkbox').focus()
  await page.keyboard.press('Tab')
  await expect(page.locator('.fd-card')).toContainText('Where it went wrong')
  await page.keyboard.press('Tab')
  await expect(row.getByRole('button', { name: 'Investigate' })).toBeFocused()
  await page.keyboard.press('Tab')
  await page.keyboard.press('Enter')
  await page.getByRole('menuitem', { name: 'Dismiss' }).click()
  await expect(shown).toHaveCount(0)
  await page.getByText(/^Dismissed 1/).click()
  await row.getByRole('button', { name: 'Put back' }).click()
  await expect(shown).toHaveCount(1)
})

/** How far the page itself can be scrolled. The hidden tabs count too: that is how it went wrong. */
const scrolls = (page: Page) =>
  page.evaluate(() => {
    scrollTo(99999, 99999)
    const at = { down: scrollY, sideways: scrollX }
    scrollTo(0, 0)
    return at
  })
const reload = async (page: Page) => {
  // The tabs are saved 200 ms after the last change: a quicker reload comes back to the tab before.
  await page.waitForTimeout(400)
  await page.reload()
  await expect(step(page, 'Greeting')).toBeVisible()
  await page.waitForTimeout(500)
}

for (const [name, width, height] of [['a wide', 1512, 900], ['a narrow', 735, 818]] as const) {
  // Below 1280 the page scrolls sideways, and only sideways.
  const only = { down: 0, sideways: Math.max(0, 1280 - width) }
  test(`the page never scrolls down in ${name} window, whatever the tabs`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    await open(page)
    const check = (when: string) => expect.poll(() => scrolls(page), when).toEqual(only)
    await check('opened')
    // Restored tabs that were not in front yet have no place: they lay below the window.
    await reload(page)
    await check('reloaded')
    await tab(page, 'Calls').click()
    await check('on Calls')
    await tab(page, 'Graph').click()
    await check('back on Graph')
    await reload(page)
    await page.getByRole('button', { name: 'Copilot', exact: true }).click()
    await check('with the copilot')
    await page.getByRole('radio', { name: 'Chat only' }).click()
    await check('with the chat only')
    await page.getByRole('radio', { name: 'Chat and tabs' }).click()
    await openFrom(page, /^Guidelines/)
    await openFrom(page, /^Versions/)
    await tab(page, 'Graph').click()
    // A click on a tab counts a moment later. Another tab pressed before that takes its place, and Versions would stay in front.
    await expect(tab(page, 'Graph')).toHaveAttribute('aria-selected', 'true')
    // Two groups one above the other, each with a tab behind another.
    const dock = await box(page, '.dock-wrap')
    await dragTab(page, 'Calls', { x: dock.x + 200, y: dock.y + dock.height - 60 })
    await expect(groups(page)).toHaveCount(2)
    await check('split by dragging')
    await reload(page)
    await check('split and reloaded')
    await page.setViewportSize({ width, height: height - 250 })
    await check('in a lower window')
    await page.getByRole('button', { name: 'Expand' }).first().click()
    await check('expanded')
  })
}

test('the editor leaves room for a sideways scrollbar', async ({ page }) => {
  await open(page)
  // What such a scrollbar does to the page: headless has none, and on a Mac they usually lie over it.
  await page.addStyleTag({ content: '#root { height: calc(100% - 15px); }' })
  expect((await box(page, '.editor')).height).toBe(900 - 15)
})

test('the whole graph is shown clear of the bar of global transitions', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 720 })
  await open(page, 'Claim Status Caller')
  await page.getByRole('button', { name: 'Copilot', exact: true }).click()
  await page.waitForTimeout(500)
  await page.reload()
  await expect(page.getByRole('region', { name: 'Copilot' })).toBeVisible()
  await expect(step(page, 'Wrap up')).toBeVisible()
  const bar = (await page.locator('.globals').boundingBox())!
  for (const card of await page.locator('.react-flow__node').all()) {
    const c = (await card.boundingBox())!
    expect(c.x < bar.x + bar.width && c.y + c.height > bar.y).toBe(false)
  }
})

test('the editor that follows the graph goes when another page takes the graph’s place, and one kept open stays', async ({ page }) => {
  await open(page)
  await step(page, 'Pick slot').click()
  await expect(groups(page)).toHaveCount(2)
  await tab(page, 'Calls').click()
  await expect(groups(page)).toHaveCount(1)
  await tab(page, 'Graph').click()
  await expect(step(page, 'Pick slot').locator('.step')).not.toHaveClass(/is-sel/)
  await step(page, 'Pick slot').click()
  await tab(page, 'Pick slot').dblclick()
  await tab(page, 'Calls').click()
  await expect(tab(page, 'Pick slot')).toBeVisible()
  // Expanded, the editor only covers the graph.
  await tab(page, 'Graph').click()
  await page.getByRole('button', { name: 'Close Pick slot' }).click()
  await step(page, 'Ask intent').click()
  await groups(page).filter({ has: tab(page, 'Ask intent') }).getByRole('button', { name: 'Expand' }).click()
  await expect(groups(page)).toHaveCount(1)
  await expect(page.getByRole('textbox', { name: 'Step name' }).filter({ visible: true })).toHaveValue('Ask intent')
})

test('the list of chats can be made wider and narrower, and stays so', async ({ page }) => {
  await page.setViewportSize({ width: 1728, height: 1000 })
  await open(page)
  await page.getByRole('button', { name: 'Copilot', exact: true }).click()
  const width = async () => Math.round((await box(page, '.sn')).width)
  const chat = async () => Math.round((await box(page, '.cp-side')).width)
  const [was, chatWas] = [await width(), await chat()]
  const at = (await page.getByRole('separator', { name: 'Resize the side panel' }).boundingBox())!
  const drag = async (from: number, to: number) => {
    await page.mouse.move(from, 500)
    await page.mouse.down()
    await page.mouse.move(to, 500, { steps: 5 })
    await page.mouse.up()
  }
  const mid = at.x + at.width / 2
  await drag(mid, mid + 70)
  expect(Math.abs((await width()) - was - 70)).toBeLessThanOrEqual(1)
  expect(await chat()).toBe(chatWas)
  await page.reload()
  expect(Math.abs((await width()) - was - 70)).toBeLessThanOrEqual(1)
  await drag(mid + 70, 20)
  expect(await width()).toBe(160)
})
