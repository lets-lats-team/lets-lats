import { expect, test, type Page } from '@playwright/test';
import type { Analysis, Point, Project, Topology, TopologyHints } from '../src/api/contracts';
import { a03Body, reanalysisBody } from '../src/lib/reanalysis';
import { brokenTopology } from '../src/api/mock/topology';
import { canAddLinks, connectionPartners, groupSelected, holdLabel, linkScope, linkSummary } from '../src/lib/topology';

async function camera(page: Page) {
  return page.locator('.tv-svg').evaluate((el: SVGSVGElement) => {
    const view = el.viewBox.baseVal;
    const rect = el.getBoundingClientRect();
    return { x: view.x + view.width / 2, y: view.y + view.height / 2, scale: view.width / rect.width, width: rect.width };
  });
}

async function expectSameCamera(page: Page, before: Awaited<ReturnType<typeof camera>>) {
  await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
  await expect.poll(async () => {
    const after = await camera(page);
    return Math.max(Math.abs(after.x - before.x) / before.scale, Math.abs(after.y - before.y) / before.scale,
      Math.abs(after.scale / before.scale - 1) * 1000);
  }, { timeout: 5000 }).toBeLessThan(1);
}

/* ---------- 본문 · 맞춰 보기 (브라우저 없이) ---------- */

const analysis = {
  analysisId: 'an_1', layers: [{ name: 'P', role: 'REFRIGERANT_PIPE' }],
  input: {
    floorCount: 4, floorHeightM: 3.6, branchHeightM: 3.2, indoorHeightM: 0, drawingId: 'd1', documentIds: ['doc1'], scope: { building: 'A', floors: ['3F'] }, unit: 'MM', scale: 100,
    floorHeights: [{ level: 2, floor: '2층', heightM: 3.1, source: 'MANUAL' }, { level: 3, floor: '3층', heightM: 4.2, source: 'COPIED' }],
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
  expect(b.floorHeights).toEqual(analysis.input.floorHeights);
  // 레이어 역할을 고쳐 다시 분석해도 지정은 함께 간다. 층 수를 비우면 뺀다
  const r = reanalysisBody(analysis, project, { layerRoles: { P: 'DRAIN_PIPE' }, floorCount: null });
  expect(r.layerRoles).toEqual({ P: 'DRAIN_PIPE' });
  expect(r.topologyHints?.links).toHaveLength(1);
  expect(r.floorCount).toBeUndefined();
  expect(r.floorHeightM).toBe(3.6);
  expect(r.floorHeights).toEqual(analysis.input.floorHeights);
  expect(a03Body(reanalysisBody(analysis, project, { floorHeights: [] })).floorHeights).toEqual([]);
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
  const riser = { ...rows[0], candidate: 'RISER-0123456789abcdef', floors: -3 };
  expect(groupSelected([riser], [riser])).toBe(true);
  expect(groupSelected([riser], [{ ...riser, floors: 0 }])).toBe(false);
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
  expect(linkScope(t, 'open:ROOF-1').options.has('open:ROOF-1')).toBe(true);
  other.holdReason = null;
  expect([...linkScope(t, 'done:ROOF-1').primary]).toEqual([1]);
});

test('연결 상대는 선택 계통과 유효한 좌표 및 층 차이 한도를 지킨다', () => {
  const t = brokenTopology();
  const f = t.fragments.findIndex(fr=>fr.systemKey==='PIPE-1');
  const i = t.fragments[f].terminals.findIndex(p=>p.kind==='OPEN');
  const roof = t.fragments.find(fr=>fr.systemKey==='ROOF-1')!;
  const outdoor = roof.units.find(p=>p.kind==='OUTDOOR')!;
  const pick = {kind:'terminal' as const,f,i};
  const scoped=linkScope(t,'open:ROOF-1');
  const partners=connectionPartners(scoped,'open:ROOF-1',new Set(),pick);
  expect(partners.length).toBeGreaterThan(0);
  expect(partners.every(p=>scoped.primary.has(p.ref.f))).toBe(true);
  expect(connectionPartners(scoped,'open:ROOF-1',new Set(),pick,500)).toHaveLength(0);
  t.fragments[f].terminals[i].level=1;
  outdoor.level=102;
  expect(connectionPartners(linkScope(t,''),'',new Set(),pick).some(p=>p.point.x===outdoor.x&&p.point.y===outdoor.y)).toBe(false);
  outdoor.level=2;
  t.fragments.push({...roof,terminals:[],pipes:[],indoorUnitCount:0,units:[{...outdoor}]});
  expect(connectionPartners(linkScope(t,''),'',new Set(),pick).some(p=>p.point.x===outdoor.x&&p.point.y===outdoor.y)).toBe(true);
  const other=t.fragments.find(fr=>fr.systemKey==='ROOF-2')!;
  other.units.push({...outdoor});
  expect(connectionPartners(linkScope(t,''),'',new Set(),pick).some(p=>p.point.x===outdoor.x&&p.point.y===outdoor.y)).toBe(false);
});

test('분기 없는 실외기와 열린 끝은 같은 접속 위치로 센다', () => {
  const t = brokenTopology();
  const roof = t.fragments[0];
  const end = roof.terminals[1], unit = roof.units[0];
  const scope = linkScope(t, '');
  const pick = { kind: 'terminal' as const, f: 3, i: 0 };
  const ownEnd = { kind: 'terminal' as const, f: 0, i: 1 };
  expect(connectionPartners(scope, '', new Set(), pick).filter(p => p.ref.f === 0)).toHaveLength(1);
  expect(connectionPartners(scope, '', new Set([`${unit.x}:${unit.y}`]), pick).some(p => p.ref.f === 0)).toBe(false);
  expect(connectionPartners(scope, '', new Set([`${end.x}:${end.y}`]), pick).some(p => p.ref.f === 0)).toBe(false);
  expect(connectionPartners(scope, '', new Set(), ownEnd).some(p => p.ref.f === 0)).toBe(false);
  roof.pipes.push({ points: [[end.x, end.y], [end.x + 100, end.y]] });
  expect(linkScope(t, '').aliases.has(`${unit.x}:${unit.y}`)).toBe(false);
});

