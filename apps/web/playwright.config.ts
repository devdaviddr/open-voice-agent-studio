import { defineConfig, devices } from '@playwright/test'

// Runs against a running stack with the stub LLM: `make e2e` starts one (docker-compose.e2e.yml).
const port = process.env.E2E_WEB_PORT ?? '5173'

export default defineConfig({
  testDir: './e2e',
  timeout: 120_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [['github'], ['list']] : 'list',
  use: {
    baseURL: `http://localhost:${port}`,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [
    { name: 'setup', testMatch: /owner\.setup\.ts/ },
    {
      name: 'chromium',
      testMatch: '**/*.e2e.ts',
      dependencies: ['setup'],
      use: { ...devices['Desktop Chrome'] },
    },
  ],
})
