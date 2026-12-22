import { expect, test, type Page } from '@playwright/test';

test.skip(!!process.env.PLAYWRIGHT_BASE_URL, 'MSW 목 계정 시험');

const DONE = 'C동 3층 냉난방 신설';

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
  await expect.poll(() => page.evaluate(() => JSON.parse(localStorage.getItem('letslats-ui')!).state.currentProjectId)).toBeNull();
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

test('내 작업 카드의 휴지통 버튼은 휴지통으로 옮기고, 휴지통 아이콘을 누르면 보고 되돌릴 수 있다', async ({ page }) => {
  await login(page);
  await page.goto('/#projects');
  await page.getByRole('button', { name: `휴지통으로 옮기기: ${DONE}` }).filter({ visible: true }).click();
  await expect(page).toHaveURL(/#projects$/);
  await expect(page.locator('.work-list').getByText(DONE)).toHaveCount(0);

  // 새로 고쳐도 휴지통에 남는다. 상단 휴지통 아이콘에 개수가 보인다
  await page.reload();
  await page.locator('.top').getByRole('button', { name: '휴지통 열기 · 작업 1개' }).click();
  const bin = page.getByRole('dialog', { name: '휴지통' });
  await expect(bin).toContainText(DONE);
  await bin.getByRole('button', { name: `${DONE} 되돌리기` }).click();
  await expect(bin).toContainText('지운 작업 0개');
  await bin.getByRole('button', { name: '휴지통 닫기' }).click();
  await expect(page.locator('.work-list').getByText(DONE)).toBeVisible();
});

test('작업 화면의 휴지통 아이콘: 이 작업을 휴지통으로 옮기고, [영구 삭제]는 한 번 더 묻고 서버에서 지운다', async ({ page }) => {
  await login(page);
  await page.goto('/#layers?p=p_done');
  await expect(page.locator('.top').getByRole('button', { name: /^휴지통 열기/ })).toBeVisible();
  await page.locator('.top').getByRole('button', { name: /^휴지통 열기/ }).click();
  const bin = page.getByRole('dialog', { name: '휴지통' });
  // 처음 초점은 [닫기]에 둔다(엔터로 실수로 옮기지 않게)
  await expect(bin.getByRole('button', { name: '휴지통 닫기' })).toBeFocused();
  await bin.getByRole('button', { name: '휴지통으로 옮기기' }).click();
  await expect(page).toHaveURL(/#projects$/);
  await expect(page.locator('.work-list').getByText(DONE)).toHaveCount(0);

  await page.locator('.top').getByRole('button', { name: /^휴지통 열기/ }).click();
  await bin.getByRole('button', { name: `${DONE} 영구 삭제` }).click();
  await expect(bin).toContainText('서버에서 지우고 되돌릴 수 없습니다.');
  await bin.getByRole('button', { name: '영구 삭제', exact: true }).click();
  await expect(page.locator('#toast')).toContainText('영구 삭제했습니다');
  await expect(bin).toContainText('지운 작업 0개');
  // Mock: 처음부터 있던 예시 작업은 지웠어도 휴지통에서 다시 만들 수 있다
  await bin.getByRole('button', { name: `${DONE} 예시 작업 되돌리기` }).click();
  await expect(page.locator('#toast')).toContainText('예시 작업 1개를 되돌렸습니다');
  await bin.getByRole('button', { name: '휴지통 닫기' }).click();
  await expect(page.locator('.work-list').getByText(DONE)).toBeVisible();
});

test('레이어 역할: [선택]으로 골라 지우면 목록에서 빠지고 해당 없음으로 보내며, 휴지통에서 되돌린다', async ({ page, isMobile }) => {
  await login(page);
  await page.goto('/#layers?p=p_done');
  const table = (n: string) => page.locator(isMobile ? '.mcards' : 'table').getByLabel(n);
  await expect(table('A-WALL 역할')).toHaveValue('ARCH_BACKGROUND');
  // 건축 배경 · 주석은 [계통에 쓰지 않는 레이어]에 접혀 있다
  await page.locator('details.lr-fold', { hasText: '계통에 쓰지 않는 레이어' }).locator(':scope > summary').click();
  await page.getByRole('button', { name: '선택', exact: true }).click();
  await table('A-WALL 선택').check();
  // 체크 칸이 아니라 줄 어디를 눌러도 고른다
  await page.locator(isMobile ? '.mcard' : 'tr', { hasText: 'A-DIM' }).getByText('A-DIM', { exact: true }).click();
  await expect(table('A-DIM 선택')).toBeChecked();
  await expect(page.getByRole('toolbar', { name: '레이어 선택' })).toContainText('2개 선택됨');
  await page.getByRole('button', { name: '선택한 레이어 삭제' }).click();
  await expect(table('A-WALL 역할')).toHaveCount(0);
  await page.getByRole('button', { name: /지운 레이어 2개 보기/ }).click();
  await expect(page.locator('.lr-hidden')).toContainText('A-WALL');

  await page.getByRole('button', { name: '역할 확정 · 새 분석 만들기' }).click();
  await expect(page.getByRole('dialog')).toContainText('목록에서 지운 2개');
  await page.getByRole('button', { name: '취소' }).click();

  await page.locator('.top').getByRole('button', { name: /^휴지통 열기/ }).click();
  const bin = page.getByRole('dialog', { name: '휴지통' });
  await expect(bin).toContainText('이 작업에서 지운 레이어 2개');
  await bin.getByRole('button', { name: 'A-WALL 레이어 되돌리기' }).click();
  await bin.getByRole('button', { name: '휴지통 닫기' }).click();
  await expect(table('A-WALL 역할')).toHaveValue('ARCH_BACKGROUND');
  await expect(table('A-DIM 역할')).toHaveCount(0);
});
