import { expect, test, type Page } from '@playwright/test';
import type { Analysis, ReviewAction } from '../src/api/contracts';
import type { components } from '../src/api/generated/openapi';
import { toReviewChanges } from '../src/lib/reviewChanges';
import { loadAnalysis, shdExportBody } from '../src/api/real/loadAnalysis';
import { fromExportView } from '../src/api/real/exportMapping';
import { latsCheckBody, overallResult } from '../src/lib/latsCheck';
import { holdText, inputKindOf, needsFloorHeight, needsLink, tierOf, whyLong } from '../src/lib/triage';
import { reanalysisBody } from '../src/lib/reanalysis';

type View = components['schemas']['AnalysisView'];

/* ---------- 계약 모양 (브라우저 없이) ---------- */

const analysis = {
  reviewItems: [{ itemId: 'len-3', elementId: 'seg-3', elbowCount: 2 }],
  valueItems: [
    { itemId: 'dia-3', elementId: 'seg-3', valueType: 'SEGMENT_DIAMETER' },
    { itemId: 'h-3', elementId: 'seg-3', valueType: 'SEGMENT_HEIGHT' },
    { itemId: 'eq-1', elementId: 'idu-1', valueType: 'EQUIPMENT' },
  ],
} as unknown as Analysis;

test('A05 본문: reason은 비우지 않고, value는 값 전체, 관경 · 수직 값은 같은 구간 항목으로, actor는 보내지 않는다', () => {
  // 동작마다 따로 바꿔 본다(한 요청에 같은 항목이 여럿이면 합쳐지므로 아래 테스트에서 따로 본다)
  const changes = ([
    { itemId: 'len-3', action: 'CONFIRM' },
    { itemId: 'eq-1', action: 'CONFIRM', reason: 'LG 모델로 변경', full: { valueType: 'EQUIPMENT', elementKind: 'INDOOR_UNIT', model: 'RNW072QT2S', capacityKw: 7.2 } },
    { itemId: 'len-3', action: 'HOLD' },
    { itemId: 'len-3', action: 'EDIT', value: 4.2, reason: '현장 실측' },
    { itemId: 'len-3', action: 'EDIT', diameter: 'Ø15.88/9.52', reason: '관경 표기' },
    { itemId: 'len-3', action: 'EDIT', valueKind: 'VERTICAL', value: 3.6, reason: '층고' },
  ] as ReviewAction[]).flatMap((o) => toReviewChanges([o], analysis));
  expect(changes).toEqual([
    { action: 'CONFIRM', itemId: 'len-3', reason: '확인' },
    { action: 'CONFIRM', itemId: 'eq-1', reason: 'LG 모델로 변경', value: { valueType: 'EQUIPMENT', elementKind: 'INDOOR_UNIT', model: 'RNW072QT2S', capacityKw: 7.2 } },
    { action: 'HOLD', itemId: 'len-3', reason: '현장 확인 필요' },
    { action: 'EDIT', itemId: 'len-3', reason: '현장 실측', value: { valueType: 'SEGMENT_LENGTH', lengthKind: 'FIELD_INPUT', lengthM: 4.2, elbowCount: 2 } },
    { action: 'EDIT', itemId: 'dia-3', reason: '관경 표기', value: { valueType: 'SEGMENT_DIAMETER', gasMm: 15.88, liquidMm: 9.52 } },
    { action: 'EDIT', itemId: 'h-3', reason: '층고', value: { valueType: 'SEGMENT_HEIGHT', heightDiffM: 3.6 } },
  ]);
  expect(JSON.stringify(changes)).not.toContain('actor');
});

test('A05 본문: 값을 고쳐 확정하면 같은 itemId는 value를 실은 CONFIRM 하나만 간다', () => {
  const changes = toReviewChanges([
    { itemId: 'len-3', action: 'EDIT', valueKind: 'ADOPTED', value: 4.2, reason: '현장 실측값' },
    { itemId: 'len-3', action: 'CONFIRM', reason: '현장 실측값' },
    // 수직 값은 고저차 항목으로 가므로 구간 확정과 겹치지 않는다
    { itemId: 'len-3', action: 'EDIT', valueKind: 'VERTICAL', value: -12, reason: '층고' },
    { itemId: 'eq-1', action: 'CONFIRM', reason: '확인' },
    { itemId: 'eq-1', action: 'CONFIRM', reason: '확인' },
  ], analysis);
  const ids = changes.map((c) => c.itemId);
  expect(new Set(ids).size).toBe(ids.length);
  expect(changes).toEqual([
    { action: 'CONFIRM', itemId: 'len-3', reason: '현장 실측값', value: { valueType: 'SEGMENT_LENGTH', lengthKind: 'FIELD_INPUT', lengthM: 4.2, elbowCount: 2 } },
    { action: 'EDIT', itemId: 'h-3', reason: '층고', value: { valueType: 'SEGMENT_HEIGHT', heightDiffM: -12 } },
    { action: 'CONFIRM', itemId: 'eq-1', reason: '확인' },
  ]);
});

test('400 알림: 필드 경로(items[0].itemId) 없이 errors[0].message만 보인다', async () => {
  const { problemError } = await import('../src/api/real/problem');
  const e = problemError(400, 'Bad Request', { detail: '요청이 올바르지 않습니다', errors: [{ field: 'items[0].itemId', message: '같은 항목이 두 번 있습니다' }] } as never);
  expect(e.message).toBe('같은 항목이 두 번 있습니다');
  expect(e.message).not.toContain('items[0]');
});

test('화면 이름: 긴 itemId 대신 elementId로 구간 · 분기 이름을 만든다', async () => {
  const { elementName, itemName } = await import('../src/lib/names');
  expect(elementName('seg-1')).toBe('구간 1');
  expect(elementName('branch-1')).toBe('분기 1');
  expect(elementName('seg-1-feed-1')).toBe('구간 1 연결관 1');
  expect(itemName({ itemId: '20bf1b90-aff3-4a1b-b923-c4d5e6f70812', elementId: 'seg-12' })).toBe('구간 12');
  expect(itemName({ itemId: '20bf1b90-aff3-4a1b-b923-c4d5e6f70812', elementId: null })).not.toContain('20bf1b90');
  expect(itemName({ itemId: 'S-01' })).toBe('S-01'); // Mock
});

test('장비 모델: EQUIPMENT 항목의 adopted, 없으면 original, 그것도 없으면 모델 확인 필요', async () => {
  const { equipmentModel } = await import('../src/lib/names');
  const n = { id: 'idu-1', label: 'I-1', kind: 'IDU', x: 0, y: 0 } as const;
  const a = (adopted: unknown, model: string | null) => ({ valueItems: [{ valueType: 'EQUIPMENT', elementId: 'idu-1', original: { valueType: 'EQUIPMENT', model }, adopted }] }) as unknown as Analysis;
  expect(equipmentModel(a({ valueType: 'EQUIPMENT', model: 'RNW072' }, 'FXFQ71'), n)).toBe('RNW072');
  expect(equipmentModel(a(null, 'FXFQ71'), n)).toBe('FXFQ71');
  expect(equipmentModel(a(null, null), n)).toBe('모델 확인 필요');
  expect(equipmentModel({ valueItems: [] } as unknown as Analysis, n)).toBe('모델 확인 필요');
});

