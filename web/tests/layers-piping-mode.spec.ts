import { expect, test, type Page } from '@playwright/test';

test.skip(!!process.env.PLAYWRIGHT_BASE_URL, '실제 모드 개발 서버(5175)에서 응답을 가로채는 시험');
test.use({ baseURL: 'http://localhost:5175' });

const EVIDENCE = '기존 배관을 재사용한다';
const project = {
  projectId: 'pr-1', name: '공사 방식 시험', aiEnabled: false, createdAt: '2026-12-14T00:00:00Z',
  documents: [{ documentId: 'dr-1', fileName: 'a.dxf', fileSize: 10, role: 'DRAWING', createdAt: '2026-12-14T00:00:00Z' }],
  analyses: [{ analysisId: 'an-1', createdAt: '2026-12-14T00:00:00Z', drawingId: 'dr-1', exports: [], state: 'REVIEW' }],
};
const analysis = (input: object, suggested: object | null) => ({
  analysisId: 'an-1', projectId: 'pr-1', state: 'REVIEW', stage: 'LAYER_ROLES', attemptNo: 1, maxAttempts: 3, compareVersion: 1, reviewVersion: 1,
  layers: [{ name: 'PIPE', entityCounts: { LINE: 5 }, textSamples: ['PIPE'], role: null }],
  input: { documentIds: [], drawingId: 'dr-1', scope: { building: null, floors: [] }, ...input },
  suggestedInputs: suggested, systems: [], reviewItems: [],
});
const suggest = (value: string) => ({ pipingMode: { value, evidenceText: EVIDENCE, sourceRefId: null } });

test('역할 제안은 편집만 하고 확정 후에 한 레이어만 바꾼다', async ({ page }) => {
  const layerChange = { layer: 'IDU', fromRole: 'UNKNOWN', role: 'UNIT_LABEL', beforeTrees: 0, afterTrees: 2, beforeIndoor: 0, afterIndoor: 23 };
  const layerRoles = { PIPE: 'REFRIGERANT_PIPE', IDU: 'UNKNOWN' };
  const posted = await intercept(page, {
    ...analysis({ pipingMode: 'NEW_ROUTE', layerRoles }, { layerChange, floorCount: { value: 3, evidenceText: '3층' } }), stage: null,
    layers: Object.entries(layerRoles).map(([name, role]) => ({ name, role, entityCounts: { INSERT: 1 }, textSamples: [] })),
  });
  await page.goto('/#review?p=pr-1');
  await page.getByRole('button', { name: '레이어 수정 제안 보기' }).click();
  await expect(page.getByText(/연결 실내기 0대 → 23대/)).toBeVisible();
  await page.getByRole('button', { name: '제안 적용' }).click();
  await expect(page.getByRole('button', { name: '제안 적용' })).toHaveCount(0);
  expect(posted).toHaveLength(0);
  await page.getByRole('button', { name: '역할 확정 · 새 분석 만들기' }).click();
  await page.getByRole('button', { name: '새 분석 생성' }).click();
  await expect.poll(() => posted.length).toBe(1);
  expect(posted[0].layerRoles).toEqual({ ...layerRoles, IDU: 'UNIT_LABEL' });
  expect(posted[0]).not.toHaveProperty('floorCount');
});

/** A11 · A04를 가로채고 A03 본문과 A04 요청 횟수를 모은다. 분석은 n번째 요청(1부터)에 맞는 응답을 돌려줄 수 있다 */
async function intercept(page: Page, a: object | ((n: number) => object)) {
  const posted: Record<string, unknown>[] = [];
  const hits = { a04: 0 };
  await page.route((u) => u.pathname.startsWith('/api/'), (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    if (req.method() === 'POST' && path === '/api/projects/pr-1/analyses') {
      posted.push(req.postDataJSON());
      return route.fulfill({ status: 202, json: { analysisId: 'an-2' } });
    }
    const json = path === '/api/projects/pr-1' ? project : path === '/api/analyses/an-1' ? (typeof a === 'function' ? a(++hits.a04) : (hits.a04++, a)) : null;
    return json ? route.fulfill({ json }) : route.fulfill({ status: 404, json: { status: 404, code: 'NOT_FOUND', title: 'x', detail: 'x', type: 'about:blank' } });
  });
  return Object.assign(posted, { hits });
}
const closeGuide = async (page: Page) => {
  const guide = page.getByRole('button', { name: '사용 가이드 닫기' });
  if (await guide.count()) await guide.click();
};

