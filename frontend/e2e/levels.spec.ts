import type { Page } from '@playwright/test'
import { expect, open, step, test } from './fixtures'

// How much the graph shows: the slider alone decides, for every agent, and switching or zooming moves nothing.

const slider = (page: Page) => page.getByRole('slider', { name: 'Level of detail' })
const name = (page: Page) => page.locator('.graph-level-name')
const back = (page: Page) => page.locator('.edge-path.tucked')
const label = (page: Page, text: string) => page.locator('.edge-labels').filter({ hasText: text })
/** The camera, and where and how large every card is. */
const places = (page: Page) => page.evaluate(() => [...document.querySelectorAll<HTMLElement>('.react-flow__viewport, .react-flow__node')].map((n) => `${n.dataset.id ?? 'camera'} ${n.style.cssText}`).sort())
const zoom = async (page: Page, by: number) => {
  await page.keyboard.down('Meta')
  await page.mouse.wheel(0, by)
  await page.keyboard.up('Meta')
}

test('the slider goes from names only to every arrow, with the keyboard, and no card moves', async ({ page }) => {
  await open(page)
  await expect(slider(page)).toHaveAttribute('aria-valuetext', 'Steps')
  await expect(name(page)).toHaveText('Steps')
  const before = await places(page)
  const verify = step(page, 'Verify identity')
  await expect(verify.locator('.step-sub')).toBeVisible()
  await expect(verify.locator('.back-tag')).toHaveText('↩ Try again')
  await expect(label(page, 'Start verification')).toHaveCSS('opacity', '1')
  await expect(back(page)).toHaveCount(0)

  await slider(page).focus()
  await page.keyboard.press('ArrowRight')
  await expect(slider(page)).toHaveAttribute('aria-valuetext', 'Everything')
  await expect(back(page)).toHaveCount(3)
  await expect(label(page, 'Retry verification')).toBeVisible()
  await expect(page.locator('.back-tag')).toHaveCount(0)
  await expect(verify.locator('.step-sub')).toBeVisible()
  expect(await places(page)).toEqual(before)

  await page.keyboard.press('Home')
  await expect(name(page)).toHaveText('Outline')
  await expect(verify.locator('.step-sub')).toBeHidden()
  await expect(label(page, 'Start verification')).toHaveCSS('opacity', '0')
  await expect(back(page)).toHaveCount(0)
  await expect(page.locator('.back-tag')).toHaveCount(0)
  expect(await places(page)).toEqual(before)
})

test('it is one setting for all agents, and a reload keeps it', async ({ page }) => {
  await open(page)
  await slider(page).fill('2')
  await page.reload()
  await expect(slider(page)).toHaveAttribute('aria-valuetext', 'Everything')
  await expect(back(page)).toHaveCount(3)
  await page.goto('/')
  await open(page, 'Claim Status Caller')
  await expect(slider(page)).toHaveAttribute('aria-valuetext', 'Everything')
  await expect(label(page, 'New rep ready')).toBeVisible()
})

