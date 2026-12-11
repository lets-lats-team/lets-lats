import { expect, test, type Page } from '@playwright/test';

test.skip(!!process.env.PLAYWRIGHT_BASE_URL, '실제 모드 개발 서버(5175)에서 응답을 가로채는 시험');
test.use({ baseURL: 'http://localhost:5175' });

// 실외기에서 345 m 떨어진 곳에 실내기 3대가 7~14 m 간격으로 있는 한 계통(좌표 mm, y 위쪽)
const el = (elementId: string, elementKind: string, points: number[][], extra = {}) => ({ elementId, elementKind, points, ...extra });
const nodeEls = [
  el('ou-1', 'OUTDOOR_UNIT', [[0, 0]], { tag: 'ODU-1' }),
  el('branch-1', 'BRANCH_FITTING', [[0, 345000]]),
  el('idu-1', 'INDOOR_UNIT', [[-7000, 345000]], { tag: 'IDU-1' }),
  el('idu-2', 'INDOOR_UNIT', [[7000, 345000]], { tag: 'IDU-2' }),
  el('idu-3', 'INDOOR_UNIT', [[0, 352000]], { tag: 'IDU-3' }),
];
const segs: [string, string, string, number[][], string][] = [
  ['seg-1', 'ou-1', 'branch-1', [[0, 0], [0, 345000]], 'FIELD_INPUT'],
  ['seg-2', 'branch-1', 'idu-1', [[0, 345000], [-7000, 345000]], 'PLANAR'],
  ['seg-3', 'branch-1', 'idu-2', [[0, 345000], [7000, 345000]], 'PLANAR'],
  ['seg-4', 'branch-1', 'idu-3', [[0, 345000], [0, 352000]], 'PLANAR'],
];
const view = {
  analysisId: 'an-1', projectId: 'pr-1', state: 'REVIEW', stage: null, attemptNo: 1, maxAttempts: 3, compareVersion: 1, reviewVersion: 1, layers: [],
  input: { documentIds: [], drawingId: 'dr-1', pipingMode: 'NEW_ROUTE', scope: { building: null, floors: [] } },
  systems: [{ systemKey: 'SYS-1', outdoorUnitTag: 'ODU-1', segmentCount: 4, indoorUnitCount: 3, pendingCount: 4, heldCount: 0, shdRequiredUnconfirmedCount: 0, lengthSummaries: [] }],
  preview: {
    systemKey: 'SYS-1', hasBackground: false, bounds: { minX: -7000, minY: 0, maxX: 7000, maxY: 352000 },
    elements: [...nodeEls, ...segs.map(([id, from, to, points]) => el(id, 'PIPE_SEGMENT', points, { fromNodeId: from, toNodeId: to }))],
  },
  reviewItems: segs.map(([id, , , , lengthKind]) => ({
    itemId: `len-${id}`, elementId: id, systemKey: 'SYS-1', kind: 'CAD_VALUE', targetKey: id, shdRequired: true, status: 'PENDING', sourceRefs: [],
    original: { valueType: 'SEGMENT_LENGTH', lengthKind, lengthM: lengthKind === 'FIELD_INPUT' ? 345 : 7, elbowCount: 0 },
  })),
};
const project = {
  projectId: 'pr-1', name: '배율 시험', aiEnabled: false, createdAt: '2026-12-11T00:00:00Z', documents: [],
  analyses: [{ analysisId: 'an-1', createdAt: '2026-12-11T00:00:00Z', drawingId: 'dr-1', exports: [], state: 'REVIEW' }],
};

const background = {
  bounds: { minX: -8000, minY: 340000, maxX: 8000, maxY: 353000 }, simplifiedToleranceMm: 50,
  polylines: [{ points: [[-8000, 340000], [8000, 340000], [8000, 353000]] }],
  rooms: [
    { text: '로비', x: -3000, y: 346000 }, { text: '로비', x: -1800, y: 346000 },
    { text: '회의실', x: 7000, y: 351000 }, { text: '복도', x: -7000, y: 351000 },
  ],
};

type Opts = { background?: boolean; analysis?: (systemKey: string | null) => object };
async function intercept(page: Page, { background: withBackground = false, analysis }: Opts = {}) {
  const base = withBackground ? { ...view, preview: { ...view.preview, hasBackground: true } } : view;
  await page.route((u) => u.pathname.startsWith('/api/'), (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    const json = path === '/api/projects/pr-1' ? project
      : path === '/api/analyses/an-1' ? (analysis ? analysis(url.searchParams.get('systemKey')) : base)
      : path === '/api/analyses/an-1/background' && withBackground ? background : null;
    return json ? route.fulfill({ json }) : route.fulfill({ status: 404, json: { status: 404, code: 'NOT_FOUND', title: 'x', detail: 'x', type: 'about:blank' } });
  });
}

