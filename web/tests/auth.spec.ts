import { expect, test } from '@playwright/test';
import { signupAndLogin } from './account';

test.skip(!!process.env.PLAYWRIGHT_BASE_URL, 'MSW 세션 및 오류 응답 시험');

test('세션 복원, 만료 후 다시 로그인하면 처음 화면, 로그아웃', async ({ page, context }) => {
  await page.goto('/#register');
  const { loginId, password } = await signupAndLogin(page);
  await page.goto('/#register');
  await expect(page.getByText('도면 담당자', { exact: true })).toBeVisible();
  await context.clearCookies({ name: 'XSRF-TOKEN' });
  await page.reload();
  await expect(page.getByRole('heading', { name: '도면 등록' })).toBeVisible();
  expect((await context.cookies()).some((cookie) => cookie.name === 'XSRF-TOKEN')).toBeTruthy();
  // 다음 실제 화면 요청이 401이면 로그인 화면으로 가고, 로그인 뒤에는 처음 화면으로 간다.
  await context.clearCookies({ name: 'LATS_MOCK_SESSION' });
  await page.getByLabel('작업명', { exact: true }).fill('세션 만료');
  await page.getByLabel('설비 도면').setInputFiles({ name: 'test.dxf', mimeType: 'application/octet-stream', buffer: Buffer.from('DXF') });
  await page.getByRole('button', { name: '판독 시작' }).click();
  await expect(page.getByRole('heading', { name: '로그인' })).toBeVisible();
  await page.getByLabel('아이디').fill(loginId);
  await page.getByLabel('비밀번호').fill(password);
  await page.getByRole('button', { name: '로그인하기' }).click();
  await expect(page).toHaveURL(/#top$/);
  await page.getByRole('button', { name: '로그아웃' }).click();
  await expect(page.getByRole('heading', { name: '로그인' })).toBeVisible();
  await page.reload();
  await expect(page.getByRole('heading', { name: '로그인' })).toBeVisible();
});

test('입력 검사, 중복 아이디, 로그인 오류', async ({ page }) => {
  await page.goto('/#login');
  await page.getByRole('button', { name: '회원가입', exact: true }).click();
  await expect(page.getByText('회원가입하고 작업을 저장해 효율적으로 관리해 보세요.')).toBeVisible();
  await page.getByLabel('이름').fill('테스터');
  await page.getByLabel('아이디').fill('betauser');
  await page.getByLabel('비밀번호').fill('한'.repeat(25));
  const submit = page.getByRole('button', { name: '회원가입하기' });
  await submit.click();
  await expect(page.getByRole('alert')).toContainText('72바이트');
  await page.getByLabel('비밀번호').fill('mock-password-123');
  await submit.click();
  await expect(page.getByRole('heading', { name: '로그인' })).toBeVisible();
  await page.getByLabel('비밀번호').fill('wrong-password-123');
  await page.getByRole('button', { name: '로그인하기' }).click();
  await expect(page.getByRole('alert')).toContainText('아이디 또는 비밀번호');
  await page.getByRole('button', { name: '회원가입', exact: true }).click();
  await page.getByLabel('이름').fill('테스터');
  await page.getByLabel('비밀번호').fill('mock-password-123');
  await submit.click();
  await expect(page.getByRole('alert')).toContainText('이미 사용 중');
});

test('요청 제한의 일반 텍스트 응답도 한국어로 안내한다', async ({ page }) => {
  await page.goto('/#login');
  await expect(page.getByRole('heading', { name: '로그인' })).toBeVisible();
  await page.evaluate(async () => {
    for (let count = 0; count < 10; count++) await fetch('/api/auth/me');
  });
  await page.getByLabel('아이디').fill('testuser');
  await page.getByLabel('비밀번호').fill('test-password-123');
  await page.getByRole('button', { name: '로그인하기' }).click();
  await expect(page.getByRole('alert')).toContainText('잠시 뒤 다시 시도');
});
