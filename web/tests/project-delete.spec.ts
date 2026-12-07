import { expect, test, type Page } from '@playwright/test';

test.skip(!!process.env.PLAYWRIGHT_BASE_URL, 'MSW 목 계정 시험');

const DONE = '산학협력관 3F 냉난방 신설';

async function login(page: Page) {
  await page.goto('/#projects');
  await page.getByLabel('아이디').fill('123');
  await page.getByLabel('비밀번호').fill('123456');
  await page.getByRole('button', { name: '로그인하기' }).click();
  await expect(page).toHaveURL(/#top$/);
}

test('산출물 화면에서 도면 관련 데이터를 지운다. [취소]는 아무것도 지우지 않는다', async ({ page }) => {
  await login(page);
  await page.goto('/#projects');
  await expect(page.getByText(DONE).filter({ visible: true }).first()).toBeVisible();

  await page.goto('/#exports?p=p_done');
  const open = page.getByRole('button', { name: '도면 관련 데이터 삭제' });
  await open.click();
  const dialog = page.getByRole('dialog', { name: '도면 관련 데이터 삭제' });
  await expect(dialog).toContainText(DONE);
  await expect(dialog).toContainText('되돌릴 수 없습니다');
  await dialog.getByRole('button', { name: '취소' }).click();
  await expect(dialog).toHaveCount(0);
  await page.goto('/#projects');
  await expect(page.getByText(DONE).filter({ visible: true }).first()).toBeVisible();

  await page.goto('/#exports?p=p_done');
  await open.click();
  await dialog.getByRole('button', { name: '삭제', exact: true }).click();
  await expect(page).toHaveURL(/#projects$/);
  await expect(page.locator('#toast')).toContainText('삭제했습니다');
  await expect(page.getByText(DONE)).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole('heading', { name: '내 작업' }).first()).toBeVisible();
  await expect(page.getByText(DONE)).toHaveCount(0);
});

test('분석이 진행 중인 작업은 409 안내가 보이고 지워지지 않는다', async ({ page }) => {
  await login(page);
  await page.goto('/#projects');
  await expect(page.getByText(DONE).filter({ visible: true }).first()).toBeVisible();
  // Mock 저장소에서 이 작업의 분석을 1분 동안 대기열 상태로 둔다
  await page.evaluate(() => {
    const key = Object.keys(localStorage).find((k) => k.startsWith('letslats-mock-db-v3:'))!;
    const db = JSON.parse(localStorage.getItem(key)!);
    db.analyses.an_p_done.startedAt = Date.now() + 60_000;
    localStorage.setItem(key, JSON.stringify(db));
  });
  await page.goto('/#exports?p=p_done');
  await page.getByRole('button', { name: '도면 관련 데이터 삭제' }).click();
  const dialog = page.getByRole('dialog', { name: '도면 관련 데이터 삭제' });
  await dialog.getByRole('button', { name: '삭제', exact: true }).click();
  await expect(dialog.getByRole('alert')).toHaveText('분석이나 출력이 진행 중입니다. 끝난 뒤 다시 지우세요.');
  await dialog.getByRole('button', { name: '취소' }).click();
  await page.goto('/#projects');
  await expect(page.getByText(DONE).filter({ visible: true }).first()).toBeVisible();
});

test('내 작업 카드의 휴지통 버튼으로 지운다. 버튼을 눌러도 작업이 열리지 않고, [취소]는 아무것도 지우지 않는다', async ({ page }) => {
  await login(page);
  await page.goto('/#projects');
  const trash = page.getByRole('button', { name: `작업 삭제: ${DONE}` }).filter({ visible: true });
  await trash.click();
  const dialog = page.getByRole('dialog', { name: '도면 관련 데이터 삭제' });
  await expect(dialog).toContainText(DONE);
  await expect(page).toHaveURL(/#projects$/);
  await dialog.getByRole('button', { name: '취소' }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page).toHaveURL(/#projects$/);

  await trash.click();
  await dialog.getByRole('button', { name: '삭제', exact: true }).click();
  await expect(page.locator('#toast')).toContainText('삭제했습니다');
  await expect(page.getByText(DONE)).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole('heading', { name: '내 작업' }).first()).toBeVisible();
  await expect(page.getByText(DONE)).toHaveCount(0);
});

test('작업 화면 상단 바(검토 버전 옆)의 휴지통 버튼으로 지운다', async ({ page }) => {
  await login(page);
  await page.goto('/#layers?p=p_done');
  await expect(page.locator('.top')).toContainText('검토 v');
  await page.locator('.top').getByRole('button', { name: `작업 삭제: ${DONE}` }).click();
  const dialog = page.getByRole('dialog', { name: '도면 관련 데이터 삭제' });
  await expect(dialog).toContainText('되돌릴 수 없습니다');
  await dialog.getByRole('button', { name: '삭제', exact: true }).click();
  await expect(page).toHaveURL(/#projects$/);
  await expect(page.getByText(DONE)).toHaveCount(0);
});