const roleDialog = async (page: Page) => {
  await page.getByRole('button', { name: /역할 확정/ }).click();
  return page.getByRole('dialog');
};

test('AI 역할 조사는 근거와 보류 이유를 보여 주고 확정하기 전에는 역할을 바꾸지 않는다', async ({ page }, testInfo) => {
  const posted = await intercept(page, analysis({ pipingMode: 'NEW_ROUTE' }, { investigation: {
    kind: 'LAYERS', status: 'STOPPED', targetCount: 2, calls: 4, usd: 0.002, seconds: 12, unvisitedCount: 1,
    steps: [{ tool: 'try_role', fact: '신설 배관을 검산했습니다.', ok: true }],
    stops: [{ target: 'IDU', reason: '도면에서 장비 소속을 확인해 주세요.' }],
    roleProposals: [{ layer: 'PIPE', fromRole: 'UNKNOWN', role: 'REFRIGERANT_PIPE', beforeTrees: 0, afterTrees: 1,
      beforeIndoor: 0, afterIndoor: 2, evidence: ['신설 평면에서 배관을 확인했습니다.'] }],
  } }));
  await page.goto('/#layers?p=pr-1');
  await closeGuide(page);
  await expect(page.getByText('AI가 조사함', { exact: true })).toBeVisible();
  await page.getByText('조사 근거 보기').click();
  await expect(page.getByText('신설 평면에서 배관을 확인했습니다.')).toBeVisible();
  await page.getByText('AI 조사 과정', { exact: true }).click();
  await expect(page.getByText('도면에서 장비 소속을 확인해 주세요.', { exact: false })).toBeVisible();
  await expect(page.getByText('원본 근거를 직접 조회하지 못한 대상이 1곳 남았습니다.')).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath('investigation-layer.png') });
  expect(posted).toHaveLength(0);
  await page.getByRole('button', { name: 'AI 조사 제안 적용' }).click();
  expect(posted).toHaveLength(0);
  await (await roleDialog(page)).getByRole('button', { name: '새 분석 생성' }).click();
  await expect.poll(() => posted.length).toBe(1);
  expect(posted[0]).toMatchObject({ layerRoles: { PIPE: 'REFRIGERANT_PIPE' } });
});

