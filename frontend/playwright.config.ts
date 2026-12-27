import { existsSync } from 'node:fs'
import { defineConfig } from '@playwright/test'

// Screenshots of the key UI states and behaviour tests. The suite serves the built frontend
// from a backend on a scratch database, so run `npm run build` first (`make e2e` does both).
const port = Number(process.env.E2E_PORT ?? 7895)
// A second backend, whose copilot replays recorded runs.
const replayPort = port + 50

export default defineConfig({
  testDir: 'e2e',
  // Without saved screenshots there is nothing to compare: the tests still go through every state.
  ignoreSnapshots: !existsSync('e2e/__screenshots__') && !process.argv.some((a) => a.startsWith('--update-snapshots')),
  snapshotPathTemplate: '{testDir}/__screenshots__/{arg}{ext}',
  fullyParallel: true,
  workers: 4,
  reporter: [['list']],
  timeout: 30_000,
  // Any colour change counts (threshold 0). A handful of pixels may flicker by 1 or 2 in 255 between runs.
  expect: { toHaveScreenshot: { animations: 'disabled', caret: 'hide', threshold: 0, maxDiffPixels: 15 } },
  use: {
    baseURL: `http://localhost:${port}`,
    viewport: { width: 1440, height: 900 },
    deviceScaleFactor: 1,
    colorScheme: 'light',
    locale: 'en-US',
    timezoneId: 'UTC',
    actionTimeout: 5_000,
  },
  // The read-only states share one database in parallel; the one that writes waits for them.
  projects: [
    { name: 'states', grepInvert: /@writes/, testIgnore: 'replay.spec.ts' },
    { name: 'writes', grep: /@writes/, testIgnore: 'replay.spec.ts', dependencies: ['states'] },
    { name: 'replay', /* Every test starts on a fresh database, which takes 10 s when the machine is busy. */ timeout: 60_000, testMatch: 'replay.spec.ts', use: { baseURL: `http://localhost:${replayPort}` } },
  ],
  webServer: [
    {
      command: 'bash e2e/serve.sh',
      url: `http://localhost:${port}/api/health`,
      env: { E2E_PORT: String(port) },
      reuseExistingServer: false,
      timeout: 120_000,
    },
    {
      command: 'bash e2e/serve-replay.sh',
      url: `http://localhost:${replayPort}/api/health`,
      env: { REPLAY_PORT: String(replayPort) },
      reuseExistingServer: false,
      timeout: 120_000,
    },
  ],
})