test('검토 항목이 없는 PIPE_SEGMENT만 있는 계통도 배관을 그리고, 화면 맞춤에 넣는다', async () => {
  const { fromAnalysisView } = await import('../src/api/real/analysisMapping');
  const a = fromAnalysisView({
    analysisId: 'an', projectId: 'p', state: 'REVIEW', reviewVersion: 1, compareVersion: 1, attemptNo: 1, maxAttempts: 3,
    input: { drawingId: 'd', documentIds: [], pipingMode: 'NEW_ROUTE', scope: {} }, layers: [], reviewItems: [],
    systems: [{ systemKey: 'X', segmentCount: 0, indoorUnitCount: 1, heldCount: 0, pendingCount: 0, shdRequiredUnconfirmedCount: 1, lengthSummaries: [] }],
    preview: {
      systemKey: 'X', hasBackground: false, bounds: { minX: 0, minY: 0, maxX: 1, maxY: 1 } as never,
      elements: [
        { elementId: 'ou-1', elementKind: 'OUTDOOR_UNIT', points: [[-500000, 1200000]] },
        { elementId: 'seg-1', elementKind: 'PIPE_SEGMENT', points: [[-500000, 1200000], [-440000, 1200000], [-440000, 1150000]] },
        { elementId: 'seg-1-feed-1', elementKind: 'PIPE_SEGMENT', fromNodeId: 'ou-1', toNodeId: 'ou-2' },
        { elementId: 'ou-2', elementKind: 'OUTDOOR_UNIT', points: [[-500500, 1200000]] },
      ],
    },
  } as unknown as View, 'X');
  expect(a.reviewItems).toHaveLength(0);
  expect(a.pipes?.map((p) => p.elementId)).toEqual(['seg-1', 'seg-1-feed-1']);
  for (const p of a.pipes!.flatMap((x) => x.points)) {
    expect(p[0]).toBeGreaterThanOrEqual(30); expect(p[0]).toBeLessThanOrEqual(970);
    expect(p[1]).toBeGreaterThanOrEqual(30); expect(p[1]).toBeLessThanOrEqual(670);
  }
});

const view = (over: Partial<View>): View => ({
  analysisId: 'an-1', projectId: 'p-1', state: 'REVIEW', reviewVersion: 3, compareVersion: 3, attemptNo: 1, maxAttempts: 3,
  input: { drawingId: 'd', documentIds: [], pipingMode: 'NEW_ROUTE', scope: {} }, layers: [], reviewItems: [], systems: [
    { systemKey: 'ODU-1', segmentCount: 1, indoorUnitCount: 1, heldCount: 0, pendingCount: 1, shdRequiredUnconfirmedCount: 3, lengthSummaries: [] },
    { systemKey: 'ODU-2', segmentCount: 1, indoorUnitCount: 1, heldCount: 0, pendingCount: 1, shdRequiredUnconfirmedCount: 0, lengthSummaries: [] },
  ], ...over,
} as View);
const item = (id: string, systemKey: string) => ({
  itemId: id, kind: 'CAD_VALUE', targetKey: id, status: 'PENDING', shdRequired: true, sourceRefs: [], systemKey, elementId: id,
  original: { valueType: 'EQUIPMENT', elementKind: 'INDOOR_UNIT', model: 'X' },
});

test('A04: 계통을 고르면 systemKey · limit=200으로 부르고 nextCursor를 끝까지 이어 받는다', async () => {
  const calls: string[] = [];
  const get = async (path: string): Promise<View> => {
    calls.push(path);
    if (!path.includes('systemKey')) return view({});
    if (path.includes('cursor=c2')) return view({ reviewItems: [item('b', 'ODU-2')] as never, nextCursor: null });
    return view({ reviewItems: [item('a', 'ODU-2')] as never, nextCursor: 'c2' });
  };
  const a = await loadAnalysis(get, 'an-1', 'ODU-2');
  expect(calls).toEqual(['/api/analyses/an-1?systemKey=ODU-2&limit=200', '/api/analyses/an-1?systemKey=ODU-2&limit=200&cursor=c2']);
  expect(a.systemKey).toBe('ODU-2');
  expect(a.valueItems?.map((v) => v.itemId)).toEqual(['a', 'b']);
  expect(a.systems.map((s) => s.shdRequiredUnconfirmedCount)).toEqual([3, 0]);
  // 고르지 않았거나 없는 계통이면 첫 계통으로 다시 부른다
  calls.length = 0;
  const b = await loadAnalysis(get, 'an-1', null);
  expect(calls[1]).toBe('/api/analyses/an-1?systemKey=ODU-1&limit=200');
  expect(b.systemKey).toBe('ODU-1');
});

test('A06 본문: systemKey와 SHD만 보낸다 · 보류 문구 · 단위(자동이면 보내지 않음)', () => {
  expect(shdExportBody({ systemKey: 'ODU-1', reviewVersion: 4, format: 'SHD', targetVersion: '1.9.14.0', requestId: 'r' }))
    .toEqual({ format: 'SHD', systemKey: 'ODU-1', reviewVersion: 4, targetVersion: '1.9.14.0', requestId: 'r' });
  expect(holdText('NEEDS_FLOOR_HEIGHT')).toBe('층고가 없어 수직 길이를 계산하지 못했습니다');
  expect(holdText('CAD_TOO_DEEP')).toBe('분기 단계가 너무 많습니다');
  expect(holdText('CAD_NO_RISER_FLOORS')).toBe('층 이동 정보가 없습니다');
  const noRiser = { status: 'HELD', shdRequired: true, holdCode: 'CAD_NO_RISER_FLOORS' } as never;
  expect(tierOf(noRiser)).toBe('missing');
  expect(whyLong(noRiser)).toBe('도면에서 지나는 층 수와 방향을 확인하지 못했습니다. 원본에서 확인해 길이와 고저차를 직접 입력하세요.');
  expect(inputKindOf(noRiser)).toBe('LENGTH');
  expect(needsLink('CAD_NO_RISER_FLOORS')).toBe(false);
  expect(needsFloorHeight('CAD_NO_RISER_FLOORS')).toBe(false);
  expect(holdText('CAD_NOT_BINARY')).toBe('헤더 또는 분기 연결 문제로 SHD를 만들 수 없습니다');
  expect(holdText('USER_HELD', '현장 확인 필요')).toBe('담당자가 보류했습니다 · 현장 확인 필요');
  expect(holdText('SOMETHING_NEW')).toBe('확인이 필요합니다');
  const a = { input: { floorCount: null, floorHeightM: null, unit: 'MM', layerRoles: { P: 'REFRIGERANT_PIPE' } }, layers: [] } as unknown as Analysis;
  const p = { drawing: { documentId: 'd' }, documents: [] } as never;
  expect(reanalysisBody(a, p, { unit: 'M' }).unit).toBe('M');
  expect(reanalysisBody(a, p, { unit: null }).unit).toBeUndefined();
});

test('A07: ExportView를 화면용으로 바꾼다 — latsChecks가 비면 UNVERIFIED, 있으면 latsChecks[0]의 result와 단계', () => {
  const view: components['schemas']['ExportView'] = {
    exportId: 'e1', analysisId: 'a1', systemKey: 'SYS-2', format: 'SHD', reviewVersion: 3, targetVersion: '1.9.14.0',
    draft: false, state: 'READY', sha256: 'ab'.repeat(32), downloadUrl: 'https://x/y.shd', createdAt: '2026-12-08T00:00:00Z', latsChecks: [],
  };
  const empty = fromExportView(view);
  expect(empty).toMatchObject({ systemId: 'SYS-2', isDemo: false, downloadUrl: 'https://x/y.shd', latsCheck: { status: 'UNVERIFIED' } });
  expect(empty.latsCheck.steps).toBeUndefined();

  const check = (result: 'PASS' | 'FAIL', at: string): components['schemas']['LatsCheckView'] => ({
    latsCheckId: at, appVersion: '1.9.14.0', checkedAt: at, checkedBy: { userId: 'u1', displayName: '검증자' } as components['schemas']['UserRef'],
    result, sha256: 'ab'.repeat(32),
    checks: { shdImport: { result: 'PASS' }, hvcReopen: { result: result === 'PASS' ? 'PASS' : 'FAIL' }, systemCheck: { result: 'SKIPPED' }, extra: {} },
  });
  const done = fromExportView({ ...view, latsChecks: [check('FAIL', '2026-12-08T02:00:00Z'), check('PASS', '2026-12-07T02:00:00Z')] });
  expect(done.latsCheck.status).toBe('FAIL');
  // valueMatch가 없는 기록은 그 단계가 빠진다(미실행)
  expect(done.latsCheck.steps).toEqual({
    shdImport: { result: 'PASS', note: null }, hvcReopen: { result: 'FAIL', note: null }, systemCheck: { result: 'SKIPPED', note: null },
  });
});

