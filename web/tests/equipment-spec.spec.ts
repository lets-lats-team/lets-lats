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
          v.requirements = { ambiguous: false, documentNotes: ['내역서 3쪽 / 모델 충돌 RNW072QT2S / MMU-UP0241H-K'] };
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
  await expect(specified.getByRole('button', { name: '확정', exact: true })).toBeDisabled();
  const conflict = page.locator('.vals-eq').filter({ hasText: '모델 충돌' }).first();
  await expect(conflict).toContainText('MMU-UP0241H-K');
  await expect(conflict).not.toContainText('추천 후보');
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
