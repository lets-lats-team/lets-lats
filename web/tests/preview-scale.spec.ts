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
  await expect(page.getByRole('group', { name: '도면 층 선택' })).toHaveCount(0);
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

  // 층 이동 구간은 중간 층을 가로지르는 선 대신 양 끝 표식만 그린다
  await expect.soft(page.locator('#cad polyline.seg.riser')).toHaveCount(0);
  await expect.soft(page.locator('#cad polyline.hit[data-id="len-seg-1"]')).toHaveCount(0);
  await expect.soft(page.locator('#cad .riser-end')).toHaveCount(2);
  await expect.soft(page.locator('#cad text', { hasText: '층 이동 구간' })).toHaveCount(2);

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

const labelH = (page: Page, tag: string) => page.locator('#cad text.lbl', { hasText: tag }).evaluate((e) => e.getBoundingClientRect().height);

test('장비 글자는 맞춤 보기보다 확대하면 커지고 2배에서 멈추며, 기호는 그대로다', async ({ page, isMobile }) => {
  test.skip(isMobile, '데스크톱 화면');
  await intercept(page);
  await page.goto('/#review?p=pr-1');
  await expect(page.locator('#cad .unit rect.o')).toHaveCount(3);
  await closeGuide(page);
  // 글꼴이 늦게 바뀌면 글자 높이가 달라지므로 글꼴을 다 받은 뒤 기준 높이를 잰다
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  const h0 = await labelH(page, 'ODU-1');
  const zoom = async (n: number) => { for (let i = 0; i < n; i++) await page.getByRole('button', { name: '확대' }).click(); };
  await zoom(3);
  const h1 = await labelH(page, 'ODU-1');
  console.log(`글자 높이 맞춤 ${h0.toFixed(1)}px, 3번 확대 ${h1.toFixed(1)}px`);
  expect.soft(h1 / h0, '확대하면 글자가 커져야 함').toBeGreaterThan(1.2);
  await zoom(12);
  const h2 = await labelH(page, 'ODU-1');
  await zoom(3);
  const h3 = await labelH(page, 'ODU-1');
  console.log(`글자 높이 많이 확대 ${h2.toFixed(1)}px, 더 확대 ${h3.toFixed(1)}px`);
  expect.soft(h2 / h0, '맞춤 보기의 2배를 넘지 않아야 함').toBeLessThanOrEqual(2.05);
  expect.soft(h2 / h0, '많이 확대하면 2배에 이르러야 함').toBeGreaterThanOrEqual(1.9);
  expect.soft(Math.abs(h3 - h2), '상한에서는 더 커지지 않아야 함').toBeLessThanOrEqual(1);
});

test('실내기 글자가 겹치면 둘 다 숨기지 않고 하나만 남긴다', async ({ page, isMobile }) => {
  test.skip(isMobile, '데스크톱 화면');
  const close = [
    el('ou-1', 'OUTDOOR_UNIT', [[0, 0]], { tag: 'ODU-1' }),
    el('branch-1', 'BRANCH_FITTING', [[0, 345000]]),
    el('idu-1', 'INDOOR_UNIT', [[-100, 345000]], { tag: 'IDU-1' }),
    el('idu-2', 'INDOOR_UNIT', [[100, 345000]], { tag: 'IDU-2' }),
    el('idu-3', 'INDOOR_UNIT', [[0, 352000]], { tag: 'IDU-3' }),
    ...segs.map(([id, from, to]) => el(id, 'PIPE_SEGMENT', id === 'seg-1' ? [[0, 0], [0, 345000]] : [[0, 345000], [id === 'seg-2' ? -100 : id === 'seg-3' ? 100 : 0, id === 'seg-4' ? 352000 : 345000]], { fromNodeId: from, toNodeId: to })),
  ];
  await intercept(page, { analysis: () => ({ ...view, preview: { ...view.preview, elements: close } }) });
  await page.goto('/#review?p=pr-1');
  await expect(page.locator('#cad .unit rect.o')).toHaveCount(3);
  await closeGuide(page);
  await expect(page.locator('#cad text.lbl', { hasText: 'IDU-3' })).toHaveCount(1);
  await expect(page.locator('#cad text.lbl', { hasText: /^IDU-[12]$/ }), '가까운 두 실내기 중 하나는 보여야 함').toHaveCount(1);
});