test('A08 본문: 네 단계를 모두 보내고, 모두 PASS일 때만 PASS · 실패한 단계가 있을 때만 FAIL · 원인은 실패한 단계에만', () => {
  const pass = { result: 'PASS' } as const;
  const all = { shdImport: pass, valueMatch: pass, hvcReopen: pass, systemCheck: pass };
  expect(overallResult(all)).toBe('PASS');
  // 실패 없이 하지 않은 단계만 있으면 서버가 PASS도 FAIL도 받지 않는다(400): 결과를 정할 수 없다
  expect(overallResult({ ...all, valueMatch: { result: 'SKIPPED' } })).toBeNull();
  expect(() => latsCheckBody('1.9.14.0', 'ab', { ...all, valueMatch: { result: 'SKIPPED' } })).toThrow('네 단계를 모두 통과하거나 실패한 단계가 있어야 등록할 수 있습니다');
  expect(overallResult({ ...all, valueMatch: { result: 'SKIPPED' }, hvcReopen: { result: 'FAIL' } })).toBe('FAIL');
  const body = latsCheckBody(' 1.9.14.0 ', 'ab', { ...all, hvcReopen: { result: 'PASS', note: '남은 메모' }, systemCheck: { result: 'FAIL', note: ' 경고 3건 ' } });
  expect(body).toEqual({
    appVersion: '1.9.14.0', sha256: 'ab', result: 'FAIL',
    checks: { shdImport: pass, valueMatch: pass, hvcReopen: pass, systemCheck: { result: 'FAIL', note: '경고 3건' } },
  });
});

test('422 SHD_MODEL_UNSUPPORTED: code와 detail을 그대로, 항목은 targetKey로 실내기 1처럼 부른다', async () => {
  const { problemError } = await import('../src/api/real/problem');
  const { targetName } = await import('../src/lib/names');
  const e = problemError(422, '', {
    code: 'SHD_MODEL_UNSUPPORTED', detail: 'LATS에서 고를 수 없는 장비 모델이 있습니다. 모델 목록에서 다시 골라 확정하세요.',
    items: [{ itemId: '4a1b3c5d-6e7f-4801-b923-c4d5e6f70812', kind: 'CAD_VALUE', status: 'CONFIRMED', targetKey: 'OAC-5-1:idu-1' }],
  });
  expect(e.code).toBe('SHD_MODEL_UNSUPPORTED');
  expect(e.message).toBe('LATS에서 고를 수 없는 장비 모델이 있습니다. 모델 목록에서 다시 골라 확정하세요.');
  expect(targetName(e.details?.missing?.[0].targetKey)).toBe('실내기 1');
  expect(targetName('OAC-5-1:odu-2')).toBe('실외기 2');
  // 서버의 실외기 키에는 번호가 없다. 도면 단위 키도 사람이 읽는 이름으로
  expect(targetName('ODU-1:odu')).toBe('실외기');
  expect(targetName('ODU-1:unit')).toBe('도면 단위');
  expect(targetName('OAC-5-1:seg-12:length')).toBe('구간 12 길이');
  expect(targetName(undefined)).toBeNull();
});

test('관경 일괄 확정은 유효한 미확인 값만 보내고 입력 중에는 막는다', async ({ page }) => {
  test.skip(!!process.env.PLAYWRIGHT_BASE_URL, '실제 모드 개발 서버에서 응답을 가로채는 시험');
  const input = (itemId: string, gasMm: number | null, liquidMm: number | null, shdRequired: boolean, status = 'PENDING', holdCode: string | null = null, systemKey = 'S') => ({
    itemId, elementId: itemId, systemKey, status, holdCode, shdRequired,
    original: { valueType: 'SEGMENT_DIAMETER', gasMm, liquidMm, legendSymbol: 'A' },
  });
  const items = [
    input('ready', 15.88, 9.52, true), input('edge', 0.005, null, false),
    input('incomplete', 12.7, null, true), input('too-small', 0.004, null, false), input('empty', null, null, false),
    input('held', 19.05, 12.7, true, 'HELD'), input('link', 19.05, 9.52, true, 'PENDING', 'CAD_DISCONNECTED'),
    input('done', 12.7, 6.35, true, 'CONFIRMED'), input('unconnected', 15.88, 9.52, true, 'PENDING', null, 'U'),
    input('conflict', 15.88, 9.52, true, 'PENDING', null, 'C'), input('other', 12.7, 6.35, true, 'PENDING', null, 'C'),
  ];
  const saved: unknown[] = [];
  await page.route(url => url.pathname.startsWith('/api/'), route => {
    const request = route.request();
    const url = new URL(request.url());
    if (request.method() === 'PATCH') {
      const body = request.postDataJSON();
      saved.push(body);
      if (body.items.some((change: { itemId: string }) => change.itemId === 'conflict')) {
        const conflict = items.find(item => item.itemId === 'conflict')!;
        Object.assign(conflict, { status: 'CONFIRMED', adopted: { ...conflict.original, gasMm: 16 } });
        return route.fulfill({ status: 409, json: { code: 'REVIEW_VERSION_CONFLICT', detail: '검토 버전이 최신이 아닙니다.' } });
      }
      for (const item of items) if (body.items.some((change: { itemId: string }) => change.itemId === item.itemId)) item.status = 'CONFIRMED';
      return route.fulfill({ json: { reviewVersion: saved.length } });
    }
    if (url.pathname === '/api/projects/p') return route.fulfill({ json: {
      projectId: 'p', name: '관경 시험', documents: [{ documentId: 'd', role: 'DRAWING', fileName: 'a.dxf' }],
      analyses: [{ analysisId: 'a', drawingId: 'd', state: 'REVIEW', exports: [] }],
    } });
    if (url.pathname === '/api/analyses/a') return route.fulfill({ json: {
      analysisId: 'a', projectId: 'p', state: 'REVIEW', stage: 'SYSTEM_REVIEW', reviewVersion: saved.length, compareVersion: 0,
      input: { drawingId: 'd', documentIds: [] },
      systems: [{ systemKey: 'S', segmentCount: 8, indoorUnitCount: 1 }, { systemKey: 'U', segmentCount: 0, indoorUnitCount: 1 }, { systemKey: 'C', segmentCount: 2, indoorUnitCount: 1 }],
      reviewItems: items.filter(item => item.systemKey === (url.searchParams.get('systemKey') ?? 'S')),
    } });
    return route.fulfill({ status: 404, json: {} });
  });
  await page.goto('http://localhost:5175/#values?p=p');
  const section = page.locator('.vals-sec').filter({ has: page.getByRole('heading', { name: /^관경/ }) });
  const bulk = section.getByRole('button', { name: /^값이 있는 관경 모두 확정/ });
  await expect(section).toBeVisible();
  await expect(bulk).toHaveText('값이 있는 관경 모두 확정 (2)', { timeout: 3000 });
  const gas = section.getByRole('textbox', { name: /가스관$/ }).first();
  await gas.fill('20');
  await expect(bulk).toBeDisabled();
  await gas.fill('15.880');
  await expect(bulk).toBeEnabled();
  const liquid = section.getByRole('textbox', { name: /액관$/ }).first();
  await liquid.fill('8');
  await expect(bulk).toBeDisabled();
  await liquid.fill('9.520');
  await expect(bulk).toBeEnabled();
  await bulk.click();
  await expect.poll(() => saved.length).toBe(1);
  expect(saved[0]).toMatchObject({ items: [
    { itemId: 'ready', action: 'CONFIRM', reason: '관경 일괄 확인' },
    { itemId: 'edge', action: 'CONFIRM', reason: '관경 일괄 확인' },
  ] });
  await expect(bulk).toBeDisabled();
  await page.getByLabel('계통 선택').selectOption('U');
  await expect(section.getByRole('textbox', { name: /가스관$/ })).toHaveCount(1);
  await expect(bulk).toHaveText('값이 있는 관경 모두 확정 (0)');
  await expect(bulk).toBeDisabled();
  await expect(section.getByRole('button', { name: '확정', exact: true })).toBeDisabled();

  await page.getByLabel('계통 선택').selectOption('C');
  await expect(bulk).toHaveText('값이 있는 관경 모두 확정 (2)');
  const conflictRow = section.locator('.vals-row').filter({ hasText: 'conflict' });
  const conflictGas = conflictRow.getByRole('textbox', { name: /가스관$/ });
  await conflictGas.fill('22');
  await conflictRow.getByRole('button', { name: '확정', exact: true }).click();
  await expect(bulk).toHaveText('값이 있는 관경 모두 확정 (1)');
  await expect(conflictGas).toHaveValue('22');
  await expect(conflictRow).toContainText('저장된 값: Ø16/9.52');
  await expect(bulk).toBeDisabled();
  await conflictGas.fill('16');
  await expect(conflictRow).toHaveCount(0);
  await expect(bulk).toBeEnabled();
});

