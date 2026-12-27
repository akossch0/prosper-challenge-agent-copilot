import { expect, test as base, type Page } from '@playwright/test'

// Before any row a run writes, so everything made now reads "just now"; the mock calls' dates are fixed.
const NOW = new Date('2026-12-15T12:00:00Z')

/** `page` opened on the agents list, with a fixed clock and the web fonts replayed from a recording. */
export const test = base.extend({
  page: async ({ page }, use) => {
    // The network never decides how text is drawn. RECORD_FONTS=1 records them again.
    await page.routeFromHAR('e2e/fonts/fonts.har', { url: /fonts\.(googleapis|gstatic)\.com/, update: !!process.env.RECORD_FONTS })
    await page.clock.setFixedTime(NOW)
    // Newer browsers than the pinned one return a promise from scrolling. An effect that hands it to React crashes the page.
    await page.addInitScript(() => {
      for (const name of ['scrollIntoView', 'scrollTo', 'scrollBy'] as const) {
        const scroll = Element.prototype[name] as (...args: unknown[]) => void
        Object.assign(Element.prototype, { [name](this: Element, ...args: unknown[]) { scroll.apply(this, args); return Promise.resolve() } })
      }
    })
    await page.goto('/')
    await expect(page.getByRole('link', { name: 'Open Clinic Scheduler' })).toBeVisible()
    await use(page)
  },
})

export async function open(page: Page, agent = 'Clinic Scheduler') {
  await page.getByRole('link', { name: `Open ${agent}`, exact: true }).click()
  await expect(page.locator('.react-flow__node').first()).toBeVisible()
  await page.waitForTimeout(500)
}

export const step = (page: Page, name: string) => page.locator('.react-flow__node').filter({ has: page.locator('.step-name', { hasText: new RegExp(`^${name}$`) }) })
export const testTab = (page: Page) => page.locator('.topbar').getByRole('button', { name: 'Test' })
/** The flask only shows while the pointer is in the window's bottom right corner. */
export const showDemo = async (page: Page) => {
  const { width, height } = await page.evaluate(() => ({ width: innerWidth, height: innerHeight }))
  await page.mouse.move(width - 4, height - 4)
}

export { expect }
