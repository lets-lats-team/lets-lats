import { expect, test, type Page } from '@playwright/test';
import type { Analysis, Point, Project, Topology, TopologyHints } from '../src/api/contracts';
import { a03Body, reanalysisBody } from '../src/lib/reanalysis';
import { brokenTopology } from '../src/api/mock/topology';
import { canAddLinks, groupSelected, holdLabel, linkScope, linkSummary } from '../src/lib/topology';

/* ---------- 본문 · 맞춰 보기 (브라우저 없이) ---------- */

const analysis = {
  analysisId: 'an_1', layers: [{ name: 'P', role: 'REFRIGERANT_PIPE' }],
  input: {
    floorCount: 4, floorHeightM: 3.6, branchHeightM: 3.2, indoorHeightM: 0, drawingId: 'd1', documentIds: ['doc1'], scope: { building: 'A', floors: ['3F'] }, unit: 'MM', scale: 100,
    pipingMode: 'NEW_ROUTE', layerRoles: { P: 'REFRIGERANT_PIPE', X: 'UNKNOWN' }, topologyHints: { links: [{ from: [1, 2], to: [3, 4], floors: 3 }], units: [] },
  },
} as unknown as Analysis;
const project = { drawing: { documentId: 'd1' }, documents: [{ documentId: 'doc1' }] } as unknown as Project;

test('다시 분석: A04 input 전부와 지금까지 지정한 배관 잇기를 그대로 다시 보낸다', () => {
  const hints: TopologyHints = { links: [{ from: [1, 2], to: [3, 4], floors: 3 }, { from: [5, 6], to: [7, 8], floors: 0 }], units: [{ x: 9, y: 9, kind: 'OUTDOOR' }] };
  const b = reanalysisBody(analysis, project, { topologyHints: hints });
  expect(b).toMatchObject({
    drawingId: 'd1', documentIds: ['doc1'], scope: { building: 'A', floors: ['3F'] }, unit: 'MM', scale: 100, pipingMode: 'NEW_ROUTE',
    floorCount: 4, floorHeightM: 3.6, branchHeightM: 3.2, indoorHeightM: 0, layerRoles: { P: 'REFRIGERANT_PIPE', X: 'UNKNOWN' }, topologyHints: hints,
  });
  expect(b.requestId).toBeTruthy();
  // 레이어 역할을 고쳐 다시 분석해도 지정은 함께 간다. 층 수를 비우면 뺀다
  const r = reanalysisBody(analysis, project, { layerRoles: { P: 'DRAIN_PIPE' }, floorCount: null });
  expect(r.layerRoles).toEqual({ P: 'DRAIN_PIPE' });
  expect(r.topologyHints?.links).toHaveLength(1);
  expect(r.floorCount).toBeUndefined();
  expect(r.floorHeightM).toBe(3.6);
});

test('실제 A03: 배관 잇기 지정은 늘 보내고, 빈 지정과 빈 값은 보내지 않는다', () => {
  const b = reanalysisBody(analysis, project, {});
  expect(a03Body(b).topologyHints?.links).toHaveLength(1);
  expect(a03Body(b)).toMatchObject({ branchHeightM: 3.2, indoorHeightM: 0 });
  expect(a03Body({ ...b, topologyHints: { links: [], units: [] } })).not.toHaveProperty('topologyHints');
  expect(a03Body({ ...b, scale: null, floorCount: undefined })).not.toHaveProperty('scale');
});

test('Mock 맞춰 보기: 좌표가 같은 지정만 맞고, 못 찾은 지정 수를 센다', () => {
  const t0 = brokenTopology();
  expect(linkSummary(t0)).toEqual({ systems: 1, unlinked: 8, unmatched: 0 });
  const end = (key: string, n = 0) => { const t = t0.fragments.find((f) => f.systemKey === key)!.terminals.filter((x) => x.kind === 'OPEN')[n]; return [t.x, t.y] as [number, number]; };
  const ou = (key: string) => { const u = t0.fragments.find((f) => f.systemKey === key)!.units.find((x) => x.kind === 'OUTDOOR')!; return [u.x, u.y] as [number, number]; };
  const t = brokenTopology({
    links: [
      { from: end('PIPE-1'), to: ou('ROOF-1'), floors: 3 },
      { from: end('PIPE-2'), to: end('ROOF-2'), floors: 2 },
      { from: [0, 0], to: ou('ROOF-3'), floors: 1 }, // 없는 자리
    ],
    units: [{ x: end('PIPE-3')[0], y: end('PIPE-3')[1], kind: 'OUTDOOR' }, { x: 1, y: 1, kind: 'OUTDOOR' }],
  });
  expect(linkSummary(t)).toEqual({ systems: 4, unlinked: 5, unmatched: 2 });
  expect(holdLabel('NO_OUTDOOR')).toBe('실외기 없음');
  expect(holdLabel('SOMETHING_NEW')).toBe('확인 필요');
});