test('층 이동 구간: 양 끝 표식을 누르면 구간이 선택되고 반대쪽 끝으로 옮긴다', async ({ page, isMobile }) => {
  test.skip(isMobile, '데스크톱 화면');
  await intercept(page);
  await page.goto('/#review?p=pr-1');
  await expect(page.locator('#cad .unit rect.o')).toHaveCount(3);
  await closeGuide(page);
  await expect(page.locator('#cad .riser-link')).toHaveCount(0);
  // 처음 화면은 실내기 쪽이라 실외기는 화면 밖이다. 분기 쪽 끝 표식(data-end=1)을 누르면 실외기 쪽으로 간다
  // 처음 화면(실내기 쪽)으로 옮겨진 뒤에 표식 자리를 잰다. 부하가 크면 첫 그림은 맞춤 보기일 수 있다
  await expect.poll(async () => inside((await page.locator('#cad .ou rect').boundingBox())!, await svgBox(page)),
    { message: '처음에는 실외기가 화면 밖', timeout: 5000 }).toBe(false);
  const mark = (await page.locator('#cad .riser-end[data-end="1"] rect').boundingBox())!;
  await page.mouse.click(mark.x + mark.width / 2, mark.y + mark.height / 2);
  await expect(page.locator('#cad .riser-link'), '고르면 흐린 연결선').toHaveCount(1);
  await expect.poll(async () => inside((await page.locator('#cad .ou rect').boundingBox())!, await svgBox(page)),
    { message: '반대쪽 끝(실외기)이 화면 안으로 와야 함', timeout: 5000 }).toBe(true);
});

test('확인한 층을 고르고 실제 입상 위치에서 반대쪽 층으로 이동한다', async ({ page, isMobile }) => {
  const box = (id: string, floor: string, y: number, purpose = 'INSTALLATION', label = floor) => ({
    id, floor, label, purpose, outline: [[-10000,y-9000],[10000,y-9000],[10000,y+9000],[-10000,y+9000]],
  });
  const floorRegions = [box('floor-1','1층',0), box('floor-2','2층',170000),
    box('floor-3','3층',345000,'INSTALLATION','3층 (설치)'), box('floor-old','3층',385000,'DEMOLITION','3층 (철거)')];
  const path = ['1층','2층','3층'];
  const floorTransitions = [{ from: { floor: '1층', floorId: 'floor-1', point: [0,1000] },
    through: [{ floor: '2층', floorId: 'floor-2', point: [0,170000] }],
    to: { floor: '3층', floorId: 'floor-3', point: [0,344000] } }];
  const elements = [...view.preview.elements.map(e => e.elementId === 'seg-1' ? { ...e, floorPath: path, floorTransitions } : e),
    el('seg-1-run-1','PIPE_SEGMENT',[[0,100000],[1000,100000]])];
  await intercept(page, { analysis: () => ({ ...view, systems: view.systems.map(s => ({ ...s, floorNames: path })),
    preview: { ...view.preview, floorRegions, elements } }) });
  await page.goto('/#review?p=pr-1');
  if (isMobile) await page.getByRole('button', { name: '도면', exact: true }).click();
  await closeGuide(page);
  const picker = page.getByRole('group', { name: '도면 층 선택' });
  await expect(picker.getByRole('button')).toHaveText(['전체','1층','2층','3층 (설치)','3층 (철거)','층 확인 필요']);
  await picker.getByRole('button', { name: '층 확인 필요', exact: true }).click();
  await expect(page.locator('#cad .seg.plain')).toHaveCSS('opacity','1');
  await picker.getByRole('button', { name: '1층', exact: true }).click();
  await expect(page.locator('#cad .ou')).toHaveAttribute('opacity','1');
  await expect(page.locator('#cad .unit').first()).toHaveAttribute('opacity','0.18');
  const mark = page.locator('#cad .riser-end[data-end="0"]');
  await expect(mark).toContainText('1층 → 2층 → 3층');
  await mark.locator('rect').click();
  await expect(picker.getByRole('button', { name: '3층 (설치)', exact: true })).toHaveAttribute('aria-pressed','true');
  await expect(page.locator('#cad .unit').first()).toHaveAttribute('opacity','1');
  await page.locator('#cad .riser-end[data-end="1"] rect').click();
  await expect(picker.getByRole('button', { name: '1층', exact: true })).toHaveAttribute('aria-pressed','true');
  if (isMobile) await page.getByRole('button', { name: '목록', exact: true }).click();
  await expect(page.locator('.tree .ti').filter({ hasText: '구간 1' })).toContainText('1층 → 2층 → 3층');
});

test('한 구간에 입상이 두 개면 누른 표식의 상대 층으로 이동한다', async ({ page, isMobile }) => {
  const regions = [0,170000,345000].map((y,i)=>({
    id: 'floor-'+(i+1), floor: (i+1)+'층', label: (i+1)+'층', purpose:'INSTALLATION',
    outline:[[-10000,y-9000],[10000,y-9000],[10000,y+9000],[-10000,y+9000]],
  }));
  const step = (i:number,y:number) => ({floor:regions[i].floor,floorId:regions[i].id,point:[0,y]});
  const floorTransitions = [
    {from:step(0,1000),to:step(1,169000),through:[]},
    {from:step(1,171000),to:step(2,344000),through:[]},
  ];
  await intercept(page, { analysis: () => ({...view, preview:{...view.preview,floorRegions:regions,
    elements:view.preview.elements.map(e=>e.elementId==='seg-1'?{...e,floorPath:['1층','2층','3층'],floorTransitions}:e)}}) });
  await page.goto('/#review?p=pr-1');
  if (isMobile) await page.getByRole('button', { name: '도면', exact: true }).click();
  await closeGuide(page);
  const picker=page.getByRole('group',{name:'도면 층 선택'});
  await picker.getByRole('button',{name:'2층',exact:true}).click();
  const second=page.locator('#cad .riser-end[data-transition="1"][data-end="0"]');
  await expect(second).toContainText('2층 → 3층');
  await second.locator('rect').click();
  await expect(picker.getByRole('button',{name:'3층',exact:true})).toHaveAttribute('aria-pressed','true');
});

