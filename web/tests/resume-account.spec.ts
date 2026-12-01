import { expect, test } from '@playwright/test';

test.skip(!!process.env.PLAYWRIGHT_BASE_URL, 'MSW 목 계정 시험');

const shots = process.env.AUTH_SHOTS_DIR;

test('랜딩의 [내 작업]으로 마지막 작업 화면에 돌아가고, 내 정보에서 계정을 확인한다', async ({ page }, info) => {
  await page.goto('/#projects');
  await page.getByLabel('아이디').fill('123');
  await page.getByLabel('비밀번호').fill('123456');
  await page.getByRole('button', { name: '로그인하기' }).click();
  await expect(page).toHaveURL(/#top$/);

  // 처음에는 기억한 작업이 없어 [내 작업]이 작업 목록으로 간다
  await page.goto('/#overview');
  const work = page.getByRole('link', { name: /^(내 작업|시작하기)$/ });
  await expect(work.first()).toHaveAttribute('href', '#projects');

  // 목 작업 하나를 열면 그 화면을 기억한다
  await page.goto('/#projects');
  await page.locator(info.project.name === 'phone' ? '.mcard' : 'tbody tr').first().click();
  await expect(page).toHaveURL(/#(register|layers|review)\?p=/);
  // 작업 정보를 불러온 뒤에 기억한다
  await expect(page.locator('.top .job b')).not.toHaveText('작업을 선택하세요');
  await expect.poll(() => page.evaluate(() => localStorage.getItem('letslats-ui') ?? '')).toContain('"lastWork":{"');
  const opened = page.url().split('#')[1];

  await page.goto('/#overview');
  const resume = page.getByRole('link', { name: '내 작업' });
  await expect(resume).toHaveAttribute('href', '#' + opened);
  if (shots) await page.screenshot({ path: `${shots}/landing-nav-${info.project.name}.png` });
  await resume.click();
  await expect(page).toHaveURL(new RegExp('#' + opened.replace('?', '\\?') + '$'));

  // 상단 이름을 누르면 내 정보
  await page.getByRole('link', { name: '내 계정' }).click();
  await expect(page.getByRole('heading', { name: '내 정보' })).toBeVisible();
  await expect(page.getByText('켜짐 · 14일 동안 유지')).toBeVisible();
  await expect(page.locator('.acct-row', { hasText: '아이디' }).first()).toContainText('123');
  await expect(page.locator('.acct-resume')).toHaveAttribute('href', '#' + opened);
  if (shots) await page.screenshot({ path: `${shots}/account-${info.project.name}.png`, fullPage: true });
});