test('zooming changes nothing about what is shown', async ({ page }) => {
  await open(page)
  const scale = () => page.evaluate(() => Number(document.querySelector<HTMLElement>('.react-flow__viewport')!.style.transform.match(/scale\(([\d.]+)/)![1]))
  await step(page, 'Pick slot').hover()
  await zoom(page, 400)
  await expect.poll(scale).toBeLessThan(0.5)
  await expect(step(page, 'Verify identity').locator('.step-sub')).toBeVisible()
  await expect(step(page, 'Verify identity').locator('.back-tag')).toBeVisible()
  await slider(page).fill('0')
  await step(page, 'Pick slot').hover()
  await zoom(page, -900)
  await expect.poll(scale).toBeGreaterThan(0.9)
  await expect(page.locator('.step-sub:visible')).toHaveCount(0)
})

for (const [value, level] of ['Outline', 'Steps', 'Everything'].entries())
  test(`${level}: pointing at a step lights every arrow in and out of it, with its name, and the rest fades`, async ({ page }) => {
    await open(page)
    await slider(page).fill(String(value))
    const before = await places(page)
    await step(page, 'Ask intent').locator('.step-name').hover()
    // In from above, out below, and the two that lead back up to it.
    const names = ['Identity verified', 'Book appointment', 'Cancel appointment', 'Reschedule appointment', 'No appointment to move', 'No appointment to cancel']
    await expect(page.locator('.edge-labels.hot')).toHaveCount(names.length)
    for (const n of names) await expect(label(page, n)).toHaveCSS('opacity', '1')
    await expect(page.locator('.edge-path.peek')).toHaveCount(names.length)
    for (const n of ['Verify identity', 'Book reason', 'Find existing for cancel']) await expect(step(page, n).locator('.step')).not.toHaveClass(/\boff\b/)
    for (const n of ['Greeting', 'Confirm', 'Pick slot']) await expect(step(page, n).locator('.step')).toHaveClass(/\boff\b/)
    expect(await places(page)).toEqual(before)
    await page.mouse.move(5, 500)
    await expect(page.locator('.edge-path.peek, .step.off')).toHaveCount(0)
    // The same with the keyboard.
    await step(page, 'Ask intent').focus()
    await expect(page.locator('.edge-labels.hot')).toHaveCount(names.length)
  })

for (const [value, level] of ['Outline', 'Steps', 'Everything'].entries())
  test(`${level}: pointing at an arrow lights it and the two steps it connects, and the rest fades`, async ({ page }) => {
    await open(page)
    await slider(page).fill(String(value))
    const before = await places(page)
    const lit = async () => {
      await expect(page.locator('.edge-path.peek')).toHaveCount(1)
      await expect(page.locator('.edge-labels.hot')).toHaveText('Identity verified')
      for (const n of ['Verify identity', 'Ask intent']) await expect(step(page, n).locator('.step')).not.toHaveClass(/\boff\b/)
      for (const n of ['Greeting', 'Book reason', 'Confirm']) await expect(step(page, n).locator('.step')).toHaveClass(/\boff\b/)
    }
    // On the line, a little beside it, clear of its label and of the cards.
    const from = await step(page, 'Verify identity').getAttribute('data-id')
    const on = await page.locator(`.edge-hit[data-from="${from}"][data-target="ask_intent"]`).evaluate((el) => {
      const p = el as SVGPathElement
      const m = p.getScreenCTM()!
      for (let i = 1; i < 60; i++) {
        const at = p.getPointAtLength((p.getTotalLength() * i) / 60).matrixTransform(m)
        if (document.elementFromPoint(at.x + 2, at.y) === p) return { x: at.x + 2, y: at.y }
      }
      return null
    })
    expect(on).not.toBeNull()
    await page.mouse.move(on!.x, on!.y)
    await lit()
    expect(await places(page)).toEqual(before)
    await page.mouse.move(5, 500)
    await expect(page.locator('.edge-path.peek, .step.off')).toHaveCount(0, { timeout: 1000 })
    if (level !== 'Outline') {
      await label(page, 'Identity verified').locator('.edge-chip').hover()
      await lit()
    }
    // From a step to the label of one of its arrows, over what lies between.
    await page.mouse.move(5, 500)
    await expect(page.locator('.step.off')).toHaveCount(0)
    await step(page, 'Ask intent').locator('.step-name').hover()
    await expect(page.locator('.edge-labels.hot')).toHaveCount(6)
    const to = (await label(page, 'No appointment to cancel').locator('.edge-chip').boundingBox())!
    await page.mouse.move(to.x + to.width / 2, to.y + to.height / 2, { steps: 12 })
    await expect(page.locator('.edge-labels.hot')).toHaveCount(1)
    await expect(page.locator('.edge-labels.hot')).toHaveText('No appointment to cancel')
  })

test('a click on an arrow beside its label is one on the canvas, and a drag there moves the view', async ({ page }) => {
  await open(page)
  await step(page, 'Greeting').click()
  await expect(page.locator('.step-wrap.is-sel')).toHaveCount(1)
  await page.waitForTimeout(500)
  const hit = page.locator('.edge-hit').first()
  const on = await hit.evaluate((el) => {
    const p = el as SVGPathElement
    const m = p.getScreenCTM()!
    for (let i = 1; i < 60; i++) {
      const at = p.getPointAtLength((p.getTotalLength() * i) / 60).matrixTransform(m)
      if (document.elementFromPoint(at.x, at.y)?.classList.contains('edge-hit')) return { x: at.x, y: at.y }
    }
    return null
  })
  expect(on).not.toBeNull()
  const camera = () => page.locator('.react-flow__viewport').getAttribute('style')
  const was = await camera()
  await page.mouse.move(on!.x, on!.y)
  await page.mouse.down()
  await page.mouse.move(on!.x + 60, on!.y + 30, { steps: 5 })
  await page.mouse.up()
  expect(await camera()).not.toBe(was)
  await expect(page.locator('.step-wrap.is-sel')).toHaveCount(1)
  await page.waitForTimeout(400) // right after a drag the canvas takes no click
  await page.mouse.click(on!.x + 60, on!.y + 30)
  await expect(page.locator('.step-wrap.is-sel')).toHaveCount(0)
})

test('what is selected shows at Outline, and stays while another step is pointed at', async ({ page }) => {
  await open(page)
  await label(page, 'Day preferred').locator('.edge-chip').click()
  await slider(page).fill('0')
  await expect(label(page, 'Day preferred')).toHaveCSS('opacity', '1')
  await step(page, 'Greeting').hover()
  await expect(step(page, 'Confirm').locator('.step')).toHaveClass(/\boff\b/)
  await expect(label(page, 'Day preferred')).toHaveCSS('opacity', '1')
})

test('the slider is in the corner and clear of the bar, also in a narrow graph, and makes way for a delete', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 720 })
  await open(page)
  const clear = async () => {
    const [s, bar, graph] = await Promise.all(['.graph-level', '.globals', '.graph-wrap'].map(async (c) => (await page.locator(c).boundingBox())!))
    expect(Math.round(graph.x + graph.width - s.x - s.width)).toBe(16)
    expect(bar.x + bar.width).toBeLessThan(s.x)
    expect(bar.y + bar.height).toBeLessThanOrEqual(graph.y + graph.height)
    return graph.width
  }
  await clear()
  await page.getByRole('button', { name: 'Copilot', exact: true }).click()
  await step(page, 'Greeting').click()
  await page.waitForTimeout(500)
  expect(await clear()).toBeLessThan(560)
  await step(page, 'Ask intent').click()
  await page.keyboard.press('Delete')
  await expect(page.locator('.del-picker')).toBeVisible()
  await expect(slider(page)).toBeHidden()
})