test('같은 번호라도 일부만 지정하거나 좌표가 다르면 묶음 선택을 표시하지 않는다', () => {
  const rows: TopologyHints['links'] = [1, 2].map((x) => ({
    from: [x, 0], to: [x, 10], floors: 0, candidate: 'CONTACT-0123456789abcdef',
  }));
  expect(groupSelected(rows, [rows[1], rows[0]])).toBe(true);
  expect(groupSelected(rows, [rows[0]])).toBe(false);
  expect(groupSelected(rows, [rows[0], rows[0]])).toBe(false);
  expect(groupSelected(rows, [rows[0], { ...rows[1], to: [2, 11] }])).toBe(false);
});

test('상대 쪽의 후보도 묶음 전체를 보여 주고 좌표가 겹치면 소속을 추측하지 않는다', () => {
  const t = brokenTopology();
  const [roof, other, , pipe] = t.fragments;
  const end = roof.terminals.find((p) => p.kind === 'OPEN')!;
  const candidate = 'CONTACT-0123456789abcdef';
  pipe.suggestions = [
    { from: [1, 2], to: [end.x, end.y], floors: 0, candidate },
    { from: [2, 3], to: [4, 5], floors: 0, candidate },
  ];
  const scope = linkScope(t, 'open:ROOF-1');
  expect(scope.groups.get(candidate)?.links).toHaveLength(2);
  expect(scope.related.has(3)).toBe(true);
  expect(canAddLinks(498, pipe.suggestions)).toBe(true);
  expect(canAddLinks(499, pipe.suggestions)).toBe(false);
  expect(linkScope(t, 'open:ROOF-2').groups.size).toBe(0);
  other.terminals.push({ ...end });
  expect(linkScope(t, 'open:ROOF-1').groups.size).toBe(0);
  expect(linkScope(t, 'unknown').groups.get(candidate)?.links).toHaveLength(2);
});

test('같은 계통 번호의 조각을 함께 보여 주고 실외기 근거가 충돌하면 소속을 보류한다', () => {
  const t = brokenTopology();
  const [roof, other] = t.fragments;
  other.systemKey = roof.systemKey;
  expect(linkScope(t, 'unknown').primary.has(0)).toBe(true);
  other.units = [];
  other.terminals = [];
  expect([...linkScope(t, 'open:ROOF-1').primary]).toEqual([0, 1]);
  other.holdReason = 'NO_OUTDOOR';
  expect(linkScope(t, 'unknown').primary.has(1)).toBe(true);
  other.holdReason = null;
  expect([...linkScope(t, 'done:ROOF-1').primary]).toEqual([1]);
});

