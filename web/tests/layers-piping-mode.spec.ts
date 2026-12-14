import { expect, test, type Page } from '@playwright/test';

test.skip(!!process.env.PLAYWRIGHT_BASE_URL, '실제 모드 개발 서버(5175)에서 응답을 가로채는 시험');
test.use({ baseURL: 'http://localhost:5175' });

const EVIDENCE = '기존 배관을 재사용한다';
const project = {
  projectId: 'pr-1', name: '공사 방식 시험', aiEnabled: false, createdAt: '2026-12-14T00:00:00Z',
  documents: [{ documentId: 'dr-1', fileName: 'a.dxf', fileSize: 10, role: 'DRAWING', createdAt: '2026-12-14T00:00:00Z' }],
  analyses: [{ analysisId: 'an-1', createdAt: '2026-12-14T00:00:00Z', drawingId: 'dr-1', exports: [], state: 'REVIEW' }],
};
const analysis = (input: object, suggested: object | null) => ({
  analysisId: 'an-1', projectId: 'pr-1', state: 'REVIEW', stage: 'LAYER_ROLES', attemptNo: 1, maxAttempts: 3, compareVersion: 1, reviewVersion: 1,
  layers: [{ name: 'PIPE', entityCounts: { LINE: 5 }, textSamples: ['PIPE'], role: null }],
  input: { documentIds: [], drawingId: 'dr-1', scope: { building: null, floors: [] }, ...input },
  suggestedInputs: suggested, systems: [], reviewItems: [],
});
const suggest = (value: string) => ({ pipingMode: { value, evidenceText: EVIDENCE, sourceRefId: null } });

/** A11 · A04를 가로채고 A03 본문과 A04 요청 횟수를 모은다. 분석은 n번째 요청(1부터)에 맞는 응답을 돌려줄 수 있다 */
async function intercept(page: Page, a: object | ((n: number) => object)) {
  const posted: Record<string, unknown>[] = [];
  const hits = { a04: 0 };
  await page.route((u) => u.pathname.startsWith('/api/'), (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    if (req.method() === 'POST' && path === '/api/projects/pr-1/analyses') {
      posted.push(req.postDataJSON());
      return route.fulfill({ status: 202, json: { analysisId: 'an-2' } });
    }
    const json = path === '/api/projects/pr-1' ? project : path === '/api/analyses/an-1' ? (typeof a === 'function' ? a(++hits.a04) : (hits.a04++, a)) : null;
    return json ? route.fulfill({ json }) : route.fulfill({ status: 404, json: { status: 404, code: 'NOT_FOUND', title: 'x', detail: 'x', type: 'about:blank' } });
  });
  return Object.assign(posted, { hits });
}
const closeGuide = async (page: Page) => {
  const guide = page.getByRole('button', { name: '사용 가이드 닫기' });
  if (await guide.count()) await guide.click();
};

test('첫 분석: 문서에서 찾은 공사 방식으로 시작하고, 다른 값을 고르면 [적용]이 보이며, 고른 값을 A03으로 보낸다', async ({ page }) => {
  const posted = await intercept(page, analysis({ pipingMode: 'NEW_ROUTE' }, suggest('REUSE_PIPE')));
  await page.goto('/#layers?p=pr-1');
  await closeGuide(page);
  const mode = page.locator('label', { hasText: '공사 방식' }).locator('select');
  await expect(mode).toHaveValue('REUSE_PIPE');
  await expect(page.getByText(`공고문 · 시방서에서 찾은 공사 방식입니다. 근거: ${EVIDENCE}`)).toBeVisible();
  await expect(page.getByText('기존 배관 재사용은 관경도 SHD 필수 값이 됩니다.')).toBeVisible();

  await mode.selectOption('NEW_ROUTE');
  await expect(page.getByText('문서에서 찾은 공사 방식:')).toContainText(`(근거: ${EVIDENCE})`);
  await expect(page.getByText('기존 배관 재사용은 관경도 SHD 필수 값이 됩니다.')).toHaveCount(0);
  await page.getByRole('button', { name: '문서에서 찾은 공사 방식 기존 배관 재사용 적용' }).click();
  await expect(mode).toHaveValue('REUSE_PIPE');

  await mode.selectOption('REPLACE_AFTER_DEMO');
  await page.getByRole('button', { name: '역할 확정 · 새 분석 만들기' }).click();
  await expect(page.getByRole('dialog')).toContainText('공사 방식 철거 후 교체');
  await page.getByRole('button', { name: '새 분석 생성' }).click();
  await expect.poll(() => posted.length).toBe(1);
  expect(posted[0].pipingMode).toBe('REPLACE_AFTER_DEMO');
});