test('실제 A04 고저차 수정값과 A05 근거를 이어서 확인한다', async ({ page, isMobile }) => {
  test.skip(!!process.env.PLAYWRIGHT_BASE_URL, '실제 모드 응답을 가로채는 시험');
  const changes: Record<string, unknown>[] = [];
  let height: number | null = null;
  const common = { kind: 'CAD_VALUE', status: 'HELD', shdRequired: true, sourceRefs: [], systemKey: 'S', elementId: 'seg-1' };
  await page.route(url => url.pathname.startsWith('/api/'), route => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    if (req.method() === 'PATCH') {
      const change = req.postDataJSON().items[0];
      changes.push(change);
      if (change.value?.valueType === 'SEGMENT_HEIGHT') height = change.value.heightDiffM;
      return route.fulfill({ json: { reviewVersion: changes.length } });
    }
    if (path === '/api/projects/p') return route.fulfill({ json: {
      projectId: 'p', name: '고저차 확인', documents: [{ documentId: 'd', role: 'DRAWING', fileName: 'a.dxf' }],
      analyses: [{ analysisId: 'a', drawingId: 'd', state: 'REVIEW', exports: [] }],
    } });
    if (path === '/api/analyses/a') return route.fulfill({ json: {
      analysisId: 'a', projectId: 'p', state: 'REVIEW', reviewVersion: changes.length, compareVersion: 0,
      input: { drawingId: 'd', documentIds: [] }, systems: [{ systemKey: 'S', segmentCount: 1, indoorUnitCount: 1 }],
      reviewItems: [
        { ...common, itemId: 'length', targetKey: 'S:seg-1:length', holdCode: 'NO_VERTICAL_EVIDENCE',
          holdReason: '수직 길이 근거 없음', original: { valueType: 'SEGMENT_LENGTH', lengthKind: 'FIELD_INPUT', lengthM: null } },
        { ...common, itemId: 'height', targetKey: 'S:seg-1:height', original: { valueType: 'SEGMENT_HEIGHT', heightDiffM: null },
          adopted: height == null ? null : { valueType: 'SEGMENT_HEIGHT', heightDiffM: height } },
      ],
      preview: { systemKey: 'S', hasBackground: false, elements: [
        { elementId: 'seg-1', elementKind: 'PIPE_SEGMENT', points: [[0, 0], [5, 0]], fromNodeId: 'odu', toNodeId: 'idu' },
      ] },
    } });
    return route.fulfill({ status: 404, json: {} });
  });
  await page.goto('http://localhost:5175/#review?p=p');
  if (isMobile) await page.getByRole('button', { name: '목록', exact: true }).click();
  await page.locator('.tree .ti').filter({ hasText: '구간 1' }).click();
  const detail = page.getByLabel('상세 검토');
  await detail.getByRole('button', { name: '수정', exact: true }).click();
  await expect(detail.getByLabel('값 (m)')).toHaveValue('');
  await expect(detail.getByLabel('근거', { exact: true })).toHaveValue('');
  await detail.getByLabel('값 (m)').fill('-3.5');
  await detail.getByLabel('사유 메모').fill('확인 전 메모');
  await detail.getByRole('button', { name: /저장.*기준/ }).click();
  expect(changes).toHaveLength(0);
  await detail.getByRole('button', { name: '보류 유지' }).click();
  await expect(detail.getByLabel('사유 메모')).toHaveValue('');
  await detail.getByLabel('보류 사유').selectOption('현장 확인 필요');
  await detail.getByRole('button', { name: /저장.*기준/ }).click();
  await expect.poll(() => changes.length).toBe(1);
  expect(changes[0]).toEqual({ action: 'HOLD', itemId: 'length', reason: '현장 확인 필요' });
  for (const value of [-3.5, 0]) {
    await detail.getByRole('button', { name: '수정', exact: true }).click();
    await detail.getByLabel('값 (m)').fill(String(value));
    await detail.getByLabel('근거', { exact: true }).fill('도면 높이 속성');
    await detail.getByLabel('사유 메모').fill('높이 확인');
    await detail.getByRole('button', { name: /저장.*기준/ }).click();
    await expect(detail.getByText(`${value.toFixed(2)} m`, { exact: true })).toBeVisible();
    expect(changes.at(-1)).toMatchObject({ action: 'EDIT', itemId: 'height', value: { valueType: 'SEGMENT_HEIGHT', heightDiffM: value },
      reason: '높이 확인 · 도면 높이 속성' });
  }
  await detail.getByRole('button', { name: '수정', exact: true }).click();
  await expect(detail.getByLabel('값 (m)')).toHaveValue('0');
});

/* ---------- 화면 (Mock) ---------- */

