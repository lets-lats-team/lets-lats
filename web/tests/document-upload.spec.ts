import { expect, test, type Page, type Request } from '@playwright/test';
import { writeFile } from 'node:fs/promises';
import { signupAndLogin } from './account';

test.skip(!!process.env.PLAYWRIGHT_BASE_URL, 'MSW 목 계정 시험');

const dxf = ['0', 'SECTION', '2', 'ENTITIES', '0', 'LINE', '8', 'REFRIGERANT', '10', '0', '20', '0', '11', '1', '21', '1', '0', 'ENDSEC', '0', 'EOF', ''].join('\n');
const file = (name: string, size = 64) => ({ name, mimeType: 'application/octet-stream', buffer: Buffer.alloc(size, 1) });

async function pick(page: Page, role: '내역서' | '시방서' | '공고문') {
  await page.getByRole('radiogroup', { name: '올릴 문서 종류' }).getByText(role, { exact: true }).click();
}

test('도면 등록 화면(A02A · A02 계약): 문서 종류별로 올리고, .xls와 50 MB 초과는 요청 전에 막는다', async ({ page }) => {
  const sent: { url: string; body: Record<string, unknown> }[] = [];
  page.on('request', (r: Request) => {
    if (r.method() === 'POST' && /\/api\/projects\/[^/]+\/(uploads|documents)$/.test(r.url())) sent.push({ url: r.url(), body: r.postDataJSON() });
  });
  await page.goto('/#projects');
  await signupAndLogin(page);
  await page.goto('/#register');
  await expect(page.getByText(/작업명과 도면으로 작업을 만들면 내역서 · 시방서 · 공고문을 올릴 수 있습니다/)).toBeVisible();
  await page.getByLabel('작업명', { exact: true }).fill('문서 올리기 시험');
  await page.getByLabel('설비 도면').setInputFiles({ ...file('배관.dxf'), buffer: Buffer.from(dxf) });
  await page.getByRole('button', { name: '작업 만들기' }).click();
  await expect(page.getByRole('radiogroup', { name: '올릴 문서 종류' })).toBeVisible();

  // 요청 본문은 계약 그대로: A02A fileSize, A02 sizeBytes · scope · revision 없음
  const drawingUpload = sent.find((s) => s.url.endsWith('/uploads'))!;
  expect(Object.keys(drawingUpload.body).sort()).toEqual(['contentType', 'fileName', 'fileSize', 'role']);

  await pick(page, '내역서');
  await page.getByLabel('내역서 파일').setInputFiles([file('공내역서.xlsx'), file('공내역서.pdf')]);
  await pick(page, '시방서');
  await page.getByLabel('시방서 파일').setInputFiles(file('시방서.pdf'));
  await pick(page, '공고문');
  await page.getByLabel('공고문 파일').setInputFiles(file('공고문.hwp'));
  // 도면 줄도 '등록됨'이라 개수로 세지 않고 문서마다 등록이 끝났는지 본다
  for (const [name, role] of [['공내역서.xlsx', '내역서'], ['공내역서.pdf', '내역서'], ['시방서.pdf', '시방서'], ['공고문.hwp', '공고문']]) {
    const row = page.locator('.file', { hasText: name });
    await expect(row).toContainText('등록됨');
    await expect(row).toContainText(role);
  }

  const docs = sent.filter((s) => s.url.endsWith('/documents')).map((s) => s.body);
  expect(docs.map((b) => b.role)).toEqual(expect.arrayContaining(['DRAWING', 'BOQ', 'BOQ', 'SPEC', 'NOTICE']));
  for (const b of docs) expect(Object.keys(b).sort()).toEqual(['fileName', 'objectKey', 'requestId', 'role']);

  // .xls와 50 MB 초과는 서버에 요청하지 않고 화면에서 막는다
  const before = sent.length;
  await pick(page, '내역서');
  await page.getByLabel('내역서 파일').setInputFiles(file('예전내역서.xls'));
  await expect(page.locator('.file', { hasText: '예전내역서.xls' })).toContainText('XLSX로 저장해서 올려 주세요');
  await pick(page, '시방서');
  const big = test.info().outputPath('큰시방서.pdf');
  await writeFile(big, Buffer.alloc(52_428_801, 1)); // 50 MiB + 1바이트
  await page.getByLabel('시방서 파일').setInputFiles(big);
  await expect(page.locator('.file', { hasText: '큰시방서.pdf' })).toContainText('50 MB 이하 파일만 올릴 수 있습니다');
  expect(sent.length).toBe(before);
});

