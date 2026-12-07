import { expect, test } from '@playwright/test';

test.skip(!!process.env.PLAYWRIGHT_BASE_URL, 'MSW 목 계정 시험');

/**
 * 창 폭을 줄여도 화면이 일그러지지 않는지:
 * 페이지가 가로로 넘치지 않고, 상단 바 · 하단 단추 줄이 넘치지 않으며, 상단 바와 버튼 글자가 두 줄로 꺾이지 않는다
 */
const views = ['top', 'projects', 'register?p=p_done', 'layers?p=p_done', 'review?p=p_done', 'review?p=p_a', 'link?p=p_a', 'table?p=p_done', 'summary?p=p_done', 'exports?p=p_done', 'account'];
const widths = [1280, 1100, 981, 900, 760, 600, 390, 320];

test('창 폭을 줄여도 상단 바와 버튼이 줄바꿈되거나 넘치지 않는다', async ({ page }) => {
  test.skip(test.info().project.name === 'phone', '폭을 직접 바꿔 보므로 데스크톱에서만 본다');
  test.setTimeout(300_000);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/#projects');
  await page.getByLabel('아이디').fill('123'); await page.getByLabel('비밀번호').fill('123456');
  await page.getByRole('button', { name: '로그인하기' }).click(); await page.waitForURL(/#top$/);
  for (const v of views) {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/#' + v); await page.waitForTimeout(1000);
    for (const w of widths) {
      await page.setViewportSize({ width: w, height: 900 });
      const bad = await page.evaluate(() => {
        const out: string[] = [];
        if (document.documentElement.scrollWidth > innerWidth + 1) out.push(`페이지 가로 넘침 ${document.documentElement.scrollWidth}`);
        document.querySelectorAll<HTMLElement>('.top, .nav .wrap, .sum-bar, .bnav').forEach((el) => {
          if (el.getBoundingClientRect().width && el.scrollWidth > el.clientWidth + 1) out.push(`넘침 .${el.className} ${el.scrollWidth}>${el.clientWidth}`);
        });
        document.querySelectorAll<HTMLElement>('.top > *, .top .account-menu > *, .btn, .badge, .nav nav a').forEach((el) => {
          if (!el.getBoundingClientRect().width || getComputedStyle(el).visibility === 'hidden') return;
          const mids: number[] = [];
          const tw = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
          for (let n = tw.nextNode(); n; n = tw.nextNode()) {
            if (!n.textContent?.trim() || (n.parentElement && n.parentElement.closest('.job') && el.classList.contains('job'))) continue;
            const r = document.createRange(); r.selectNodeContents(n);
            for (const x of r.getClientRects()) if (x.width > 1) mids.push(x.top + x.height / 2);
          }
          const fs = parseFloat(getComputedStyle(el).fontSize) || 14;
          if (mids.length > 1 && Math.max(...mids) - Math.min(...mids) > fs * 0.8) out.push(`줄바꿈 "${(el.innerText || '').trim().slice(0, 20)}" .${el.className}`);
        });
        return out;
      });
      expect(bad, `${v} @${w}px`).toEqual([]);
    }
  }
});

test('랜딩 히어로: 아래 칸(입력 · 판독 · 검토 · 출력)을 누르면 그 장면으로 간다', async ({ page }) => {
  await page.goto('/#top');
  const cap = page.locator('#cap');
  const slots = page.getByRole('group', { name: '장면 고르기' }).getByRole('button');
  await expect(slots).toHaveCount(4);
  const want = ['01 · 받은 CAD 도면', '02 · 계통 검산', '03 · 원본 근거 검토', '04 · LATS 초안'];
  for (const i of [3, 0, 2, 1]) {
    await slots.nth(i).click();
    await expect(cap).toContainText(want[i]);
    await expect(slots.nth(i)).toHaveAttribute('aria-pressed', 'true');
  }
});

test('랜딩 건물 장면: 점(칸)을 누르면 누른 장면으로, 화살표는 앞뒤 장면으로 간다', async ({ page }) => {
  await page.goto('/#inside');
  const n = page.locator('#bN');
  const dots = page.locator('#bDots button');
  await expect(dots).toHaveCount(4);
  for (const i of [1, 2, 3, 0, 2]) {
    await dots.nth(i).click();
    await expect(n).toHaveText(`0${i + 1} / 04`);
    await expect(dots.nth(i)).toHaveAttribute('aria-selected', 'true');
  }
  await page.getByRole('button', { name: '다음 장면' }).click();
  await expect(n).toHaveText('04 / 04');
  await page.getByRole('button', { name: '이전 장면' }).click();
  await expect(n).toHaveText('03 / 04');
});