test('설치 높이 안내와 세 가지 일괄 확정 확인', async ({ page, isMobile }) => {
  test.skip(!!process.env.PLAYWRIGHT_BASE_URL, '실제 모드 응답을 가로채는 시험');
  const flags = ['installationHeightMissing', 'installationHeightInput', 'installationHeightUnverified'];
  const items = flags.flatMap((_, i) => {
    const elementId = `seg-${i + 1}`;
    const common = { kind: 'CAD_VALUE', status: 'PENDING', shdRequired: true, sourceRefs: [], systemKey: 'S', elementId };
    return [
      { ...common, itemId: `l-${i}`, targetKey: `S:${elementId}:length`, original: { valueType: 'SEGMENT_LENGTH', lengthKind: 'PLANAR', lengthM: 5, elbowCount: 0 } },
      { ...common, itemId: `h-${i}`, targetKey: `S:${elementId}:height`, original: { valueType: 'SEGMENT_HEIGHT', heightDiffM: i ? -0.5 : 0 } },
    ];
  });
  const elements = flags.map((flag, i) => ({
    elementId: `seg-${i + 1}`, elementKind: 'PIPE_SEGMENT', points: [[0, i], [5, i]], estimated: [flag], fromNodeId: 'odu', toNodeId: `idu-${i + 1}`,
  }));
  const saved: unknown[] = [];
  await page.route(url => url.pathname.startsWith('/api/'), route => {
    const request = route.request();
    const url = new URL(request.url());
    if (request.method() === 'PATCH') {
      saved.push(request.postDataJSON());
      return route.fulfill({ json: { reviewVersion: saved.length } });
    }
    if (url.pathname === '/api/projects/p') return route.fulfill({ json: {
      projectId: 'p', name: '설치 높이 시험', documents: [{ documentId: 'd', role: 'DRAWING', fileName: 'a.dxf' }],
      analyses: [{ analysisId: 'a', drawingId: 'd', state: 'REVIEW', exports: [] }],
    } });
    if (url.pathname === '/api/analyses/a') return route.fulfill({ json: {
      analysisId: 'a', projectId: 'p', state: 'REVIEW', stage: 'SYSTEM_REVIEW', reviewVersion: saved.length, compareVersion: 0,
      input: { drawingId: 'd', documentIds: [] }, systems: [{ systemKey: 'S', segmentCount: 3, indoorUnitCount: 3 }],
      reviewItems: items, preview: { systemKey: 'S', hasBackground: false, elements },
    } });
    return route.fulfill({ status: 404, json: {} });
  });
  await page.goto('http://localhost:5175/#values?p=p');
  await expect(page.getByText('높이 정보 없음, 평면 길이만 반영')).toBeVisible();
  await expect(page.getByText('입력한 설치 높이로 계산')).toBeVisible();
  await expect(page.getByText('이전 분석의 설치 높이 출처 확인 필요')).toBeVisible();
  await page.getByRole('button', { name: /^값이 있는 고저차 모두 확정/ }).click();
  let dialog = page.getByRole('dialog');
  await expect(dialog).toContainText('높이 정보가 빠진 구간 1개');
  await expect(dialog).toContainText('높이 출처를 확인할 수 없는 구간 1개');
  await dialog.getByRole('button', { name: '취소' }).click();
  expect(saved).toHaveLength(0);
  await page.getByRole('button', { name: /^값이 있는 고저차 모두 확정/ }).click();
  await dialog.getByRole('button', { name: '3개 확정' }).click();
  await expect.poll(() => saved.length).toBe(1);
  await page.goto('http://localhost:5175/#review?p=p');
  if (isMobile) await page.getByRole('button', { name: '목록', exact: true }).click();
  await page.locator('.tree .ti').filter({ hasText: '구간 2' }).click();
  await expect(page.getByLabel('상세 검토')).toContainText('계산된 전체 길이');
  await expect(page.getByLabel('상세 검토')).toContainText('입력한 설치 높이로 계산');
  const valueBoxes = page.getByLabel('상세 검토').locator('.cmp');
  const heightNotice = page.getByLabel('상세 검토').locator('.cmp + .info');
  await expect(valueBoxes).toBeVisible();
  await expect(heightNotice).toBeVisible();
  const valueRect = (await valueBoxes.boundingBox())!;
  const noticeRect = (await heightNotice.boundingBox())!;
  expect(noticeRect.y - valueRect.y - valueRect.height).toBeGreaterThanOrEqual(8);
  await page.getByRole('button', { name: '계통 일괄 확정' }).click();
  dialog = page.getByRole('dialog');
  await expect(dialog).toContainText('높이 정보가 빠진 구간 1개');
  await expect(dialog).toContainText('높이 출처를 확인할 수 없는 구간 1개');
  await dialog.getByRole('button', { name: '3개 확정 (A05)' }).click();
  await expect.poll(() => saved.length).toBe(2);
  await page.goto('http://localhost:5175/#summary?p=p');
  await page.getByRole('button', { name: '정상 3개 확정' }).click();
  dialog = page.getByRole('dialog', { name: '정상 후보 일괄 확정' });
  await expect(dialog).toContainText('높이 정보가 빠진 구간 1개');
  await expect(dialog).toContainText('높이 출처를 확인할 수 없는 구간 1개');
  const confirm = dialog.getByRole('button', { name: /3개 확정/ });
  await expect(confirm).toBeDisabled();
  await dialog.getByLabel(/샘플 근거를 확인했습니다/).check();
  await confirm.click();
  await expect.poll(() => saved.length).toBe(3);
  for (const it of items) {
    if (it.original.valueType === 'SEGMENT_LENGTH') {
      Object.assign(it, { status: 'HELD', holdCode: 'CAD_CONFLICT', original: { ...it.original, lengthM: null } });
    }
  }
  await page.reload();
  await expect(page.locator('.sum-len')).toContainText('보류');
  await expect(page.getByText('원본 길이가 보류된 3개 구간은 길이 합계와 할증에서 제외합니다.')).toBeVisible();
  await page.goto('http://localhost:5175/#table?p=p');
  const length = isMobile
    ? page.locator('.mcards .mcard').first().locator('.mkv > span').filter({ hasText: '원본 길이' }).getByText('보류', { exact: true })
    : page.locator('tbody tr').first().locator('td').nth(3);
  await expect(length).toHaveText('보류');
});

