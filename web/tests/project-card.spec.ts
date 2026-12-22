import { expect, test } from '@playwright/test';

test.skip(!!process.env.PLAYWRIGHT_BASE_URL, '실제 모드 개발 서버에서 응답을 가로채는 시험');
test.use({ baseURL: 'http://localhost:5175' });

test('실제 모드 목록은 최신 도면과 개정을 표시하고 삭제 후 다시 읽는다', async ({ page }) => {
  const createdAt = '2026-12-01T00:00:00Z';
  const document = (documentId: string, fileName: string, revisionLabel: string | null, at = createdAt) => ({
    documentId, fileName, revisionLabel, fileSize: 10, role: 'DRAWING', scope: {}, createdAt: at,
  });
  const reviewed = document('reviewed', `판독_${'긴도면이름'.repeat(24)}.dxf`, 'R3');
  const older = document('00000000-0000-0000-0000-000000000001', '이전.dxf', 'R1');
  const newer = document('00000000-0000-0000-0000-000000000002', '최신.dxf', 'R2');
  let drawings = [older, newer];
  const deleted: string[] = [];
  const detailRequests: string[] = [];
  let listRequests = 0;
  const base = (projectId: string, name: string) => ({ projectId, name, externalRef: null, createdAt });
  const draft = base('draft', '판독 전 작업');
  const summary = (d: typeof older | undefined) => d ? {
    documentId: d.documentId, fileName: d.fileName, revisionLabel: d.revisionLabel, fileSize: d.fileSize,
  } : null;

  await page.route((url) => url.pathname.startsWith('/api/'), (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/projects') {
      listRequests++;
      return route.fulfill({ json: { items: [
        { ...base('reviewed', '판독 완료 작업'), latestDrawing: summary(reviewed), latestAnalysis: { analysisId: 'an', state: 'REVIEW', stage: null, createdAt } },
        { ...draft, latestDrawing: summary(drawings.at(-1)), latestAnalysis: null },
        { ...base('empty', '빈 작업'), latestDrawing: null, latestAnalysis: null },
      ], nextCursor: null } });
    }
    if (route.request().method() === 'DELETE' && path.startsWith('/api/projects/draft/documents/')) {
      const id = path.split('/').at(-1)!;
      deleted.push(id);
      drawings = drawings.filter(d => d.documentId !== id);
      return route.fulfill({ status: 204 });
    }
    if (/^\/api\/projects\/[^/]+$/.test(path)) {
      detailRequests.push(path);
      if (path === '/api/projects/draft') return route.fulfill({ json: { ...draft, aiEnabled: false, documents: drawings, analyses: [] } });
    }
    return route.fulfill({ status: 404, json: { code: 'NOT_FOUND', detail: '없음' } });
  });

  await page.goto('/#projects');
  const card = (name: string) => page.locator('.work-card').filter({ hasText: name });
  await expect(card('판독 완료 작업')).toContainText(`${reviewed.fileName} · 개정 R3`);
  const revision = card('판독 완료 작업').getByText('· 개정 R3', { exact: true });
  await expect(revision).toBeVisible();
  expect(await revision.evaluate((el) => {
    const row = el.closest('.wc-file')!.getBoundingClientRect();
    const box = el.getBoundingClientRect();
    return box.left >= row.left && box.right <= row.right && el.scrollWidth <= el.clientWidth;
  })).toBe(true);
  await expect(card('판독 전 작업')).toContainText('최신.dxf · 개정 R2');
  await expect(card('판독 전 작업')).toContainText('도면 등록 · 판독 전');
  await expect(card('빈 작업')).toContainText('도면 미등록');
  expect(listRequests).toBe(1);
  expect(detailRequests).toEqual([]);

  await page.getByRole('searchbox', { name: '작업 검색' }).fill('최신.dxf');
  await expect(page.locator('.work-card')).toHaveCount(1);
  await page.getByRole('searchbox', { name: '작업 검색' }).clear();

  // 기존 등록 화면과 신규 작업은 서로 다른 작업 상태로 열린다.
  await card('판독 전 작업').click();
  await expect(page.getByLabel('작업명', { exact: true })).toHaveValue('판독 전 작업');
  await page.evaluate(() => { location.hash = 'register'; });
  await expect(page.getByLabel('작업명', { exact: true })).toHaveValue('');
  await expect(page.getByLabel('작업명', { exact: true })).toBeEnabled();
  await expect(page.getByRole('button', { name: '작업 만들기', exact: true })).toBeDisabled();
  await page.goBack();
  await expect(page.getByLabel('작업명', { exact: true })).toHaveValue('판독 전 작업');
  await page.evaluate(() => { location.hash = 'projects'; });

  for (const [id, fileName, remaining] of [
    [newer.documentId, newer.fileName, '이전.dxf · 개정 R1'],
    [older.documentId, older.fileName, '도면 미등록'],
  ]) {
    await card('판독 전 작업').click();
    await expect(page).toHaveURL(/#register\?p=draft$/);
    const button = page.getByRole('button', { name: `파일 지우기: ${fileName}` });
    await expect(button).toBeEnabled();
    const response = page.waitForResponse(r => r.request().method() === 'DELETE' && r.url().endsWith(`/documents/${id}`));
    await button.click();
    expect((await response).status()).toBe(204);
    await expect(button).toHaveCount(0);
    await page.evaluate(() => { location.hash = 'projects'; });
    await expect(card('판독 전 작업')).toContainText(remaining);
    await expect(card('판독 전 작업')).not.toContainText(fileName);
  }
  expect(deleted).toEqual([newer.documentId, older.documentId]);
  expect(new Set(detailRequests)).toEqual(new Set(['/api/projects/draft']));
});
