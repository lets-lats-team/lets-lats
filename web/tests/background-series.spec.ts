import { expect, test, type Page } from '@playwright/test';
import type { components } from '../src/api/generated/openapi';
import type { CatalogModel } from '../src/api/contracts';

async function login(page: Page) {
  await page.goto('/#projects');
  await page.getByLabel('아이디').fill('123');
  await page.getByLabel('비밀번호').fill('123456');
  await page.getByRole('button', { name: '로그인하기' }).click();
  await expect(page).toHaveURL(/#top$/);
}

test('A04A: 점이 2개 안 되는 선과 이름 없는 방은 버리고, rooms가 없으면 빈 목록', async () => {
  const { fromBackground } = await import('../src/api/real/analysisMapping');
  const b = fromBackground({
    bounds: { minX: 0, minY: 0, maxX: 10, maxY: 10 }, simplifiedToleranceMm: 50,
    polylines: [{ points: [[0, 0], [10, 0], [10, 10]] }, { points: [[1, 1]] }],
    rooms: [{ text: ' 강의실 501 ', x: 5, y: 5 }, { text: '', x: 1, y: 1 }],
  } as components['schemas']['PreviewBackground']);
  expect(b.polylines).toEqual([[[0, 0], [10, 0], [10, 10]]]);
  expect(b.rooms).toEqual([{ text: '강의실 501', x: 5, y: 5 }]);
  expect(fromBackground({ bounds: { minX: 0, minY: 0, maxX: 1, maxY: 1 }, simplifiedToleranceMm: 50, polylines: [] }).rooms).toEqual([]);
});

test('배경은 배관과 같은 변환(viewFit)으로 옮겨 같은 자리에 겹친다', async () => {
  const { fitToViewer, toViewer } = await import('../src/api/real/analysisMapping');
  const r = fitToViewer(
    [{ id: 'ou', label: 'OU', kind: 'OU', x: -518560, y: 1228201 }, { id: 'i1', label: 'I', kind: 'IDU', x: -457160, y: 1186201 }],
    [],
  );
  expect(r.viewFit).not.toBeNull();
  expect(toViewer(r.viewFit!, [-518560, 1228201])).toEqual([r.nodes[0].x, r.nodes[0].y]);
  expect(toViewer(r.viewFit!, [-457160, 1186201])).toEqual([r.nodes[1].x, r.nodes[1].y]);
  expect(fitToViewer([], []).viewFit).toBeNull();
});

test('실외기 모델은 정한 시리즈 순서로 묶고, 모르는 시리즈는 뒤에, 시리즈 없는 모델은 맨 뒤에 둔다', async () => {
  const { bySeries } = await import('../src/lib/catalog');
  const m = (model: string, series: string | null): CatalogModel => ({ model, series, kind: 'OUTDOOR_UNIT' });
  const g = bySeries([m('a', 'SUPER II GEO'), m('b', null), m('c', 'NEW'), m('d', 'MULTI V i (프리미엄)'), m('e', 'SUPER 5'), m('f', 'SUPER 5')]);
  expect(g.map((x) => x.series)).toEqual(['MULTI V i (프리미엄)', 'SUPER 5', 'SUPER II GEO', 'NEW', null]);
  expect(g[1].models.map((x) => x.model)).toEqual(['e', 'f']);
});

test('대조 줄 이름: 모델이 있으면 모델, 모델 없이 용량으로 센 줄은 "실내기 6 kW"', async () => {
  const { comparisonLabel } = await import('../src/lib/catalog');
  const c = (v: object) => ({ valueType: 'COMPARISON' as const, ...v });
  expect(comparisonLabel(c({ kind: 'INDOOR_UNIT', model: null, capacityKw: 6 }))).toBe('실내기 6 kW');
  expect(comparisonLabel(c({ kind: 'INDOOR_UNIT', model: null, capacityKw: 7.2 }))).toBe('실내기 7.2 kW');
  expect(comparisonLabel(c({ kind: 'INDOOR_UNIT', model: 'RNW072QT2S', capacityKw: 7.2 }))).toBe('실내기 RNW072QT2S');
  expect(comparisonLabel(c({ kind: 'INDOOR_UNIT', model: null, capacityKw: null }))).toBe('실내기');
});

test.describe('Mock 화면', () => {
  test.skip(!!process.env.PLAYWRIGHT_BASE_URL, 'MSW 목 계정 시험');

  test('건축 배경과 방 이름이 배관 아래에 그려지고 "건축" 스위치로 끄고 켠다', async ({ page, isMobile }) => {
    test.skip(isMobile, '데스크톱 화면');
    await login(page);
    await page.goto('/#review?p=p_sample_b');
    const arch = page.locator('#cad g.arch');
    await expect(arch.locator('path')).toHaveCount(1);
    await expect(arch.locator('text.room', { hasText: '강의실 501' })).toHaveCount(1);
    // 배경이 배관보다 먼저(아래 겹)
    const order = await page.locator('#cad').evaluate((svg) => {
      const all = [...svg.querySelectorAll('g.arch, polyline.seg')];
      return all.findIndex((e) => e.matches('g.arch'));
    });
    expect(order).toBe(0);
    await page.getByRole('button', { name: '사용 가이드 닫기' }).click();
    await page.getByRole('button', { name: '레이어' }).click();
    const sw = page.getByRole('checkbox', { name: /건축 배경/ });
    await sw.uncheck();
    await expect(arch).toHaveCount(0);
    expect(await page.locator('#cad polyline.seg').count()).toBeGreaterThan(0);
    await sw.check();
    await expect(arch.locator('path')).toHaveCount(1);
  });

  test('실외기 모델 목록이 시리즈별로 묶이고, SHD 값 확인에는 문서 대조 줄이 없다', async ({ page, isMobile }) => {
    test.skip(isMobile, '데스크톱 화면');
    await login(page);
    await page.goto('/#values?p=p_a');
    await expect(page.locator('.vals-sec', { hasText: '장비 모델' })).toBeVisible();
    await expect(page.getByText('실내기 6 kW')).toHaveCount(0);

    const ou = page.locator('.vals-eq').filter({ hasText: 'SAM-DVM-20HP' }).first();
    await ou.getByRole('button', { name: '전체 목록' }).click();
    const dialog = page.getByRole('dialog', { name: '모델 목록' });
    const heads = dialog.locator('.vals-cat-group h3');
    await expect(heads.first()).toContainText('MULTI V i (프리미엄)');
    expect((await heads.allTextContents()).map((t) => t.replace(/\s*\d+개$/, ''))).toEqual(
      ['MULTI V i (프리미엄)', 'SUPER 5', 'MULTI V S', 'GHP', 'GHP HYBRID', 'SUPER IV GEO', 'SUPER II GEO'],
    );
    await expect(dialog.getByRole('group', { name: 'SUPER 5' }).getByRole('button', { name: /RPUW200X9E/ })).toBeVisible();
  });
});

test('원본 위치: 등록한 문서 이름과 시트 · 셀, 쪽 · 조항으로 적는다', async () => {
  const { sourceText } = await import('../src/lib/compare');
  const docs = [{ documentId: 'd1', fileName: '공내역서.xlsx' }, { documentId: 'd2', fileName: '시방서.pdf' }];
  expect(sourceText({ kind: 'XLSX', documentId: 'd1', sourceRefId: 's', sheet: '내역', cell: 'F27' }, docs)).toBe('공내역서.xlsx · 내역 F27');
  expect(sourceText({ kind: 'PDF', documentId: 'd2', sourceRefId: 's', page: 12, clauseNo: '3.2.1', area: null }, docs)).toBe('시방서.pdf · 12쪽 · 3.2.1');
  expect(sourceText({ kind: 'XLSX', documentId: 'x', sourceRefId: 's', sheet: '내역', cell: 'A1' }, docs)).toBe('내역서 · 내역 A1');
});

test.describe('문서 대조 화면(Mock)', () => {
  test.skip(!!process.env.PLAYWRIGHT_BASE_URL, 'MSW 목 계정 시험');

  test('실제 대조 항목을 판정 순서로 보이고, 판정 · 검토 상태 · 원본 위치를 따로 보이며 판정으로 거른다', async ({ page, isMobile }) => {
    test.skip(isMobile, '데스크톱 화면');
    await login(page);
    await page.goto('/#compare?p=p_a');
    await expect(page.getByText('가상')).toHaveCount(0);
    await expect(page.getByText('P2')).toHaveCount(0);
    const rows = page.locator('.cmp-table tbody tr');
    await expect(rows).toHaveCount(5);
    // 차이 → 조건 미충족 → 비교 보류 → 일치
    await expect(rows.nth(0)).toContainText('실내기 6 kW');
    await expect(rows.nth(0)).toContainText('차이');
    await expect(rows.nth(0)).toContainText('공내역서 F27');
    await expect(rows.nth(1)).toContainText('조건 미충족 후보');
    await expect(rows.nth(1)).toContainText('12쪽 · 3.2.1');
    await expect(rows.nth(2)).toContainText('비교 보류');
    await expect(rows.nth(4)).toContainText('실내기 7.2 kW');
    await page.getByRole('group', { name: '판정 거르기' }).getByRole('button', { name: /^일치/ }).click();
    await expect(rows).toHaveCount(2);
  });
});
