import { expect, test } from '@playwright/test';

test.skip(!!process.env.PLAYWRIGHT_BASE_URL, 'MSW 목 계정 시험');

const shots = process.env.AUTH_SHOTS_DIR;

test('내 계정 123 / 123456으로 바로 로그인한다', async ({ page }, info) => {
  if (info.project.name === 'phone') {
    // HTTP Android WebViews can provide getRandomValues without randomUUID.
    await page.addInitScript(() => Reflect.deleteProperty(Crypto.prototype, 'randomUUID'));
  }
  await page.goto('/#login');
  await expect(page.getByRole('heading', { name: '로그인' })).toBeVisible();
  if (shots) await page.screenshot({ path: `${shots}/login-${info.project.name}.png` });
  await page.getByLabel('아이디').fill('123');
  await page.getByLabel('비밀번호').fill('123456');
  await page.getByRole('button', { name: '로그인하기' }).click();
  await expect(page.getByRole('button', { name: '로그아웃' })).toBeVisible();
  await expect(page).toHaveURL(/#top$/);
});

test('로그인하지 않아도 랜딩이 보이고 작업 화면만 로그인으로 보낸다', async ({ page }) => {
  await page.goto('/');
  const nav = page.locator('#nav');
  await expect(nav.getByRole('link', { name: '로그인', exact: true })).toBeVisible();
  await expect(nav.getByRole('link', { name: '회원가입', exact: true })).toBeVisible();
  await expect(page.getByRole('heading', { name: '로그인' })).toHaveCount(0);

  await nav.getByRole('link', { name: '회원가입', exact: true }).click();
  await expect(page.getByRole('heading', { name: '회원가입' })).toBeVisible();
  await expect(page.getByLabel('가입 코드')).toBeVisible();

  await page.goto('/#projects');
  await expect(page).toHaveURL(/#login$/);
  await expect(page.getByRole('heading', { name: '로그인' })).toBeVisible();
  await page.getByLabel('아이디').fill('123');
  await page.getByLabel('비밀번호').fill('123456');
  await page.getByRole('button', { name: '로그인하기' }).click();
  await expect(page).toHaveURL(/#top$/);
  await expect(page.locator('#nav').getByRole('button', { name: '로그아웃' })).toBeVisible();
});

test('아이디 찾기와 비밀번호 재설정은 보이지 않는다', async ({ page }) => {
  await page.goto('/#login');
  await expect(page.getByRole('heading', { name: '로그인' })).toBeVisible();
  await expect(page.getByText('아이디 찾기')).toHaveCount(0);
  await expect(page.getByText('비밀번호 재설정')).toHaveCount(0);
  await page.getByLabel('아이디').fill('123');
  await page.getByLabel('비밀번호').fill('123456');
  await page.getByRole('button', { name: '로그인하기' }).click();
  await expect(page.getByRole('button', { name: '로그아웃' })).toBeVisible();
  await page.goto('/#account');
  await expect(page.getByText('비밀번호를 바꾸려면 운영자에게 문의하세요.')).toBeVisible();
  await expect(page.getByText('비밀번호 재설정')).toHaveCount(0);
});

test('로그인은 새 탭에서도 유지되고, 로그아웃하면 화면 그대로 로그인 전 상태가 된다', async ({ page, context }) => {
  await page.goto('/#login');
  await page.getByLabel('아이디').fill('123');
  await page.getByLabel('비밀번호').fill('123456');
  await page.getByRole('button', { name: '로그인하기' }).click();
  const nav = page.locator('#nav');
  await expect(nav.getByRole('button', { name: '로그아웃' })).toBeVisible();

  const other = await context.newPage();
  await other.goto('/#overview');
  await expect(other.locator('#nav').getByRole('button', { name: '로그아웃' })).toBeVisible();
  await other.close();

  await page.goto('/#overview');
  await nav.getByRole('button', { name: '로그아웃' }).click();
  await expect(nav.getByRole('link', { name: '로그인', exact: true })).toBeVisible();
  await expect(page).toHaveURL(/#overview$/);
  await expect(page.getByRole('heading', { name: '로그인' })).toHaveCount(0);
});

test("로그인 화면의 LET'S LATS 로고를 누르면 처음 화면으로 간다", async ({ page }) => {
  await page.goto('/#login');
  await expect(page.getByRole('heading', { name: '로그인' })).toBeVisible();
  await page.getByRole('link', { name: "LET'S LATS" }).filter({ visible: true }).click();
  await expect(page).toHaveURL(/#top$/);
  await expect(page.locator('#nav').getByRole('link', { name: '로그인', exact: true })).toBeVisible();
});
