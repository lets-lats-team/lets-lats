import { expect, test } from '@playwright/test';
import { signupAndLogin } from './account';
import { floorBody, parseFloorCount, parseFloorHeight, parseInstallationHeight } from '../src/lib/floorInputs';

test('층 수 · 층고 검사: 비우면 빼고, 0 · 음수 · 소수 층 수 · 문자는 보내지 않는다', () => {
  expect(parseFloorCount('')).toEqual({ value: null, error: null });
  expect(parseFloorCount(' 3 ')).toEqual({ value: 3, error: null });
  for (const bad of ['0', '-1', '2.5', 'abc']) expect(parseFloorCount(bad).error).not.toBeNull();
  expect(parseFloorHeight('3.6')).toEqual({ value: 3.6, error: null });
  for (const bad of ['0', '-3', 'NaN', 'x']) expect(parseFloorHeight(bad).error).not.toBeNull();
  expect(floorBody(parseFloorCount(''), parseFloorHeight(''))).toEqual({});
  expect(floorBody(parseFloorCount('0'), parseFloorHeight('3.6'))).toEqual({ floorHeightM: 3.6 });
  expect(floorBody(parseFloorCount('3'), parseFloorHeight('3.6'))).toEqual({ floorCount: 3, floorHeightM: 3.6 });
  expect(parseInstallationHeight('0.0')).toEqual({ value: 0, error: null });
  for (const bad of ['-1', 'Infinity', '문자']) expect(parseInstallationHeight(bad).error).not.toBeNull();
});

test.describe('레이어 역할 화면의 층 수 · 층고', () => {
  test.skip(!!process.env.PLAYWRIGHT_BASE_URL, 'Mock 시험');

  test('도면에서 찾은 층 수를 적용해 보내고, 다시 열면 보낸 값이 채워진다', async ({ page }) => {
    await page.goto('/#projects');
    await signupAndLogin(page);
    await page.goto('/#layers?p=p_sample_b');
    const count = page.getByLabel('층 수', { exact: true });
    const height = page.getByLabel('층고 (m)');
    const branch = page.getByLabel('분기관 높이 (m)');
    const indoor = page.getByLabel('실내기 높이 (m)');
    await expect(branch).toHaveValue('');
    await expect(indoor).toHaveValue('');
    await branch.fill('3.2');
    await expect(page.getByText('분기관 높이와 실내기 높이를 함께 입력해 주세요.')).toBeVisible();
    await page.getByRole('button', { name: '바닥형 0.0 m' }).click();
    await expect(indoor).toHaveValue('0.0');
    await indoor.fill('-1');
    await expect(page.getByText('설치 높이는 0 이상인 숫자로 입력해 주세요.')).toBeVisible();
    await page.getByRole('button', { name: '바닥형 0.0 m' }).click();
    // 이전 분석 입력값이 없으면 도면에서 찾은 층 수를 미리 채운다
    await expect(count).toHaveValue('3');
    await expect(page.getByText('도면에서 찾은 층 수입니다. 근거: 1층, 2층, 3층, 지붕층')).toBeVisible();

    await count.fill('0');
    await expect(page.getByText('층 수는 1 이상 정수로 입력해 주세요.')).toBeVisible();
    await count.fill('');
    await expect(page.getByText('도면에서 찾은 층 수:')).toContainText('(근거: 1층, 2층, 3층, 지붕층)');
    await height.fill('3.6');
    await expect(page.getByText('수직 구간은 층 수와 층고가 모두 있어야 계산됩니다')).toBeVisible();

    await page.getByRole('button', { name: '도면에서 찾은 층 수 3 적용' }).click();
    await expect(count).toHaveValue('3');
    await expect(page.getByText('도면에서 찾은 층 수:')).toHaveCount(0);

    await page.getByRole('button', { name: '역할 확정 · 새 분석 만들기' }).click();
    await expect(page.getByRole('dialog')).toContainText('층 수 3 · 층고 3.6 m로 수직 구간을 계산합니다.');
    await page.getByRole('button', { name: '새 분석 생성' }).click();
    await expect(page).toHaveURL(/#review\?p=p_sample_b/);

    await page.goto('/#layers?p=p_sample_b');
    await expect(page.getByLabel('층 수', { exact: true })).toHaveValue('3');
    await expect(page.getByLabel('층고 (m)')).toHaveValue('3.6');
    await expect(branch).toHaveValue('3.2');
    await expect(indoor).toHaveValue('0');
  });
});