test('대조 범위는 입력 후 올린 문서와 판독 요청에만 보낸다', async ({ page }) => {
  await page.goto('/#projects');
  await signupAndLogin(page);
  await page.goto('/#register');
  await page.getByLabel('작업명', { exact: true }).fill('층 범위 시험');
  await page.getByLabel('설비 도면').setInputFiles({ ...file('시험.dxf'), buffer: Buffer.from(dxf) });
  await page.getByRole('button', { name: '작업 만들기' }).click();
  await page.getByLabel('대조 건물').fill('연구동');
  await page.getByLabel('대조 층').fill('2층, 3층');
  const scope = { building: '연구동', floors: ['2층', '3층'] };
  const doc = page.waitForRequest(r => r.method() === 'POST' && r.url().endsWith('/documents'));
  await page.getByLabel('내역서 파일').setInputFiles(file('내역서.pdf'));
  expect((await doc).postDataJSON().scope).toEqual(scope);
  await expect(page.locator('.file', { hasText: '내역서.pdf' })).toContainText('등록됨');
  const analysis = page.waitForRequest(r => r.method() === 'POST' && r.url().endsWith('/analyses'));
  await page.getByRole('button', { name: '판독 시작' }).click();
  expect((await analysis).postDataJSON().scope).toEqual(scope);
});

test('파일이 올라가지 않으면 다시 올리기로 A02A부터 새로 받는다', async ({ page }) => {
  const uploads: string[] = [];
  const requestIds: string[] = [];
  page.on('request', (r) => {
    if (r.method() !== 'POST') return;
    if (/\/uploads$/.test(r.url())) uploads.push(r.url());
    if (/\/documents$/.test(r.url())) requestIds.push(r.postDataJSON().requestId);
  });
  await page.goto('/#projects');
  await signupAndLogin(page);
  await page.goto('/#register');
  await page.getByLabel('작업명', { exact: true }).fill('다시 올리기 시험');
  await page.getByLabel('설비 도면').setInputFiles({ ...file('배관.dxf'), buffer: Buffer.from(dxf) });
  await page.getByRole('button', { name: '작업 만들기' }).click();
  await expect(page.getByRole('button', { name: '판독 시작' })).toBeVisible(); // 도면 등록이 끝난 뒤

  // 서명 PUT이 S3에서 거절된 것처럼 한 번 실패시킨다(MSW 시험용 스위치)
  await page.evaluate(() => sessionStorage.setItem('letslats-mock-fail-upload', '1'));
  const uploadsBefore = uploads.length;
  await pick(page, '시방서');
  await page.getByLabel('시방서 파일').setInputFiles(file('시방서.pdf'));
  const row = page.locator('.file', { hasText: '시방서.pdf' });
  await expect(row).toContainText('파일이 올라가지 않았습니다. 다시 올려 주세요.');
  await row.getByRole('button', { name: '다시 올리기' }).click();
  await expect(row).toContainText('등록됨');
  expect(uploads.length - uploadsBefore).toBe(2);
  expect(new Set(requestIds).size).toBe(requestIds.length);
});

