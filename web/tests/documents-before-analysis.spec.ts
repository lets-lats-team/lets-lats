import { expect, test, type Page } from '@playwright/test';
import { signupAndLogin } from './account';

test.skip(!!process.env.PLAYWRIGHT_BASE_URL, 'MSW 목 계정 시험');

const dxf = ['0', 'SECTION', '2', 'ENTITIES', '0', 'LINE', '8', 'REFRIGERANT', '10', '0', '20', '0', '11', '1', '21', '1', '0', 'ENDSEC', '0', 'EOF', ''].join('\n');
const file = (name: string, size = 64) => ({ name, mimeType: 'application/octet-stream', buffer: Buffer.alloc(size, 1) });
type StartBody = { drawingId: string; documentIds: string[]; requestId: string };

/** 작업명과 도면으로 작업만 만든다(A01 · A02A · PUT · A02). 판독(A03)은 아직 보내지 않는다 */
async function createWork(page: Page, name: string) {
  const starts: StartBody[] = [];
  page.on('request', (r) => {
    if (r.method() === 'POST' && /\/api\/projects\/[^/]+\/analyses$/.test(r.url())) starts.push(r.postDataJSON());
  });
  await page.goto('/#projects');
  await signupAndLogin(page);
  await page.goto('/#register');
  await page.getByLabel('작업명', { exact: true }).fill(name);
  await page.getByLabel('설비 도면').setInputFiles({ ...file('배관.dxf'), buffer: Buffer.from(dxf) });
  await page.getByRole('button', { name: '작업 만들기' }).click();
  await expect(page.getByRole('radiogroup', { name: '올릴 문서 종류' })).toBeVisible();
  await expect(page.getByRole('button', { name: '판독 시작' })).toBeEnabled();
  expect(starts).toHaveLength(0);
  return starts;
}

async function put(page: Page, role: '내역서' | '시방서' | '공고문', name: string) {
  await page.getByRole('radiogroup', { name: '올릴 문서 종류' }).getByText(role, { exact: true }).click();
  await page.getByLabel(`${role} 파일`).setInputFiles(file(name));
}

/** 다음 A04 응답 중 판독 입력(input)이 있는 것 */
const nextView = (page: Page) => page.waitForResponse((r) =>
  r.request().method() === 'GET' && /\/api\/analyses\/[^/]+$/.test(r.url()) && r.ok());

test('판독 전에 올린 내역서 · 시방서 · 공고문이 첫 판독 입력에 모두 들어간다', async ({ page }) => {
  const starts = await createWork(page, '문서 먼저 시험');
  await put(page, '내역서', '공내역서.pdf');
  await put(page, '시방서', '시방서.pdf');
  await put(page, '공고문', '공고문.pdf');
  await expect(page.locator('.file', { hasText: '.pdf' }).filter({ hasText: '등록됨' })).toHaveCount(3);
  await expect(page.getByText('등록된 문서 3개를 함께 판독합니다.')).toBeVisible();

  const view = nextView(page);
  await page.getByRole('button', { name: '판독 시작' }).click();
  const { analysisId, input } = await (await view).json();
  await expect(page.getByText(`분석 ID ${analysisId}`, { exact: true })).toBeVisible();
  expect(starts).toHaveLength(1);
  expect(starts[0].documentIds).toHaveLength(3);
  expect(input.documentIds).toHaveLength(3);
  expect([...input.documentIds].sort()).toEqual([...starts[0].documentIds].sort());
  await expect(page.getByRole('heading', { name: '레이어 목록' })).toBeVisible();
});

test('문서 없이 판독하면 documentIds는 빈 배열이다', async ({ page }) => {
  const starts = await createWork(page, '문서 없이 시험');
  await expect(page.getByText('문서 없이 도면만 판독합니다. 문서는 선택입니다.')).toBeVisible();
  await page.getByRole('button', { name: '판독 시작' }).click();
  await expect(page.getByRole('heading', { name: '레이어 목록' })).toBeVisible();
  expect(starts).toHaveLength(1);
  expect(starts[0].documentIds).toEqual([]);
});