type Box = { x: number; y: number; width: number; height: number };
const inside = (b: Box, c: Box) => b.x >= c.x && b.y >= c.y && b.x + b.width <= c.x + c.width && b.y + b.height <= c.y + c.height;
const svgBox = async (page: Page) => (await page.locator('#cad').boundingBox())!;
const closeGuide = async (page: Page) => {
  const guide = page.getByRole('button', { name: '사용 가이드 닫기' });
  if (await guide.count()) await guide.click();
};

test('방 이름: 도면에 같은 이름이 가까이 두 번 있으면 확대해도 하나만 그리고, 다른 이름은 떨어져 있으면 모두 그린다', async ({ page, isMobile }) => {
  test.skip(isMobile, '데스크톱 화면');
  await intercept(page, { background: true });
  await page.goto('/#review?p=pr-1');
  const room = (t: string) => page.locator('#cad text.room', { hasText: t });
  await expect(room('회의실')).toHaveCount(1);
  await expect(room('복도')).toHaveCount(1);
  await expect(room('로비')).toHaveCount(1);
  await closeGuide(page);
  for (let i = 0; i < 3; i++) await page.getByRole('button', { name: '확대' }).click();
  await expect(room('로비')).toHaveCount(1);
  await expect(room('회의실')).toHaveCount(1);
});

test('실내기 기호는 화면 크기가 고정이라 345 m 떨어진 계통에서도 겹치지 않고, 층 이동 구간은 점선 표시', async ({ page, isMobile }) => {
  test.skip(isMobile, '데스크톱 화면');
  await intercept(page);
  await page.goto('/#review?p=pr-1');
  const rects = page.locator('#cad .unit rect.o');
  await expect(rects).toHaveCount(3);
  await closeGuide(page);

  const boxes = async () => Promise.all((await rects.all()).map((r) => r.boundingBox()));
  const before = await boxes();
  let overlaps = 0;
  for (let i = 0; i < before.length; i++) for (let j = i + 1; j < before.length; j++) {
    const a = before[i]!, b = before[j]!;
    if (a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height) overlaps++;
  }
  const frame = await svgBox(page);
  expect.soft(before.every((b) => inside(b!, frame)), '첫 화면에서 실내기 3대가 모두 도면 안에 있어야 함').toBe(true);
  const pct = async () => parseInt((await page.locator('.zoomv').textContent())!, 10);
  const pct0 = await pct();
  console.log(`첫 화면 실내기 사각형 폭 ${before[0]!.width.toFixed(1)}px, 겹친 쌍 ${overlaps}`);
  expect.soft(overlaps, '첫 화면에서 실내기 사각형이 서로 겹침').toBe(0);

  await page.getByRole('button', { name: '확대' }).click();
  expect.soft(await pct(), '확대하면 배율 표시가 커져야 함').toBeGreaterThan(pct0);
  const after = await boxes();
  console.log(`확대 뒤 실내기 사각형 폭 ${after[0]!.width.toFixed(1)}px`);
  expect.soft(Math.abs(after[0]!.width - before[0]!.width), '확대해도 기호 화면 폭은 같아야 함').toBeLessThanOrEqual(1);

  await expect.soft(page.locator('#cad polyline.seg.riser')).toHaveCount(1);
  await expect.soft(page.locator('#cad text', { hasText: '층 이동' })).toHaveCount(1);

  await page.getByRole('button', { name: '맞춤 보기' }).click();
  const svg = (await page.locator('#cad').boundingBox())!;
  const ou = (await page.locator('#cad .ou rect').boundingBox())!;
  expect(ou.x >= svg.x && ou.y >= svg.y && ou.x + ou.width <= svg.x + svg.width && ou.y + ou.height <= svg.y + svg.height, '맞춤 보기에서 실외기가 화면 안에 있어야 함').toBe(true);
});