test('등록(A02) 응답을 못 받으면 다시 올리기는 같은 본문으로 A02만 다시 보낸다', async ({ page }) => {
  let uploads = 0;
  const bodies: string[] = [];
  page.on('request', (r) => {
    if (r.method() !== 'POST') return;
    if (/\/uploads$/.test(r.url())) uploads += 1;
    if (/\/documents$/.test(r.url())) bodies.push(r.postData() ?? '');
  });
  await page.goto('/#projects');
  await signupAndLogin(page);
  await page.goto('/#register');
  await page.getByLabel('작업명', { exact: true }).fill('등록 응답 유실 시험');
  await page.getByLabel('설비 도면').setInputFiles({ ...file('배관.dxf'), buffer: Buffer.from(dxf) });
  await page.getByRole('button', { name: '작업 만들기' }).click();
  await expect(page.getByRole('button', { name: '판독 시작' })).toBeVisible();

  await page.evaluate(() => sessionStorage.setItem('letslats-mock-lose-register', '1'));
  const uploadsBefore = uploads;
  const bodiesBefore = bodies.length;
  await pick(page, '내역서');
  await page.getByLabel('내역서 파일').setInputFiles(file('공내역서.xlsx'));
  const row = page.locator('.file', { hasText: '공내역서.xlsx' });
  await expect(row.getByRole('button', { name: '다시 올리기' })).toBeVisible();
  await row.getByRole('button', { name: '다시 올리기' }).click();
  await expect(row).toContainText('등록됨');
  expect(uploads - uploadsBefore).toBe(1); // A02A와 PUT은 처음 한 번뿐
  const sent = bodies.slice(bodiesBefore);
  expect(sent).toHaveLength(2);
  expect(sent[1]).toBe(sent[0]); // 같은 requestId · 같은 본문
});