test.describe('같은 층 연결 후보', () => {
  test.use({ baseURL: 'http://localhost:5175' });
  test.skip(!!process.env.PLAYWRIGHT_BASE_URL, '실제 모드 개발 서버에서 시험');

  async function show(page: Page, topology: Topology, topologyHints: TopologyHints | null = null, compare: boolean | 'duplicate' | 'missing' = false) {
    const posted: unknown[] = [];
    await page.route((u) => u.pathname.startsWith('/api/'), (route) => {
      const req = route.request();
      if (req.method() === 'POST') {
        posted.push(req.postDataJSON());
        return route.fulfill({ status: 202, json: { analysisId: 'an-2' } });
      }
      const path = new URL(req.url()).pathname;
      if (path.endsWith('/topology')) return route.fulfill({ json: topology });
      if (path.endsWith('/projects/pr-1')) return route.fulfill({ json: {
        projectId: 'pr-1', name: '연결 확인',
        documents: [{ documentId: 'd1', fileName: 'a.dxf', fileSize: 10, role: 'DRAWING', createdAt: '2026-12-16T00:00:00Z' }],
        analyses: [
          { analysisId: 'an-1', drawingId: 'd1', state: 'REVIEW', exports: [], createdAt: '2026-12-16T00:00:00Z' }],
      } });
      if (path.endsWith('/analyses/an-1')) return route.fulfill({ json: {
        analysisId: 'an-1', projectId: 'pr-1', state: 'REVIEW', stage: null, layers: analysis.layers,
        input: { ...analysis.input, topologyHints,
          comparisonSystemKeys: compare === 'duplicate' ? ['1'.repeat(64), '2'.repeat(64)]
            : compare === 'missing' ? ['1'.repeat(64), '3'.repeat(64)] : null },
        systems: compare ? [1, 2, 3].map(i => ({
          systemKey: 'ODU-' + i, comparisonKey: i === 3 ? null : String(compare === 'duplicate' ? 1 : i).repeat(64), indoorUnitCount: i, segmentCount: 2,
        })) : [], reviewItems: [],
      } });
      return route.fulfill({ status: 404, json: {} });
    });
    await page.goto(compare ? '/#compare?p=pr-1' : '/#link?p=pr-1');
    const guide = page.getByRole('button', { name: '사용 가이드 닫기' });
    if (await guide.count()) await guide.click();
    return posted;
  }

  test('사라진 계통을 빼고 남은 계통과 새로 선택한 계통으로 다시 대조한다', async ({ page }) => {
    const posted = await show(page, brokenTopology(), null, 'missing');
    await expect(page.getByText(/계통 구성이 달라져 보류/)).toBeVisible();
    await expect(page.getByRole('checkbox', { name: /ODU-1/ })).toBeChecked();
    await page.getByRole('checkbox', { name: /ODU-2/ }).check();
    await expect(page.getByRole('button', { name: '다시 대조' })).toBeEnabled({ timeout: 3000 });
    await page.getByRole('button', { name: '다시 대조' }).click();
    await expect.poll(() => posted.length).toBe(1);
    expect(posted[0]).toMatchObject({ comparisonSystemKeys: ['1'.repeat(64), '2'.repeat(64)] });
  });

  test('선택한 두 계통 중 하나가 사라지고 다른 하나가 중복되면 대조를 보류한다', async ({ page }) => {
    const posted = await show(page, brokenTopology(), null, 'duplicate');
    await expect(page.getByText(/계통 구성이 달라져 보류/)).toBeVisible();
    await expect(page.getByRole('checkbox', { name: /ODU-/ })).toHaveCount(0);
    await page.getByRole('button', { name: '도면 전체', exact: true }).click();
    await page.getByRole('button', { name: '다시 대조' }).click();
    await expect.poll(() => posted.length).toBe(1);
    expect(posted[0]).not.toHaveProperty('comparisonSystemKeys');
  });

  test('문서 대조에서 선택한 계통만 새 분석에 보내고 배관 지정을 유지한다', async ({ page }) => {
    const posted = await show(page, brokenTopology(), analysis.input.topologyHints, true);
    const submit = page.getByRole('button', { name: '다시 대조' });
    await expect(submit).toBeDisabled();
    await expect(page.getByRole('checkbox', { name: /ODU-3/ })).toHaveCount(0);
    await page.getByRole('checkbox', { name: /ODU-2/ }).check();
    await expect(page.getByText(/선택한 계통 1개.*실내기 2대/)).toBeVisible();
    expect(posted).toHaveLength(0);
    await submit.click();
    await expect.poll(() => posted.length).toBe(1);
    expect(posted[0]).toMatchObject({ ...analysis.input, comparisonSystemKeys: ['2'.repeat(64)] });
    const scoped = { ...analysis, input: { ...analysis.input, comparisonSystemKeys: ['2'.repeat(64)] } };
    expect(reanalysisBody(scoped, project, {}).comparisonSystemKeys).toEqual(['2'.repeat(64)]);
    expect(reanalysisBody(scoped, project, { comparisonSystemKeys: null }).comparisonSystemKeys).toBeUndefined();
  });

  test('장비 접속 의심점은 표시만 하고 이웃한 열린 끝은 선택할 수 있다', async ({ page }) => {
    const t = brokenTopology();
    const fr = t.fragments.find(f => f.holdReason && f.terminals.some(p => p.kind === 'OPEN'))!;
    const end = fr.terminals.find(p => p.kind === 'OPEN')!;
    fr.terminals.push({ ...end, x: end.x + 300, kind: 'PENDING_UNIT' });
    await show(page, t);
    await expect(page.getByText(/장비 접속이 의심되는 1곳/)).toBeVisible();
    const mark = page.locator('.tv-pending');
    await expect(mark).toHaveCount(1);
    expect(await mark.getAttribute('data-pick')).toBeNull();
    expect(await mark.getAttribute('tabindex')).toBeNull();
    await expect(page.locator(`[data-pick="terminal:${t.fragments.indexOf(fr)}:${fr.terminals.indexOf(end)}"]`)).toHaveCount(1);
  });

  const links = [101, 303].map((x) => ({
    from: [x, 1000], to: [x, 1010.967], floors: 0, candidate: 'CONTACT-0123456789abcdef',
  }));

  test('기존 연결 499개를 보존하고 두 곳짜리 접속을 거부한다', async ({ page, isMobile }) => {
    const t = brokenTopology();
    t.fragments[0].suggestions = links;
    const posted = await show(page, t, {
      links: Array.from({ length: 499 }, (_, i) => ({ from: [i, 1], to: [i, 2], floors: 0 })), units: [],
    });
    await page.getByLabel('작업 계통').selectOption('open:ROOF-1');
    if (isMobile) await page.getByRole('button', { name: '연결 후보 1' }).click();
    await expect(page.getByRole('button', { name: '접속 2곳 함께 선택' })).toBeDisabled();
    await expect(page.getByRole('button', { name: /적용.*새 분석 \(499\)/ })).toBeDisabled();
    expect(posted).toEqual([]);
  });

  test('겹친 점은 선택 계통부터 고르고 범위 변경 방법을 안내한다', async ({ page, isMobile }) => {
    const t = brokenTopology();
    const roof = t.fragments[0];
    t.fragments = [roof, { ...roof, systemKey: 'PIPE-1', holdReason: 'NO_OUTDOOR', units: [] }];
    await show(page, t);
    await page.getByLabel('작업 계통').selectOption('open:ROOF-1');
    const end = page.locator('[data-pick="terminal:1:1"]');
    if (isMobile) await end.tap(); else await end.click();
    await expect(page.locator('.lk-step')).toContainText('ROOF-1의 끝');
    await expect(page.locator('.lk-scope')).toContainText('전체 계통');
  });

  test('끝점만 있는 실외기와 완성 계통의 실외기도 미확인 배관에서 고를 수 있다', async ({ page, isMobile }) => {
    const t = brokenTopology();
    t.fragments[0].units = [];
    t.fragments[0].terminals.push({ ...t.fragments[0].terminals[0] });
    t.fragments[2].systemKey = 'ROOF-2';
    t.fragments[2].units = [];
    await show(page, t);
    await expect(page.locator('option[value="open:ROOF-2"]')).toHaveCount(1, { timeout: 5000 });
    await page.getByLabel('작업 계통').selectOption('unknown');
    const svg = page.locator('.tv-svg');
    await expect(svg.getByRole('button', { name: /실외기/ })).toHaveCount(0);
    await svg.getByRole('button', { name: 'PIPE-1 열린 끝' }).press('Enter');
    await expect(svg.getByRole('button', { name: 'ROOF-1 실외기' })).toHaveCount(1);
    await expect(svg.getByRole('button', { name: 'ROOF-2 실외기' })).toHaveCount(1);
    const done = svg.getByRole('button', { name: 'DONE-1 실외기' });
    if (isMobile) await done.tap(); else await done.click();
    const dialog = page.getByRole('dialog', { name: '층 차이' });
    await expect(dialog).toContainText('PIPE-1 끝 → DONE-1 실외기 (완성된 계통)');
    await dialog.getByLabel('층 차이').fill('0');
    const apply = dialog.getByRole('button', { name: '잇기' });
    if (isMobile) await apply.tap(); else await apply.click();
    await expect(page.getByRole('button', { name: /적용.*새 분석 \(1\)/ })).toBeEnabled();
    await svg.getByRole('button', { name: 'PIPE-2 열린 끝' }).press('Enter');
    await expect(done).toHaveCount(1, { timeout: 3000 });
    await done.press('Enter');
    await expect(dialog).toContainText('같은 접속점');
    await dialog.getByRole('button', { name: '취소' }).click();
    await svg.getByRole('button', { name: 'ROOF-1 실외기' }).press('Enter');
    await expect(dialog).toContainText('PIPE-2 끝 → ROOF-1 실외기');
  });

  test('실내기 0대 묶음에서도 실외기 접속을 함께 선택하고 취소한 뒤 적용한다', async ({ page, isMobile }) => {
    const topology = brokenTopology();
    const fragment = { ...topology.fragments[0], indoorUnitCount: 0, suggestions: links };
    const posted = await show(page, { ...topology, fragments: [fragment] });
    if (isMobile) await page.getByRole('button', { name: /연결 후보 1/ }).click();
    const choose = page.getByRole('button', { name: '접속 2곳 함께 선택' });
    await expect(page.getByText(/10.967 mm/).first()).toBeVisible();
    await choose.click();
    await page.getByRole('button', { name: '선택 취소' }).click();
    await expect(page.getByRole('button', { name: /적용.*새 분석/ })).toBeDisabled();
    await choose.click();
    await page.getByRole('button', { name: /적용.*새 분석/ }).click();
    await page.getByRole('dialog', { name: '배관 잇기 적용' }).getByRole('button', { name: '적용' }).click();
    await expect.poll(() => posted.length).toBe(1);
    expect(posted[0]).toMatchObject({ topologyHints: { links } });
  });

  test('자동 연결 이유를 보고 해제한 식별자를 재분석에 보낸다', async ({ page, isMobile }, testInfo) => {
    const topology = brokenTopology();
    const link = { id: 'AUTO-1234567890abcdef', from: [1000, 2000] as Point,
      to: [3500, 2000] as Point, floors: -2, reason: '배관 계통도와 이름표 2F-01의 소속이 같아 자동으로 이었습니다.', handles: ['A', 'B'] };
    const fragment = { ...topology.fragments[0], holdReason: null, systemNames: ['2F-01'], automaticLinks: [link] };
    const posted = await show(page, { ...topology, fragments: [fragment] });
    await page.goto('/#review?p=pr-1');
    await expect(page.getByText('자동으로 이은 곳이 1개 있습니다.')).toBeVisible();
    await page.getByRole('button', { name: '배관 잇기', exact: true }).click();
    if (isMobile) await page.getByRole('button', { name: '지정 0', exact: true }).click();
    const saved = page.getByRole('complementary', { name: '지정한 목록' });
    await expect(saved.getByText(link.reason)).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath('automatic-link.png') });
    await page.getByRole('button', { name: '자동 연결 해제', exact: true }).click();
    await page.getByRole('button', { name: /적용.*새 분석/ }).click();
    await page.getByRole('dialog', { name: '배관 잇기 적용' }).getByRole('button', { name: '적용' }).click();
    await expect.poll(() => posted.length).toBe(1);
    expect(posted[0]).toMatchObject({ topologyHints: { excludedAutoLinks: [link.id] } });
  });

  test('재분석 뒤 해제한 자동 연결 이름과 이유를 보고 다시 허용한다', async ({ page, isMobile }) => {
    const topology = brokenTopology();
    const link = { id: 'AUTO-1234567890abcdef', from: [1000, 2000] as Point, to: [3500, 2000] as Point,
      floors: -2, reason: '배관 계통도와 이름표 2F-01의 소속이 같습니다.', handles: ['A', 'B'] };
    const fragment = { ...topology.fragments[0], systemNames: ['2F-01'], excludedAutomaticLinks: [link] };
    const posted = await show(page, { ...topology, fragments: [fragment] },
      { links: [], units: [], excludedAutoLinks: [link.id] });
    if (isMobile) await page.getByRole('button', { name: '지정 1', exact: true }).click();
    const saved = page.getByRole('complementary', { name: '지정한 목록' });
    await expect(saved.getByText(link.reason)).toBeVisible();
    await saved.getByRole('button', { name: '해제한 자동 연결 다시 허용' }).click();
    await page.getByRole('button', { name: /적용.*새 분석/ }).click();
    await page.getByRole('dialog', { name: '배관 잇기 적용' }).getByRole('button', { name: '적용' }).click();
    await expect.poll(() => posted.length).toBe(1);
    expect(posted[0]).not.toHaveProperty('topologyHints');
  });
});

