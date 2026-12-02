import { expect, test } from '@playwright/test';
import { randomUUID } from 'node:crypto';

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

test('아이디 찾기와 비밀번호 재설정', async ({ page }, info) => {
  const loginId = 'u' + randomUUID().replace(/-/g, '').slice(0, 10);
  const displayName = '복구 시험 ' + loginId.slice(-4);
  await page.goto('/#login');
  await page.getByRole('button', { name: '회원가입', exact: true }).click();
  await page.getByLabel('이름').fill(displayName);
  await page.getByLabel('아이디').fill(loginId);
  await page.getByLabel('비밀번호').fill('first1');
  await page.getByRole('button', { name: '회원가입하기' }).click();
  await expect(page.getByText('회원가입을 마쳤습니다')).toBeVisible();

  await page.getByRole('button', { name: '아이디 찾기' }).click();
  await expect(page.getByRole('heading', { name: '아이디 찾기' })).toBeVisible();
  await page.getByLabel('이름').fill(displayName);
  await page.getByRole('button', { name: '아이디 찾기' }).click();
  await expect(page.getByText(loginId.slice(0, 6) + '*****')).toBeVisible();
  if (shots) await page.screenshot({ path: `${shots}/find-id-${info.project.name}.png` });

  await page.getByRole('button', { name: '비밀번호도 잊으셨나요?' }).click();
  await page.getByLabel('아이디').fill(loginId);
  await page.getByLabel('이름').fill('다른 이름');
  await page.getByLabel('새 비밀번호', { exact: true }).fill('second2');
  await page.getByLabel('새 비밀번호 확인').fill('second2');
  await page.getByRole('button', { name: '비밀번호 바꾸기' }).click();
  await expect(page.getByRole('alert')).toContainText('일치하는 계정이 없습니다');
  await page.getByLabel('이름').fill(displayName);
  if (shots) await page.screenshot({ path: `${shots}/reset-${info.project.name}.png` });
  await page.getByRole('button', { name: '비밀번호 바꾸기' }).click();
  await expect(page.getByText('비밀번호를 바꿨습니다')).toBeVisible();

  await page.getByLabel('아이디').fill(loginId);
  await page.getByLabel('비밀번호').fill('first1');
  await page.getByRole('button', { name: '로그인하기' }).click();
  await expect(page.getByRole('alert')).toContainText('아이디 또는 비밀번호');
  await page.getByLabel('비밀번호').fill('second2');
  await page.getByRole('button', { name: '로그인하기' }).click();
  await expect(page.getByRole('button', { name: '로그아웃' })).toBeVisible();
});
