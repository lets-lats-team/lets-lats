import { expect, test } from '@playwright/test';
import { MOCK_SIGNUP_CODE, signupAndLogin } from './account';

test.skip(!!process.env.PLAYWRIGHT_BASE_URL, 'MSW 세션 및 오류 응답 시험');

test('세션 복원, 만료 후 다시 로그인하면 처음 화면, 로그아웃하면 화면 그대로', async ({ page, context }) => {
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
  await page.getByRole('button', { name: '작업 만들기' }).click();
  await expect(page.getByRole('heading', { name: '로그인' })).toBeVisible();
  await page.getByLabel('아이디').fill(loginId);
  await page.getByLabel('비밀번호').fill(password);
  await page.getByRole('button', { name: '로그인하기' }).click();
  await expect(page).toHaveURL(/#top$/);
  // 로그아웃하면 화면(랜딩) 그대로 로그인 전 상태가 된다
  await page.getByRole('button', { name: '로그아웃' }).click();
  await expect(page.locator('#nav').getByRole('link', { name: '로그인', exact: true })).toBeVisible();
  await page.reload();
  await expect(page.locator('#nav').getByRole('link', { name: '로그인', exact: true })).toBeVisible();
  await page.goto('/#projects');
  await expect(page.getByRole('heading', { name: '로그인' })).toBeVisible();
});

test('입력 검사, 가입 코드, 중복 아이디, 로그인 오류', async ({ page }) => {
  await page.goto('/#login');
  await page.getByRole('button', { name: '회원가입', exact: true }).click();
  await expect(page.getByText('회원가입하고 작업을 저장해 효율적으로 관리해 보세요.')).toBeVisible();
  await expect(page.getByText('영문 소문자, 숫자, . _ - 4~32자')).toBeVisible();
  await expect(page.getByText('10자 이상 · UTF-8 기준 최대 72바이트')).toBeVisible();
  const submit = page.getByRole('button', { name: '회원가입하기' });
  const code = page.getByLabel('가입 코드');
  await code.fill(MOCK_SIGNUP_CODE);
  await page.getByLabel('이름').fill('테스터');
  await page.getByLabel('아이디').fill('beta.user');
  // 9자 비밀번호와 72바이트 초과는 화면에서 막는다
  await page.getByLabel('비밀번호').fill('123456789');
  await submit.click();
  await expect(page.getByRole('alert')).toContainText('10자 이상');
  await code.fill(MOCK_SIGNUP_CODE);
  await page.getByLabel('비밀번호').fill('한'.repeat(25));
  await submit.click();
  await expect(page.getByRole('alert')).toContainText('72바이트');
  // 틀린 가입 코드는 403 안내가 가입 코드 칸 아래에 보이고 입력값은 지운다
  await code.fill('wrong-code');
  await page.getByLabel('비밀번호').fill('mock-password-123');
  await submit.click();
  await expect(page.getByRole('alert')).toHaveText('가입 코드가 맞지 않거나 지금은 가입을 받지 않습니다.');
  await expect(code).toHaveValue('');
  await code.fill(MOCK_SIGNUP_CODE);
  await submit.click();
  await expect(page.getByRole('heading', { name: '로그인' })).toBeVisible();
  await page.getByLabel('비밀번호').fill('wrong-password-123');
  await page.getByRole('button', { name: '로그인하기' }).click();
  await expect(page.getByRole('alert')).toContainText('아이디 또는 비밀번호');
  await page.getByRole('button', { name: '회원가입', exact: true }).click();
  await code.fill(MOCK_SIGNUP_CODE);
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