test('관경이 비었고 SHD 필수가 아니면 LATS가 가져올 때 자동 선정이라고 알린다', async ({ page, isMobile }) => {
  test.skip(isMobile, '데스크톱 화면');
  // seg-3은 관경 항목이 SHD 필수라서 그대로 확인을 요청한다
  const dia = { itemId: 'dia-seg-3', elementId: 'seg-3', systemKey: 'SYS-1', kind: 'CAD_VALUE', targetKey: 'seg-3:dia', shdRequired: true, status: 'PENDING', sourceRefs: [], original: { valueType: 'SEGMENT_DIAMETER', gasMm: null, liquidMm: null } };
  await intercept(page, { analysis: () => ({ ...view, reviewItems: [...view.reviewItems, dia] }) });
  await page.goto('/#review?p=pr-1');
  await expect(page.locator('#cad .unit rect.o')).toHaveCount(3);
  await closeGuide(page);
  await expect(page.locator('.ti', { hasText: '구간 2' }).first()).toContainText('LATS가 가져올 때 자동 선정');
  await expect(page.locator('.ti', { hasText: '구간 3' }).first()).toContainText('관경 확인 필요');
});

test('같은 끝 점을 공유하는 층 이동 구간의 표식은 포개지지 않고 따로 누를 수 있다', async ({ page, isMobile }) => {
  test.skip(isMobile, '데스크톱 화면');
  const up = el('seg-5', 'PIPE_SEGMENT', [[0, 345000], [0, 690000]], { fromNodeId: 'branch-1', toNodeId: 'ou-1' });
  const upItem = { ...view.reviewItems[0], itemId: 'len-seg-5', elementId: 'seg-5', targetKey: 'seg-5' };
  await intercept(page, { analysis: () => ({ ...view, preview: { ...view.preview, elements: [...view.preview.elements, up] }, reviewItems: [...view.reviewItems, upItem] }) });
  await page.goto('/#review?p=pr-1');
  await expect(page.locator('#cad .unit rect.o')).toHaveCount(3);
  await closeGuide(page);
  // seg-1의 끝 점(data-end=1)과 seg-5의 첫 점(data-end=0)은 같은 좌표다
  const a = (await page.locator('#cad .riser-end[data-id="len-seg-1"][data-end="1"] rect').boundingBox())!;
  const b = (await page.locator('#cad .riser-end[data-id="len-seg-5"][data-end="0"] rect').boundingBox())!;
  expect(a.y + a.height <= b.y || b.y + b.height <= a.y, '두 표식이 서로 겹치지 않아야 함').toBe(true);
});

test('누르기가 취소(pointercancel)되면 구간을 고르지 않는다', async ({ page, isMobile }) => {
  test.skip(isMobile, '데스크톱 화면');
  await intercept(page);
  await page.goto('/#review?p=pr-1');
  await expect(page.locator('#cad .unit rect.o')).toHaveCount(3);
  await closeGuide(page);
  const tag = (n: number) => page.locator('#cad text', { hasText: `구간 ${n} ·` });
  await expect(tag(1)).toHaveCount(1);
  const hit = (await page.locator('#cad polyline.hit[data-id="len-seg-3"]').boundingBox())!;
  await page.mouse.move(hit.x + hit.width / 2, hit.y + hit.height / 2);
  await page.mouse.down();
  await page.locator('#cad').dispatchEvent('pointercancel', { pointerId: 1, pointerType: 'mouse' });
  await page.mouse.up();
  await expect(tag(3)).toHaveCount(0);
  await expect(tag(1)).toHaveCount(1);
});

test('층 이동 구간을 목록에서 고르면 양 끝을 잇는 흐린 선이 보인다', async ({ page, isMobile }) => {
  test.skip(isMobile, '데스크톱 화면');
  await intercept(page);
  await page.goto('/#review?p=pr-1');
  await expect(page.locator('#cad .unit rect.o')).toHaveCount(3);
  await closeGuide(page);
  await expect(page.locator('#cad .riser-link')).toHaveCount(0);
  await page.locator('.ti', { hasText: '구간 2' }).first().click();
  await expect(page.locator('#cad .riser-link')).toHaveCount(0);
  await page.locator('.ti', { hasText: '구간 1' }).first().click();
  await expect(page.locator('#cad .riser-link')).toHaveCount(1);
});