test('문서가 올라가는 중에는 판독을 막고, 실패한 문서는 판독에 넣지 않는다', async ({ page }) => {
  const starts = await createWork(page, '업로드 중 시험');
  const startButton = page.getByRole('button', { name: '판독 시작' });

  await page.evaluate(() => sessionStorage.setItem('letslats-mock-hold-upload', '1'));
  await put(page, '시방서', '시방서.pdf');
  await expect(page.getByText('문서 업로드가 끝난 뒤 판독할 수 있습니다.')).toBeVisible();
  await expect(startButton).toBeDisabled();
  await page.evaluate(() => sessionStorage.removeItem('letslats-mock-hold-upload'));
  await expect(page.locator('.file', { hasText: '시방서.pdf' })).toContainText('등록됨');
  await expect(startButton).toBeEnabled();

  await page.evaluate(() => sessionStorage.setItem('letslats-mock-fail-upload', '1'));
  await put(page, '공고문', '공고문.pdf');
  await expect(page.locator('.file', { hasText: '공고문.pdf' })).toContainText('업로드 실패');
  await expect(page.getByText('등록된 문서 1개를 함께 판독합니다.')).toBeVisible();

  await startButton.click();
  await expect(page.getByRole('heading', { name: '판독 상태' })).toBeVisible();
  expect(starts).toHaveLength(1);
  expect(starts[0].documentIds).toHaveLength(1);
});

test('판독이 실패한 뒤 문서를 더 올려 다시 요청하면 새 requestId로 늘어난 문서가 모두 들어간다', async ({ page }) => {
  const starts = await createWork(page, '다시 판독 시험');
  await put(page, '내역서', '공내역서.pdf');
  await expect(page.getByText('등록된 문서 1개를 함께 판독합니다.')).toBeVisible();

  await page.evaluate(() => sessionStorage.setItem('letslats-mock-fail-analysis', '1'));
  const failedView = nextView(page);
  await page.getByRole('button', { name: '판독 시작' }).click();
  const failedAnalysisId = (await (await failedView).json()).analysisId;
  await expect(page.getByText('DRAWING_PARSE_FAILED')).toBeVisible();
  await expect(page.getByText(`분석 ID ${failedAnalysisId}`, { exact: true })).toBeVisible();

  await put(page, '시방서', '시방서.pdf');
  await expect(page.getByText('등록된 문서 2개를 함께 판독합니다.')).toBeVisible();
  await page.evaluate(() => {
    const fetch = window.fetch;
    window.fetch = (input, init) => {
      if (init?.method === 'POST' && String(input).endsWith('/analyses')) {
        window.fetch = fetch;
        return Promise.reject(new TypeError('판독 요청 연결 끊김'));
      }
      return fetch(input, init);
    };
  });
  await page.getByRole('button', { name: '판독 다시 요청' }).click();
  await expect(page.getByText('네트워크에 연결할 수 없습니다.')).toBeVisible();
  await expect(page.getByText(`분석 ID ${failedAnalysisId}`, { exact: true })).toBeVisible();

  const view = nextView(page);
  await page.getByRole('button', { name: '판독 시작' }).click();
  const { analysisId, input } = await (await view).json();
  expect(analysisId).not.toBe(failedAnalysisId);
  await expect(page.getByText(`분석 ID ${analysisId}`, { exact: true })).toBeVisible();
  await expect(page.getByText(`분석 ID ${failedAnalysisId}`, { exact: true })).toHaveCount(0);
  expect(starts).toHaveLength(2);
  expect(starts[1].requestId).not.toBe(starts[0].requestId);
  expect(starts[1].documentIds).toHaveLength(2);
  expect(starts[1].documentIds).toEqual(expect.arrayContaining(starts[0].documentIds));
  expect(input.documentIds).toHaveLength(2);
  await expect(page.getByRole('heading', { name: '레이어 목록' })).toBeVisible();
});