test('역할을 확정한 분석: NEW_ROUTE를 보냈어도 제안보다 입력이 먼저다(첫 분석 검사가 틀리면 실패한다)', async ({ page }) => {
  await intercept(page, { ...analysis({ pipingMode: 'NEW_ROUTE', layerRoles: { PIPE: 'REFRIGERANT_PIPE' } }, suggest('REUSE_PIPE')), stage: null });
  await page.goto('/#layers?p=pr-1');
  await closeGuide(page);
  await expect(page.locator('label', { hasText: '공사 방식' }).locator('select')).toHaveValue('NEW_ROUTE');
  await expect(page.getByText('문서에서 찾은 공사 방식:')).toBeVisible();
});

test('분석이 아직 돌 때는 제안이 없다가 REVIEW가 되며 제안이 들어오면 그 값으로 채운다', async ({ page }) => {
  const review = analysis({ pipingMode: 'NEW_ROUTE' }, suggest('REUSE_PIPE'));
  const running = { ...review, state: 'RUNNING', stage: 'PARSING', layers: [], suggestedInputs: null };
  await intercept(page, (n) => (n < 2 ? running : review));
  await page.goto('/#layers?p=pr-1');
  await closeGuide(page);
  await expect(page.locator('label', { hasText: '공사 방식' }).locator('select')).toHaveValue('REUSE_PIPE');
  await expect(page.getByText(`공고문 · 시방서에서 찾은 공사 방식입니다. 근거: ${EVIDENCE}`)).toBeVisible();
});

test('담당자가 고른 뒤 같은 분석을 다시 받아도 고른 값을 덮어쓰지 않는다', async ({ page }) => {
  const first = analysis({ pipingMode: 'NEW_ROUTE' }, suggest('REUSE_PIPE'));
  // 같은 분석 번호, 새 객체(입력과 레이어가 조금 다름), 제안은 그대로
  const second = { ...analysis({ pipingMode: 'NEW_ROUTE', scale: 100 }, suggest('REUSE_PIPE')), layers: [...first.layers, { name: 'EXTRA', entityCounts: { LINE: 1 }, textSamples: [], role: null }] };
  const posted = await intercept(page, (n) => (n < 2 ? first : second));
  await page.goto('/#layers?p=pr-1');
  await closeGuide(page);
  const mode = page.locator('label', { hasText: '공사 방식' }).locator('select');
  await expect(mode).toHaveValue('REUSE_PIPE');
  await mode.selectOption('REPLACE_AFTER_DEMO');
  // 화면이 다시 보일 때 받아 오는 동작을 일으킨다(받은 지 2초가 지나야 해서 요청이 갈 때까지 되풀이)
  await expect.poll(async () => {
    await page.evaluate(() => window.dispatchEvent(new Event('visibilitychange')));
    return posted.hits.a04;
  }).toBeGreaterThanOrEqual(2);
  await expect(page.locator('b.num', { hasText: 'EXTRA' }).first()).toBeAttached();
  await expect(mode).toHaveValue('REPLACE_AFTER_DEMO');
});

test('제안이 없으면 제안 문구 없이 신규 경로로 시작한다', async ({ page }) => {
  await intercept(page, analysis({ pipingMode: 'NEW_ROUTE' }, null));
  await page.goto('/#layers?p=pr-1');
  await closeGuide(page);
  await expect(page.locator('label', { hasText: '공사 방식' }).locator('select')).toHaveValue('NEW_ROUTE');
  await expect(page.getByText('찾은 공사 방식')).toHaveCount(0);
});