// 같은 아이디(ou-1 · idu-1 …)를 쓰는 두 번째 계통: 실외기에서 오른쪽으로 100 m
const sys2 = {
  elements: [
    el('ou-1', 'OUTDOOR_UNIT', [[0, 0]], { tag: 'ODU-2' }),
    el('branch-1', 'BRANCH_FITTING', [[100000, 0]]),
    el('idu-1', 'INDOOR_UNIT', [[100000, -7000]], { tag: 'IDU-1' }),
    el('idu-2', 'INDOOR_UNIT', [[100000, 7000]], { tag: 'IDU-2' }),
    el('idu-3', 'INDOOR_UNIT', [[107000, 0]], { tag: 'IDU-3' }),
    el('seg-1', 'PIPE_SEGMENT', [[0, 0], [100000, 0]], { fromNodeId: 'ou-1', toNodeId: 'branch-1' }),
    el('seg-2', 'PIPE_SEGMENT', [[100000, 0], [100000, -7000]], { fromNodeId: 'branch-1', toNodeId: 'idu-1' }),
    el('seg-3', 'PIPE_SEGMENT', [[100000, 0], [100000, 7000]], { fromNodeId: 'branch-1', toNodeId: 'idu-2' }),
    el('seg-4', 'PIPE_SEGMENT', [[100000, 0], [107000, 0]], { fromNodeId: 'branch-1', toNodeId: 'idu-3' }),
  ],
};
const twoSystems = [...view.systems, { ...view.systems[0], systemKey: 'SYS-2', outdoorUnitTag: 'ODU-2' }];

test('계통을 바꾸면 아이디가 같아도 새 계통의 실내기 쪽으로 처음 화면을 다시 맞춘다', async ({ page, isMobile }) => {
  test.skip(isMobile, '데스크톱 화면');
  await intercept(page, {
    analysis: (key) => key === 'SYS-2'
      ? {
        ...view, systems: twoSystems, preview: { ...view.preview, systemKey: 'SYS-2', elements: sys2.elements },
        reviewItems: view.reviewItems.map((r) => ({ ...r, systemKey: 'SYS-2' })),
      }
      : { ...view, systems: twoSystems },
  });
  await page.goto('/#review?p=pr-1');
  await expect(page.locator('#cad .unit rect.o')).toHaveCount(3);
  await closeGuide(page);
  await page.getByLabel('계통 선택').selectOption('SYS-2');
  await expect(page.locator('#cad text.lbl', { hasText: 'ODU-2' })).toHaveCount(1);
  await expect.poll(async () => {
    const frame = await svgBox(page);
    return (await page.locator('#cad .unit rect.o').all()).length === 3
      && (await Promise.all((await page.locator('#cad .unit rect.o').all()).map((r) => r.boundingBox()))).every((b) => inside(b!, frame));
  }, { message: '계통을 바꾼 뒤 실내기 3대가 모두 도면 안에 있어야 함', timeout: 5000 }).toBe(true);
});

test('이어지지 않은 배관(검토 항목 없음)도 처음 화면 범위에 넣는다', async ({ page, isMobile }) => {
  test.skip(isMobile, '데스크톱 화면');
  const stray = el('seg-9', 'PIPE_SEGMENT', [[30000, 345000], [30000, 352000]]);
  await intercept(page, { analysis: () => ({ ...view, preview: { ...view.preview, elements: [...view.preview.elements, stray] } }) });
  await page.goto('/#review?p=pr-1');
  await expect(page.locator('#cad polyline.seg.plain')).toHaveCount(1);
  await closeGuide(page);
  await expect.poll(async () => inside((await page.locator('#cad polyline.seg.plain').boundingBox())!, await svgBox(page)),
    { message: '이어지지 않은 배관이 처음 화면 안에 있어야 함', timeout: 5000 }).toBe(true);
});

test('도면에서 배관 선을 누르면 그 구간이 선택되고, 구간을 고르면 양 끝 장비가 화면 안에 들어온다', async ({ page, isMobile }) => {
  test.skip(isMobile, '데스크톱 화면');
  await intercept(page);
  await page.goto('/#review?p=pr-1');
  await expect(page.locator('#cad .unit rect.o')).toHaveCount(3);
  await closeGuide(page);
  const tag = (n: number) => page.locator('#cad text', { hasText: `구간 ${n} ·` });
  await expect(tag(1)).toHaveCount(1);
  const hit = (await page.locator('#cad polyline.hit[data-id="len-seg-3"]').boundingBox())!;
  await page.mouse.click(hit.x + hit.width / 2, hit.y + hit.height / 2);
  await expect.soft(tag(3), '도면의 배관 선을 눌러도 선택돼야 함').toHaveCount(1, { timeout: 3000 });

  // 345 m 층 이동 구간을 목록에서 고르면 실외기와 분기가 모두 보인다
  await page.locator('.ti', { hasText: '구간 1' }).first().click();
  await expect.poll(async () => {
    const frame = await svgBox(page);
    return inside((await page.locator('#cad .ou rect').boundingBox())!, frame) && inside((await page.locator('#cad rect.br').boundingBox())!, frame);
  }, { message: '선택한 구간의 양 끝 장비가 도면 안에 있어야 함', timeout: 5000 }).toBe(true);
});
