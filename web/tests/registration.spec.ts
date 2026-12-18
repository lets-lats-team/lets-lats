import { expect, test } from '@playwright/test';
import { signupAndLogin } from './account';

const dxf = [
  '0','SECTION','2','HEADER','9','$ACADVER','1','AC1009','0','ENDSEC',
  '0','SECTION','2','ENTITIES','0','LINE','8','REFRIGERANT',
  '10','0','20','0','30','0','11','1000','21','500','31','0','0','ENDSEC','0','EOF','',
].join('\n');

test('새 작업에서 도면을 등록하고 레이어를 확인한다. 레이어 역할 전에는 SHD를 출력하지 않는다', async ({ page }) => {
  const real = !!process.env.PLAYWRIGHT_BASE_URL;
  await page.goto('/#projects');
  if (!real) { await signupAndLogin(page); await page.goto('/#projects'); }
  await page.getByRole('button', { name: '+ 새 작업' }).click();
  await page.getByLabel('작업명', { exact: true }).fill('도면 등록 경로 시험');
  await page.getByLabel('설비 도면').setInputFiles({
    name: '배관.dxf', mimeType: 'application/octet-stream', buffer: Buffer.from(dxf),
  });
  await page.getByRole('button', { name: '작업 만들기' }).click();
  await page.getByRole('button', { name: '판독 시작' }).click();
  await expect(page.getByRole('heading', { name: '레이어 목록' })).toBeVisible();
  await expect(page.getByRole('listitem').filter({ hasText: 'REFRIGERANT' })).toBeVisible();
  // 서버가 레이어 역할 전 출력을 409로 막으므로 [SHD 출력]과 출력 상태 카드가 없다
  await expect(page.getByRole('button', { name: 'SHD 출력', exact: true })).toHaveCount(0);
  await expect(page.getByRole('heading', { name: 'SHD 출력 상태' })).toHaveCount(0);
  if (real) await expect(page.getByRole('button', { name: /레이어 역할 지정으로/ })).toBeVisible();
});

test('판독 진행 중에는 로딩 표시만 보이고 실패 배지는 남는다', async ({ page }) => {
  test.skip(!!process.env.PLAYWRIGHT_BASE_URL, '실제 모드 개발 서버에서 응답을 가로채는 시험');
  let state: 'QUEUED' | 'RUNNING' | 'FAILED' = 'QUEUED';
  await page.route(url => url.pathname.startsWith('/api/'), route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/projects/p') return route.fulfill({ json: {
      projectId: 'p', name: '판독 상태 시험', documents: [{ documentId: 'd', role: 'DRAWING', fileName: 'a.dxf' }], analyses: [],
    } });
    if (path === '/api/projects/p/analyses') return route.fulfill({ status: 202, json: { analysisId: 'a', state: 'QUEUED' } });
    if (path === '/api/analyses/a') return route.fulfill({ json: {
      analysisId: 'a', state, stage: state === 'RUNNING' ? 'EXTRACTING' : null,
      errorCode: state === 'FAILED' ? 'DRAWING_PARSE_FAILED' : null,
    } });
    return route.fulfill({ status: 404, json: {} });
  });
  await page.goto('http://localhost:5175/#register?p=p');
  await page.getByRole('button', { name: '판독 시작' }).click();
  const panel = page.locator('.card').filter({ has: page.getByRole('heading', { name: '판독 상태' }) });
  await expect(panel.getByText('대기열에서 순서 기다리는 중', { exact: true })).toBeVisible();
  await expect(panel.getByText('대기열', { exact: true })).toHaveCount(0, { timeout: 3000 });
  await expect(panel.locator('.ld-time')).toBeVisible();
  state = 'RUNNING';
  await expect(panel.getByText('레이어 · 개체 추출 중', { exact: true })).toBeVisible();
  await expect(panel.getByText('판독 중', { exact: true })).toHaveCount(0, { timeout: 3000 });
  await expect(panel.locator('.ld-time')).toBeVisible();
  state = 'FAILED';
  await expect(panel.getByText('실패', { exact: true })).toBeVisible();
  await expect(panel.getByText(/DRAWING_PARSE_FAILED/)).toBeVisible();
});
