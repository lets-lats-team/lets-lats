import { expect, test } from '@playwright/test';
import { signupAndLogin } from './account';

test.skip(!!process.env.PLAYWRIGHT_BASE_URL, 'MSW 목 계정 시험');

const dxf = ['0', 'SECTION', '2', 'ENTITIES', '0', 'LINE', '8', 'REFRIGERANT', '10', '0', '20', '0', '11', '1', '21', '1', '0', 'ENDSEC', '0', 'EOF', ''].join('\n');

/** 다크 모드에서 버튼(.btn)이 바탕에 묻히지 않는지: 테두리나 바탕이 1.6:1, 글자가 3:1 이상 */
const views = ['projects', 'register?p=p_sample_b', 'layers?p=p_sample_b', 'review?p=p_sample_b', 'table?p=p_sample_b', 'summary?p=p_sample_b', 'compare?p=p_sample_b', 'exports?p=p_sample_b', 'account'];
test('다크 모드에서 버튼이 바탕에 묻히지 않는다', async ({ page }) => {
  test.skip(test.info().project.name === 'phone', '같은 CSS라 데스크톱에서만 본다');
  await page.emulateMedia({ colorScheme: 'dark' });
  await page.setViewportSize({ width: 1600, height: 1000 });
  await page.goto('/#projects');
  await page.getByLabel('아이디').fill('123'); await page.getByLabel('비밀번호').fill('123456');
  await page.getByRole('button', { name: '로그인하기' }).click(); await page.waitForURL(/#top$/);
  for (const v of views) {
    await page.goto('/#' + v); await page.waitForTimeout(1500);
    const bad = await page.evaluate(() => {
      const rgb = (s: string) => (s.match(/[\d.]+/g) ?? []).map(Number);
      const lum = ([r, g, b]: number[]) => { const f = (c: number) => { c /= 255; return c <= .03928 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4; }; return .2126 * f(r) + .7152 * f(g) + .0722 * f(b); };
      const cr = (a: number[], b: number[]) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + .05) / (Math.min(x, y) + .05); };
      const behind = (el: Element | null): number[] => { while (el) { const c = rgb(getComputedStyle(el).backgroundColor); if (c.length >= 3 && (c[3] ?? 1) > 0.5) return c.slice(0, 3); el = el.parentElement; } return [18, 20, 23]; };
      const out: string[] = [];
      document.querySelectorAll('button.btn, a.btn').forEach((el) => {
        const r = el.getBoundingClientRect(); if (!r.width || !r.height || getComputedStyle(el).visibility === 'hidden') return;
        const cs = getComputedStyle(el);
        const own = rgb(cs.backgroundColor); const back = behind(el.parentElement);
        const fill = own.length >= 3 && (own[3] ?? 1) > 0.5 ? own.slice(0, 3) : back;
        const bw = parseFloat(cs.borderTopWidth); const bc = rgb(cs.borderTopColor);
        const edge = Math.max(cr(fill, back), bw > 0 && (bc[3] ?? 1) > 0.3 ? cr(bc.slice(0, 3), back) : 1);
        const text = cr(rgb(cs.color).slice(0, 3), fill);
        if (el.classList.contains('btn') && (edge < 1.6 || text < 3)) out.push(`${(el.textContent || el.getAttribute('aria-label') || '').trim().slice(0, 24)} [${el.className}] edge=${edge.toFixed(2)} text=${text.toFixed(2)}`);
      });
      return out;
    });
    expect(bad, v).toEqual([]);
  }
});

/** 다크 모드에서도 켜진 스위치는 브랜드 색, 꺼진 스위치와 색이 달라야 한다. 작업을 만든 뒤 잠긴 스위치도 같다 */
test('다크 모드에서 AI 동의 스위치를 켜면 브랜드 색으로 바뀐다', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'dark' });
  await page.goto('/#projects');
  await signupAndLogin(page);
  await page.goto('/#register');
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  const consent = page.getByRole('switch', { name: 'AI 외부 전송 동의' });
  const bg = () => consent.evaluate((el) => getComputedStyle(el).backgroundColor);
  const brand = await page.evaluate(() => {
    const probe = document.createElement('i'); probe.style.color = 'var(--brand)'; document.body.append(probe);
    const c = getComputedStyle(probe).color; probe.remove(); return c;
  });
  await expect(consent).toHaveAttribute('aria-checked', 'false');
  const off = await bg();
  expect(off).not.toBe(brand);
  await consent.click();
  await expect(consent).toHaveAttribute('aria-checked', 'true');
  await expect.poll(bg).toBe(brand);
  await consent.click();
  await expect.poll(bg).toBe(off);

  await consent.click();
  await page.getByLabel('작업명', { exact: true }).fill('다크 스위치 시험');
  await page.getByLabel('설비 도면').setInputFiles({ name: '배관.dxf', mimeType: 'application/octet-stream', buffer: Buffer.from(dxf) });
  await page.getByRole('button', { name: '작업 만들기' }).click();
  await expect(consent).toBeDisabled();
  await expect(consent).toHaveAttribute('aria-checked', 'true');
  await expect.poll(bg).toBe(brand);
});

/** 다크 모드 표: 머리글과 마우스를 올린 줄의 글자가 바탕에 묻히지 않는다(4.5:1 이상) */
test('다크 모드에서 표 머리글과 마우스를 올린 줄의 글자가 보인다', async ({ page }) => {
  test.skip(test.info().project.name === 'phone', '마우스를 올리는 시험이라 데스크톱에서만 본다');
  await page.emulateMedia({ colorScheme: 'dark' });
  await page.setViewportSize({ width: 1400, height: 900 });
  await page.goto('/#projects');
  await page.getByLabel('아이디').fill('123'); await page.getByLabel('비밀번호').fill('123456');
  await page.getByRole('button', { name: '로그인하기' }).click(); await page.waitForURL(/#top$/);
  for (const v of ['table?p=p_done', 'compare?p=p_done', 'layers?p=p_done']) {
    await page.goto('/#' + v);
    const row = page.locator('table.t tbody tr').first();
    await row.hover();
    const ratios = await page.evaluate(() => {
      const rgb = (s: string) => (s.match(/[\d.]+/g) ?? []).map(Number);
      const lum = ([r, g, b]: number[]) => { const f = (c: number) => { c /= 255; return c <= .03928 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4; }; return .2126 * f(r) + .7152 * f(g) + .0722 * f(b); };
      const cr = (a: number[], b: number[]) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + .05) / (Math.min(x, y) + .05); };
      const bg = (el: Element | null): number[] => { while (el) { const c = rgb(getComputedStyle(el).backgroundColor); if (c.length >= 3 && (c[3] ?? 1) > 0.5) return c.slice(0, 3); el = el.parentElement; } return [18, 20, 23]; };
      const th = document.querySelector('table.t th')!;
      const td = document.querySelector('table.t tbody tr:hover td b, table.t tbody tr:hover td')!;
      return { th: cr(rgb(getComputedStyle(th).color), bg(th)), td: cr(rgb(getComputedStyle(td).color), bg(td)) };
    });
    expect(ratios.th, `${v} 머리글`).toBeGreaterThanOrEqual(4.5);
    expect(ratios.td, `${v} 마우스를 올린 줄`).toBeGreaterThanOrEqual(4.5);
  }
});