test('숫자와 긴 레이어 이름을 실제 개체로 설명하고 화면 폭 안에서 역할을 확정한다', async ({ page, isMobile }) => {
  const longName = 'A_�깨진이름_' + 'ARCHITECTURE'.repeat(20);
  const candidate = { role: 'ARCH_BACKGROUND', status: 'SURE', reason: '건축 평면의 선과 글자', evidenceSamples: ['4350'] };
  const layers = [
    { name: '4', entityCounts: { LINE: 3581, MTEXT: 8, INSERT: 2 }, textSamples: ['(여)화장실', '4350'], role: null, aiCandidate: candidate },
    { name: '01', entityCounts: { DIMENSION: 124 }, textSamples: [], role: null },
    { name: '1', entityCounts: { CIRCLE: 3 }, textSamples: [], role: null },
    { name: longName, entityCounts: { INSERT: 5, TEXT: 1 }, textSamples: ['�' + '글'.repeat(150)], role: null },
  ];
  const posted = await intercept(page, { ...analysis({ pipingMode: 'NEW_ROUTE' }, null), layers });
  await page.goto('/#layers?p=pr-1');
  await closeGuide(page);
  const notice = page.getByText('0은 CAD 기본 레이어입니다. 다른 숫자는 도면 작성자가 붙인 이름이며 도면마다 의미가 다릅니다.', { exact: true });
  await expect(notice).toHaveCount(1);
  const rest = page.locator('details.lr-fold', { hasText: '계통에 쓰지 않는 레이어' });
  await rest.locator(':scope > summary').click();
  const rowFor = (name: string) => page.locator(isMobile ? '.mcard' : 'tbody tr').filter({ has: page.getByRole('combobox', { name: `${name} 역할`, exact: true }) }).filter({ visible: true });
  const numeric = rowFor('4');
  await expect(numeric).toContainText('선 3,581개, 글자 8개, 블록 삽입 2개');
  await expect(numeric).toContainText('“(여)화장실”, “4350”');
  await expect(numeric.getByText('AI 후보: 건축 배경', { exact: true })).toBeVisible();
  await expect(rowFor('01')).toContainText('치수 124개');
  const long = rowFor(longName);
  await expect(long.getByText(longName, { exact: true })).toBeVisible();
  await expect(long).toContainText('블록 삽입 5개, 글자 1개');
  await expect.poll(() => long.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
  await numeric.getByText('이유', { exact: true }).click();
  await expect(numeric.locator('details.lr-reason[open]')).toContainText('건축 평면의 선과 글자');
  await page.getByRole('button', { name: '선택', exact: true }).click();
  await long.getByRole('checkbox').check();
  await page.getByRole('button', { name: '선택한 레이어 삭제' }).click();
  await page.getByRole('button', { name: /지운 레이어 1개 보기/ }).click();
  const restore = page.getByRole('button', { name: `${longName} 되돌리기`, exact: true });
  await expect(restore).toBeVisible();
  if (isMobile) await expect.poll(() => restore.evaluate(el => el.getBoundingClientRect().right - window.innerWidth)).toBeLessThanOrEqual(1);
  await restore.click();
  await numeric.getByRole('combobox').selectOption('REFRIGERANT_PIPE');
  await expect(numeric.getByText('AI 후보: 건축 배경', { exact: true })).toHaveCount(0);
  await rowFor('1').getByRole('combobox').selectOption('ANNOTATION');
  await long.getByRole('combobox').selectOption('UNIT_LABEL');
  await roleDialog(page);
  await page.getByRole('button', { name: '새 분석 생성' }).click();
  await expect.poll(() => posted.length).toBe(1);
  expect(posted[0].layerRoles).toEqual({ '4': 'REFRIGERANT_PIPE', '01': 'UNKNOWN', '1': 'ANNOTATION', [longName]: 'UNIT_LABEL' });
});

test('층별 높이의 출처, 빈 층 채움, 확정 및 다시 분석 입력이 이어진다', async ({ page }) => {
  const floorHeights = [{ level: 1, floor: '1층', heightM: 3.5, source: 'LATS', evidenceText: 'LATS 장비의 층 기준 높이 차' },
    { level: 2, floor: '2층' }, { level: 3, floor: '3층' }];
  const suggested = { floorHeights, branchHeight: { heightM: 3.2, source: 'LATS', evidenceText: '분기관 속성' },
    indoorHeight: { heightM: 2.7, source: 'LATS', evidenceText: '실내기 속성' },
    ceilingNotes: [{ floor: '2층', text: 'CH:2700' }] };
  let a = analysis({ pipingMode: 'NEW_ROUTE' }, suggested);
  const posted = await intercept(page, () => a);
  await page.goto('/#layers?p=pr-1');
  await closeGuide(page);
  const table = page.getByRole('table', { name: '층별 층고' });
  await expect(table.getByLabel('1층 높이 (m)')).toHaveValue('3.5');
  await expect(table.getByLabel('2층 높이 (m)')).toHaveValue('');
  await expect(table.getByText('LATS 장비의 층 기준 높이 차')).toBeVisible();
  await expect(page.getByLabel('분기관 높이 (m)')).toHaveValue('3.2');
  await expect(page.getByLabel('실내기 높이 (m)')).toHaveValue('2.7');
  await page.getByText('CH 표기 참고', { exact: true }).click();
  await expect(page.getByText('2층 CH:2700')).toBeVisible();
  await table.getByLabel('2층 높이 (m)').pressSequentially('4.2');
  await table.getByLabel('2층 높이 (m)').press('Tab');
  await expect(table.getByLabel('3층 높이 (m)')).toHaveValue('4.2');
  await expect(table.getByText('다른 층 값으로 채움')).toBeVisible();
  await table.getByLabel('3층 높이 (m)').fill('');
  await page.getByRole('combobox', { name: 'PIPE 역할' }).selectOption('REFRIGERANT_PIPE');
  const modal = await roleDialog(page);
  await expect(modal).toContainText('층별 층고 2개');
  await modal.getByRole('button', { name: '새 분석 생성' }).click();
  await expect.poll(() => posted.length).toBe(1);
  expect(posted[0].floorHeights).toEqual([{ level: 1, floor: '1층', heightM: 3.5, source: 'LATS' },
    { level: 2, floor: '2층', heightM: 4.2, source: 'MANUAL' }]);
  expect(posted[0]).toMatchObject({ branchHeightM: 3.2, indoorHeightM: 2.7 });
  a = { ...analysis({ ...posted[0], layerRoles: { PIPE: 'REFRIGERANT_PIPE' } }, suggested), stage: 'SYSTEM_REVIEW' };
  await page.reload();
  await page.goto('/#layers?p=pr-1');
  await expect(table.getByLabel('2층 높이 (m)')).toHaveValue('4.2');
  await expect(table.getByLabel('3층 높이 (m)')).toHaveValue('');
});

test('확신이 낮은 계통 후보는 이유와 확인 필요를 보이고 선택된 역할로 제출한다', async ({ page }) => {
  const posted = await intercept(page, {
    ...analysis({ pipingMode: 'NEW_ROUTE' }, null),
    layers: [
      { name: 'PIPE', entityCounts: { LINE: 5 }, textSamples: [], role: null,
        aiCandidate: { role: 'REFRIGERANT_PIPE', status: 'UNSURE', evidenceSamples: [], reason: '평면과 계통도의 배관 표기를 확인했습니다', holdCode: null } },
      { name: 'CONTROL', entityCounts: { LINE: 2 }, textSamples: [], role: null,
        aiCandidate: { role: 'UNKNOWN', status: 'HELD', evidenceSamples: [], reason: '제어 상세의 선입니다', holdCode: null } },
    ],
  });
  await page.goto('/#layers?p=pr-1');
  await closeGuide(page);
  const pipe = page.getByRole('combobox', { name: 'PIPE 역할' });
  const row = page.locator('tr:visible, .mcard:visible').filter({ has: pipe });
  await expect(pipe).toHaveValue('REFRIGERANT_PIPE');
  await expect(row.getByText('확인 필요 · AI 후보: 냉매 배관')).toBeVisible();
  await expect(row.getByText('평면과 계통도의 배관 표기를 확인했습니다')).toBeVisible();
  await expect(page.getByRole('combobox', { name: 'CONTROL 역할' })).toHaveValue('UNKNOWN');
  const modal = await roleDialog(page);
  await expect(modal).toContainText('확인하지 않은 레이어가 2개 있습니다. 이대로 확정하면 화면에 선택된 역할로 분석합니다.');
  await modal.getByRole('button', { name: '새 분석 생성' }).click();
  await expect.poll(() => posted.length).toBe(1);
  expect(posted[0].layerRoles).toEqual({ PIPE: 'REFRIGERANT_PIPE', CONTROL: 'UNKNOWN' });
});

test('다른 배관이 남아도 빠진 확정 역할을 알리고 제출은 직접 선택한다', async ({ page }) => {
  const layerRoles = { MAIN: 'REFRIGERANT_PIPE', AUX: 'REFRIGERANT_PIPE', EQ: 'UNIT_LABEL', OLD: 'UNKNOWN' };
  const topologyHints = { units: [], links: [{ from: [0, 0], to: [4, 0], floors: 0 }] };
  const posted = await intercept(page, {
    ...analysis({ pipingMode: 'NEW_ROUTE', layerRoles, topologyHints }, null), stage: null,
    layers: Object.entries({ ...layerRoles, UNSET: null }).map(([name, role]) => ({ name, role, entityCounts: { LINE: 2 },
      aiCandidate: { role: 'BRANCH_FITTING', status: 'SURE' } })),
  });
  await page.goto('/#layers?p=pr-1');
  await closeGuide(page);
  const main = page.getByRole('combobox', { name: 'MAIN 역할' });
  await page.getByRole('combobox', { name: 'UNSET 역할' }).selectOption('UNKNOWN');
  await main.selectOption('UNKNOWN');
  const modal = await roleDialog(page);
  await expect(modal).toContainText('MAIN');
  await expect(modal).toContainText('냉매 배관 → 해당 없음');
  await expect(modal).not.toContainText(/OLD|UNSET/);
  await expect(modal).not.toContainText('냉매 배관 역할 레이어가 없습니다');
  await modal.getByText('취소').click();
  await main.selectOption('REFRIGERANT_PIPE');
  await expect(await roleDialog(page)).not.toContainText('MAIN');
  await modal.getByText('취소').click();
  await main.selectOption('BRANCH_FITTING');
  await expect(await roleDialog(page)).toContainText('냉매 배관 → 분기 이음');
  expect(posted).toHaveLength(0);
  await modal.getByText('새 분석 생성').click();
  await expect.poll(() => posted.length).toBe(1);
  expect(posted[0].layerRoles).toEqual({ ...layerRoles, MAIN: 'BRANCH_FITTING', UNSET: 'UNKNOWN' });
  expect(posted[0].topologyHints).toEqual(topologyHints);
});

test('첫 분석은 명시된 SURE만 비교하고 숨긴 장비를 복원하면 경고를 지운다', async ({ page }) => {
  const layers = ['EQ', 'WEAK', 'LEGACY', 'EMPTY'].map((name) => ({
    name, role: null, entityCounts: { INSERT: name === 'EMPTY' ? 0 : 2 },
    aiCandidate: { role: 'UNIT_LABEL', status: name === 'WEAK' ? 'UNSURE' : name === 'LEGACY' ? null : 'SURE' },
  }));
  await page.addInitScript(() => localStorage.setItem('letslats-trash', JSON.stringify({
    state: { layers: { 'pr-1': ['EQ', 'WEAK', 'LEGACY', 'EMPTY'] }, projects: {} }, version: 0,
  })));
  await intercept(page, { ...analysis({ pipingMode: 'NEW_ROUTE' }, null), layers });
  await page.goto('/#layers?p=pr-1');
  await closeGuide(page);
  const modal = await roleDialog(page);
  await expect(modal).toContainText('추천');
  await expect(modal).toContainText('EQ');
  await expect(modal).toContainText('목록에서 숨김');
  await expect(modal).toContainText('장비 라벨 역할');
  await expect(modal).toContainText('연결된 계통을 구성하기 어렵습니다');
  await expect(modal).not.toContainText(/WEAK|LEGACY|EMPTY/);
  await modal.getByText('취소').click();
  await page.getByLabel('지운 레이어 4개 보기').click();
  await page.getByLabel('EQ 되돌리기', { exact: true }).click();
  await expect(await roleDialog(page)).not.toContainText(/EQ|장비 라벨 역할/);
});

test('누락 목록이 길어도 마지막 레이어와 확정 버튼에 접근할 수 있다', async ({ page }) => {
  const names = Array.from({ length: 30 }, (_, i) => '긴레이어'.repeat(15) + i);
  await page.addInitScript((hidden) => localStorage.setItem('letslats-trash', JSON.stringify({
    state: { layers: { 'pr-1': hidden }, projects: {} }, version: 0,
  })), names);
  const posted = await intercept(page, {
    ...analysis({ pipingMode: 'NEW_ROUTE' }, null), stage: null,
    layers: names.map((name) => ({ name, role: 'BRANCH_FITTING', entityCounts: { INSERT: 1 } })),
  });
  await page.goto('/#layers?p=pr-1');
  await closeGuide(page);
  const modal = await roleDialog(page);
  const list = modal.getByRole('list', { name: '변경된 주요 레이어' });
  await expect(list.getByRole('listitem')).toHaveCount(30);
  await list.getByRole('listitem').last().scrollIntoViewIfNeeded();
  expect(await list.evaluate((el) => el.scrollTop > 0 && el.scrollWidth <= el.clientWidth)).toBe(true);
  await modal.getByRole('button', { name: '새 분석 생성' }).click();
  await expect.poll(() => posted.length).toBe(1);
});

test('검증한 제안을 그대로 적용한 경우에만 해당 변경 경고를 생략한다', async ({ page }) => {
  const layerRoles = { FIX: 'REFRIGERANT_PIPE', KEEP: 'REFRIGERANT_PIPE' };
  const layerChange = { layer: 'FIX', fromRole: layerRoles.FIX, role: 'UNIT_LABEL', beforeTrees: 0, afterTrees: 1, beforeIndoor: 0, afterIndoor: 2 };
  await intercept(page, {
    ...analysis({ pipingMode: 'NEW_ROUTE', layerRoles }, { layerChange }), stage: null,
    layers: Object.entries(layerRoles).map(([name, role]) => ({ name, role, entityCounts: { INSERT: 1 } })),
  });
  await page.goto('/#layers?p=pr-1');
  await closeGuide(page);
  await page.getByRole('button', { name: '제안 적용' }).click();
  const modal = await roleDialog(page);
  await expect(modal).not.toContainText('FIX');
  await modal.getByText('취소').click();
  await page.getByRole('spinbutton', { name: '층고 (m)' }).fill('3.6');
  await expect(await roleDialog(page)).toContainText('FIX');
  await modal.getByText('취소').click();
  await page.getByRole('combobox', { name: 'KEEP 역할' }).selectOption('UNKNOWN');
  await expect(await roleDialog(page)).toContainText('KEEP');
  await expect(modal).toContainText('FIX');
  await modal.getByText('취소').click();
  await page.getByRole('combobox', { name: 'FIX 역할' }).selectOption('BRANCH_FITTING');
  await expect(await roleDialog(page)).toContainText('냉매 배관 → 분기 이음');
  await modal.getByText('취소').click();
  await page.locator('label', { hasText: '공사 방식' }).locator('select').selectOption('REUSE_PIPE');
  await expect(await roleDialog(page)).not.toContainText(/KEEP|FIX|장비 라벨 역할/);
});

test('첫 분석: 문서에서 찾은 공사 방식으로 시작하고, 다른 값을 고르면 [적용]이 보이며, 고른 값을 A03으로 보낸다', async ({ page }) => {
  const posted = await intercept(page, analysis({ pipingMode: 'NEW_ROUTE' }, suggest('REUSE_PIPE')));
  await page.goto('/#layers?p=pr-1');
  await closeGuide(page);
  const mode = page.locator('label', { hasText: '공사 방식' }).locator('select');
  await expect(mode).toHaveValue('REUSE_PIPE');
  await expect(page.getByText(`공고문 · 시방서에서 찾은 공사 방식입니다. 근거: ${EVIDENCE}`)).toBeVisible();
  await expect(page.getByText('기존 배관 재사용은 관경도 SHD 필수 값이 됩니다.')).toBeVisible();

  await mode.selectOption('NEW_ROUTE');
  await expect(page.getByText('문서에서 찾은 공사 방식:')).toContainText(`(근거: ${EVIDENCE})`);
  await expect(page.getByText('기존 배관 재사용은 관경도 SHD 필수 값이 됩니다.')).toHaveCount(0);
  await page.getByRole('button', { name: '문서에서 찾은 공사 방식 기존 배관 재사용 적용' }).click();
  await expect(mode).toHaveValue('REUSE_PIPE');

  await mode.selectOption('REPLACE_AFTER_DEMO');
  await page.getByLabel('분기관 높이 (m)').fill('3.2');
  await page.getByRole('button', { name: '바닥형 0.0 m' }).click();
  await page.getByRole('button', { name: '역할 확정 · 새 분석 만들기' }).click();
  await expect(page.getByRole('dialog')).toContainText('공사 방식 철거 후 교체');
  await page.getByRole('button', { name: '새 분석 생성' }).click();
  await expect.poll(() => posted.length).toBe(1);
  expect(posted[0].pipingMode).toBe('REPLACE_AFTER_DEMO');
  expect(posted[0]).toMatchObject({ branchHeightM: 3.2, indoorHeightM: 0 });
});

test('역할을 확정한 분석: NEW_ROUTE를 보냈어도 제안보다 입력이 먼저다(첫 분석 검사가 틀리면 실패한다)', async ({ page }) => {
  await intercept(page, { ...analysis({ pipingMode: 'NEW_ROUTE', layerRoles: { PIPE: 'REFRIGERANT_PIPE' } }, suggest('REUSE_PIPE')), stage: null });
  await page.goto('/#layers?p=pr-1');
  await closeGuide(page);
  await expect(page.locator('label', { hasText: '공사 방식' }).locator('select')).toHaveValue('NEW_ROUTE');
  await expect(page.getByText('문서에서 찾은 공사 방식:')).toBeVisible();
});

test('분석이 아직 돌 때는 제안이 없다가 REVIEW가 되며 제안이 들어오면 그 값으로 채운다', async ({ page }) => {
  const review = analysis({ pipingMode: 'NEW_ROUTE' }, suggest('REUSE_PIPE'));
  const running = { ...review, state: 'RUNNING', stage: 'PARSING', layers: [], suggestedInputs: null };
  await intercept(page, (n) => (n < 2 ? running : review));
  await page.goto('/#layers?p=pr-1');
  await closeGuide(page);
  await expect(page.locator('label', { hasText: '공사 방식' }).locator('select')).toHaveValue('REUSE_PIPE');
  await expect(page.getByText(`공고문 · 시방서에서 찾은 공사 방식입니다. 근거: ${EVIDENCE}`)).toBeVisible();
});

test('담당자가 고른 뒤 같은 분석을 다시 받아도 고른 값을 덮어쓰지 않는다', async ({ page }) => {
  const first = analysis({ pipingMode: 'NEW_ROUTE' }, suggest('REUSE_PIPE'));
  // 같은 분석 번호, 새 객체(입력과 레이어가 조금 다름), 제안은 그대로
  const second = { ...analysis({ pipingMode: 'NEW_ROUTE', scale: 100 }, suggest('REUSE_PIPE')), layers: [...first.layers, { name: 'EXTRA', entityCounts: { LINE: 1 }, textSamples: [], role: null }] };
  const posted = await intercept(page, (n) => (n < 2 ? first : second));
  await page.goto('/#layers?p=pr-1');
  await closeGuide(page);
  const mode = page.locator('label', { hasText: '공사 방식' }).locator('select');
  await expect(mode).toHaveValue('REUSE_PIPE');
  await mode.selectOption('REPLACE_AFTER_DEMO');
  // 화면이 다시 보일 때 받아 오는 동작을 일으킨다(받은 지 2초가 지나야 해서 요청이 갈 때까지 되풀이)
  await expect.poll(async () => {
    await page.evaluate(() => window.dispatchEvent(new Event('visibilitychange')));
    return posted.hits.a04;
  }).toBeGreaterThanOrEqual(2);
  await expect(page.locator('b.num', { hasText: 'EXTRA' }).first()).toBeAttached();
  await expect(mode).toHaveValue('REPLACE_AFTER_DEMO');
});

test('제안이 없으면 제안 문구 없이 신규 경로로 시작한다', async ({ page }) => {
  await intercept(page, analysis({ pipingMode: 'NEW_ROUTE' }, null));
  await page.goto('/#layers?p=pr-1');
  await closeGuide(page);
  await expect(page.locator('label', { hasText: '공사 방식' }).locator('select')).toHaveValue('NEW_ROUTE');
  await expect(page.getByText('찾은 공사 방식')).toHaveCount(0);
});
