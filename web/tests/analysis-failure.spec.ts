import { expect, test } from '@playwright/test';
import { failureMessage, failureShort, retryNote } from '../src/lib/analysisFailure';
import { signupAndLogin } from './account';

test('판독 실패 안내: 코드마다 다시 올리는 방법이 다르다', () => {
  expect(failureMessage('DWG_CONVERSION_FAILED')).toContain('같은 개정본을 CAD에서 DXF로 저장해');
  expect(failureMessage('DXF_READ_FAILED')).toContain('다른 DXF 판(예: 2018)');
  expect(failureMessage('UNSUPPORTED_DRAWING')).toBe('DWG나 DXF 파일만 판독할 수 있습니다.');
  expect(failureMessage('SOURCE_CHANGED')).toContain('도면을 다시 등록해 주세요');
  expect(failureMessage('WORKER_ERROR')).toContain('잠시 뒤 다시 판독해 주세요');
  // 모르는 값은 코드를 괄호로 붙이고, 없으면 문구만
  expect(failureMessage('NEW_SERVER_CODE')).toBe('판독에 실패했습니다 (NEW_SERVER_CODE).');
  expect(failureMessage(null)).toBe('판독에 실패했습니다.');
  expect(failureShort('NEW_SERVER_CODE')).toBe('판독 실패 · 작업 등록에서 원인 확인');
  expect(failureShort('DWG_CONVERSION_FAILED')).toContain('DXF로 다시 올려');
});

test('WORKER_ERROR로 다시 판독하는 중이면 시도 번호를 보인다', () => {
  expect(retryNote({ state: 'RUNNING', errorCode: 'WORKER_ERROR', attemptNo: 2, maxAttempts: 3 })).toBe('서버 오류로 다시 판독하는 중(2/3)');
  expect(retryNote({ state: 'RUNNING', errorCode: 'WORKER_ERROR', attemptNo: 1, maxAttempts: 3 })).toBeNull();
  expect(retryNote({ state: 'RUNNING', errorCode: null, attemptNo: 2, maxAttempts: 3 })).toBeNull();
  expect(retryNote({ state: 'FAILED', errorCode: 'WORKER_ERROR', attemptNo: 3, maxAttempts: 3 })).toBeNull();
});

test('작업 등록과 레이어 역할 지정에서 대기 중이거나 실패한 분석의 ID를 보인다', async ({ page }) => {
  test.skip(!!process.env.PLAYWRIGHT_BASE_URL, 'MSW 목 계정 시험');
  await page.goto('/#projects');
  await signupAndLogin(page);
  await page.goto('/#projects');
  await expect.poll(() => page.evaluate(() => Object.keys(localStorage).some((key) => key.startsWith('letslats-mock-db-v3:')))).toBe(true);
  for (const failed of [false, true]) {
    await page.evaluate((failed) => {
      const key = Object.keys(localStorage).find((key) => key.startsWith('letslats-mock-db-v3:'))!;
      const db = JSON.parse(localStorage.getItem(key)!);
      db.analyses.an_p_done.startedAt = Date.now() + (failed ? -60_000 : 60_000);
      db.analyses.an_p_done.fail = failed ? 'DWG_CONVERSION_FAILED' : null;
      localStorage.setItem(key, JSON.stringify(db));
    }, failed);
    await page.reload();

    for (const view of ['register', 'layers', 'review']) {
      await page.goto(`/#${view}?p=p_done`);
      await expect(page.locator('.top').getByText(failed ? '실패' : '대기열', { exact: true })).toBeVisible();
      await expect(page.getByText('분석 ID an_p_done', { exact: true })).toBeVisible();
      await expect(page.locator('.top')).not.toContainText(/검토 v\d/);
    }
  }
});