test.describe('같은 층 연결 후보', () => {
  test.use({ baseURL: 'http://localhost:5175' });
  test.skip(!!process.env.PLAYWRIGHT_BASE_URL, '실제 모드 개발 서버에서 시험');

  async function show(page: Page, topology: Topology, topologyHints: TopologyHints | null = null, compare: boolean | 'duplicate' | 'missing' = false, review = false, suggestedInputs: Analysis['suggestedInputs'] = null) {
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
        })) : review ? [{ systemKey: 'ROOF-1', outdoorUnitTag: 'ROOF-1', indoorUnitCount: 0, segmentCount: 0 },
          { systemKey: 'DONE-1', outdoorUnitTag: 'DONE-1', indoorUnitCount: 3, segmentCount: 2 }] : [],
        systemKey: review ? new URL(req.url()).searchParams.get('systemKey') ?? 'ROOF-1' : null, reviewItems: [], suggestedInputs,
      } });
      return route.fulfill({ status: 404, json: {} });
    });
    await page.goto(compare ? '/#compare?p=pr-1' : '/#link?p=pr-1');
    const guide = page.getByRole('button', { name: '사용 가이드 닫기' });
    if (await guide.count()) await guide.click();
    return posted;
  }

  test('AI 조사 추천은 근거를 펼쳐 보고 직접 선택하면 지정으로 적용한다', async ({ page, isMobile }, testInfo) => {
    const t = brokenTopology();
    const roof = t.fragments[0], indoor = t.fragments[3];
    const a = roof.terminals.find((p) => p.kind === 'OPEN')!, b = indoor.terminals.find((p) => p.kind === 'OPEN')!;
    const link = { from: [a.x, a.y] as Point, to: [b.x, b.y] as Point, floors: -2, candidate: 'AGENT-1234567890abcdef' };
    roof.suggestions = [{ ...link, strong: false, reason: '검산된 연결', evidenceHandles: ['A1', 'B1'] }];
    const posted = await show(page, t, null, false, false, { investigation: {
      kind: 'LINKS', status: 'STOPPED', targetCount: 3, calls: 3, usd: 0.001, seconds: 10, unvisitedCount: 1,
      steps: [{ tool: 'diagram', fact: '계통도에서 소속을 확인했습니다.', ok: true }], stops: [],
      linkProposals: [{ candidate: link.candidate, evidence: ['원본 계통도 확인', '연결 검산 통과'] }],
    } });
    if (isMobile) await page.getByRole('button', { name: '추천 1' }).click();
    const card = page.locator('.lk-recommend-card');
    await expect(card.getByText('AI가 조사함')).toBeVisible();
    await expect(page.getByRole('button', { name: /추천 모두 잇기/ })).toHaveCount(0);
    await card.getByText('AI 조사 근거 보기').click();
    await expect(card.getByText('연결 검산 통과')).toBeVisible();
    await page.getByText('AI 조사 과정', { exact: true }).click();
    await expect(page.getByText('계통도에서 소속을 확인했습니다.')).toBeVisible();
    await expect(page.getByText('원본 근거를 직접 조회하지 못한 대상이 1곳 남았습니다.')).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath('investigation-link.png') });
    await card.getByRole('button', { name: '잇기', exact: true }).click();
    await expect(page.getByRole('button', { name: /적용.*새 분석 \(1\)/ })).toBeEnabled();
    await page.getByRole('button', { name: /적용.*새 분석/ }).click();
    await page.getByRole('dialog', { name: '배관 잇기 적용' }).getByRole('button', { name: '적용' }).click();
    await expect.poll(() => posted.length).toBe(1);
    expect(posted[0]).toMatchObject({ topologyHints: { links: [link] } });
  });

  test('기존 배관 접속 문구와 드레인 원문을 확인하고 기존 접속점은 이을 끝에서 제외한다', async ({ page }) => {
    const topology: Topology = {
      bounds: { minX: 0, minY: 0, maxX: 1000, maxY: 1000 }, unmatchedLinkHints: 0, unmatchedUnitHints: 0,
      fragments: [{ systemKey: 'PIPE-1', holdReason: 'DISCONNECTED', indoorUnitCount: 1,
        pipes: [{ points: [[100,100],[800,800]] }], units: [{ x: 800, y: 800, kind: 'INDOOR' }],
        terminals: [{ x: 100, y: 100, kind: 'EXISTING_PIPE' }, { x: 800, y: 800, kind: 'OPEN' }] }],
      pipeNotes: [{ id: 'note-1', handle: 'A1', text: '기존 냉매배관에서 분기', point: [130, 210], layer: 'NOTE',
        kind: 'EXISTING_CONNECTION', medium: 'REFRIGERANT', status: 'ATTACHED', terminal: [100, 100], systemKey: 'PIPE-1',
        globalCondition: false, reason: '기존 배관 구간 길이 확인 필요', source: 'CODE' },
      { id: 'note-2', handle: 'A2', text: '기존 드레인에 연결', point: [250, 300], layer: 'NOTE',
        kind: 'EXISTING_CONNECTION', medium: 'DRAIN', status: 'IGNORED', globalCondition: false,
        reason: '냉매 배관 접속에 반영하지 않는 문구입니다.', source: 'CODE' }],
    };
    await show(page, topology);
    await expect(page.getByRole('img', { name: '기존 배관에 접속', exact: true })).toBeVisible();
    await expect(page.locator('.tv-open.live')).toHaveCount(1);
    await page.locator('.lk-note-box summary').click();
    await expect(page.getByRole('button', { name: '기존 드레인에 연결 원문 위치 보기' })).toContainText('드레인 / 기존 배관에 접속');
    await expect(page.getByRole('button', { name: '기존 드레인에 연결 원문 위치 보기' })).toContainText('냉매 배관 접속에 반영하지 않는 문구입니다.');
    await page.getByRole('button', { name: '기존 냉매배관에서 분기 원문 위치 보기' }).click();
    await expect(page.locator('.lk-step')).toContainText('기존 냉매배관에서 분기');
    await expect(page.locator('.lk-step')).toContainText('원문 (130, 210 mm)');
    await expect(page.locator('.lk-step')).toContainText('접속 (100, 100 mm)');
    await expect(page.getByRole('img', { name: '도면 원문 위치' })).toBeVisible();
    await expect(page.locator('.lk-step')).toContainText('기존 배관 구간 길이 확인 필요');
    await page.getByRole('button', { name: '확대', exact: true }).click();
    const before = await camera(page);
    await page.locator('.lk-step').getByRole('button', { name: '닫기', exact: true }).click();
    await expect(page.getByRole('img', { name: '도면 원문 위치' })).toHaveCount(0);
    await expectSameCamera(page, before);
  });

  test('배관 잇기는 설치와 철거 평면을 구분하고 선택한 층의 배관만 강조한다', async ({ page }) => {
    const topology: Topology = {
      bounds: { minX: 0, minY: 0, maxX: 3000, maxY: 1000 },
      unmatchedLinkHints: 0, unmatchedUnitHints: 0,
      floorRegions: [
        { id: 'floor-1', floor: '1층', label: '1층 (설치)', purpose: 'INSTALLATION', outline: [[0,0],[900,0],[900,1000],[0,1000]] },
        { id: 'floor-old', floor: '1층', label: '1층 (철거)', purpose: 'DEMOLITION', outline: [[1000,0],[1900,0],[1900,1000],[1000,1000]] },
        { id: 'floor-2', floor: '2층', label: '2층', purpose: 'INSTALLATION', outline: [[2000,0],[2900,0],[2900,1000],[2000,1000]] },
      ],
      fragments: [{ systemKey: 'PIPE-1', holdReason: 'NO_OUTDOOR', indoorUnitCount: 1,
        pipes: [{ points: [[200,200],[600,600]] }, { points: [[2100,200],[2600,600]] },
          { points: [[3000,200],[3000,600]] }], terminals: [], units: [{ x: 2100, y: 200, kind: 'INDOOR' }] },
        { systemKey:'DONE-1',holdReason:null,indoorUnitCount:1,pipes:[],terminals:[],
          units:[{x:200,y:200,kind:'OUTDOOR'},{x:2200,y:200,kind:'OUTDOOR'}] }],
    };
    await show(page, topology);
    const picker = page.getByRole('group', { name: '도면 층 선택' });
    await expect(picker.getByRole('button')).toHaveText(['전체','1층 (설치)','1층 (철거)','2층','층 확인 필요']);
    const pipes = page.locator('.tv-pipe');
    await picker.getByRole('button', { name: '1층 (설치)', exact: true }).click();
    await expect(pipes.nth(0)).toHaveAttribute('opacity','1');
    await expect(pipes.nth(1)).toHaveAttribute('opacity','0.18');
    await expect(page.locator('.tv-unit.k-OUTDOOR').first()).toHaveCSS('opacity','1');
    await expect(page.locator('.tv-unit.k-OUTDOOR').nth(1)).toHaveCSS('opacity','0.18');
    await picker.getByRole('button', { name: '층 확인 필요', exact: true }).click();
    await expect(pipes.nth(2)).toHaveAttribute('opacity','1');
    await picker.getByRole('button', { name: '전체', exact: true }).click();
    await expect(pipes.nth(0)).toHaveAttribute('opacity','1');
    await expect(pipes.nth(1)).toHaveAttribute('opacity','1');
  });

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

  test('층간 추천을 한 번 눌러 지정하고 되돌린 뒤 층 선택 없이 적용한다', async ({ page, isMobile }, testInfo) => {
    const t = brokenTopology();
    const roof = t.fragments[0], indoor = t.fragments[3];
    const a = roof.terminals.find((p) => p.kind === 'OPEN')!;
    const b = indoor.terminals.find((p) => p.kind === 'OPEN')!;
    const link = { from: [a.x, a.y] as Point, to: [b.x, b.y] as Point, floors: -3, candidate: 'RISER-1234567890abcdef' };
    roof.suggestions = [{ ...link, fromLabel: '옥상 실외기 A', toLabel: '2층 실내기 14대', strong: true,
      reason: '계통도와 이름표의 소속이 같습니다.', evidence: [[a.x + 1000, a.y + 1000], [a.x + 1001, a.y + 1000]],
      evidenceLabels: ['A 실외기 1대', 'A 실외기 1대'], evidenceHandles: ['123A', '123B'] }];
    const posted = await show(page, t);
    if (isMobile) await page.getByRole('button', { name: '추천 1' }).click();
    const card = page.locator('.lk-recommend-card');
    await expect(card).toContainText('옥상 실외기 A');
    await card.getByText('원본 개체 2개').click();
    await expect(card.getByText('123A')).toBeVisible();
    await card.getByRole('button', { name: /근거 위치 보기/ }).click();
    await expect(page.locator('.tv-evidence')).toHaveText('A 실외기 1대 × 2');
    if (isMobile) await page.getByRole('button', { name: '추천 1' }).click();
    await card.getByRole('button', { name: /옥상 실외기 A/ }).click();
    await expect(page.locator('.tv-preview .tv-link')).toBeVisible();
    for (const end of await page.locator('.tv-preview circle').all()) await expect(end).toBeInViewport({ ratio: 1 });
    await page.screenshot({ path: testInfo.outputPath('recommendation.png') });
    await page.locator('.lk-step').getByRole('button', { name: '잇기', exact: true }).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await expect(page.getByRole('button', { name: /적용.*새 분석 \(1\)/ })).toBeEnabled();
    await page.getByRole('button', { name: '되돌리기' }).click();
    await expect(page.getByRole('button', { name: /적용.*새 분석 \(0\)/ })).toBeDisabled();
    if (isMobile) await page.getByRole('button', { name: '추천 1' }).click();
    await card.getByRole('button', { name: '잇기', exact: true }).click();
    await page.getByRole('button', { name: /적용.*새 분석/ }).click();
    await page.getByRole('dialog', { name: '배관 잇기 적용' }).getByRole('button', { name: '적용' }).click();
    await expect.poll(() => posted.length).toBe(1);
    expect(posted[0]).toMatchObject({ topologyHints: { links: [link] } });
  });

  test('적용 결과를 연결별로 보여 주고 이름과 위치를 유지한다', async ({ page, isMobile }, testInfo) => {
    const t = brokenTopology();
    const links = [0, 1, 2].map((i) => ({ from: [i, 1] as Point, to: [i, 2] as Point, floors: -2 }));
    t.fragments[0].holdReason = null;
    t.fragments[0].appliedLinks = [{ ...links[0], fromLabel: '옥상 실외기 A', toLabel: '2층 실내기 5대' }];
    t.fragments[1].appliedLinks = [{ ...links[1], fromLabel: '옥상 실외기 B', toLabel: '3층 실내기 2대' }];
    t.unmatchedLinkHints = 1;
    await show(page, t, { links, units: [] });
    if (isMobile) await page.getByRole('button', { name: '지정 3' }).click();
    const saved = page.locator('.lk-saved');
    await expect(saved.nth(0)).toContainText('완성');
    await expect(saved.nth(0)).toContainText('2층 실내기 5대');
    await expect(saved.nth(1)).toContainText('이어졌지만 아직 미완성');
    await expect(saved.nth(2)).toContainText('자리를 찾지 못함');
    await page.screenshot({ path: testInfo.outputPath('applied-results.png') });
    await saved.nth(0).click();
    await expect(page.locator('.tv-ring')).toHaveCount(2);
  });

  test('같은 실외기의 추천 대안은 서로 다른 좌표여도 하나만 지정한다', async ({ page, isMobile }) => {
    const t = brokenTopology();
    const choiceGroup = 'RISER-1234567890abcded';
    t.fragments[0].suggestions = [
      { from: [1000, 2000], to: [3000, 2000], floors: -2, candidate: 'RISER-1234567890abcdef', choiceGroup, strong: false },
      { from: [1100, 2100], to: [3100, 2100], floors: -2, candidate: 'RISER-1234567890abcdee', choiceGroup, strong: false },
    ];
    await show(page, t);
    if (isMobile) await page.getByRole('button', { name: '추천 2' }).click();
    await page.locator('.lk-recommend-card').first().getByRole('button', { name: '잇기', exact: true }).click();
    if (isMobile) await page.getByRole('button', { name: '추천 1' }).click();
    const alternative = page.locator('.lk-recommend-card');
    await expect(alternative).toContainText('같은 실외기의 다른 연결');
    await expect(alternative.getByRole('button', { name: '잇기', exact: true })).toBeDisabled();
    if (isMobile) await page.getByRole('button', { name: '지정 1' }).click();
    await page.getByRole('button', { name: '되돌리기' }).click();
    if (isMobile) await page.getByRole('button', { name: '추천 2' }).click();
    await expect(page.locator('.lk-recommend-card').last().getByRole('button', { name: '잇기', exact: true })).toBeEnabled();
  });

  test('추천 모두 잇기는 근거가 강한 후보만 담고 약한 추천을 다음에 보여 준다', async ({ page, isMobile }) => {
    const t = brokenTopology();
    const links = [
      { from: [1000, 2000], to: [1050, 2000], floors: 0, candidate: 'GAP-1234567890abcdef', strong: true },
      { from: [1100, 2100], to: [1150, 2100], floors: 0, candidate: 'CONTACT-1234567890abcdef', strong: true },
      { from: [2000, 2200], to: [3000, 2200], floors: -2, candidate: 'RISER-1234567890abcdef', strong: false },
    ];
    t.fragments[0].suggestions = links;
    const posted = await show(page, t);
    if (isMobile) await page.getByRole('button', { name: '추천 3' }).click();
    await page.getByRole('button', { name: '추천 모두 잇기 (2)' }).click();
    await expect(page.getByRole('button', { name: /적용.*새 분석 \(2\)/ })).toBeEnabled();
    await expect(page.locator('.tv-preview .tv-link')).toHaveCount(1);
    await page.getByRole('button', { name: /적용.*새 분석/ }).click();
    await page.getByRole('dialog', { name: '배관 잇기 적용' }).getByRole('button', { name: '적용' }).click();
    await expect.poll(() => posted.length).toBe(1);
    expect((posted[0] as { topologyHints: TopologyHints }).topologyHints.links.map(l => l.candidate)).toEqual(links.slice(0,2).map(l => l.candidate));
    expect(posted[0]).toMatchObject({ floorHeights: analysis.input.floorHeights, branchHeightM: 3.2, indoorHeightM: 0 });
  });

  test('실외기만 있는 계통 안내의 바로가기와 닫기를 분석별로 기억한다', async ({ page }, testInfo) => {
    const t = brokenTopology();
    await show(page, t, null, false, true);
    await page.goto('/#review?p=pr-1');
    const guide = page.getByRole('region', { name: '배관 잇기 안내' });
    await expect(guide).toContainText('실외기만 보입니다');
    await page.getByLabel('계통 선택').selectOption('DONE-1');
    await expect(guide).toHaveCount(0);
    await page.getByLabel('계통 선택').selectOption('ROOF-1');
    await expect(guide).toContainText('실외기만 보입니다');
    await page.screenshot({ path: testInfo.outputPath('link-guidance.png') });
    await guide.getByRole('button', { name: '배관 잇기' }).click();
    await expect(page.getByLabel('작업 계통')).toHaveValue('open:ROOF-1');
    await page.goto('/#review?p=pr-1');
    await guide.getByRole('button', { name: '닫기' }).click();
    await page.reload();
    await expect(guide).toHaveCount(0);
    await page.getByLabel('계통 선택').selectOption('DONE-1');
    await expect(guide).toHaveCount(0);
  });

  test('미확인 묶음으로 바로가면 해당 묶음이 선택된 상태에서 잇는다', async ({ page }) => {
    await show(page, brokenTopology(), null, false, true);
    await page.goto('/#review?p=pr-1');
    await page.goto('/#link?p=pr-1&system=PIPE-1');
    await expect(page.getByLabel('작업 계통')).toHaveValue('open:PIPE-1');
    await page.locator('.tv-svg').getByRole('button', { name: 'PIPE-1 열린 끝' }).press('Enter');
    await expect(page.locator('.tv-svg').getByRole('button', { name: 'ROOF-1 실외기' })).toHaveCount(1);
    await expect(page.locator('.tv-svg').getByRole('button', { name: 'ROOF-1 열린 끝' })).toHaveCount(1);
  });

  test('직접 잇기에서 두 층을 알면 층 선택 없이 지정한다', async ({ page }, testInfo) => {
    const t = brokenTopology();
    const indoor = t.fragments.find(f => f.systemKey === 'PIPE-1')!;
    const roof = t.fragments.find(f => f.systemKey === 'ROOF-1')!;
    indoor.terminals.forEach(p => { p.floor = '2층'; p.level = 2; });
    roof.terminals.forEach(p => { p.floor = '옥상'; p.level = 5; });
    roof.units.forEach(p => { p.floor = '옥상'; p.level = 5; });
    const posted = await show(page, t);
    const svg = page.locator('.tv-svg');
    await svg.getByRole('button', { name: 'PIPE-1 열린 끝' }).press('Enter');
    await expect(page.locator('.tv-rank')).toHaveCount(3);
    await page.screenshot({ path: testInfo.outputPath('manual-partners.png') });
    await svg.getByRole('button', { name: 'ROOF-1 실외기' }).press('Enter');
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await page.getByRole('button', { name: /적용.*새 분석 \(1\)/ }).click();
    await page.getByRole('dialog', { name: '배관 잇기 적용' }).getByRole('button', { name: '적용' }).click();
    await expect.poll(() => posted.length).toBe(1);
    expect(posted[0]).toMatchObject({ topologyHints: { links: [{ floors: 3 }] } });
  });

  test('도면에서 확인된 층만 선택하고 없는 층은 직접 입력한다', async ({ page }) => {
    const t = brokenTopology();
    t.floorRegions = [
      { id: 'b1', floor: '지하1층', label: '지하1층', level: 1, purpose: 'INSTALLATION', outline: [[0,0],[1,0],[1,1],[0,1]] },
      { id: 'rf', floor: '옥상', label: '옥상', level: 6, purpose: 'INSTALLATION', outline: [[2,0],[3,0],[3,1],[2,1]] },
      { id: 'unknown', floor: '층 확인 필요', label: '층 확인 필요', level: 7, purpose: 'UNKNOWN', outline: [[4,0],[5,0],[5,1],[4,1]] },
    ];
    const posted = await show(page, t);
    const svg = page.locator('.tv-svg');
    await svg.getByRole('button', { name: 'PIPE-1 열린 끝' }).press('Enter');
    await svg.getByRole('button', { name: 'ROOF-1 실외기' }).press('Enter');
    const dialog = page.getByRole('dialog', { name: '배관이 있는 층' });
    const from = dialog.getByRole('combobox', { name:'출발 층', exact:true });
    await expect(from.locator('option')).toHaveText(['층 선택', '옥상', '지하1층', '직접 입력']);
    await from.selectOption('manual');
    await dialog.getByLabel('출발 층 직접 입력').fill('B2');
    await dialog.getByRole('combobox', { name:'도착 층', exact:true }).selectOption('6');
    await dialog.getByRole('button', { name: '잇기' }).click();
    await page.getByRole('button', { name: /적용.*새 분석 \(1\)/ }).click();
    await page.getByRole('dialog', { name: '배관 잇기 적용' }).getByRole('button', { name: '적용' }).click();
    await expect.poll(() => posted.length).toBe(1);
    expect(posted[0]).toMatchObject({ topologyHints: { links: [{ floors: 6 }] } });
  });

  test('두 층을 직접 입력해도 도면의 층 번호를 우선한다', async ({ page }) => {
    const t = brokenTopology();
    t.floorRegions = [
      { id: 'f1', floor: '1층', label: '1층', level: 1, purpose: 'INSTALLATION', outline: [[0,0],[1,0],[1,1],[0,1]] },
      { id: 'f3', floor: '3층', label: '3층', level: 2, purpose: 'INSTALLATION', outline: [[2,0],[3,0],[3,1],[2,1]] },
    ];
    const posted = await show(page, t);
    const svg = page.locator('.tv-svg');
    await svg.getByRole('button', { name: 'PIPE-1 열린 끝' }).press('Enter');
    await svg.getByRole('button', { name: 'ROOF-1 실외기' }).press('Enter');
    const dialog = page.getByRole('dialog', { name: '배관이 있는 층' });
    await dialog.getByRole('combobox', { name:'출발 층', exact:true }).selectOption('manual');
    await dialog.getByRole('combobox', { name:'도착 층', exact:true }).selectOption('manual');
    await expect(dialog.getByText('직접 입력한 층과 도면 층 번호의 관계를 확인할 수 없습니다.')).toHaveCount(0);
    await dialog.getByLabel('출발 층 직접 입력').fill('1층');
    await dialog.getByLabel('도착 층 직접 입력').fill('2층');
    await expect(dialog.getByText('직접 입력한 층과 도면 층 번호의 관계를 확인할 수 없습니다.')).toBeVisible();
    await expect(dialog.getByRole('button', { name: '잇기' })).toBeDisabled();
    await dialog.getByLabel('도착 층 직접 입력').fill('3층');
    await dialog.getByRole('button', { name: '잇기' }).click();
    await page.getByRole('button', { name: /적용.*새 분석 \(1\)/ }).click();
    await page.getByRole('dialog', { name: '배관 잇기 적용' }).getByRole('button', { name: '적용' }).click();
    await expect.poll(() => posted.length).toBe(1);
    expect(posted[0]).toMatchObject({ topologyHints: { links: [{ floors: 1 }] } });
  });

  test('작업 계통에 연결 상대가 없으면 출발 끝을 유지하고 전체 계통에서 찾는다', async ({ page, isMobile }) => {
    const t: Topology = { bounds: {minX:0,minY:0,maxX:1000,maxY:1000}, unmatchedLinkHints:0, unmatchedUnitHints:0,
      fragments: [
        { systemKey:'ODU-A', holdReason:'DISCONNECTED', indoorUnitCount:0, pipes:[],
          terminals:[{x:100,y:100,kind:'OPEN',floor:'옥상',level:5}], units:[{x:150,y:100,kind:'OUTDOOR',floor:'옥상',level:5}] },
        { systemKey:'PIPE-A', holdReason:'NO_OUTDOOR', indoorUnitCount:0, pipes:[], units:[],
          terminals:[{x:500,y:500,kind:'OPEN',floor:'4층',level:4}] },
        { systemKey:'PIPE-B', holdReason:'NO_OUTDOOR', indoorUnitCount:1, pipes:[], units:[],
          terminals:[{x:900,y:900,kind:'OPEN',floor:'3층',level:3}] },
      ] };
    const hints: TopologyHints = { links:[{from:[100,100],to:[150,100],floors:0}], units:[] };
    const posted = await show(page, t, hints);
    await page.getByLabel('작업 계통').selectOption('open:ODU-A');
    await page.getByRole('button', { name: '확대', exact: true }).click();
    await page.getByRole('button', { name: '확대', exact: true }).click();
    const before = await camera(page);
    await page.locator('.tv-svg').getByRole('button', { name:'PIPE-A 열린 끝' }).press('Enter');
    const step = page.locator('.lk-step');
    await expect(step).toContainText('현재 작업 계통에 이을 수 있는 상대가 없습니다');
    await expect(step).not.toContainText('진하게 표시된 끝이나 실외기를 누르세요');
    await step.getByRole('button', { name:'전체 계통에서 상대 찾기' }).click();
    await expectSameCamera(page, before);
    await expect(page.getByLabel('작업 계통')).toHaveValue('');
    await expect(step).toContainText('PIPE-A의 끝을 골랐습니다');
    await expect(step).toContainText('이을 수 있는 상대가 1곳');
    await step.getByRole('button',{name:/3층 PIPE-B 배관 끝 위치 보기/}).click();
    const target = page.locator('.tv-svg').getByRole('button',{name:'PIPE-B 열린 끝'});
    if (isMobile) await target.tap(); else await target.click();
    await page.getByRole('button',{name:/적용.*새 분석 \(2\)/}).click();
    await page.getByRole('dialog',{name:'배관 잇기 적용'}).getByRole('button',{name:'적용'}).click();
    await expect.poll(()=>posted.length).toBe(1);
    expect(posted[0]).toMatchObject({topologyHints:{links:[hints.links[0],{from:[500,500],to:[900,900],floors:-1}]}});
  });

  test('추천 양끝 도구가 층 목록과 겹치지 않고 잇기 다음 추천 및 취소가 확대를 유지한다', async ({ page, isMobile }) => {
    if (isMobile) await page.setViewportSize({ width: 360, height: 640 });
    const t = brokenTopology();
    const { minX, minY, maxX, maxY } = t.bounds;
    const mid = (minY + maxY) / 2;
    t.floorRegions = [
      { id: 'floor', floor: '1층', label: '1층', level: 1, purpose: 'INSTALLATION', outline: [[minX,minY],[maxX,minY],[maxX,mid],[minX,mid]] },
      { id: 'roof', floor: '옥상', label: '옥상', level: 2, purpose: 'INSTALLATION', outline: [[minX,mid],[maxX,mid],[maxX,maxY],[minX,maxY]] },
    ];
    for (const i of [0, 1]) {
      const from = t.fragments[i].terminals.find(p => p.kind === 'OPEN')!;
      const to = t.fragments[i + 3].terminals.find(p => p.kind === 'OPEN')!;
      t.fragments[i].suggestions = [{ from: [from.x, from.y], to: [to.x, to.y], floors: -1,
        candidate: `RISER-1234567890abcde${i}`, strong: true, fromLabel: `옥상 실외기 ${i+1}`, toLabel: `1층 실내기 ${i+1}` }];
    }
    await show(page, t);
    if (isMobile) await page.getByRole('button', { name: '추천 2' }).click();
    await page.locator('.lk-recommend-card').first().getByRole('button', { name: /옥상 실외기 1/ }).click();
    const tools = page.locator('.tv-tools');
    const start = tools.getByRole('button', { name: '출발 끝 확대', exact: true });
    const end = tools.getByRole('button', { name: '도착 끝 확대', exact: true });
    await expect(start).toBeVisible({ timeout: 3000 });
    await expect(end).toBeVisible();
    const floor = (await page.locator('.floor-picker').boundingBox())!;
    const first = (await start.boundingBox())!;
    const last = (await end.boundingBox())!;
    const drawing = (await page.locator('.tv').boundingBox())!;
    expect(first.y).toBeGreaterThanOrEqual(floor.y + floor.height - 1);
    expect(last.y + last.height).toBeLessThanOrEqual(drawing.y + drawing.height + 1);
    await start.click();
    const startCamera = await camera(page);
    await end.click();
    const endCamera = await camera(page);
    expect(Math.hypot(startCamera.x - endCamera.x, startCamera.y - endCamera.y)).toBeGreaterThan(1000);
    await tools.getByRole('button', { name: '확대', exact: true }).click();
    const before = await camera(page);
    await page.locator('.lk-step').getByRole('button', { name: '잇기', exact: true }).click();
    await expect(page.locator('.lk-step')).toContainText('옥상 실외기 2');
    await expectSameCamera(page, before);
    await page.locator('.lk-step').getByRole('button', { name: '취소', exact: true }).click();
    await expectSameCamera(page, before);
    await page.locator('.tv-svg').getByRole('button', { name: 'PIPE-3 열린 끝' }).press('Enter');
    await expect(page.locator('.lk-step')).toContainText('끝을 골랐습니다');
    await expectSameCamera(page, before);
    await page.locator('.lk-step').getByRole('button', { name: '취소 (Esc)' }).click();
    if (isMobile) await page.getByRole('button', { name: '지정 1' }).click();
    await page.getByRole('button', { name: '되돌리기' }).click();
    if (isMobile) await page.locator('.lk-tabs').getByRole('button', { name: '도면' }).click();
    await expectSameCamera(page, before);
    await expect(page.getByRole('button', { name: /적용.*새 분석 \(0\)/ })).toBeDisabled();
    if (isMobile) {
      await page.setViewportSize({ width: 640, height: 360 });
      await expectSameCamera(page, before);
      await page.getByRole('button', { name: '전체 보기', exact: true }).click();
      await page.locator('.tv-svg').getByRole('button', { name: 'PIPE-1 열린 끝' }).tap();
      await expect(page.locator('.lk-step')).toContainText('PIPE-1의 끝을 골랐습니다');
    }
  });

  test('PC 좌우 패널은 독립적으로 접히며 전용 버튼 공간과 실제 도면 배율을 유지한다', async ({ page, isMobile }) => {
    test.skip(isMobile, 'PC는 좌우 패널, 휴대폰은 기존 탭 사용');
    await page.setViewportSize({ width: 1440, height: 900 });
    await show(page, brokenTopology());
    const left = page.locator('.lk-left-toggle');
    const right = page.locator('.lk-right-toggle');
    const leftPanel = page.locator('.lk-list');
    const rightPanel = page.locator('.lk-hints');
    const drawing = page.locator('.lk-draw');
    await expect(left).toBeVisible({ timeout: 3000 });
    await expect(right).toBeVisible();
    const l = (await leftPanel.boundingBox())!, r = (await rightPanel.boundingBox())!;
    const d = (await drawing.boundingBox())!, lt = (await left.boundingBox())!, rt = (await right.boundingBox())!;
    expect(lt.x).toBeGreaterThan(l.x + l.width);
    expect(lt.x + lt.width).toBeLessThan(d.x);
    expect(rt.x).toBeGreaterThan(d.x + d.width);
    expect(rt.x + rt.width).toBeLessThan(r.x);
    await expect(left).toHaveAttribute('aria-expanded', 'true');
    await expect(right).toHaveAttribute('aria-expanded', 'true');
    await expect(left.locator('use')).toHaveAttribute('href', '#i-left');
    await expect(right.locator('use')).toHaveAttribute('href', '#i-right');
    await page.getByRole('button', { name: '확대', exact: true }).click();
    await page.getByRole('button', { name: '확대', exact: true }).click();
    const before = await camera(page);
    await left.click();
    await expect(leftPanel).toBeHidden();
    await expect(rightPanel).toBeVisible();
    await expect(left).toHaveAttribute('aria-expanded', 'false');
    await expect(left.locator('use')).toHaveAttribute('href', '#i-right');
    await expectSameCamera(page, before);
    const one = await camera(page);
    expect(one.width).toBeGreaterThan(before.width + 100);
    await right.click();
    await expect(rightPanel).toBeHidden();
    await expect(right.locator('use')).toHaveAttribute('href', '#i-left');
    await expectSameCamera(page, before);
    const both = await camera(page);
    expect(both.width).toBeGreaterThan(one.width + 100);
    await left.click();
    await expect(leftPanel).toBeVisible();
    await expect(rightPanel).toBeHidden();
    await expectSameCamera(page, before);
    expect((await camera(page)).width).toBeGreaterThan(before.width + 100);
    await page.locator('.top .themeb').click();
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
    await expect(left).toBeVisible();
    await expect(right).toBeVisible();
    await right.click();
    await expect(rightPanel).toBeVisible();
    await expectSameCamera(page, before);
    expect((await camera(page)).width).toBeCloseTo(before.width, 0);
  });

  test('넓고 낮은 도면에서도 전체 맞춤과 확대 한도의 조작 방향을 유지한다', async ({ page, isMobile }) => {
    test.skip(isMobile, 'PC 좌우 패널 전환 시험');
    await page.setViewportSize({ width: 1800, height: 520 });
    const t: Topology = { bounds: { minX: 0, minY: 0, maxX: 1000, maxY: 1000 }, unmatchedLinkHints: 0, unmatchedUnitHints: 0,
      fragments: [{ systemKey: 'SYS', holdReason: null, indoorUnitCount: 1, pipes: [{ points: [[0,0],[1000,1000]] }],
        terminals: [], units: [] }] };
    await show(page, t);
    const left = page.locator('.lk-left-toggle'), right = page.locator('.lk-right-toggle');
    const zoomIn = page.getByRole('button', { name: '확대', exact: true });
    const zoomOut = page.getByRole('button', { name: '축소', exact: true });
    for (let i = 0; i < 35; i++) await zoomOut.click();
    const zoomedOut = await camera(page);
    await left.click();
    await right.click();
    await expectSameCamera(page, zoomedOut);
    await zoomOut.click();
    expect((await camera(page)).scale).toBeGreaterThanOrEqual(zoomedOut.scale - 0.001);
    await page.getByRole('button', { name: '전체 보기', exact: true }).click();
    const view = await page.locator('.tv-svg').evaluate((svg: SVGSVGElement) => {
      const v = svg.viewBox.baseVal;
      return { x: v.x, y: v.y, right: v.x + v.width, bottom: v.y + v.height };
    });
    expect(view.x).toBeLessThanOrEqual(0);
    expect(view.y).toBeLessThanOrEqual(0);
    expect(view.right).toBeGreaterThanOrEqual(1000);
    expect(view.bottom).toBeGreaterThanOrEqual(1000);
    for (let i = 0; i < 35; i++) await zoomIn.click();
    const zoomedIn = await camera(page);
    await left.click();
    await right.click();
    await expectSameCamera(page, zoomedIn);
    await zoomIn.click();
    expect((await camera(page)).scale).toBeLessThanOrEqual(zoomedIn.scale + 0.000001);
  });

  test('전체 계통에 다른 상대가 없으면 연결하라고 안내하지 않는다', async ({ page }) => {
    const t = brokenTopology();
    const source = t.fragments.find(f=>f.systemKey==='PIPE-1')!;
    source.terminals = source.terminals.filter(p=>p.kind==='OPEN').slice(0,1);
    t.fragments = [source];
    const point = source.terminals[0];
    t.fragments.push({...source, systemKey:'PIPE-DUP', terminals:[{...point}]});
    const scope = linkScope(t,'');
    expect(connectionPartners(scope,'',new Set(),{kind:'terminal',f:0,i:0})).toHaveLength(0);
    await show(page,t);
    await expect(page.locator('.lk-step')).toContainText('현재 이을 수 있는 다른 열린 끝이나 실외기가 없습니다');
    await expect(page.locator('.lk-view .vh')).not.toContainText('배관 끝을 직접 이을 수 있습니다');
    await page.locator('.tv-svg').getByRole('button',{name:'PIPE-1 열린 끝'}).press('Enter');
    const step = page.locator('.lk-step');
    await expect(step).toContainText('현재 이을 수 있는 다른 열린 끝이나 실외기가 없습니다');
    await expect(step.getByRole('button',{name:'전체 계통에서 상대 찾기'})).toHaveCount(0);
    await expect(step.getByRole('button',{name:'취소 (Esc)'})).toBeVisible();
  });

  test('열린 끝과 종류 미확인 장비가 없으면 첫 선택을 안내하지 않고 지정 목록을 열 수 있다', async ({page, isMobile}) => {
    const t = brokenTopology();
    t.fragments = t.fragments.filter(f=>f.holdReason===null);
    await show(page,t,{ links: [{ from:[0,0],to:[1,1],floors:0 }], units:[] });
    const step = page.locator('.lk-step');
    await expect(step).toContainText('현재 선택할 수 있는 열린 끝이 없습니다');
    await expect(step).not.toContainText('빨간 점을 누르세요');
    await expect(page.locator('.tv-svg [data-pick]')).toHaveCount(0);
    await page.getByRole('button', { name: '확대', exact: true }).click();
    const before = await camera(page);
    if (!isMobile) {
      await page.locator('.lk-right-toggle').click();
      await expect(page.locator('.lk-hints')).toBeHidden();
      await expectSameCamera(page, before);
    }
    await step.getByRole('button', { name: '지정한 목록 보기' }).click();
    await expect(page.locator('.lk-hints')).toBeVisible();
    if (isMobile) await page.locator('.lk-tabs').getByRole('button', { name: '도면' }).click();
    await expectSameCamera(page, before);
  });

  test('연결 한도를 채웠으면 처음부터 지정 한도를 안내한다', async ({page}) => {
    const t = brokenTopology();
    await show(page, t, {links: Array.from({length: 500}, (_, i) => ({from:[i,1],to:[i,2],floors:0})), units:[]});
    const step = page.locator('.lk-step');
    await expect(step).toContainText('배관 연결은 500곳까지 지정할 수 있습니다.');
    await expect(step).not.toContainText('전체 계통의 상대');
  });

  test('기존 연결 499개를 보존하고 두 곳짜리 접속을 거부한다', async ({ page, isMobile }) => {
    const t = brokenTopology();
    t.fragments[0].suggestions = links;
    const posted = await show(page, t, {
      links: Array.from({ length: 499 }, (_, i) => ({ from: [i, 1], to: [i, 2], floors: 0 })), units: [],
    });
    await page.getByLabel('작업 계통').selectOption('open:ROOF-1');
    if (isMobile) await page.getByRole('button', { name: '추천 1' }).click();
    await expect(page.getByRole('button', { name: '잇기', exact: true })).toBeDisabled();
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
    const dialog = page.getByRole('dialog', { name: '배관이 있는 층' });
    await expect(dialog).toContainText('완성된 계통');
    await dialog.getByLabel('출발 층').fill('1'); await dialog.getByLabel('도착 층').fill('1');
    const apply = dialog.getByRole('button', { name: '잇기' });
    if (isMobile) await apply.tap(); else await apply.click();
    await expect(page.getByRole('button', { name: /적용.*새 분석 \(1\)/ })).toBeEnabled();
    await svg.getByRole('button', { name: 'PIPE-2 열린 끝' }).press('Enter');
    await expect(done).toHaveCount(0);
    await svg.getByRole('button', { name: 'ROOF-1 실외기' }).press('Enter');
    await expect(dialog).toContainText('ROOF-1');
  });

  test('실내기 0대 묶음에서도 실외기 접속을 함께 선택하고 취소한 뒤 적용한다', async ({ page, isMobile }) => {
    const topology = brokenTopology();
    const fragment = { ...topology.fragments[0], indoorUnitCount: 0, suggestions: links };
    const posted = await show(page, { ...topology, fragments: [fragment] });
    if (isMobile) await page.getByRole('button', { name: /추천 1/ }).click();
    const choose = page.getByRole('button', { name: '잇기', exact: true });
    await expect(page.getByText(/10.967 mm/).first()).toBeVisible();
    await choose.click();
    await page.getByRole('button', { name: '되돌리기' }).click();
    if (isMobile) await page.getByRole('button', { name: '추천 1' }).click();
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

  test('해제한 자동 연결을 추천으로 복구하면 적용 개수는 한 곳으로 표시한다', async ({ page, isMobile }) => {
    const t = brokenTopology();
    const auto = { id: 'AUTO-1234567890abcdef', from: [1000, 2000] as Point, to: [3500, 2000] as Point,
      floors: -2, reason: '계통도와 이름표의 소속이 같습니다.', handles: ['A', 'B'] };
    const recommendation = { from: auto.from, to: auto.to, floors: auto.floors, candidate: 'RISER-1234567890abcdef', strong: true };
    t.fragments[0].excludedAutomaticLinks = [auto];
    t.fragments[0].suggestions = [recommendation];
    const posted = await show(page, t, { links: [], units: [], excludedAutoLinks: [auto.id] });
    if (isMobile) await page.getByRole('button', { name: '추천 1' }).click();
    await page.locator('.lk-recommend-card').getByRole('button', { name: '잇기', exact: true }).click();
    await page.getByRole('button', { name: /적용.*새 분석 \(1\)/ }).click();
    const dialog = page.getByRole('dialog', { name: '배관 잇기 적용' });
    await expect(dialog).toContainText('이은 곳 1개, 실외기 및 장비 지정 0개, 자동 연결 해제 0개');
    await dialog.getByRole('button', { name: '적용' }).click();
    await expect.poll(() => posted.length).toBe(1);
    expect(posted[0]).toMatchObject({ topologyHints: { links: [{ from: auto.from, to: auto.to, floors: auto.floors,
      candidate: recommendation.candidate }], excludedAutoLinks: [auto.id] } });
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
    const dialog = page.getByRole('dialog', { name: '배관이 있는 층' });
    await expect(dialog).toContainText('ROOF-1');
    await dialog.getByLabel('출발 층').fill('1'); await dialog.getByLabel('도착 층').fill('2');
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
    await expect(page.locator('.lk-hints')).toContainText('ROOF-1');
    await expect(page.locator('.lk-hints')).toContainText('PIPE-8');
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
    await expect(step).toContainText('진하게 표시된 끝이나 실외기를 누르세요.');
    await page.keyboard.press('Escape');
    await expect(step).toContainText('빨간 점을 누르세요. 빨간 점은 아직 이어지지 않은 배관 끝입니다.');
    // 범례(aria-hidden)는 그림의 일곱 모양을 모두 설명한다
    await expect(page.locator('.tv-legend span')).toHaveText(['이을 배관 끝', '실외기', '실내기', '실내기 연결점', '종류 확인 필요 장비', '직접 이은 곳', '완성된 계통']);
    // 넓은 화면은 늘 보이고 [기호 설명] 단추는 없다
    await expect(page.locator('.tv-legend')).toBeVisible();
    await expect(page.getByRole('button', { name: '기호 설명' })).toBeHidden();

    // 끝 → 실외기. 층 차이는 기본값이 없고 비우면 넘어가지 않는다
    const fullView = page.getByRole('button', { name: '전체 보기', exact: true });
    await ends(page, 'PIPE-1 열린 끝').click();
    // 선택 후에도 배율을 유지하므로 멀리 있는 상대는 전체 보기로 찾는다.
    await fullView.click();
    await page.locator('.tv-svg').getByRole('button', { name: 'ROOF-1 실외기' }).click();
    const floors = page.getByRole('dialog', { name: '배관이 있는 층' });
    await expect(floors).toContainText('두 끝이 있는 층을 확인해 주세요.');
    await expect(floors.getByLabel('출발 층')).toHaveValue(''); await expect(floors.getByLabel('도착 층')).toHaveValue('');
    await expect(floors.getByRole('button', { name: '잇기' })).toBeDisabled();
    await floors.getByLabel('출발 층').fill('1'); await floors.getByLabel('도착 층').fill('4');
    await floors.getByRole('button', { name: '잇기' }).click();
    const list = page.getByRole('complementary', { name: '지정한 목록' });
    await expect(list).toContainText('ROOF-1');
    await expect(list).toContainText('실외기 3층 위');
    // 이은 끝은 다시 고르지 못한다
    await expect(ends(page, 'PIPE-1 열린 끝')).toHaveCount(0);

    // 끝 → 다른 열린 끝(같은 층 0)
    await ends(page, 'PIPE-2 열린 끝').click();
    await fullView.click();
    await ends(page, 'ROOF-2 열린 끝').click();
    await expect(floors).toContainText('두 끝이 있는 층을 확인해 주세요.');
    await floors.getByLabel('출발 층').fill('2'); await floors.getByLabel('도착 층').fill('2');
    await floors.getByRole('button', { name: '잇기' }).click();
    await expect(list).toContainText('같은 층');

    // 이 자리에 실외기
    await ends(page, 'PIPE-3 열린 끝').click();
    await page.getByRole('button', { name: '여기에 실외기' }).click();
    await expect(list).toContainText('실외기로 지정');
    await expect(list).not.toContainText('장비 → 실내기로 지정');

    // 종류를 모르는 장비를 실내기로 정하고, 그 묶음을 실외기와 잇는다
    await page.locator('.tv-svg').getByRole('button', { name: 'PIPE-8 종류를 모르는 장비' }).click();
    await page.getByRole('button', { name: '실내기', exact: true }).click();
    await expect(list).toContainText('실내기로 지정');
    await ends(page, 'PIPE-8 열린 끝').click();
    await fullView.click();
    await page.locator('.tv-svg').getByRole('button', { name: 'ROOF-3 실외기' }).click();
    await floors.getByLabel('출발 층').fill('2'); await floors.getByLabel('도착 층').fill('1');
    await floors.getByRole('button', { name: '잇기' }).click();
    await expect(list).toContainText('실외기 1층 아래');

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
    await expect(dialog).toContainText('확정한 레이어 역할은 유지됩니다');
    await dialog.getByRole('button', { name: '적용' }).click();
    await expect(page.getByText('완성된 계통 5개, 아직 못 이은 배관 4묶음')).toBeVisible();
    // 지금까지 지정한 것은 그대로 남아 이어서 고칠 수 있다(완성된 묶음은 계통 이름으로 바뀐다)
    await expect(list).toContainText('지정 5개');
    await expect(list).toContainText('PIPE-1');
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
    await page.getByRole('button', { name: /배관 8/ }).click();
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
