import { defineConfig, devices } from '@playwright/test';

const baseURL = process.env.PLAYWRIGHT_BASE_URL || 'http://localhost:5174';

const realURL = 'http://localhost:5175';

export default defineConfig({
  testDir: './tests',
  timeout: 150_000,
  expect: { timeout: 90_000 },
  outputDir: 'node_modules/.cache/playwright-results',
  // 실패하면 그 순간의 화면 · 단계 · 요청을 남긴다(드물게 실패하는 테스트의 원인 확인용). 통과한 테스트는 기록을 지운다
  use: { baseURL, channel: process.env.PLAYWRIGHT_CHANNEL, trace: 'retain-on-failure' },
  projects: [
    { name: 'desktop', use: { ...devices['Desktop Chrome'] } },
    { name: 'phone', use: { ...devices['Pixel 7'], defaultBrowserType: 'chromium' } },
  ],
  webServer: process.env.PLAYWRIGHT_BASE_URL ? undefined : [
    {
      command: 'npm run dev -- --host localhost --port 5174 --strictPort',
      url: baseURL,
      env: { VITE_API_MODE: 'mock' },
    },
    // 실제 모드 화면 시험용(응답은 시험이 가로챈다)
    {
      command: 'npm run dev -- --host localhost --port 5175 --strictPort',
      url: realURL,
      env: { VITE_API_MODE: 'real' },
    },
  ],
});
