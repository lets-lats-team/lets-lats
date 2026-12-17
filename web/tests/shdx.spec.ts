import { expect, test } from '@playwright/test';
import { compareShdx, type Comparison } from '../src/lib/shdx';

const pipe = { m_fRealPipeLength: 4, m_dElbowCount: 1 };
const segment = { lengthM: 4, elbows: 1, drawingLiquidMm: 12.70, liquidSource: 'LEGEND', confirmedLiquidMm: 9.52 };
const ref = {
  exportId: 'e1', targetVersion: '1.9.14.0', outdoorModel: 'ODU', systemName: 'SYS',
  segments: [
    { ...segment, path: '0', segmentKey: 'seg-1', branchSource: 'ATTRIBUTE', branchModel: 'PBL-1601H2' },
    ...['1', '2'].map((tag, i) => ({ ...segment, path: '0' + i, segmentKey: 'seg-' + (i + 2), tag, indoorModel: 'IDU' })),
  ],
};
function file() {
  const unit = (tag: string) => ({
    m_dUnitType: 3, m_sUserTag: tag, m_strUnitID: 'MIDU_3', m_strUnitModelName: 'IDU', Pipe: pipe,
    m_dChildCount: 1, Child: { '0_': { m_dUnitType: 4, m_dChildCount: 0, m_strUnitID: '', m_strUnitModelName: 'Room' } },
    m_fRatedPower: 0.03, m_fFLA: 0.18, m_strLiquidDiameter: '12.7', m_strGasDiameter: '28.58',
  });
  const root = {
    m_dUnitType: 2, m_strUnitID: 'BRANCH-52', m_strUnitModelName: 'PBL-3501H2', Pipe: pipe, m_dChildCount: 2,
    m_strLiquidDiameter: '12.7', m_strGasDiameter: '28.58', Child: { '0_MIDU_3': unit('1'), '1_MIDU_3': unit('2') },
  };
  const system = { m_sSystemName: 'SYS', m_bSystemcheck: 1, m_fTotalIndoorPower: 0.06, UnitObject: {
    m_dUnitType: 0, m_strUnitModelName: 'ODU', m_dChildCount: 1, Child: { '1_BRANCH-52': root },
  } };
  const tree = { ProjectInfo: { sVer: '1.9.14.0' }, '000_SYS': system };
  return { tree, system, root, first: root.Child['0_MIDU_3'], second: root.Child['1_MIDU_3'] };
}

function catalogFile() {
  const { tree, root, system, first, second } = file();
  const outdoorModel = 'RPUW181X9H';
  const indoorModel = 'RNW1101A2S';
  const reference = { ...ref, outdoorModel, segments: ref.segments.map(s => ({ ...s, indoorModel })) };
  Object.assign(system.UnitObject, { m_strUnitModelName: outdoorModel, m_strUnitID: 'DODU_1097',
    m_fNominalCapa: 52.2, m_iCheckCode: 132, m_iRefType: 2 });
  const setPipe = (id: number, gas: string, liquid: string) => ({
    Pipe: { ...pipe, m_dPipeModelID: id, m_fPipeLength: 5 }, m_iDiameterID: id,
    m_strLiquidDiameter: liquid, m_strGasDiameter: gas,
  });
  Object.assign(root, setPipe(6, '28.58', '12.7'));
  for (const u of [first, second]) Object.assign(u, setPipe(1, '15.88', '9.52'), {
    m_strUnitID: 'MIDU_1979', m_strUnitModelName: indoorModel, m_fNominalCapa: 11,
    m_iRefType: 2, m_fRatedPower: 0.076, m_fFLA: 1.83, m_iHeightDiv: u === first ? 0 : 1, m_fHeightDiff: 3,
  });
  Object.assign(root, { Child: { '0_MIDU_1979': first, '1_MIDU_1979': second } });
  return { tree, root, first, second, reference, setPipe, run: () => compareShdx(JSON.stringify(tree), reference) };
}