test.describe('계통 선택 · SHD 값 확인 · 산출물', () => {
  test.skip(!!process.env.PLAYWRIGHT_BASE_URL, 'Mock 시험');

  async function login(page: Page) {
    await page.goto('/#projects');
    await page.getByLabel('아이디').fill('123');
    await page.getByLabel('비밀번호').fill('123456');
    await page.getByRole('button', { name: '로그인하기' }).click();
    await page.waitForURL(/#top$/);
  }

  test('검토 상세는 예시 근거 없이 실제 고저차를 입력하고 보류 사유를 구분한다', async ({ page, isMobile }) => {
    await login(page);
    await page.goto('/#review?p=p_sample_b');
    const guide = page.getByRole('button', { name: '사용 가이드 닫기' });
    if (await guide.count()) await guide.click();
    if (isMobile) await page.getByRole('button', { name: '목록', exact: true }).click();
    const row = page.getByRole('button', { name: /^S07 / });
    await row.click();
    await page.getByRole('button', { name: '수정', exact: true }).click();
    await expect(page.getByLabel('값 (m)')).toHaveValue('');
    await expect(page.getByLabel('근거', { exact: true })).toHaveValue('');
    await page.getByLabel('값 (m)').fill('-3.5');
    await page.getByLabel('사유 메모').fill('층 이동 확인');
    await page.getByRole('button', { name: /저장.*기준/ }).click();
    await expect(page.locator('#toast')).toContainText('실제 근거와 수정 사유');
    await page.getByLabel('근거', { exact: true }).fill('도면의 높이 속성');
    await page.getByRole('button', { name: /저장.*기준/ }).click();
    await expect(page.locator('#toast')).toContainText('저장');
    await expect(page.getByText('-3.50 m', { exact: true }).first()).toBeVisible();
    await page.getByRole('button', { name: '보류', exact: true }).click();
    await expect(page.getByLabel('보류 사유')).toHaveValue('근거 부족');
    await page.getByLabel('보류 사유').selectOption('현장 확인 필요');
    await page.getByRole('button', { name: /저장.*기준/ }).click();
    await expect(page.getByText('보류 사유 · 현장 확인 필요')).toBeVisible();
  });

  test('계통을 바꾸면 도면 · 목록 · SHD 값 · 산출물이 함께 바뀌고, 모두 확정하면 SHD를 만들 수 있다', async ({ page, isMobile }) => {
    test.skip(isMobile, '데스크톱 화면');
    await login(page);
    await page.goto('/#review?p=p_a');
    const sel = page.getByLabel('계통 선택').first();
    await expect(sel).toHaveValue('SYS-1');
    await sel.selectOption('SYS-2');
    await expect(page.locator('.lp').getByText(/^B-S01/).first()).toBeVisible();

    // 길이 행은 계통 일괄 확정으로
    await page.getByRole('button', { name: '계통 일괄 확정' }).click();
    await page.getByRole('button', { name: /개 확정 \(A05\)/ }).click();
    await expect(page.locator('#toast')).toContainText('저장');

    // SHD 값 확인: 같은 계통이 이어진다
    await page.getByRole('button', { name: /^SHD 값 확인/ }).click();
    await expect(page.getByRole('heading', { name: 'SHD 값 확인' })).toBeVisible();
    await expect(page.getByLabel('계통 선택')).toHaveValue('SYS-2');
    const left = page.locator('.info').filter({ hasText: '남았습니다' });
    await expect(left).toBeVisible();

    // 도면 단위
    await page.getByLabel('도면 단위').selectOption('MM');
    await page.locator('.vals-sec', { hasText: '도면 단위' }).getByRole('button', { name: '확정' }).click();
    await expect(page.locator('#toast')).toContainText('도면 단위 확정');

    // 장비: 후보는 자동으로 확정하지 않는다. 고르고 같은 모델에 한 번에 고른 뒤 모아서 확정
    const eq = page.locator('.vals-sec', { hasText: '장비 모델' });
    await expect(eq.getByRole('button', { name: /^고른 0개 확정/ })).toBeDisabled();
    const firstIdu = eq.locator('.vals-eq').filter({ hasText: 'AM072JNGDBH1' }).first();
    await firstIdu.getByRole('button', { name: /RNW072QT2S/ }).click();
    await firstIdu.getByRole('button', { name: /같은 모델 \d+대에 고르기/ }).click();
    const groupConfirm = eq.getByRole('button', { name: /^고른 \d+개 확정/ });
    const groupCount = Number((await groupConfirm.textContent())!.match(/\d+/)![0]);
    await firstIdu.getByRole('button', { name: /RNW072QT2S/ }).click();
    await expect(firstIdu.getByRole('button', { name: '확정', exact: true })).toBeDisabled();
    await expect(groupConfirm).toHaveText(`고른 ${groupCount - 1}개 확정`);
    await firstIdu.getByRole('button', { name: /RNW072QT2S/ }).click();
    await expect(groupConfirm).toHaveText(`고른 ${groupCount}개 확정`);
    // 실외기는 전체 목록에서 고른다
    const ou = eq.locator('.vals-eq').filter({ hasText: 'SAM-DVM-20HP' });
    await ou.getByRole('button', { name: '전체 목록' }).click();
    const dialog = page.getByRole('dialog', { name: '모델 목록' });
    await dialog.getByLabel('모델 검색').fill('20HP');
    await dialog.getByRole('button', { name: /RPUW200X9E/ }).click();
    await eq.getByRole('button', { name: /^고른 \d+개 확정/ }).click();
    await expect(page.locator('#toast')).toContainText('확정');

    // 고저차
    const h = page.locator('.vals-sec', { hasText: '고저차' });
    for (const input of await h.getByRole('textbox').all()) await input.fill('3.6');
    // 확정한 줄은 목록에서 빠지므로 남은 첫 줄을 차례로 누른다
    const rowConfirm = h.getByRole('button', { name: '확정', exact: true });
    for (let n = await rowConfirm.count(); n > 0; n--) {
      await rowConfirm.first().click();
      await expect(page.locator('#toast')).toContainText('고저차 확정');
      await expect(rowConfirm).toHaveCount(n - 1);
    }

    await expect(page.getByText('이 계통의 SHD 필수 항목을 모두 확정했습니다.')).toBeVisible();

    // 새로고침해도 확정한 값이 남는다
    await page.reload();
    await expect(page.getByText('이 계통의 SHD 필수 항목을 모두 확정했습니다.')).toBeVisible();
    await page.getByLabel('확정하지 않은 항목만 보기').uncheck();
    await expect(page.locator('.vals-sec', { hasText: '장비 모델' }).getByRole('button', { name: /RNW072QT2S/ }).first()).toHaveAttribute('aria-pressed', 'true');

    // 산출물: 같은 계통, 1.9.14.0, SHD 출력
    await page.goto(page.url().replace('#values', '#exports'));
    await expect(page.getByLabel('계통 선택')).toHaveValue('SYS-2');
    await expect(page.getByLabel('targetVersion')).toHaveValue('1.9.14.0');
    await page.getByRole('button', { name: /출력 생성/ }).click();
    await expect(page.getByText('미확정 필수 항목')).toHaveCount(0);
    // 검증 기록이 없는 일반 계정은 출력 상태를 보고 실물 검증 카드는 보이지 않는다.
    for (const again of [false, true]) {
      if (again) await page.reload();
      await expect(page.getByText('준비 완료')).toBeVisible({ timeout: 15_000 });
      await expect(page.getByText('LATS 실물 검증', { exact: true })).toHaveCount(0);
      await expect(page.getByText('SHD 파일 열기미실행')).toHaveCount(0);
    }
  });

  test('다른 계통을 고르거나 새로고침해도 이전 계통의 SHD 링크는 보이지 않고, 돌아오면 그 계통의 출력이 보인다', async ({ page, isMobile }) => {
    test.skip(isMobile, '데스크톱 화면');
    await login(page);
    await page.goto('/#exports?p=p_a');
    const select = page.getByLabel('계통 선택');
    await expect(select).toHaveValue('SYS-1');
    await page.evaluate(() => {
      const key = Object.keys(localStorage).find((k) => k.includes('letslats-mock-db-v3:'))!;
      const db = JSON.parse(localStorage.getItem(key)!);
      db.exports.ex_a = { ...db.exports.ex_p_done, exportId: 'ex_a', analysisId: 'an_p_a', downloadUrl: '/first-system.shd' };
      localStorage.setItem(key, JSON.stringify(db));
      localStorage.setItem('letslats-last-export', JSON.stringify({ 'p_a:SYS-1': 'ex_a' }));
    });
    await page.reload();

    const download = page.getByRole('link', { name: '내려받기' });
    await expect(download).toHaveAttribute('href', '/first-system.shd');
    await select.selectOption('SYS-2');
    await expect(select).toHaveValue('SYS-2');
    await expect(download).toHaveCount(0);
    await page.reload();
    await expect(select).toHaveValue('SYS-2');
    await expect(download).toHaveCount(0);
    await select.selectOption('SYS-1');
    await expect(download).toHaveAttribute('href', '/first-system.shd');
  });

  test('예전 저장 형식(작업 ID만 키)의 마지막 출력도 이 분석 · 계통과 맞으면 복원한다', async ({ page, isMobile }) => {
    test.skip(isMobile, '데스크톱 화면');
    await login(page);
    await page.goto('/#exports?p=p_a');
    await expect(page.getByLabel('계통 선택')).toHaveValue('SYS-1');
    await page.evaluate(() => {
      const key = Object.keys(localStorage).find((k) => k.includes('letslats-mock-db-v3:'))!;
      const db = JSON.parse(localStorage.getItem(key)!);
      db.exports.ex_a = { ...db.exports.ex_p_done, exportId: 'ex_a', analysisId: 'an_p_a', downloadUrl: '/first-system.shd' };
      localStorage.setItem(key, JSON.stringify(db));
      localStorage.setItem('letslats-last-export', JSON.stringify({ p_a: 'ex_a' }));
    });
    await page.reload();
    await expect(page.getByRole('link', { name: '내려받기' })).toHaveAttribute('href', '/first-system.shd');
  });

  test('검증 담당자의 출력 칸에는 다른 분석의 저장된 출력이 자동으로 뜨지 않고, 출력 ID로 열면 보인다', async ({ page, isMobile }) => {
    test.skip(isMobile, '데스크톱 화면');
    await login(page);
    await page.goto('/#exports?p=p_a');
    await expect(page.getByLabel('계통 선택')).toHaveValue('SYS-1');
    await page.evaluate(() => {
      const key = Object.keys(localStorage).find((k) => k.includes('letslats-mock-db-v3:'))!;
      const db = JSON.parse(localStorage.getItem(key)!);
      // 같은 계통 키로 저장됐지만 이전 분석의 출력이다
      db.exports.ex_old = { ...db.exports.ex_p_done, exportId: 'ex_old', analysisId: 'an_old', downloadUrl: '/old-analysis.shd' };
      localStorage.setItem(key, JSON.stringify(db));
      localStorage.setItem('letslats-last-export', JSON.stringify({ 'p_a:SYS-1': 'ex_old' }));
    });
    await becomeVerifier(page);
    const box = page.locator('.verbox');
    await expect(box).toBeVisible();
    await expect(box.getByRole('link', { name: '내려받기' })).toHaveCount(0);
    await expect(box.getByRole('button', { name: '결과 등록' })).toHaveCount(0);

    await page.getByLabel('출력 ID').fill('ex_old');
    await page.getByRole('button', { name: '열기', exact: true }).click();
    await expect(box.getByRole('link', { name: '내려받기' })).toHaveAttribute('href', '/old-analysis.shd');
    await expect(box.getByRole('button', { name: '결과 등록' })).toBeEnabled();

    // 계통을 바꾸면 [열기]로 연 출력을 비우고 그 계통의 출력만 보인다
    await page.getByLabel('계통 선택').selectOption('SYS-2');
    await expect(box.getByRole('link', { name: '내려받기' })).toHaveCount(0);
    await expect(box.getByRole('button', { name: '결과 등록' })).toHaveCount(0);
  });

  /** 기본 계정(123)을 검증 담당자로 바꾼다. 목 모드에는 검증 담당 계정이 따로 없다 */
  async function becomeVerifier(page: Page) {
    await page.evaluate(() => new Promise<void>((done, fail) => {
      const req = indexedDB.open('lets-lats-auth-mock');
      req.onerror = () => fail(req.error);
      req.onsuccess = () => {
        const store = req.result.transaction('users', 'readwrite').objectStore('users');
        const get = store.get('123');
        get.onsuccess = () => { store.put({ ...get.result, account: { ...get.result.account, role: 'VERIFIER' } }, '123').onsuccess = () => done(); };
      };
    }));
    await page.reload();
  }

  test('목록에 없는 모델이면 미확정 필수 항목이 아니라 서버 문구와 [SHD 값 확인으로]가 보인다', async ({ page, isMobile }) => {
    test.skip(isMobile, '데스크톱 시험');
    await login(page);
    // 예시 "완료" 작업(모두 확정)에서 실내기 하나의 확정 모델을 목록에 없는 모델로 바꾼다. 값 항목은 처음 열 때 만들어진다
    // 값 항목은 처음 저장할 때 저장소에 남으므로, 실내기 한 줄을 그대로 다시 확정해 둔다
    await page.goto('/#values?p=p_done');
    const only = page.getByLabel('확정하지 않은 항목만 보기');
    if (await only.isChecked()) await only.uncheck();
    await page.locator('.vals-eq', { hasText: '실내기' }).first().getByRole('button', { name: '확정', exact: true }).click();
    await expect.poll(() => page.evaluate(() => Object.keys(localStorage).some((k) => k.includes('letslats-mock-db-v3:') &&
      Object.values(JSON.parse(localStorage.getItem(k)!).analyses as Record<string, { values?: unknown[] }>).some((x) => x.values?.length)))).toBe(true);
    await page.goto('/#exports?p=p_done');
    await expect(page.getByRole('button', { name: /출력 생성/ })).toBeVisible();
    await page.evaluate(() => {
      const key = Object.keys(localStorage).find((k) => k.includes('letslats-mock-db-v3:'))!;
      const db = JSON.parse(localStorage.getItem(key)!);
      // 값 항목이 저장된 분석은 방금 다시 확정한 이 작업 하나뿐이다
      const sa = Object.values(db.analyses as Record<string, { values?: { valueType: string; status: string; adopted: unknown; original: { elementKind?: string } }[] }>)
        .find((x) => x.values?.length)!;
      const eq = sa.values!.find((v) => v.valueType === 'EQUIPMENT' && v.original.elementKind === 'INDOOR_UNIT')!;
      eq.adopted = { ...eq.original, model: 'XX-NOT-IN-LIST' };
      eq.status = 'CONFIRMED';
      localStorage.setItem(key, JSON.stringify(db));
    });
    await page.reload();
    await page.getByRole('button', { name: /출력 생성/ }).click();
    await expect(page.getByRole('alert').filter({ hasText: 'LATS에서 고를 수 없는 장비 모델이 있습니다.' })).toBeVisible();
    await expect(page.getByText(/미확정 필수 항목/)).toHaveCount(0);
    await expect(page.getByRole('alert').getByText(/^실내기 /)).toBeVisible();
    await page.getByRole('button', { name: 'SHD 값 확인으로' }).click();
    await expect(page).toHaveURL(/#values/);
  });

  test('검증 담당자는 출력 ID로 출력을 열고, 네 단계를 등록하면 산출물 화면에 결과가 보인다', async ({ page, isMobile }) => {
    test.skip(isMobile, '데스크톱 시험');
    await login(page);
    await page.goto('/#exports?p=p_done');
    await page.getByRole('button', { name: /출력 생성/ }).click();
    await expect(page.getByText('준비 완료')).toBeVisible({ timeout: 15_000 });
    const exportId = (await page.locator('dt:has-text("exportId") + dd').textContent())!.trim();

    await becomeVerifier(page);
    await page.evaluate(() => localStorage.removeItem('letslats-last-export'));
    await page.reload();
    await expect(page.getByLabel('계통 선택')).toBeVisible();
    // 현재 작업의 서버 출력은 저장한 로컬 ID가 없어도 복원된다.
    await expect(page.locator('.verbox').getByRole('button', { name: '결과 등록' })).toBeEnabled();
    await page.getByLabel('출력 ID').fill(exportId);
    await page.getByRole('button', { name: '열기', exact: true }).click();
    await expect(page.locator('.verbox')).toContainText(exportId);
    await page.getByRole('button', { name: '결과 등록' }).click();

    const dialog = page.getByRole('dialog');
    await expect(dialog.getByLabel('근거 파일')).toHaveCount(0);
    await dialog.getByLabel('값 대조', { exact: true }).selectOption('SKIPPED');
    await dialog.getByLabel('System Check', { exact: true }).selectOption('FAIL');
    // System Check 실패면 원인을 받기 전에는 등록할 수 없다
    await expect(dialog.getByRole('button', { name: /등록/ })).toBeDisabled();
    await dialog.getByLabel('System Check 실패 원인').fill('경고 3건');
    await dialog.getByRole('button', { name: /등록/ }).click();

    await expect(dialog).toHaveCount(0);
    await expect(page.getByText('SHD 파일 열기통과')).toBeVisible();
    await expect(page.getByText('값 대조하지 않음')).toBeVisible();
    await expect(page.getByText('System Check실패 · 경고 3건')).toBeVisible();
  });

  test('실패 없이 하지 않은 단계만 있으면 [등록]을 막고, 등록 창을 다시 열면 처음 상태다', async ({ page, isMobile }) => {
    test.skip(isMobile, '데스크톱 시험');
    await login(page);
    await page.goto('/#exports?p=p_done');
    await page.getByRole('button', { name: /출력 생성/ }).click();
    await expect(page.getByText('준비 완료')).toBeVisible({ timeout: 15_000 });
    await becomeVerifier(page);
    await page.getByRole('button', { name: '결과 등록' }).click();

    const dialog = page.getByRole('dialog');
    const submit = dialog.getByRole('button', { name: /등록/ });
    await dialog.getByLabel('값 대조', { exact: true }).selectOption('SKIPPED');
    await expect(submit).toBeDisabled();
    await expect(dialog.getByText('네 단계를 모두 통과하거나 실패한 단계가 있어야 등록할 수 있습니다')).toBeVisible();
    // 실패한 단계가 생기면 FAIL로 등록할 수 있다
    await dialog.getByLabel('저장 후 다시 열기', { exact: true }).selectOption('FAIL');
    await dialog.getByLabel('저장 후 다시 열기 실패 원인').fill('열리지 않음');
    await expect(submit).toBeEnabled();
    await expect(dialog.getByText('네 단계를 모두 통과하거나 실패한 단계가 있어야 등록할 수 있습니다')).toHaveCount(0);

    // 취소하고 다시 열면 고른 결과와 실패 원인이 남지 않는다
    await dialog.getByRole('button', { name: '취소' }).click();
    await expect(dialog).toHaveCount(0);
    await page.getByRole('button', { name: '결과 등록' }).click();
    for (const step of ['SHD 파일 열기', '값 대조', '저장 후 다시 열기', 'System Check']) await expect(dialog.getByLabel(step, { exact: true })).toHaveValue('PASS');
    await expect(dialog.getByLabel('저장 후 다시 열기 실패 원인')).toHaveCount(0);
    await expect(submit).toBeEnabled();
  });

  test('작업이 없는 검증 담당 계정도 출력 ID 칸으로 출력을 열어 검증 결과를 등록한다', async ({ page, isMobile }) => {
    test.skip(isMobile, '데스크톱 시험');
    await login(page);
    await page.goto('/#exports?p=p_done');
    const accessoryNotice = page.getByText('장비 부속품 수량은 LATS 실물 검증 대상에서 제외됩니다.', { exact: true });
    await expect(accessoryNotice).toBeVisible({ timeout: 4000 });
    await page.getByRole('button', { name: /출력 생성/ }).click();
    await expect(page.getByText('준비 완료')).toBeVisible({ timeout: 15_000 });
    const exportId = (await page.locator('dt:has-text("exportId") + dd').textContent())!.trim();

    // 열린 작업과 마지막 출력을 지운다: 검증 담당자는 다른 사람의 작업을 열 수 없다(403).
    // 주소에서 작업을 먼저 빼고 지워야, 화면의 상태가 열린 작업을 다시 저장하지 않는다. 지운 뒤에는 바로 새로 고친다(becomeVerifier)
    await page.goto('/#exports');
    await page.evaluate((id) => {
      // 목 출력에는 파일 주소가 없어 검증 칸의 [내려받기]를 보려고 넣는다
      const key = Object.keys(localStorage).find((k) => k.includes('letslats-mock-db-v3:'))!;
      const db = JSON.parse(localStorage.getItem(key)!);
      db.exports[id].downloadUrl = '/verify.shd';
      localStorage.setItem(key, JSON.stringify(db));
      localStorage.removeItem('letslats-last-export');
      const ui = JSON.parse(localStorage.getItem('letslats-ui') ?? '{"state":{}}');
      ui.state.currentProjectId = null;
      localStorage.setItem('letslats-ui', JSON.stringify(ui));
    }, exportId);
    await becomeVerifier(page);
    await expect(page.getByText('열린 작업이 없습니다.')).toBeVisible();
    await expect(page.getByRole('button', { name: /출력 생성/ })).toHaveCount(0);

    await page.getByLabel('출력 ID').fill(exportId);
    await page.getByRole('button', { name: '열기', exact: true }).click();
    await expect(page.locator('.verbox').getByRole('link', { name: '내려받기' })).toHaveAttribute('href', '/verify.shd');
    await expect(accessoryNotice).toBeVisible();
    await page.getByRole('button', { name: '결과 등록' }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByRole('button', { name: /등록/ }).click();
    await expect(dialog).toHaveCount(0);
    await expect(page.getByText('System Check통과')).toBeVisible();

    // 열 수 없는 작업이 주소에 있어도 출력 ID 칸은 보인다
    await page.goto('/#exports?p=p_other');
    await expect(page.getByLabel('출력 ID')).toBeVisible();
  });

  test('고저차를 고치고 [확정]하지 않았으면 일괄 확정을 막고, 고친 값은 줄의 [확정]으로 저장된다', async ({ page, isMobile }) => {
    test.skip(isMobile, '데스크톱 화면');
    await login(page);
    await page.goto('/#values?p=p_a');
    const h = page.locator('.vals-sec', { hasText: '고저차' });
    const bulk = h.getByRole('button', { name: /^값이 있는 고저차 모두 확정/ });
    const row = h.locator('.vals-row').filter({ hasText: '도면에서 읽은 값: 0' });
    const input = row.getByRole('textbox');
    await expect(input).toHaveValue('0');
    await expect(bulk).toBeEnabled();

    // 0을 -12로 고치고 [확정]을 누르지 않으면 일괄 확정을 막는다(원래 값 0이 저장되지 않게)
    await input.fill('-12');
    await expect(bulk).toBeDisabled();
    await expect(h.getByText('입력한 값을 먼저 확정해 주세요')).toBeVisible();
    // 같은 값으로 되돌리면 다시 쓸 수 있다('0.0'도 0과 같다)
    await input.fill('0.0');
    await expect(bulk).toBeEnabled();
    await expect(h.getByText('입력한 값을 먼저 확정해 주세요')).toHaveCount(0);

    // 고친 값은 줄의 [확정]으로 저장된다
    await input.fill('-12');
    await row.getByRole('button', { name: '확정', exact: true }).click();
    await expect(page.locator('#toast')).toContainText('고저차 확정');
    await expect(row).toHaveCount(0);
    await expect(bulk).toBeDisabled(); // 남은 줄은 보류(층고 없음)뿐
    await expect(h.getByText('입력한 값을 먼저 확정해 주세요')).toHaveCount(0);
    await page.getByLabel('확정하지 않은 항목만 보기').uncheck();
    await expect(h.locator('.vals-row').filter({ hasText: '도면에서 읽은 값: 0' }).getByRole('textbox')).toHaveValue('-12');
  });

  test('보류 코드는 서버 문구로, 레이어 역할에서 도면 단위를 골라 다시 분석한다', async ({ page, isMobile }) => {
    test.skip(isMobile, '데스크톱 화면');
    await login(page);
    await page.goto('/#values?p=p_a');
    await expect(page.locator('.vals-sec', { hasText: '고저차' })).toContainText('층고가 없어 수직 길이를 계산하지 못했습니다');
    await expect(page.locator('.vals-sec', { hasText: '도면 단위' })).toContainText('도면의 단위를 알 수 없습니다');

    await page.goto('/#layers?p=p_a');
    const unit = page.getByLabel('도면 단위');
    await expect(unit).toHaveValue('');
    await unit.selectOption('M');
    await page.getByRole('button', { name: '역할 확정 · 새 분석 만들기' }).click();
    await page.getByRole('button', { name: '새 분석 생성' }).click();
    await expect(page).toHaveURL(/#review/);
    await page.goto('/#layers?p=p_a');
    await expect(page.getByLabel('도면 단위')).toHaveValue('M');
  });
});

test('실제 미리보기 좌표(mm, y 위쪽, 큰 값)를 도면 뷰어(1000 × 700)에 맞춰 넣는다', async () => {
  const { fitToViewer } = await import('../src/api/real/analysisMapping');
  const r = fitToViewer(
    [{ id: 'ou', label: 'OU', kind: 'OU', x: -518560, y: 1186201 + 42000 }, { id: 'i1', label: 'I', kind: 'IDU', x: -518560 + 61400, y: 1186201 }],
    [{ itemId: 's1', points: [[-518560, 1228201], [-457160, 1186201]] }] as never,
  );
  for (const n of r.nodes) { expect(n.x).toBeGreaterThanOrEqual(30); expect(n.x).toBeLessThanOrEqual(970); expect(n.y).toBeGreaterThanOrEqual(30); expect(n.y).toBeLessThanOrEqual(670); }
  // y가 뒤집힌다: 위쪽(큰 y)에 있던 실외기가 화면 위(작은 y)로
  expect(r.nodes[0].y).toBeLessThan(r.nodes[1].y);
  expect(r.reviewItems[0].points?.[0]).toEqual([r.nodes[0].x, r.nodes[0].y]);
});
