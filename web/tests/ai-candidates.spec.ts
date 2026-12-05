import { expect, test } from '@playwright/test';
import { signupAndLogin } from './account';

test.skip(!!process.env.PLAYWRIGHT_BASE_URL, 'MSW 목 계정 시험');

const dxf = ['0', 'SECTION', '2', 'ENTITIES', '0', 'LINE', '8', 'REFRIGERANT', '10', '0', '20', '0', '11', '1', '21', '1', '0', 'ENDSEC', '0', 'EOF', ''].join('\n');

test('도면 등록: AI 동의를 켜면 A01 aiEnabled로 보내고, 작업이 생긴 뒤에는 잠긴다', async ({ page }) => {
  const created: { name: string; aiEnabled?: boolean }[] = [];
  page.on('request', (r) => {
    if (r.method() === 'POST' && /\/api\/projects$/.test(r.url())) created.push(r.postDataJSON());
  });
  await page.goto('/#projects');
  await signupAndLogin(page);
  await page.goto('/#register');
  const consent = page.getByRole('switch', { name: 'AI 외부 전송 동의' });
  await expect(consent).toHaveAttribute('aria-checked', 'false');
  await consent.click();
  await expect(consent).toHaveAttribute('aria-checked', 'true');
  await page.getByLabel('작업명', { exact: true }).fill('AI 후보 시험');
  await page.getByLabel('설비 도면').setInputFiles({ name: '배관.dxf', mimeType: 'application/octet-stream', buffer: Buffer.from(dxf) });
  await page.getByRole('button', { name: '작업 만들기' }).click();
  await expect(page.getByRole('button', { name: '판독 시작' })).toBeEnabled();
  expect(created).toEqual([{ name: 'AI 후보 시험', aiEnabled: true }]);
  await expect(consent).toBeDisabled();
  await expect(consent).toHaveAttribute('aria-checked', 'true');

  await page.getByRole('button', { name: '판독 시작' }).click();
  await expect(page.getByRole('listitem').filter({ hasText: 'REFRIGERANT' })).toContainText('AI 후보: 냉매 배관');
});

test('도면 등록: AI 동의를 켜지 않으면 aiEnabled false로 보내고 후보가 없다', async ({ page }) => {
  const created: { aiEnabled?: boolean }[] = [];
  page.on('request', (r) => {
    if (r.method() === 'POST' && /\/api\/projects$/.test(r.url())) created.push(r.postDataJSON());
  });
  await page.goto('/#projects');
  await signupAndLogin(page);
  await page.goto('/#register');
  await page.getByLabel('작업명', { exact: true }).fill('AI 끔 시험');
  await page.getByLabel('설비 도면').setInputFiles({ name: '배관.dxf', mimeType: 'application/octet-stream', buffer: Buffer.from(dxf) });
  await page.getByRole('button', { name: '작업 만들기' }).click();
  await page.getByRole('button', { name: '판독 시작' }).click();
  await expect(page.getByRole('listitem').filter({ hasText: 'REFRIGERANT' })).toBeVisible();
  await expect(page.getByText('AI 후보:')).toHaveCount(0);
  expect(created[0].aiEnabled).toBe(false);
});

test('레이어 역할: AI 후보를 미리 채우고 표시하며, 담당자가 바꾸면 표시를 지운다', async ({ page, isMobile }) => {
  test.skip(isMobile, '[상세 등록 체험]은 좁은 화면에서 숨는다');
  await page.goto('/#projects');
  await signupAndLogin(page);
  await page.goto('/#projects');
  await page.getByRole('button', { name: '상세 등록 체험' }).click();
  await expect(page.getByRole('heading', { name: '작업 등록' })).toBeVisible();
  await page.getByRole('switch', { name: 'AI 외부 전송 동의' }).click();
  await page.getByLabel('설비 도면 파일').setInputFiles({ name: 'sample.dxf', mimeType: 'application/octet-stream', buffer: Buffer.from(dxf) });
  await page.getByRole('button', { name: '판독 시작' }).click();
  await page.getByRole('button', { name: '레이어 역할 지정으로 →' }).click();

  await expect(page.getByText(/AI 후보 \d+개/)).toBeVisible();
  const pipe = page.locator('tr', { hasText: 'M-REF-PIPE' });
  await expect(pipe.getByLabel('M-REF-PIPE 역할')).toHaveValue('REFRIGERANT_PIPE');
  await expect(pipe.getByText('AI 후보: 냉매 배관')).toBeVisible();
  // 미지정 후보는 기본값과 같아 표시하지 않는다
  const zero = page.locator('tr').filter({ has: page.locator('b.num', { hasText: /^0$/ }) });
  await expect(zero.getByLabel('0 역할')).toHaveValue('UNKNOWN');
  await expect(zero.getByText(/AI 후보:/)).toHaveCount(0);

  await pipe.getByLabel('M-REF-PIPE 역할').selectOption('DRAIN_PIPE');
  await expect(pipe.getByText('AI 후보: 냉매 배관')).toHaveCount(0);
});