test('Mock 작업 등록 화면: 문서마다 종류를 고르고, 다시 열어도 역할과 함께 보인다', async ({ page }) => {
  await page.goto('/#projects');
  await page.getByLabel('아이디').fill('123');
  await page.getByLabel('비밀번호').fill('123456');
  await page.getByRole('button', { name: '로그인하기' }).click();
  await expect(page).toHaveURL(/#top$/);
  await page.goto('/#register?p=p_a');
  await pick(page, '내역서');
  await page.getByLabel('내역서 파일').setInputFiles(file('공내역서.xlsx'));
  await pick(page, '공고문');
  await page.getByLabel('공고문 파일').setInputFiles(file('공고문.pdf'));
  await expect(page.locator('.file', { hasText: '등록됨' })).toHaveCount(3); // 도면 + 2
  await page.reload();
  await expect(page.locator('.file', { hasText: '공내역서.xlsx' })).toContainText('내역서');
  await expect(page.locator('.file', { hasText: '공고문.pdf' })).toContainText('공고문');
  await expect(page.locator('.file', { hasText: '설비 도면' })).toHaveCount(1);
});

/** 도면 등록 화면에서 작업을 만들고 도면까지 등록한다 */
async function createProject(page: Page, name: string) {
  await page.goto('/#projects');
  await signupAndLogin(page);
  await page.goto('/#register');
  await page.getByLabel('작업명', { exact: true }).fill(name);
  await page.getByLabel('설비 도면').setInputFiles({ ...file('배관.dxf'), buffer: Buffer.from(dxf) });
  await page.getByRole('button', { name: '작업 만들기' }).click();
  await expect(page.getByRole('button', { name: '판독 시작' })).toBeVisible();
}

test('X로 고른 도면을 취소하고, 등록한 도면과 문서를 서버에서도 지운다', async ({ page }) => {
  const deleted: string[] = [];
  const scope = { building: '연구동', floors: ['2층', '3층'] };
  const analysed: { documentIds: string[]; scope?: typeof scope }[] = [];
  page.on('request', (r) => {
    if (r.method() === 'DELETE') deleted.push(r.url());
    if (r.method() === 'POST' && /\/analyses$/.test(r.url())) analysed.push(r.postDataJSON());
  });
  await page.goto('/#projects');
  await signupAndLogin(page);
  await page.goto('/#register');
  // 올리기 전: 선택만 풀리고 서버에는 요청하지 않는다
  await page.getByLabel('작업명', { exact: true }).fill('파일 취소 시험');
  const input = page.getByLabel('설비 도면');
  await input.setInputFiles({ ...file('잘못.dxf'), buffer: Buffer.from(dxf) });
  await page.getByRole('button', { name: '선택 취소: 잘못.dxf' }).click();
  await expect(page.locator('.file')).toHaveCount(0);
  await expect(input).toHaveValue('');
  await expect(page.getByRole('button', { name: '작업 만들기' })).toBeDisabled();
  expect(deleted).toHaveLength(0);

  // 등록한 도면을 지우고 다른 도면을 올린다
  await input.setInputFiles({ ...file('잘못.dxf'), buffer: Buffer.from(dxf) });
  await page.getByRole('button', { name: '작업 만들기' }).click();
  await page.getByRole('button', { name: '파일 지우기: 잘못.dxf' }).click();
  await expect(page.getByText('잘못.dxf')).toHaveCount(0);
  await expect(page.getByRole('button', { name: '판독 시작' })).toHaveCount(0);
  expect(deleted).toHaveLength(1);
  await input.setInputFiles({ ...file('배관.dxf'), buffer: Buffer.from(dxf) });
  await page.getByRole('button', { name: '도면 올리기' }).click();
  await expect(page.getByRole('button', { name: '판독 시작' })).toBeVisible();

  await page.getByLabel('대조 건물').fill(scope.building);
  await page.getByLabel('대조 층').fill(scope.floors.join(', '));
  await page.getByLabel('내역서 파일').setInputFiles([file('맞는내역서.xlsx'), file('잘못내역서.pdf')]);
  await expect(page.getByText('등록된 문서 2개를 함께 판독합니다.')).toBeVisible();
  await page.getByRole('button', { name: '파일 지우기: 잘못내역서.pdf' }).click();
  await expect(page.getByText('등록된 문서 1개를 함께 판독합니다.')).toBeVisible();
  await expect(page.getByText('잘못내역서.pdf')).toHaveCount(0);
  await page.getByRole('button', { name: '판독 시작' }).click();
  await expect(page.getByRole('heading', { name: '레이어 목록' })).toBeVisible();
  expect(analysed[0].documentIds).toHaveLength(1);
  expect(deleted).toHaveLength(2);
  expect(deleted[1].split('/').pop()).not.toBe(analysed[0].documentIds[0]);
  expect(analysed[0].scope).toEqual(scope);

  // 판독에 쓴 문서는 지우지 않고 이유를 알린다
  await page.getByRole('button', { name: '파일 지우기: 맞는내역서.xlsx' }).click();
  await expect(page.getByText('이미 판독에 쓴 파일이라 지울 수 없습니다.')).toBeVisible();
  await expect(page.locator('.file', { hasText: '맞는내역서.xlsx' })).toContainText('등록됨');
});

test('올리는 중에 X를 누르면 멈추고 등록하지 않는다', async ({ page }) => {
  await createProject(page, '올리기 취소 시험');
  let registered = 0;
  page.on('request', (r) => { if (r.method() === 'POST' && /\/documents$/.test(r.url())) registered += 1; });
  await page.evaluate(() => sessionStorage.setItem('letslats-mock-hold-upload', '1'));
  await page.getByLabel('내역서 파일').setInputFiles(file('취소.pdf'));
  await page.getByRole('button', { name: '올리기 취소: 취소.pdf' }).click();
  await expect(page.locator('.file', { hasText: '취소.pdf' })).toHaveCount(0);
  await page.evaluate(() => sessionStorage.removeItem('letslats-mock-hold-upload'));
  await expect(page.getByRole('button', { name: '판독 시작' })).toBeEnabled();
  await page.waitForTimeout(500);
  expect(registered).toBe(0);
});

test('Mock 작업 등록 화면: X로 문서를 지우면 다시 열어도 없다', async ({ page }) => {
  await page.goto('/#projects');
  await page.getByLabel('아이디').fill('123');
  await page.getByLabel('비밀번호').fill('123456');
  await page.getByRole('button', { name: '로그인하기' }).click();
  await expect(page).toHaveURL(/#top$/);
  await page.goto('/#register?p=p_a');
  await page.getByLabel('내역서 파일').setInputFiles(file('공내역서.xlsx'));
  const row = page.locator('.file', { hasText: '공내역서.xlsx' });
  await expect(row).toContainText('등록됨');
  await page.reload();
  await row.getByRole('button', { name: '파일 지우기: 공내역서.xlsx' }).click();
  await expect(row).toHaveCount(0);
  await page.reload();
  await expect(page.locator('.file', { hasText: '설비 도면' })).toHaveCount(1);
  await expect(row).toHaveCount(0);
});
