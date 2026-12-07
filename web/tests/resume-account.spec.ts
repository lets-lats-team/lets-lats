import { expect, test } from '@playwright/test';

test.skip(!!process.env.PLAYWRIGHT_BASE_URL, 'MSW 목 계정 시험');

const shots = process.env.AUTH_SHOTS_DIR;

test('랜딩의 [내 작업]은 작업 목록을 열고, 목록의 [이어서 하기]와 내 정보로 마지막 작업에 돌아간다', async ({ page }, info) => {
  await page.goto('/#projects');
  await page.getByLabel('아이디').fill('123');
  await page.getByLabel('비밀번호').fill('123456');
  await page.getByRole('button', { name: '로그인하기' }).click();
  await expect(page).toHaveURL(/#top$/);

  // [내 작업]은 언제나 작업 목록으로 간다
  await page.goto('/#overview');
  await expect(page.getByRole('link', { name: '내 작업' }).first()).toHaveAttribute('href', '#projects');

  // 목 작업 하나를 열면 그 화면을 기억한다
  await page.goto('/#projects');
  await page.locator('.work-card').first().click();
  await expect(page).toHaveURL(/#(register|layers|review)\?p=/);
  // 작업 정보를 불러온 뒤에 기억한다
  await expect(page.locator('.top .job b')).not.toHaveText('작업을 선택하세요');
  await expect.poll(() => page.evaluate(() => localStorage.getItem('letslats-ui') ?? '')).toContain('"lastWork":{"');
  const opened = page.url().split('#')[1];
  const back = new RegExp(`#${opened.replace('?', '\\?')}$`);

  await page.goto('/#overview');
  if (shots) await page.screenshot({ path: `${shots}/landing-nav-${info.project.name}.png` });

  // 작업 목록 맨 위의 [이어서 하기]가 마지막 화면으로 데려간다
  await page.goto('/#projects');
  const resume = page.locator('.work-resume');
  await expect(resume).toHaveAttribute('href', `#${opened}`);
  await resume.click();
  await expect(page).toHaveURL(back);

  // 상단 이름을 누르면 내 정보
  await page.getByRole('link', { name: '내 계정' }).click();
  await expect(page.getByRole('heading', { name: '내 정보' })).toBeVisible();
  await expect(page.getByText('켜짐 · 14일 동안 유지')).toBeVisible();
  await expect(page.locator('.acct-row', { hasText: '아이디' }).first()).toContainText('123');
  await expect(page.locator('.acct-resume')).toHaveAttribute('href', `#${opened}`);
  if (shots) await page.screenshot({ path: `${shots}/account-${info.project.name}.png`, fullPage: true });
});

test('로그아웃했다가 다시 로그인하면 하던 작업 화면으로 바로 이어서 들어간다', async ({ page }) => {
  const login = async () => {
    await page.getByLabel('아이디').fill('123');
    await page.getByLabel('비밀번호').fill('123456');
    await page.getByRole('button', { name: '로그인하기' }).click();
  };
  await page.goto('/#projects');
  await login();
  await expect(page).toHaveURL(/#top$/);
  await page.goto('/#layers?p=p_done');
  await expect(page.getByRole('heading', { name: '레이어 역할 지정' })).toBeVisible();
  await expect.poll(() => page.evaluate(() => localStorage.getItem('letslats-ui') ?? '')).toContain('"projectId":"p_done"');

  await page.getByRole('button', { name: '로그아웃' }).first().click();
  await expect(page).toHaveURL(/#(top|login)$/);
  await page.goto('/#login');
  await expect(page.getByRole('heading', { name: '로그인' })).toBeVisible();
  await login();
  await expect(page).toHaveURL(/#layers\?p=p_done$/);
  await expect(page.getByRole('heading', { name: '레이어 역할 지정' })).toBeVisible();
});
