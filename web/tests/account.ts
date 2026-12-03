import { expect, type Page } from '@playwright/test';
import { randomUUID } from 'node:crypto';

/** src/api/mock/authHandlers.ts의 MOCK_SIGNUP_CODE와 같다 */
export const MOCK_SIGNUP_CODE = 'mock-signup-code';

/** 회원가입 후 로그인한다. 로그인을 마치면 처음 화면(#top)으로 간다 */
export async function signupAndLogin(page: Page) {
  const loginId = 'test' + randomUUID().replace(/-/g, '').slice(0, 12);
  const password = randomUUID();
  await page.getByRole('button', { name: '회원가입', exact: true }).click();
  await page.getByLabel('가입 코드').fill(MOCK_SIGNUP_CODE);
  await page.getByLabel('이름').fill('도면 담당자');
  await page.getByLabel('아이디').fill(loginId.toUpperCase());
  await page.getByLabel('비밀번호').fill(password);
  await page.getByRole('button', { name: '회원가입하기' }).click();
  await expect(page.getByRole('heading', { name: '로그인' })).toBeVisible();
  await expect(page.getByLabel('아이디')).toHaveValue(loginId);
  await page.getByLabel('비밀번호').fill(password);
  await page.getByRole('button', { name: '로그인하기' }).click();
  await expect(page.getByRole('button', { name: '로그아웃' })).toBeVisible();
  await expect(page).toHaveURL(/#top$/);
  return { loginId, password };
}
