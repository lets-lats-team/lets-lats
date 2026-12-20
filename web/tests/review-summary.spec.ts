import { expect, test, type Page } from '@playwright/test';

test.skip(!!process.env.PLAYWRIGHT_BASE_URL, 'MSW 목 계정 시험');

async function login(page: Page) {
  await page.goto('/#projects');
  await page.getByLabel('아이디').fill('123');
  await page.getByLabel('비밀번호').fill('123456');
  await page.getByRole('button', { name: '로그인하기' }).click();
  await expect(page).toHaveURL(/#top$/);
}

const tile = (page: Page, name: string) => page.locator('.tile', { hasText: name }).locator('b');

test('73구간 작업: 위험한 것부터 확인하고 정상 후보는 샘플만 보고 한 번에 확정한다', async ({ page }) => {
  await login(page);
  await page.goto('/#projects');

  // 카드에 남은 확인 개수가 보이고, 누르면 원래 계통 · 도면 화면으로 간다
  const card = page.locator('.work-card', { hasText: 'A동 냉매배관 평면도' });
  await expect(card).toContainText('확인할 곳 10 (필수 3)');
  await card.click();
  await expect(page).toHaveURL(/#review\?p=p_a$/);
  await expect(page.getByText('분석 ID an_p_a', { exact: true })).toBeVisible();

  // 도면의 배관 흐름 표시는 버튼으로 끄고, 끈 상태를 기억한다
  const flowBtn = page.getByRole('button', { name: '배관 흐름 표시 끄기' });
  await expect(page.locator('#cad polyline.flow').first()).toBeAttached();
  await flowBtn.click();
  await expect(page.locator('#cad polyline.flow')).toHaveCount(0);
  await expect(page.getByRole('button', { name: '배관 흐름 표시 켜기' })).toBeVisible();

  // 해 · 달 버튼은 도면만 라이트 ↔ 다크로 바꾸고, 고른 값을 기억한다
  const viewer = page.locator('.viewer').first();
  await expect(viewer).toHaveClass(/cad-light/);
  await page.getByRole('button', { name: '도면 다크 모드로' }).click();
  await expect(viewer).toHaveClass(/cad-dark/);
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  if (process.env.AUTH_SHOTS_DIR) await page.screenshot({ path: `${process.env.AUTH_SHOTS_DIR}/cad-dark.png` });
  await page.reload();
  await expect(page.locator('.viewer').first()).toHaveClass(/cad-dark/);
  await page.getByRole('button', { name: '도면 라이트 모드로' }).click();
  await expect(page.locator('.viewer').first()).toHaveClass(/cad-light/);

  // 오류 · 보류 · 확정은 문서 대조 위 메뉴
  await page.goto('/#summary?p=p_a');
  await expect(page.getByRole('heading', { name: '위험한 것부터 보세요' })).toBeVisible();
  await expect(tile(page, '필수 누락')).toHaveText('3');
  await expect(tile(page, '검토 필요')).toHaveText('7');
  await expect(tile(page, '정상 후보')).toHaveText('58');

  // 하나씩 검토. 입상마다 실제 고저차와 근거를 직접 확인한다.
  await page.getByRole('button', { name: '하나씩 검토 시작' }).click();
  const sheet = page.getByRole('dialog', { name: '하나씩 검토' });
  await expect(sheet).toContainText('필수 누락 1 / 3');
  const confirmHeight = async (height: string) => {
    await expect(sheet.getByLabel('구간 고저차')).toHaveValue('');
    await expect(sheet.getByLabel('사유')).toHaveValue('');
    await expect(sheet.locator('.apply-all')).toHaveCount(0);
    await expect(sheet.getByRole('button', { name: '층별 층고 입력하러 가기' })).toBeVisible();
    const confirm = sheet.getByRole('button', { name: /^확정하고 다음/ });
    await expect(confirm).toBeDisabled();
    await sheet.getByLabel('구간 고저차').fill(height);
    await expect(confirm).toBeDisabled();
    await sheet.getByLabel('사유').fill('입상도에서 확인한 고저차');
    await confirm.click();
  };
  await confirmHeight('3.5');

  // 첫 입상과 다음 입상 사이에 관경 확인 항목이 있다.
  await expect(sheet.locator('.focus-title')).toContainText('BR-207 → IDU-214');
  await sheet.getByRole('radio', { name: /^Ø15\.88\/9\.52/ }).click();
  await sheet.getByRole('button', { name: /^확정하고 다음/ }).click();
  await confirmHeight('-4');
  await expect(sheet.locator('.tier-pill')).toContainText('검토 필요');
  await sheet.getByRole('button', { name: '목록으로 돌아가기' }).click();
  await expect(tile(page, '필수 누락')).toHaveText('0');

  // 정상 후보 일괄 확정은 샘플 근거 확인을 체크해야 누를 수 있다
  await page.getByRole('button', { name: '정상 58개 확정' }).click();
  const bulk = page.getByRole('dialog', { name: '정상 후보 일괄 확정' });
  await expect(bulk.locator('.bulk-rows li')).toHaveCount(5);
  await bulk.locator('.bulk-rows button').first().click();
  await expect(bulk.locator('.bulk-peek svg#cad')).toBeVisible();
  const go = bulk.getByRole('button', { name: /58개 확정/ });
  await expect(go).toBeDisabled();
  await bulk.getByLabel('샘플 근거를 확인했습니다').check();
  await go.click();
  await expect(bulk).toBeHidden();
  await expect(tile(page, '정상 후보')).toHaveText('0');
  await expect(page.locator('.sum-prog')).toContainText('확정 66 / 73');
});

test('다크 모드: 기기 설정을 따르고, 버튼으로 바꾼 값을 기억한다', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'dark' });
  await login(page);
  await page.goto('/#projects');
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  const toggle = page.locator('.top .themeb');
  await toggle.click(); // 기기 설정(다크) → 라이트
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  await page.reload();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  await page.locator('.top .themeb').click(); // 라이트 → 다크
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
});

test('랜딩은 다크 모드 없이 언제나 라이트이고 테마 버튼이 없다', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'dark' });
  await login(page);
  await page.goto('/#projects');
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  await page.goto('/#top');
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  await expect(page.locator('#nav .themeb')).toHaveCount(0);
  await page.reload();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  await page.goto('/#projects');
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
});