function measuredFile() {
  const { tree, reference, first, second, root, setPipe } = catalogFile();
  const outdoor = tree['000_SYS'].UnitObject;
  const segments: Comparison['segments'] = [{ ...reference.segments[0], path: '0', segmentKey: 'main' }];
  const branch = (i: number) => {
    const path = '0' + i;
    const a = { ...first, m_sUserTag: String(i * 2 + 1) };
    const b = { ...second, m_sUserTag: String(i * 2 + 2), m_strUnitID: 'MIDU_1981', m_fNominalCapa: 14.5,
      m_strUnitModelName: 'RNW1451A2S', m_fRatedPower: 0.11 };
    segments.push({ ...reference.segments[0], path, segmentKey: path });
    [a, b].forEach((unit, j) => segments.push({ ...reference.segments[1], path: path + j,
      segmentKey: path + j, tag: unit.m_sUserTag, indoorModel: unit.m_strUnitModelName }));
    return { ...root, ...setPipe(3, '22.2', '9.52'), Child: { '0_MIDU_1979': a, '1_MIDU_1981': b } };
  };
  const main = { ...root, ...setPipe(7, '28.58', '15.88'), m_strUnitID: 'BRANCH-53', m_strUnitModelName: 'PBL-7001H2',
    Child: { '0_BRANCH-52': branch(0), '1_BRANCH-52': branch(1) } };
  Object.assign(outdoor, { Child: { '1_BRANCH-53': main }, m_fAddRef: 4.1161 });
  return { tree, outdoor, main, reference: { ...reference, segments } };
}

test('실측 장비 조합은 냉매량 경계를 포함하고 누락과 냉매 변경은 보류한다', () => {
  const { tree, reference, outdoor, main } = measuredFile();
  const charge = () => compareShdx(JSON.stringify(tree), reference).checks.find(c => c.label === '추가 냉매량');
  expect(charge()?.status).toBe('일치');
  Object.assign(outdoor, { m_fAddRef: 4.11611 });
  expect(charge()?.status).toBe('확인 필요');
  Object.assign(outdoor, { m_fAddRef: 4.116, m_iRefType: 3 });
  expect(charge()?.status).toBe('미확인');
  Object.assign(outdoor, { m_iRefType: 2 });
  Reflect.deleteProperty(main.Pipe, 'm_dPipeModelID');
  expect(charge()?.status).toBe('미확인');
});

test('기본 관경과 확대 관경이 같으면 길이에 따라 확대를 단정하지 않는다', () => {
  for (const [name, id, code] of [['GPUW160B9S', 'MODU_2190', 148], ['GPUW161C2S', 'MODU_5436', 166]] as const) {
    const { tree, reference, root, setPipe, run } = catalogFile();
    reference.outdoorModel = name;
    Object.assign(tree['000_SYS'].UnitObject, { m_strUnitModelName: name, m_strUnitID: id, m_iCheckCode: code, m_fNominalCapa: 45 });
    Object.assign(root, setPipe(7, '28.58', '15.88'));
    for (const length of [5, 95]) {
      Object.assign(root.Pipe, { m_fPipeLength: length });
      expect(run().checks.find(c => c.label === '주배관')).toMatchObject({
        value: '15.88/28.58 mm', detail: expect.stringContaining('기본과 확대 규격 동일'), status: '참고',
      });
    }
  }
});

test('정격 허용 오차를 포함하고 실길이와 상당 길이는 mm 단위로 비교한다', () => {
  const { first, root, run } = catalogFile();
  first.m_fFLA = 1.82999;
  Object.assign(root.Pipe, { m_fPipeLength: 3.9999 });
  expect(run().warnings).toEqual([]);
  expect(run().checks.find(c => c.label === '최장 상당 길이')?.value).toBe('9 m');
});

test('관경과 분지관 양쪽 출구, 높이 방향, 기본 부속과 정격을 대조한다', () => {
  const { first, second, run, setPipe } = catalogFile();
  Object.assign(first, setPipe(3, '22.2', '9.52'));
  Object.assign(second, setPipe(5, '25.4', '12.7'));
  const { checks, warnings } = run();
  expect(warnings).toEqual([]);
  expect(checks).toEqual(expect.arrayContaining([
    expect.objectContaining({ label: '관경 코드', value: '3 / 3구간', status: '일치' }),
    expect.objectContaining({ label: '분지관', value: '1 / 1개', status: '일치' }),
    expect.objectContaining({ label: '실내기 간 고저차', value: '6 m' }),
    expect.objectContaining({ label: '기본 부속', value: 'PFP-WA5CB 2개' }),
    expect.objectContaining({ label: '추가 냉매량', status: '미확인' }),
  ]));
  Object.assign(first, setPipe(5, '25.4', '12.7'));
  second.m_fFLA = 1.8;
  expect(run().checks.find(r => r.label === '분지관')?.status).toBe('확인 필요');
  expect(run().warnings.join()).toContain('정격 1.83 A');
});

