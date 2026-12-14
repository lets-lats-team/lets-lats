import { useMemo } from 'react';
import type { PreviewBackground, ViewFit } from '../../api/contracts';
import { toViewer } from '../../api/real/analysisMapping';

/** 같은 이름의 방 글자가 도면에서 이 거리(mm) 안에 있으면 한 번만 그린다(원본 도면에 겹쳐 있는 경우) */
const SAME_ROOM_MM = 5000;

/**
 * 건축 배경. 선은 수천 개일 수 있어 <path> 하나로 묶어 그린다. 좌표는 배관과 같은 변환(viewFit)으로 옮긴다.
 * 방 이름은 화면 글자 크기가 고정이다. 글자 상자(너비 = 글자 수 × 10, 높이 14, 화면 단위)가 이미 보이는 이름과 겹치면 숨기고(확대하면 다시 보인다),
 * 도면에 같은 이름이 가까이(5 m 안) 두 번 있으면 확대해도 하나만 그린다
 */
export function Arch({ bg, fit, s }: { bg: PreviewBackground; fit: ViewFit; s: number }) {
  const d = useMemo(() => bg.polylines.map((l) => 'M' + l.map((p) => toViewer(fit, p).join(' ')).join('L')).join(''), [bg, fit]);
  const rooms = useMemo(() => {
    const all = bg.rooms.map((r) => ({ ...r, at: toViewer(fit, [r.x, r.y]) }));
    // 격자: 칸 크기를 겹침 판정 거리(가장 긴 글자의 상자 너비 · 높이 14)로 잡아 이웃 8칸만 본다
    const maxLen = Math.max(1, ...all.map((r) => r.text.length));
    const cw = maxLen * 10 * s;
    const ch = 14 * s;
    const cell = (r: (typeof all)[number]) => [Math.floor(r.at[0] / cw), Math.floor(r.at[1] / ch)];
    const grid = new Map<string, typeof all>();
    const byText = new Map<string, typeof all>();
    const shown: typeof all = [];
    for (const r of all) {
      const [cx, cy] = cell(r);
      let hide = false;
      for (let i = cx - 1; i <= cx + 1 && !hide; i++) for (let j = cy - 1; j <= cy + 1 && !hide; j++) {
        hide = !!grid.get(`${i},${j}`)?.some((o) => Math.abs(o.at[0] - r.at[0]) < ((o.text.length + r.text.length) * 10 / 2) * s && Math.abs(o.at[1] - r.at[1]) < ch);
      }
      hide ||= !!byText.get(r.text)?.some((o) => Math.hypot(o.at[0] - r.at[0], o.at[1] - r.at[1]) / fit.k < SAME_ROOM_MM);
      if (hide) continue;
      shown.push(r);
      const key = `${cx},${cy}`;
      grid.set(key, [...(grid.get(key) ?? []), r]);
      byText.set(r.text, [...(byText.get(r.text) ?? []), r]);
    }
    return shown;
  }, [bg, fit, s]);
  return (
    <g className="arch" aria-hidden>
      <path d={d} fill="none" stroke="var(--cad-arch)" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" vectorEffect="non-scaling-stroke" />
      {rooms.map((r, i) => <text key={i} className="room" transform={`translate(${r.at[0]} ${r.at[1]}) scale(${s})`} textAnchor="middle" dominantBaseline="middle">{r.text}</text>)}
    </g>
  );
}
