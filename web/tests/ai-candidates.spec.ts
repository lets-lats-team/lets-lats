import { expect, test, type Page } from '@playwright/test';
import { signupAndLogin } from './account';

test.skip(!!process.env.PLAYWRIGHT_BASE_URL, 'MSW 목 계정 시험');

const dxf = ['0', 'SECTION', '2', 'ENTITIES', '0', 'LINE', '8', 'REFRIGERANT', '10', '0', '20', '0', '11', '1', '21', '1', '0', 'ENDSEC', '0', 'EOF', ''].join('\n');

test('도면 등록: AI 동의를 켜면 A01 aiEnabled로 보내고, 작업이 생긴 뒤에는 잠긴다', async ({ page }) => {
  const created: { name: string; aiEnabled?: boolean }[] = [];
  page.on('request', (r) => {
    if (r.method() === 'POST' && /\/api\/projects$/.test(r.url())) created.push(r.postDataJSON());
  });
  await page.goto('/#projects');
  await signupAndLogin(page);
  await page.goto('/#register');
  const consent = page.getByRole('switch', { name: 'AI 외부 전송 동의' });
  await expect(consent).toHaveAttribute('aria-checked', 'false');
  await consent.click();
  await expect(consent).toHaveAttribute('aria-checked', 'true');
  await page.getByLabel('작업명', { exact: true }).fill('AI 후보 시험');
  await page.getByLabel('설비 도면').setInputFiles({ name: '배관.dxf', mimeType: 'application/octet-stream', buffer: Buffer.from(dxf) });
  await page.getByRole('button', { name: '작업 만들기' }).click();
  await expect(page.getByRole('button', { name: '판독 시작' })).toBeEnabled();
  expect(created).toEqual([{ name: 'AI 후보 시험', aiEnabled: true }]);
  await expect(consent).toBeDisabled();
  await expect(consent).toHaveAttribute('aria-checked', 'true');

  await page.getByRole('button', { name: '판독 시작' }).click();
  await expect(page.getByRole('listitem').filter({ hasText: 'REFRIGERANT' })).toContainText('AI 후보: 냉매 배관');
});

test('도면 등록: AI 동의를 켜지 않으면 aiEnabled false로 보내고 후보가 없다', async ({ page }) => {
  const created: { aiEnabled?: boolean }[] = [];
  page.on('request', (r) => {
    if (r.method() === 'POST' && /\/api\/projects$/.test(r.url())) created.push(r.postDataJSON());
  });
  await page.goto('/#projects');
  await signupAndLogin(page);
  await page.goto('/#register');
  await page.getByLabel('작업명', { exact: true }).fill('AI 끔 시험');
  await page.getByLabel('설비 도면').setInputFiles({ name: '배관.dxf', mimeType: 'application/octet-stream', buffer: Buffer.from(dxf) });
  await page.getByRole('button', { name: '작업 만들기' }).click();
  await page.getByRole('button', { name: '판독 시작' }).click();
  await expect(page.getByRole('listitem').filter({ hasText: 'REFRIGERANT' })).toBeVisible();
  await expect(page.getByText('AI 후보:')).toHaveCount(0);
  expect(created[0].aiEnabled).toBe(false);
});

/** [상세 등록 체험]에서 AI를 켜고 판독한 뒤 레이어 역할 화면으로 간다 */
async function openAiLayers(page: Page) {
  await page.goto('/#projects');
  await signupAndLogin(page);
  await page.goto('/#projects');
  await page.getByRole('button', { name: '상세 등록 체험' }).click();
  await expect(page.getByRole('heading', { name: '작업 등록' })).toBeVisible();
  await page.getByRole('switch', { name: 'AI 외부 전송 동의' }).click();
  await page.getByLabel('설비 도면 파일').setInputFiles({ name: 'sample.dxf', mimeType: 'application/octet-stream', buffer: Buffer.from(dxf) });
  await page.getByRole('button', { name: '판독 시작' }).click();
  await page.getByRole('button', { name: '레이어 역할 지정으로 →' }).click();
  await expect(page.getByRole('heading', { name: '레이어 역할 지정' })).toBeVisible();
}