test('확대 경계와 잘못된 관경 코드, 장비 ID, 높이, 상당 길이는 구분한다', () => {
  const { first, root, run } = catalogFile();
  Object.assign(root.Pipe, { m_fPipeLength: 85 });
  const check = (label: string) => run().checks.find(r => r.label === label);
  expect(check('주배관')?.detail).toContain('경계');
  Object.assign(first.Pipe, { m_dPipeModelID: 3 });
  expect(check('관경 코드')?.status).toBe('확인 필요');
  Reflect.deleteProperty(first, 'm_iHeightDiv');
  Reflect.deleteProperty(first.Pipe, 'm_fPipeLength');
  expect(check('실내기 간 고저차')?.status).toBe('미확인');
  expect(check('최장 상당 길이')?.status).toBe('미확인');
  Object.assign(first, { m_fNominalCapa: 8 });
  expect(check('조합비')?.status).toBe('미확인');
  expect(check('기본 부속')?.status).toBe('미확인');
});

test('분지관 ID 변경과 반복된 모델을 경로로 구분하고 전기 사양은 개별 판정한다', () => {
  const { tree, first, second } = file();
  first.m_fRatedPower = 0;
  second.m_fFLA = -1;
  const result = compareShdx(JSON.stringify(tree), ref);
  expect(result.rows).toHaveLength(7);
  expect(result.warnings).toEqual(['1번 IDU 전력 0', '2번 IDU 전류 값 오류']);
  expect(result.rows[0]).toMatchObject({ drawing: 'PBL-1601H2', checked: 'PBL-3501H2' });
  expect(result.rows[1]).toMatchObject({ drawing: 12.7, confirmed: 9.52, checked: 12.7 });
  expect(result.rows[2].drawing).toBeNull();
  Reflect.deleteProperty(first, 'm_fFLA');
  expect(compareShdx(JSON.stringify(tree), ref).warnings).toContain('1번 IDU 전류 누락');
});

test('검사 미완료와 다른 계통 및 중복 키는 결과를 내지 않는다', () => {
  const { tree, system, second } = file();
  const text = JSON.stringify(tree);
  for (const key of ['m_bSystemcheck', 'm_dElbowCount']) {
    expect(() => compareShdx(text.replace('"' + key + '":1', '"' + key + '":1.0000000000000001'), ref)).toThrow();
  }
  expect(() => compareShdx('['.repeat(257) + text + ']'.repeat(257), ref)).toThrow(/256/);
  expect(() => compareShdx(text, { ...ref, segments: Array(2049).fill(segment) })).toThrow(/2048/);
  expect(() => compareShdx(JSON.stringify(Array(2049).fill({ m_dUnitType: 3 })), ref)).toThrow(/2048/);
  for (const t of [text.replace('1.9.14.0', '1.9.14.2'), text.replace('"SYS"', '"SYS2"'),
    text.replace('"m_bSystemcheck"', '"m_bSystemcheck":0,"m_bSystemcheck"'),
    text.replace('"m_fRealPipeLength":4', '"m_fRealPipeLength":4.1'), JSON.stringify({ ...tree, extra: system }),
    text.replace('"0_MIDU_3"', '"1_MIDU_4"'), text.replace('"m_dElbowCount":1', '"m_dElbowCount":-1'),
    text.replace('"ODU"', '"other"'), '{"not valid"', '['.repeat(257) + text + ']'.repeat(257)]) {
    expect(() => compareShdx(t, ref)).toThrow();
  }
  for (const value of [0, null, true, '1', 2]) {
    expect(() => compareShdx(JSON.stringify({ ...tree, '000_SYS': { ...system, m_bSystemcheck: value } }), ref)).toThrow();
  }
  second.m_sUserTag = '1';
  expect(() => compareShdx(JSON.stringify(tree), ref)).toThrow();
});