/* ---------- 화면 (Mock) ---------- */
test.describe('배관 잇기 화면', () => {
  test.skip(!!process.env.PLAYWRIGHT_BASE_URL, 'Mock 시험');

  async function open(page: Page) {
    await page.goto('/#projects');
    await page.getByLabel('아이디').fill('123');
    await page.getByLabel('비밀번호').fill('123456');
    await page.getByRole('button', { name: '로그인하기' }).click();
    await page.waitForURL(/#top$/);
    await page.goto('/#review?p=p_a');
    await expect(page.getByRole('status').filter({ hasText: '자동으로 잇지 못한 배관이' })).toContainText('8묶음');
    await page.getByRole('button', { name: '배관 잇기', exact: true }).click();
    await expect(page.getByRole('heading', { name: '배관 잇기' })).toBeVisible();
  }
  const ends = (page: Page, name: string) => page.locator('.tv-svg').getByRole('button', { name, exact: true });

  test('완성 계통을 조회할 때 미확인 배관을 눌러도 확대 위치가 유지된다', async ({ page }) => {
    await open(page);
    await page.getByLabel('작업 계통').selectOption('done:DONE-1');
    const svg = page.locator('.tv-svg');
    await page.getByRole('button', { name: '전체 보기', exact: true }).click();
    const line = svg.locator('[data-frag="3"] .tv-pipe-hit').first();
    await line.scrollIntoViewIfNeeded();
    const before = await svg.getAttribute('viewBox');
    const box = (await line.boundingBox())!;
    await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
    await page.evaluate(() => new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
    expect(await svg.getAttribute('viewBox')).toBe(before);
  });

  test('계통 전환은 첫 점만 취소하고 이미 지정한 연결과 장비를 유지한다', async ({ page, isMobile }) => {
    await open(page);
    const scope = page.getByLabel('작업 계통');
    await scope.selectOption('open:ROOF-1');
    await expect(ends(page, 'ROOF-2 열린 끝')).toHaveCount(0);
    await expect(ends(page, 'ROOF-1 실외기')).toHaveCount(0);
    await ends(page, 'ROOF-1 열린 끝').press('Enter');
    await scope.selectOption('unknown');
    await expect(page.locator('.lk-step')).not.toContainText('끝을 골랐습니다');
    await ends(page, 'PIPE-1 열린 끝').press('Space');
    await ends(page, 'ROOF-1 실외기').press('Enter');
    const dialog = page.getByRole('dialog', { name: '층 차이' });
    await expect(dialog).toContainText('PIPE-1 끝 → ROOF-1 실외기');
    await dialog.getByLabel('층 차이').fill('1');
    await dialog.getByRole('button', { name: '잇기' }).click();
    await ends(page, 'PIPE-8 종류를 모르는 장비').press('Enter');
    await page.locator('.lk-step').getByRole('button', { name: '실내기', exact: true }).click();
    await scope.selectOption('done:DONE-1');
    await expect(page.locator('.tv-svg [data-pick]')).toHaveCount(0);
    await expect(page.locator('.lk-step')).toContainText('조회');
    await scope.selectOption('open:ROOF-2');
    await expect(ends(page, 'PIPE-1 열린 끝')).toHaveCount(0);
    await expect(page.getByRole('button', { name: /적용.*새 분석 \(2\)/ })).toBeEnabled();
    if (isMobile) await page.getByRole('button', { name: '지정 2', exact: true }).click();
    await expect(page.locator('.lk-hints')).toContainText('ROOF-1 실외기');
    await expect(page.locator('.lk-hints')).toContainText('PIPE-8 장비');
  });

  test('열린 끝을 실외기 · 다른 끝과 잇고, 층 차이는 꼭 받고, 모아서 한 번에 적용한다', async ({ page, isMobile }) => {
    test.skip(isMobile, '휴대폰은 아래 탭 시험에서 본다');
    await open(page);
    // 왼쪽 목록은 실내기 많은 순
    const items = page.getByRole('complementary', { name: '못 이은 배관 묶음' }).locator('.lk-item');
    await expect(items.first()).toContainText('PIPE-1');
    await expect(items.first()).toContainText('실내기 14대');
    await expect(page.getByRole('button', { name: '적용 · 새 분석 (0)' })).toBeDisabled();

    // 고르고 Esc로 취소
    const step = page.locator('.lk-step');
    await ends(page, 'PIPE-1 열린 끝').click();
    await expect(step).toContainText('PIPE-1의 끝을 골랐습니다. 이을 다른 빨간 점이나 실외기(채운 사각형)를 누르세요. 배관 선 중간에는 이을 수 없습니다.');
    await page.keyboard.press('Escape');
    await expect(step).toContainText('빨간 점을 누르세요. 빨간 점은 아직 이어지지 않은 배관 끝입니다.');
    // 범례(aria-hidden)는 그림의 일곱 모양을 모두 설명한다
    await expect(page.locator('.tv-legend span')).toHaveText(['이을 배관 끝', '실외기', '실내기', '실내기 연결점', '종류 확인 필요 장비', '직접 이은 곳', '완성된 계통']);
    // 넓은 화면은 늘 보이고 [기호 설명] 단추는 없다
    await expect(page.locator('.tv-legend')).toBeVisible();
    await expect(page.getByRole('button', { name: '기호 설명' })).toBeHidden();

    // 끝 → 실외기. 층 차이는 기본값이 없고 비우면 넘어가지 않는다
    await ends(page, 'PIPE-1 열린 끝').click();
    await page.locator('.tv-svg').getByRole('button', { name: 'ROOF-1 실외기' }).click();
    const floors = page.getByRole('dialog', { name: '층 차이' });
    await expect(floors).toContainText('실외기가 몇 층 위에 있나요?');
    await expect(floors.getByLabel('층 차이')).toHaveValue('');
    await floors.getByRole('button', { name: '잇기' }).click();
    await expect(floors.getByRole('alert')).toContainText('정수로 입력');
    await floors.getByLabel('층 차이').fill('3');
    await floors.getByRole('button', { name: '잇기' }).click();
    const list = page.getByRole('complementary', { name: '지정한 목록' });
    await expect(list).toContainText('PIPE-1 끝 → ROOF-1 실외기');
    await expect(list).toContainText('실외기가 3층 위');
    // 이은 끝은 다시 고르지 못한다
    await expect(ends(page, 'PIPE-1 열린 끝')).toHaveCount(0);

    // 끝 → 다른 열린 끝(같은 층 0)
    await ends(page, 'PIPE-2 열린 끝').click();
    await ends(page, 'ROOF-2 열린 끝').click();
    await expect(floors).toContainText('이어질 끝이 몇 층 위에 있나요?');
    await floors.getByLabel('층 차이').fill('0');
    await floors.getByLabel('층 차이').press('Enter');
    await expect(list).toContainText('같은 층');

    // 이 자리에 실외기
    await ends(page, 'PIPE-3 열린 끝').click();
    await page.getByRole('button', { name: '여기에 실외기' }).click();
    await expect(list).toContainText('PIPE-3 끝 → 실외기로 지정');
    await expect(list).not.toContainText('장비 → 실내기로 지정');

    // 종류를 모르는 장비를 실내기로 정하고, 그 묶음을 실외기와 잇는다
    await page.locator('.tv-svg').getByRole('button', { name: 'PIPE-8 종류를 모르는 장비' }).click();
    await page.getByRole('button', { name: '실내기', exact: true }).click();
    await expect(list).toContainText('PIPE-8 장비 → 실내기로 지정');
    await ends(page, 'PIPE-8 열린 끝').click();
    await page.locator('.tv-svg').getByRole('button', { name: 'ROOF-3 실외기' }).click();
    await floors.getByLabel('층 차이').fill('-1');
    await floors.getByRole('button', { name: '잇기' }).click();
    await expect(list).toContainText('실외기가 1층 아래');

    // 잘못 넣은 지정은 지운다
    await ends(page, 'PIPE-4 열린 끝').click();
    await page.getByRole('button', { name: '여기에 실외기' }).click();
    await expect(page.getByRole('button', { name: '적용 · 새 분석 (6)' })).toBeEnabled();
    await list.getByRole('button', { name: '지정 3 지우기' }).click();
    await expect(page.getByRole('button', { name: '적용 · 새 분석 (5)' })).toBeEnabled();

    // 모아서 한 번에 적용 → 새 분석이 끝나면 결과
    await page.getByRole('button', { name: '적용 · 새 분석 (5)' }).click();
    const dialog = page.getByRole('dialog', { name: '배관 잇기 적용' });
    await expect(dialog).toContainText('이은 곳 3개, 실외기 및 장비 지정 2개, 자동 연결 해제 0개');
    await expect(dialog).toContainText('AI는 다시 부르지 않습니다');
    await dialog.getByRole('button', { name: '적용' }).click();
    await expect(page.getByText('완성된 계통 5개, 아직 못 이은 배관 4묶음')).toBeVisible();
    // 지금까지 지정한 것은 그대로 남아 이어서 고칠 수 있다(완성된 묶음은 계통 이름으로 바뀐다)
    await expect(list).toContainText('지정 5개');
    await expect(list).toContainText('OU-1 끝 → OU-1 실외기');
    await expect(page.getByRole('button', { name: '적용 · 새 분석 (5)' })).toBeDisabled();
  });

  test('확대한 뒤 열린 끝을 눌러 안내 줄 높이가 바뀌어도 확대가 풀리지 않는다', async ({ page, isMobile }) => {
    test.skip(isMobile, '휴대폰은 아래 탭 시험에서 본다');
    await open(page);
    const svg = page.locator('.tv-svg');
    const width = async () => Number((await svg.getAttribute('viewBox'))!.split(' ')[2]);
    const full = await width();
    await page.getByRole('button', { name: '확대', exact: true }).click();
    await page.getByRole('button', { name: '확대', exact: true }).click();
    const zoomed = await width();
    expect(zoomed).toBeLessThan(full);
    // 끝을 고르면 안내 줄에 단추가 생겨 도면 영역 높이가 바뀐다
    await ends(page, 'PIPE-1 열린 끝').focus();
    await page.keyboard.press('Enter');
    await expect(page.getByRole('button', { name: '여기에 실외기' })).toBeVisible();
    await page.waitForTimeout(300);
    expect(await width()).toBeCloseTo(zoomed, 3);
  });

  test('건축 배경이 있는 분석이면 배관 잇기 도면에 건축 배경이 깔린다', async ({ page, isMobile }) => {
    test.skip(isMobile, '휴대폰은 아래 탭 시험에서 본다');
    await open(page);
    // Mock 배경은 Mock 배관과 좌표가 달라 자리는 맞지 않는다. 그려지는지만 본다
    await expect(page.locator('.tv-svg .arch')).toHaveCount(1);
  });

  test('실내기 0대 묶음은 따로 접어 두고, 이어야 할 묶음 수에는 세지 않는다', async ({ page, isMobile }) => {
    test.skip(isMobile, '휴대폰은 아래 탭 시험에서 본다');
    await open(page);
    const aside = page.getByRole('complementary', { name: '못 이은 배관 묶음' });
    await expect(aside).toContainText('이어야 할 묶음 8개');
    // 위쪽 목록은 실내기가 있는 묶음 8개뿐이다
    await expect(aside.locator(':scope > ul .lk-item')).toHaveCount(8);
    const zero = aside.locator('details.lk-zero');
    await expect(zero.locator('summary')).toContainText('실내기 연결이 없는 묶음 4개');
    await expect(zero).not.toHaveAttribute('open', '');
    await zero.locator('summary').click();
    await expect(zero).toContainText('실외기 기호가 있는 묶음 3');
    await expect(zero).toContainText('장비 없는 배관 조각 1');
    // 펼치면 묶음을 눌러 도면에서 볼 수 있다
    await zero.getByRole('button', { name: 'PIPE-9 묶음 보기' }).click();
    await expect(zero.locator('.lk-item.on')).toHaveCount(1);
  });

  test('휴대폰: 목록 · 도면 · 지정을 탭으로 나누고, 묶음을 누르면 도면으로 간다', async ({ page, isMobile }) => {
    test.skip(!isMobile, '휴대폰 화면');
    await open(page);
    await page.getByRole('button', { name: /못 이은 배관 8/ }).click();
    await page.getByRole('button', { name: 'PIPE-2 묶음 보기' }).click();
    await expect(page.locator('.tv-svg')).toBeVisible();
    await expect(page.locator('.lk-list')).toBeHidden();
    // 기호 설명은 단추를 눌러야 보인다
    const toggle = page.getByRole('button', { name: '기호 설명' });
    await expect(toggle).toBeVisible();
    await expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await expect(page.locator('.tv-legend')).toBeHidden();
    await toggle.click();
    await expect(toggle).toHaveAttribute('aria-expanded', 'true');
    await expect(page.locator('.tv-legend')).toBeVisible();
    await expect(page.locator('.tv-legend span')).toHaveCount(7);
    await toggle.click();
    await expect(page.locator('.tv-legend')).toBeHidden();
  });
});