test('레이어 역할: 해당 없음 후보까지 모두 채우고, 계통에 쓰는 레이어만 위에 모은다', async ({ page, isMobile }) => {
  test.skip(isMobile, '[상세 등록 체험]은 좁은 화면에서 숨는다');
  await openAiLayers(page);

  // Mock 레이어 11개 중 개체가 있는 10개 모두 후보(해당 없음 포함). 개체 없는 DEFPOINTS는 후보 없음
  await expect(page.getByText('AI가 10개를 모두 채웠습니다.')).toBeVisible();
  await expect(page.getByText('계통에 쓰는 3개와 확인 필요 1개만 확인하세요.')).toBeVisible();
  await expect(page.getByText('미지정')).toHaveCount(0);

  const top = page.locator('.lr-group').first();
  await expect(top.locator('tbody tr')).toHaveCount(4);
  const pipe = top.locator('tr', { hasText: 'M-REF-PIPE' });
  await expect(pipe.getByLabel('M-REF-PIPE 역할')).toHaveValue('REFRIGERANT_PIPE');
  await expect(pipe.getByText('AI 후보: 냉매 배관')).toBeVisible();
  // 검사에 걸린 후보는 역할을 채우지 않고 확인 필요로 위에 둔다
  const held = top.locator('tr', { hasText: 'M-PIPE-TXT' });
  await expect(held.getByLabel('M-PIPE-TXT 역할')).toHaveValue('UNKNOWN');
  await expect(held).toContainText('AI 후보 보류 · 근거 글자가 글자 예시에 없음');
  await expect(held).toContainText('글자 예시에 없음');

  // 판단 재료가 없던 레이어는 따로 묶고 펼쳐 둔다
  const unsure = page.locator('details.lr-group', { hasText: 'AI가 판단할 재료가 없던 레이어 1개' });
  await expect(unsure.locator('tr', { hasText: '0' }).getByText('AI 판단 재료 없음')).toBeVisible();

  // 나머지는 접어 두고, 펼쳐서 바꿀 수 있다
  const rest = page.locator('details.lr-group', { hasText: '계통에 쓰지 않는 레이어 6개' });
  await expect(rest.locator('table').getByLabel('X-OLD-REF 역할')).toBeHidden();
  await rest.locator(':scope > summary').click();
  await expect(rest.locator('tr', { hasText: 'X-OLD-REF' }).getByText('해당 없음 · AI 후보')).toBeVisible();
  await expect(rest.locator('tr', { hasText: 'DEFPOINTS' }).getByText('개체 없음')).toBeVisible();
  await expect(rest.locator('table').getByLabel('DEFPOINTS 역할')).toHaveValue('UNKNOWN');

  // 바꾸면 후보 표시를 지우고, 줄은 원래 묶음에 남는다
  await pipe.getByLabel('M-REF-PIPE 역할').selectOption('DRAIN_PIPE');
  await expect(pipe.getByText('AI 후보: 냉매 배관')).toHaveCount(0);
  await expect(top.locator('tbody tr')).toHaveCount(4);
});

test('레이어 역할: 층 수를 미리 채우고, 확인 창은 요약만 보인다', async ({ page, isMobile }) => {
  test.skip(isMobile, '[상세 등록 체험]은 좁은 화면에서 숨는다');
  await openAiLayers(page);
  await expect(page.getByLabel('층 수', { exact: true })).toHaveValue('3');
  await expect(page.getByText('도면에서 찾은 층 수입니다. 근거: 1층, 2층, 3층, 지붕층')).toBeVisible();
  await expect(page.getByText('도면에 층고가 없어 직접 입력합니다. 비우면 수직 구간은 보류됩니다.')).toBeVisible();
  await page.getByLabel('층고 (m)').fill('3.6');
  await expect(page.getByText('도면에 층고가 없어 직접 입력합니다.')).toHaveCount(0);

  const rest = page.locator('details.lr-group', { hasText: '계통에 쓰지 않는 레이어' });
  await rest.locator(':scope > summary').click();
  await rest.locator('table').getByLabel('X-OLD-REF 역할').selectOption('DRAIN_PIPE');

  await page.getByRole('button', { name: '역할 확정 · 새 분석 만들기' }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toContainText('AI 후보 그대로 9개, 담당자가 바꾼 1개, 냉매 배관 1개, 드레인 배관 1개, 장비 라벨 1개, 분기 이음 1개, 층 수 3, 층고 3.6 m');
  await expect(dialog).toContainText('해당 없음 3개는 계통 구성에 쓰지 않습니다.');
  await expect(dialog).not.toContainText('판독에서 제외');
  await page.getByRole('button', { name: '새 분석 생성' }).click();
  await expect(page).toHaveURL(/#review/);
  await expect(page.getByLabel('계통 선택')).toBeVisible();
});

test('계통을 하나도 찾지 못하면 검토 화면에서 레이어 역할을 다시 보라고 안내한다', async ({ page, isMobile }) => {
  test.skip(isMobile, '[상세 등록 체험]은 좁은 화면에서 숨는다');
  await openAiLayers(page);
  // 계통이 그려진 레이어 대신 다른 레이어를 냉매 배관으로 고른다
  await page.locator('table').getByLabel('M-REF-PIPE 역할').selectOption('DRAIN_PIPE');
  await page.locator('table').getByLabel('0 역할').selectOption('REFRIGERANT_PIPE');
  await page.getByRole('button', { name: '역할 확정 · 새 분석 만들기' }).click();
  await page.getByRole('button', { name: '새 분석 생성' }).click();

  const guide = page.getByText('이 도면에서는 계통을 자동으로 찾지 못했습니다. 냉매 배관과 장비 레이어의 역할을 다시 확인해 주세요.');
  await expect(guide).toBeVisible();
  const url = new URL(page.url());
  for (const v of ['table', 'exports']) {
    await page.goto('/' + url.hash.replace('review', v));
    await expect(guide).toBeVisible();
  }
  await page.getByRole('button', { name: '레이어 역할 다시 보기' }).click();
  await expect(page.getByRole('heading', { name: '레이어 역할 지정' })).toBeVisible();
  await expect(page.locator('table').getByLabel('0 역할')).toHaveValue('REFRIGERANT_PIPE');
});