test.describe('산출물 대조', () => {
  test.use({ baseURL: 'http://localhost:5175' });
  test.skip(!!process.env.PLAYWRIGHT_BASE_URL, '실제 모드 개발 서버에서 시험');

  test('초안 경고를 취소하면 출력하지 않고 동의한 요청에만 확인값을 보낸다', async ({ page }) => {
    const requests: { draftAcknowledged?: boolean }[] = [];
    const createdAt = '2026-12-16T00:00:00Z';
    await page.route(u => u.pathname.startsWith('/api/'), route => {
      const req = route.request();
      const path = new URL(req.url()).pathname;
      if (path.endsWith('/projects/p')) return route.fulfill({ json: {
        projectId: 'p', name: '초안 시험', documents: [{ documentId: 'd', fileName: 'a.dxf', fileSize: 10, role: 'DRAWING', createdAt }],
        analyses: [{ analysisId: 'a', drawingId: 'd', state: 'REVIEW', exports: [], createdAt }],
      } });
      if (path.endsWith('/analyses/a')) return route.fulfill({ json: {
        analysisId: 'a', projectId: 'p', state: 'REVIEW', layers: [], reviewVersion: 3, input: { drawingId: 'd' },
        systems: [{ systemKey: 'SYS', indoorUnitCount: 1, segmentCount: 1, shdRequiredUnconfirmedCount: 0 }],
        reviewItems: [{ itemId: 'v1', status: 'CONFIRMED', systemKey: 'SYS', elementId: 'idu-1', shdRequired: true,
          original: { valueType: 'EQUIPMENT', elementKind: 'INDOOR_UNIT', model: 'RNW1101A2S' } }],
      } });
      if (path.endsWith('/analyses/a/exports')) {
        const body = req.postDataJSON();
        requests.push(body);
        if (!body.draftAcknowledged) return route.fulfill({ status: 422, json: {
          code: 'SHD_DRAFT_CONFIRMATION_REQUIRED', items: [{ itemId: 'v1', targetKey: 'SYS:idu-1', status: 'CONFIRMED' }],
        } });
        return route.fulfill({ status: 202, json: { exportId: 'e', state: 'QUEUED' } });
      }
      if (path.endsWith('/exports/e')) return route.fulfill({ json: {
        exportId: 'e', analysisId: 'a', systemKey: 'SYS', format: 'SHD', reviewVersion: 3, targetVersion: '1.9.14.0',
        draft: true, state: 'READY', sha256: 'ab'.repeat(32), downloadUrl: '/a_draft.shd', createdAt, latsChecks: [],
      } });
      return route.fulfill({ status: 404, json: {} });
    });
    await page.goto('/#exports?p=p');
    const generate = page.getByRole('button', { name: '출력 생성 (A06)' });
    await generate.click();
    const modal = page.getByRole('dialog', { name: 'SHD 초안 출력 확인' });
    await expect(modal).toContainText('전력과 전류가 0');
    await expect(modal).toContainText('RNW1101A2S');
    await modal.getByRole('button', { name: '취소' }).click();
    expect(requests).toHaveLength(1);
    await generate.click();
    await modal.getByRole('button', { name: '동의하고 초안 출력' }).click();
    await expect(page.getByText('SHD 초안', { exact: true }).first()).toBeVisible();
    expect(requests.map(r => r.draftAcknowledged)).toEqual([undefined, undefined, true]);
    await page.reload();
    await expect(page.getByText('SHD 초안', { exact: true }).first()).toBeVisible();
    await generate.click();
    await expect(modal).toBeVisible();
    expect(requests[3]).not.toHaveProperty('draftAcknowledged');
  });

  test('SHDX는 브라우저에서 대조하고 다른 파일을 고르면 이전 결과를 지운다', async ({ page }) => {
    const sent: string[] = [];
    let comparison: Comparison = ref;
    let delay = false;
    let resume!: () => void;
    const pending = new Promise<void>(resolve => { resume = resolve; });
    await page.addInitScript(() => localStorage.setItem('letslats-last-export', JSON.stringify({ 'pr-1:SYS': 'e1' })));
    await page.route(u => u.pathname.startsWith('/api/'), route => {
      const req = route.request();
      const path = new URL(req.url()).pathname;
      if (req.method() !== 'GET') sent.push(req.postData() ?? '');
      const createdAt = '2026-12-16T00:00:00Z';
      if (path.endsWith('/projects/pr-1')) return route.fulfill({ json: {
        projectId: 'pr-1', name: '검사 대조', documents: [{ documentId: 'd1', fileName: 'a.dxf', fileSize: 10, role: 'DRAWING', createdAt }],
        analyses: [{ analysisId: 'an-1', drawingId: 'd1', state: 'REVIEW', exports: [], createdAt }],
      } });
      if (path.endsWith('/analyses/an-1')) return route.fulfill({ json: {
        analysisId: 'an-1', projectId: 'pr-1', state: 'REVIEW', stage: null, layers: [], reviewVersion: 3,
        input: { layerRoles: { P: 'REFRIGERANT_PIPE' }, pipingMode: 'NEW_ROUTE', drawingId: 'd1', unit: 'MM' },
        systems: [{ systemKey: 'SYS', indoorCount: 2, segmentCount: 3 }], reviewItems: [],
      } });
      if (path.endsWith('/exports/e1')) return route.fulfill({ json: {
        exportId: 'e1', analysisId: 'an-1', systemKey: 'SYS', format: 'SHD', reviewVersion: 3, targetVersion: '1.9.14.0',
        state: 'READY', sha256: 'ab'.repeat(32), downloadUrl: '/a.shd', createdAt, latsChecks: [],
      } });
      if (path.endsWith('/exports/e1/comparison')) {
        if (delay) return pending.then(() => route.fulfill({ json: ref }));
        return route.fulfill({ json: comparison });
      }
      return route.fulfill({ status: 404, json: {} });
    });
    await page.goto('/#exports?p=pr-1');
    const pick = page.getByLabel('검사 후 SHDX 선택');
    const { tree, first, system } = file();
    first.m_strLiquidDiameter = '12.700001';
    first.m_fRatedPower = 0;
    const select = () => pick.setInputFiles({ name: 'check.shdx', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(tree)) });
    await expect(pick).toBeAttached({ timeout: 12000 });
    const notice = page.getByText(/SHD 초안에는 장비 부속품과 수량이 포함되지 않습니다/);
    await expect(notice).toBeVisible({ timeout: 4000 });
    await select();
    await expect(page.getByText('1번 IDU 전력 0', { exact: true })).toBeVisible({ timeout: 4000 });
    await expect(page.getByText('check.shdx', { exact: true })).toBeVisible();
    const checks = page.getByRole('region', { name: '카탈로그 기준 대조' });
    await expect(checks).toContainText('실내기 간 고저차');
    await expect(checks).toContainText('추가 냉매량');
    await expect(checks).toContainText('미확인');
    await expect(page.locator('.shdx-list')).toContainText('seg-1');
    await expect(page.getByText('PBL-3501H2', { exact: false })).toBeVisible();
    await expect(page.getByText('SHD 파일 열기미실행')).toBeVisible();
    await expect(page.getByText(/부속품 수량은 LATS 실물 검증 대상에서 제외됩니다/)).toBeVisible();
    await page.getByRole('button', { name: '전체 항목 보기' }).click();
    await expect(page.locator('.shdx-item').filter({ hasText: 'seg-2 / 1번 IDU / 액관' })).toContainText('도면12.7일치');
    await expect(page.getByText('미확인', { exact: true }).first()).toBeVisible();
    await page.locator('.shdx-list').screenshot({ path: test.info().outputPath('comparison.png'), scale: 'css' });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBeTruthy();
    const measured = measuredFile();
    comparison = measured.reference;
    await pick.setInputFiles({ name: 'measured.shdx', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(measured.tree)) });
    await expect(checks).toContainText('4.116 kg');
    await expect(checks).toContainText('PFP-WA5CB 4개');
    await checks.screenshot({ path: test.info().outputPath('catalog.png'), scale: 'css' });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBeTruthy();
    comparison = ref;
    delay = true;
    const started = page.waitForRequest('**/e1/comparison');
    await select();
    await started;
    await expect(page.getByText('1번 IDU 전력 0')).toHaveCount(0);
    delay = false;
    system.m_bSystemcheck = 0;
    await select();
    await expect(page.getByText(/시스템체크를 먼저/)).toBeVisible({ timeout: 4000 });
    resume();
    await expect(page.getByText('1번 IDU 전력 0')).toHaveCount(0);
    await pick.setInputFiles({ name: 'bad.shdx', mimeType: 'application/json', buffer: Buffer.from([255, 254]) });
    await expect(page.getByText(/접근 권한과 파일 형식/)).toBeVisible({ timeout: 4000 });
    expect(sent.join('')).not.toContain('m_sSystemName');
  });
});
