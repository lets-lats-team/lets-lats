import { defineConfig, devices } from '@playwright/test';

const baseURL = process.env.PLAYWRIGHT_BASE_URL || 'http://localhost:5174';

export default defineConfig({
  testDir: './tests',
  timeout: 150_000,
  expect: { timeout: 90_000 },
  outputDir: 'node_modules/.cache/playwright-results',
  use: { baseURL, channel: process.env.PLAYWRIGHT_CHANNEL },
  projects: [
    { name: 'desktop', use: { ...devices['Desktop Chrome'] } },
    { name: 'phone', use: { ...devices['Pixel 7'], defaultBrowserType: 'chromium' } },
  ],
  webServer: process.env.PLAYWRIGHT_BASE_URL ? undefined : {
    command: 'npm run dev -- --host localhost --port 5174 --strictPort',
    url: baseURL,
    env: { VITE_API_MODE: 'mock' },
  },
});
