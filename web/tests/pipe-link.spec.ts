import { expect, test, type Page } from '@playwright/test';
import type { Analysis, Project, TopologyHints } from '../src/api/contracts';
import { a03Body, reanalysisBody } from '../src/lib/reanalysis';
import { brokenTopology } from '../src/api/mock/topology';
import { groupSelected, holdLabel, linkSummary } from '../src/lib/topology';

/* ---------- 본문 · 맞춰 보기 (브라우저 없이) ---------- */

const analysis = {
  analysisId: 'an_1', layers: [{ name: 'P', role: 'REFRIGERANT_PIPE' }],
  input: {
    floorCount: 4, floorHeightM: 3.6, drawingId: 'd1', documentIds: ['doc1'], scope: { building: 'A', floors: ['3F'] }, unit: 'MM', scale: 100,
    pipingMode: 'NEW_ROUTE', layerRoles: { P: 'REFRIGERANT_PIPE', X: 'UNKNOWN' }, topologyHints: { links: [{ from: [1, 2], to: [3, 4], floors: 3 }], units: [] },
  },
} as unknown as Analysis;
const project = { drawing: { documentId: 'd1' }, documents: [{ documentId: 'doc1' }] } as unknown as Project;

test('다시 분석: A04 input 전부와 지금까지 지정한 배관 잇기를 그대로 다시 보낸다', () => {
  const hints: TopologyHints = { links: [{ from: [1, 2], to: [3, 4], floors: 3 }, { from: [5, 6], to: [7, 8], floors: 0 }], units: [{ x: 9, y: 9, kind: 'OUTDOOR' }] };
  const b = reanalysisBody(analysis, project, { topologyHints: hints });
  expect(b).toMatchObject({
    drawingId: 'd1', documentIds: ['doc1'], scope: { building: 'A', floors: ['3F'] }, unit: 'MM', scale: 100, pipingMode: 'NEW_ROUTE',
    floorCount: 4, floorHeightM: 3.6, layerRoles: { P: 'REFRIGERANT_PIPE', X: 'UNKNOWN' }, topologyHints: hints,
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

test.describe('같은 층 연결 후보', () => {
  test.use({ baseURL: 'http://localhost:5175' });
  test.skip(!!process.env.PLAYWRIGHT_BASE_URL, '실제 모드 개발 서버에서 시험');

  test('실내기 0대 묶음에서도 실외기 접속을 함께 선택하고 취소한 뒤 적용한다', async ({ page, isMobile }) => {
    const links = [101, 303].map((x) => ({
      from: [x, 1000], to: [x, 1010.967], floors: 0, candidate: 'CONTACT-0123456789abcdef',
    }));
    const topology = brokenTopology();
    const fragment = { ...topology.fragments[0], indoorUnitCount: 0, suggestions: links };
    const posted: unknown[] = [];
    await page.route((u) => u.pathname.startsWith('/api/'), (route) => {
      const req = route.request();
      if (req.method() === 'POST') {
        posted.push(req.postDataJSON());
        return route.fulfill({ status: 202, json: { analysisId: 'an-2' } });
      }
      const path = new URL(req.url()).pathname;
      if (path.endsWith('/topology')) return route.fulfill({ json: { ...topology, fragments: [fragment] } });
      if (path.endsWith('/projects/pr-1')) return route.fulfill({ json: {
        projectId: 'pr-1', name: '연결 확인',
        documents: [{ documentId: 'd1', fileName: 'a.dxf', fileSize: 10, role: 'DRAWING', createdAt: '2026-12-16T00:00:00Z' }],
        analyses: [
          { analysisId: 'an-1', drawingId: 'd1', state: 'REVIEW', exports: [], createdAt: '2026-12-16T00:00:00Z' }],
      } });
      if (path.endsWith('/analyses/an-1')) return route.fulfill({ json: {
        analysisId: 'an-1', projectId: 'pr-1', state: 'REVIEW', stage: null, layers: analysis.layers,
        input: { ...analysis.input, topologyHints: null }, systems: [], reviewItems: [],
      } });
      return route.fulfill({ status: 404, json: {} });
    });
    await page.goto('/#link?p=pr-1');
    const guide = page.getByRole('button', { name: '사용 가이드 닫기' });
    if (await guide.count()) await guide.click();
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
    await expect(dialog).toContainText('이은 곳 3개, 실외기 · 장비 지정 2개');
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
