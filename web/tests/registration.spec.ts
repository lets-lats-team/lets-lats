import { expect, test } from '@playwright/test';
import { signupAndLogin } from './account';
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';

const dxf = [
  '0','SECTION','2','HEADER','9','$ACADVER','1','AC1009','0','ENDSEC',
  '0','SECTION','2','ENTITIES','0','LINE','8','REFRIGERANT',
  '10','0','20','0','30','0','11','1000','21','500','31','0','0','ENDSEC','0','EOF','',
].join('\n');

test('새 작업에서 도면을 등록하고 레이어와 출력 파일을 확인한다', async ({ page }) => {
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
  const ready = page.waitForResponse(async (response) =>
    response.url().includes('/api/exports/') && response.ok() && (await response.json()).state === 'READY');
  await page.getByRole('button', { name: 'SHD 출력', exact: true }).click();
  const result = await (await ready).json();
  const link = page.getByRole('link', { name: /내려받기/ });
  await expect(link).toHaveAttribute('href', result.downloadUrl);
  const downloaded = page.waitForEvent('download');
  await link.click();
  const file = await downloaded;
  expect(file.suggestedFilename()).toBe(result.fileName);
  const bytes = await readFile((await file.path())!);
  if (real) {
    expect(file.suggestedFilename()).toMatch(/\.shd$/i);
    expect(createHash('sha256').update(bytes).digest('hex')).toBe(result.sha256);
  } else {
    expect(bytes.toString()).toContain('목 서버');
  }
});
