import { expect, test } from '@playwright/test';
import type { ValueItem } from '../src/api/contracts';

test('규격 추천은 미확정이며 빈 모델명끼리 일괄 적용하지 않는다', async ({ page }) => {
  await page.goto('/#projects');
  await page.getByLabel('아이디').fill('123');
  await page.getByLabel('비밀번호').fill('123456');
  await page.getByRole('button', { name: '로그인하기' }).click();
  await page.waitForURL(/#top$/);
  await page.goto('/#values?p=p_done');
  const only = page.getByLabel('확정하지 않은 항목만 보기');
  if (await only.isChecked()) await only.uncheck();
  await page.locator('.vals-eq').first().getByRole('button', { name: '확정', exact: true }).click();
  await expect(page.locator('#toast')).toContainText('확정');
  await page.evaluate(() => {
    const key = Object.keys(localStorage).find((k) => k.includes('letslats-mock-db-v3:'))!;
    const db = JSON.parse(localStorage.getItem(key)!);
    const values = Object.values(db.analyses as Record<string, { values?: ValueItem[] }>).find((a) => a.values?.length)!.values!;
    let indoorIndex = 0;
    for (const v of values) {
      if (v.original.valueType !== 'EQUIPMENT') continue;
      v.status = 'PENDING';
      v.adopted = null;
      if (v.original.elementKind === 'INDOOR_UNIT') {
        v.original.model = null;
        v.original.capacityKw = 7.1;
        v.typeText = '4WAY 카세트';
        v.modelCandidates = [{ model: 'RNW072QT2S', coolingKw: 7.2, reason: 'NEXT_LARGER' }];
        indoorIndex++;
        if (indoorIndex === 2) {
          v.requirements = { ambiguous: false, documentModel: 'RNW072QT2S', documentNotes: ['내역서 3쪽 / 지정 모델 RNW072QT2S'] };
          v.modelCandidates[0].reason = 'EXACT_MODEL';
        } else if (indoorIndex === 3) {
          v.requirements = { ambiguous: false, modelConflict: true, documentModel: 'RNW052QT2S', documentNotes: ['내역서 3쪽 / 모델 충돌 RNW072QT2S / RNW052QT2S'] };
          v.original.model = 'RNW072QT2S';
          v.modelCandidates = [];
        }
      } else {
        v.original.model = 'rpuw-200x9e';
        v.original.capacityKw = 45;
        v.requirements = { ambiguous: false, documentNotes: ['내역서 3쪽 / 에너지 효율 1등급 충족 여부 확인 필요', '내역서 7쪽 / 기존 제어기 연동과 호환성 확인 필요'] };
        v.modelCandidates = [{ model: 'RPUW200X9E', coolingKw: 56, reason: 'EXACT_MODEL' }];
      }
    }
    localStorage.setItem(key, JSON.stringify(db));
  });
  await page.reload();
  const row = page.locator('.vals-eq').filter({ hasText: '실내기' }).first();
  await expect(row).toContainText('추천 후보');
  await expect(row).toContainText('7.1 kW');
  await expect(row).toContainText('7.2 kW');
  const confirm = row.getByRole('button', { name: '확정', exact: true });
  await expect(confirm).toBeDisabled();
  await row.getByRole('button', { name: /RNW072QT2S/ }).click();
  await expect(row.getByText(/같은 모델/)).toHaveCount(0);
  await expect(confirm).toBeEnabled();
  await expect(page.getByRole('button', { name: '고른 1개 확정' })).toBeEnabled();
  const outdoor = page.locator('.vals-eq').filter({ hasText: 'RPUW200X9E' }).first();
  await expect(outdoor).toContainText('지정 모델');
  await expect(outdoor).not.toContainText('추천 후보');
  await expect(outdoor).not.toContainText('카탈로그에 없는 모델');
  await expect(outdoor).toContainText('도면 지정 모델');
  await expect(outdoor).toContainText('1등급 충족 여부 확인 필요');
  await expect(outdoor).toContainText('기존 제어기 연동과 호환성 확인 필요');
  const specified = page.locator('.vals-eq').filter({ hasText: '문서 지정 모델' }).first();
  await expect(specified).toContainText('내역서 3쪽');
  await expect(specified).not.toContainText('추천 후보');
  await expect(specified.getByRole('button', { name: '확정', exact: true })).toBeEnabled();
  await expect(specified.locator('[aria-pressed="true"]')).toContainText('RNW072QT2S');
  await expect(outdoor.locator('[aria-pressed="true"]')).toContainText('RPUW200X9E');
  const conflict = page.locator('.vals-eq').filter({ hasText: '모델 충돌' }).first();
  await expect(conflict.getByRole('button', { name: '확정', exact: true })).toBeDisabled();
  await expect(conflict.getByRole('button', { name: /지정 모델 RNW052QT2S/, pressed: false })).toBeEnabled();
  await expect(conflict).not.toContainText('추천 후보');
  await expect(conflict).toContainText('사용할 모델을 직접 선택');
  await conflict.getByRole('button', { name: /지정 모델 RNW072QT2S/, pressed: false }).click();
  await expect(conflict.getByRole('button', { name: '확정', exact: true })).toBeEnabled();
  await expect(page.getByRole('button', { name: '고른 1개 확정' })).toBeEnabled();
  await row.getByRole('button', { name: '전체 목록' }).click();
  await page.getByRole('dialog').getByRole('button', { name: /RNW052QT2S/ }).click();
  await expect(row).toContainText('RNW052QT2S');
  await expect(row).not.toContainText('토출 방향 확인 필요');
  await expect(outdoor).toContainText('냉방 용량 확인 필요');
  await row.getByRole('button', { name: '전체 목록' }).click();
  await page.getByRole('dialog').getByRole('button', { name: /RNW072BE2S/ }).click();
  await expect(row).toContainText('토출 방향 확인 필요');
  await page.reload();
  await expect(confirm).toBeDisabled();
});

test.describe('이전 분석의 도면 지정값', () => {
  test.use({ baseURL: 'http://localhost:5175' });
  test.skip(!!process.env.PLAYWRIGHT_BASE_URL, '실제 모드 개발 서버에서 시험');

  test('문서 수량 보류로 후보가 비어도 같은 종류의 지정값만 선택하고 직접 확정할 때 저장한다', async ({ page }) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    const saved: unknown[] = [];
    const model = 'RNW1101A2S';
    const kind = 'INDOOR_UNIT';
    await page.route(url => url.pathname.startsWith('/api/'), route => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      if (request.method() === 'PATCH') {
        saved.push(request.postDataJSON());
        return route.fulfill({ json: { reviewVersion: 1 } });
      }
      if (path.endsWith('/catalog/models')) return route.fulfill({ json: [
        { model, kind, coolingKw: 11, shdVerified: false, powerSupply: '1/2/220/60', refrigerant: 'R410A' },
        { model: 'OTHER', kind: 'OUTDOOR_UNIT', coolingKw: 11, shdVerified: false },
      ] });
      if (path.endsWith('/projects/p')) return route.fulfill({ json: {
        projectId: 'p', name: '지정값 검토', documents: [{ documentId: 'd', role: 'DRAWING', fileName: 'a.dxf' }],
        analyses: [{ analysisId: 'a', drawingId: 'd', state: 'REVIEW', exports: [] }],
      } });
      if (path.endsWith('/analyses/a')) return route.fulfill({ json: {
        analysisId: 'a', projectId: 'p', state: 'REVIEW', reviewVersion: 0, compareVersion: 0,
        input: { drawingId: 'd', documentIds: ['b'] }, systems: [{ systemKey: 'S', indoorUnitCount: 2, segmentCount: 3 }],
        reviewItems: [model, 'OTHER', model, model].map((name, i) => ({
          itemId: 'v' + i, elementId: 'idu-' + i, systemKey: 'S', status: 'PENDING', shdRequired: true,
          original: { valueType: 'EQUIPMENT', elementKind: kind, model: name, capacityKw: i === 2 ? 7 : 11 },
          requirements: { ambiguous: false, documentNotes: ['내역서 E25 / 장비 규격과 수량 또는 지정 대상 확인 필요'],
            ...(i === 3 ? { powerSupply: '3/4/380/60', refrigerant: 'R32' } : {}) },
          modelCandidates: i === 3 ? [{ model, coolingKw: 11, reason: 'EXACT_MODEL' }] : [],
        })),
      } });
      return route.fulfill({ status: 404, json: {} });
    });
    await page.goto('/#values?p=p');
    const first = page.locator('.vals-eq').first();
    await expect(first.getByRole('button', { name: new RegExp(model), pressed: true })).toBeVisible();
    await expect(first).toContainText('LATSER에서 SHD 출력 보류');
    await expect(page.locator('.vals-eq').nth(1).getByRole('button', { name: '확정', exact: true })).toBeDisabled();
    const capacity = page.locator('.vals-eq').nth(2);
    await expect(capacity.getByRole('button', { name: '확정', exact: true })).toBeDisabled();
    await expect(capacity.getByRole('button', { name: new RegExp(model), pressed: false })).toBeEnabled();
    const mismatch = page.locator('.vals-eq').last();
    await expect(mismatch).toContainText('전원 요구 3/4/380/60 / 제품 1/2/220/60');
    await expect(mismatch).toContainText('냉매 요구 R32 / 제품 R410A');
    const confirm = mismatch.getByRole('button', { name: '확정', exact: true });
    await expect(confirm).toBeDisabled();
    await expect(page.getByRole('button', { name: '고른 0개 확정' })).toBeDisabled();
    const designated = first.getByRole('button', { name: new RegExp(model) });
    await expect(designated).toHaveClass(/b-sec/, { timeout: 3000 });
    expect(await designated.evaluate(el => el.getBoundingClientRect().width)).toBeLessThanOrEqual(240);
    expect(await designated.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
    await designated.click();
    await expect(designated).toHaveClass(/b-pri/);
    await expect(page.getByRole('button', { name: '고른 1개 확정' })).toBeEnabled();
    await designated.click();
    await expect(designated).toHaveAttribute('aria-pressed', 'false');
    await expect(first.getByRole('button', { name: '확정', exact: true })).toBeDisabled();
    await expect(page.getByRole('button', { name: '고른 0개 확정' })).toBeDisabled();
    await designated.click();
    await expect(designated).toHaveAttribute('aria-pressed', 'true');
    await expect(page.getByRole('button', { name: '고른 1개 확정' })).toBeEnabled();
    await mismatch.getByRole('button', { name: new RegExp(model), pressed: false }).click();
    await expect(confirm).toBeEnabled();
    expect(saved).toHaveLength(0);
    await first.getByRole('button', { name: '확정', exact: true }).click();
    await expect.poll(() => saved.length).toBe(1);
    expect(saved[0]).toMatchObject({ items: [{ itemId: 'v0', action: 'CONFIRM', value: { model, capacityKw: 11 } }] });
    await confirm.click();
    await expect.poll(() => saved.length).toBe(2);
    expect(saved[1]).toMatchObject({ items: [{ itemId: 'v3', action: 'CONFIRM', value: { model, capacityKw: 11 } }] });
  });
});
