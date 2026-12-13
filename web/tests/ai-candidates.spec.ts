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

  // Mock 레이어 14개 중 개체가 있는 13개 모두 후보(해당 없음 · 보류 포함). 개체 없는 DEFPOINTS는 후보 없음
  await expect(page.getByText('AI가 13개를 모두 채웠습니다.')).toBeVisible();
  await expect(page.getByText('계통에 쓰는 3개와 확인 필요 4개만 확인하세요.')).toBeVisible();
  await expect(page.getByText('미지정')).toHaveCount(0);

  const top = page.locator('.lr-group').first();
  await expect(top.locator('tbody tr')).toHaveCount(7);
  const pipe = top.locator('tr', { hasText: 'M-REF-PIPE' });
  await expect(pipe.getByLabel('M-REF-PIPE 역할')).toHaveValue('REFRIGERANT_PIPE');
  await expect(pipe.getByText('AI 후보: 냉매 배관')).toBeVisible();
  // 검사에 걸린 후보는 역할을 채우지 않고 확인 필요로 위에 둔다
  const held = top.locator('tr', { hasText: 'M-PIPE-TXT' });
  await expect(held.getByLabel('M-PIPE-TXT 역할')).toHaveValue('UNKNOWN');
  await expect(held).toContainText('확인 필요 · 두 AI의 답이 다름');
  // 확인 필요는 맨 위
  await expect(top.locator('tbody tr').first()).toContainText('M-PIPE-TXT');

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
  await expect(top.locator('tbody tr')).toHaveCount(7);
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
  await expect(dialog).toContainText('AI 후보 그대로 12개, 담당자가 바꾼 1개, 냉매 배관 1개, 드레인 배관 1개, 장비 라벨 1개, 분기 이음 1개, 층 수 3, 층고 3.6 m');
  await expect(dialog).toContainText('해당 없음 6개는 계통 구성에 쓰지 않습니다.');
  await expect(dialog).toContainText('확인하지 않은 레이어가 4개 있습니다. 이대로 확정하면 이 레이어는 계통 구성에 쓰지 않습니다.');
  await expect(dialog).not.toContainText('판독에서 제외');
  await page.getByRole('button', { name: '새 분석 생성' }).click();
  await expect(page).toHaveURL(/#review/);
  await expect(page.getByLabel('계통 선택')).toBeVisible();
});

test('레이어 역할: 냉매 배관 레이어가 없어도 확정 창이 열리고 경고를 보인다', async ({ page, isMobile }) => {
  test.skip(isMobile, '[상세 등록 체험]은 좁은 화면에서 숨는다');
  await openAiLayers(page);
  const warning = '냉매 배관 역할 레이어가 없습니다. 이대로 확정하면 계통은 배관이 연결되지 않은 보류 상태가 되고 SHD 출력은 할 수 없습니다. 장비 수량 대조는 도면에서 모델이나 용량을 읽은 장비만 할 수 있습니다.';
  const dialog = page.getByRole('dialog');
  const confirm = page.getByRole('button', { name: '역할 확정 · 새 분석 만들기' });
  await confirm.click();
  await expect(dialog).toBeVisible();
  await expect(dialog).not.toContainText('냉매 배관 역할 레이어가 없습니다');
  await dialog.getByRole('button', { name: '취소' }).click();

  await page.locator('table').getByLabel('M-REF-PIPE 역할').selectOption('UNKNOWN');
  await confirm.click();
  await expect(dialog).toContainText(warning);
  await dialog.getByRole('button', { name: '새 분석 생성' }).click();
  await expect(page).toHaveURL(/#review/);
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

test('레이어 역할: 두 AI의 답이 다르면 두 답을 단추로 보이고, 누르면 그 역할로 확정된다', async ({ page, isMobile }) => {
  test.skip(isMobile, '[상세 등록 체험]은 좁은 화면에서 숨는다');
  await openAiLayers(page);
  const row = (name: string) => page.locator('table').locator('tr', { has: page.locator('b.num', { hasText: new RegExp(`^${name}$`) }) });

  // 답이 둘: 주 AI의 답이 앞. 미리 채우지 않는다
  const two = row('M-PIPE-TXT');
  await expect(two.getByLabel('M-PIPE-TXT 역할')).toHaveValue('UNKNOWN');
  const picks = two.getByRole('group', { name: 'M-PIPE-TXT 두 AI의 답' });
  await expect(picks).toContainText('두 AI의 답이 다릅니다');
  await expect(picks.getByRole('button')).toHaveText(['배관 태그', '주석']);
  // 답이 하나, 한 AI만 답함, 모르는 보류 코드
  await expect(row('E-TAG2').getByRole('group', { name: 'E-TAG2 두 AI의 답' }).getByRole('button')).toHaveText(['장비 라벨']);
  await expect(row('C-NOTE')).toContainText('AI 하나가 답하지 못했습니다. 직접 골라 주세요.');
  await expect(row('C-NOTE').getByRole('button')).toHaveCount(0);
  await expect(row('Q-NEW')).toContainText('확인 필요');
  await expect(row('Q-NEW')).not.toContainText('AI_SOMETHING_NEW');

  // 누르면 역할 칸이 그 값으로. 기존 선택 칸으로 다른 역할도 고를 수 있다
  await picks.getByRole('button', { name: '배관 태그' }).click();
  await expect(two.getByLabel('M-PIPE-TXT 역할')).toHaveValue('PIPE_TAG');
  await expect(picks.getByRole('button', { name: '배관 태그' })).toHaveAttribute('aria-pressed', 'true');
  await row('C-NOTE').getByLabel('C-NOTE 역할').selectOption('ANNOTATION');

  // 확인하지 않은 레이어 수(E-TAG2, Q-NEW)를 알려 주되 막지 않는다
  await page.getByRole('button', { name: '역할 확정 · 새 분석 만들기' }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toContainText('확인하지 않은 레이어가 2개 있습니다.');
  await dialog.getByRole('button', { name: '새 분석 생성' }).click();
  await expect(page).toHaveURL(/#review/);

  // A03 layerRoles에 고른 역할이 들어가 새 분석의 역할로 돌아온다
  await page.goto(page.url().replace('#review', '#layers'));
  await expect(page.locator('table').getByLabel('M-PIPE-TXT 역할')).toHaveValue('PIPE_TAG');
});
