import { devices, expect, test, type Page } from '@playwright/test';

test.skip(!!process.env.PLAYWRIGHT_BASE_URL, 'Mock 작업 목록과 도면 전환 시험');

async function checkNavigation(page: Page, isMobile: boolean) {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto('/#projects');
  await page.getByLabel('아이디').fill('123');
  await page.getByLabel('비밀번호').fill('123456');
  await page.getByRole('button', { name: '로그인하기' }).click();
  await expect(page).toHaveURL(/#top$/);
  await page.goto('/#review?p=p_a');
  const cad = page.locator('#cad');
  const assertDrawing = async (id: string, title: string) => {
    await expect(page).toHaveURL(new RegExp('#review\\?p=' + id + '$'), { timeout: 5000 });
    await expect(page.locator('.top .job b')).toHaveText(title, { timeout: 5000 });
    await expect(cad).toBeVisible({ timeout: 5000 });
    await expect(cad.locator('polyline').first()).toBeAttached({ timeout: 5000 });
    await expect.poll(() => page.evaluate(() => JSON.parse(localStorage.getItem('letslats-ui')!).state.currentProjectId),
      { timeout: 5000 }).toBe(id);
    expect(errors).toEqual([]);
  };
  const list = isMobile
    ? page.locator('.bnav').getByRole('link', { name: '목록', exact: true })
    : page.locator('.rail').getByRole('link', { name: '내 작업', exact: true });
  const drawing = isMobile
    ? page.locator('.bnav').getByRole('link', { name: '도면', exact: true })
    : page.locator('.rail').getByRole('link', { name: '계통 · 도면', exact: true });
  await assertDrawing('p_a', 'A동 냉매배관 평면도');
  for (const [id, title] of [['p_done', 'C동 3층 냉난방 신설'], ['p_a', 'A동 냉매배관 평면도'], ['p_done', 'C동 3층 냉난방 신설']]) {
    await list.click();
    await page.locator('.work-card').filter({ hasText: title }).click();
    await expect(page).toHaveURL(new RegExp('#(review|exports)\\?p=' + id + '$'));
    if (!page.url().includes('#review?')) {
      await expect(drawing).toHaveAttribute('href', '#review?p=' + id, { timeout: 5000 });
      await drawing.click({ timeout: 5000 });
    }
    await assertDrawing(id, title);
  }
  await page.evaluate(() => { location.hash = 'review?p=p_a'; });
  await assertDrawing('p_a', 'A동 냉매배관 평면도');
  await page.goBack();
  await assertDrawing('p_done', 'C동 3층 냉난방 신설');
  await page.evaluate(() => { location.hash = 'review'; });
  await expect(page).toHaveURL(/#review$/);
  await expect(page.locator('.top .job b')).toHaveText('C동 3층 냉난방 신설');
  await expect(cad).toBeVisible();
  expect(errors).toEqual([]);
}

test('내 작업에서 다른 도면을 여러 번 열고 주소로도 도면을 바꿀 수 있다', async ({ page, isMobile }) => {
  await checkNavigation(page, isMobile);
});

test.describe('Android 앱 사용자 에이전트', () => {
  test.use({ userAgent: devices['Pixel 7'].userAgent + ' LetsLatsApp/1.0' });
  test('앱 환경의 작업 목록에서 도면을 전환할 수 있다', async ({ page, isMobile }) => {
    test.skip(!isMobile, '휴대폰 화면에서 확인');
    await checkNavigation(page, isMobile);
  });
});
