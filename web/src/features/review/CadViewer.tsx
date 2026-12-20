import { useCallback, useEffect, useMemo, useRef, useState, type PointerEvent as RPointerEvent, type ReactNode } from 'react';
import type { Analysis, FloorTransition, PlanNode, Point, ReviewItem } from '../../api/contracts';
import { Arch } from './Arch';
import { useBackground } from '../../hooks/queries';
import { Icon } from '../../components/Sprite';
import { safeStorage } from '../../lib/util';
import { useTheme } from '../../lib/theme';
import { elementName, itemName } from '../../lib/names';
import { FloorPicker } from '../../components/FloorPicker';
import { floorMatches, pointBounds, regionAt, UNKNOWN_FLOOR } from '../../lib/floors';

/** 배관 흐름 애니메이션 켜기/끄기. 눈이 피로할 수 있어 사용자가 끌 수 있고, 모든 도면 화면에서 같은 값을 쓴다 */
const flowStore = safeStorage<boolean>('letslats-cad-flow', true);
/** 도면만 라이트 · 다크. 고르지 않았으면 화면 테마를 따른다 */
const cadThemeStore = safeStorage<'light' | 'dark' | null>('letslats-cad-theme', null);

/**
 * 도면 뷰어 (SVG 좌표 기반 벡터 렌더링).
 * - A04의 nodes · reviewItems 좌표로 배관과 장비를 그리고, preview.hasBackground면 그 아래에 A04A 건축 배경(건물 선 · 방 이름)을 깐다.
 * - 휠 · 핀치 확대, 드래그 이동, 맞춤 보기, 전체 화면, 레이어 토글, 선택 구간 강조.
 */

export type LayerKey = 'arch' | 'pipe' | 'br' | 'unit' | 'lbl' | 'other';
const LAYER_NAMES: [LayerKey, string, string][] = [
  ['arch', '건축 배경 · ARCH_BACKGROUND', '#BDB6B0'], ['pipe', '냉매 배관 · REFRIGERANT_PIPE', '#0E7490'], ['br', '분기 · BRANCH_FITTING', '#BE185D'],
  ['unit', '장비 · UNIT', '#1D4ED8'], ['lbl', '라벨 · UNIT_LABEL/PIPE_TAG', '#4b4650'], ['other', '타 계통 선 (교차 확인)', '#9CA3AF'],
];
interface VB { x: number; y: number; w: number; h: number }
const FULL: VB = { x: 0, y: 0, w: 1000, h: 700 };
/** 확대 한도: 너비 lo(처음 화면이 좁으면 처음 화면의 절반)부터 4000(25%)까지. 처음 화면 기준 글자 배율이 2배까지 오르게 한다 */
const clampW = (w: number, lo = 20) => Math.min(4000, Math.max(lo, w));
/** 글자 배율의 위쪽 한도 */
const MAX_LABEL_SCALE = 2;
/** 장비 글자끼리 이 거리(화면 단위, 뷰어 거리 / 배율) 안에 있으면 하나만 보인다 */
const LABEL_GAP = 36;

export const segPoints = (it: ReviewItem, nodes: Record<string, PlanNode>): [number, number][] =>
  it.points ?? [[nodes[it.from].x, nodes[it.from].y], [nodes[it.to].x, nodes[it.to].y]];

function riserPairs(it: ReviewItem, nodes: Record<string, PlanNode>): FloorTransition[] {
  if (it.floorTransitions?.length) return it.floorTransitions;
  const p = segPoints(it, nodes);
  return [{ from: { point: p[0] }, to: { point: p[p.length - 1] }, through: [] }];
}

/** 구간 가운데(꺾인 선이면 가운데 마디의 중점) */
const midOf = (p: [number, number][]): [number, number] => {
  const m = Math.floor((p.length - 1) / 2);
  return [(p[m][0] + p[m + 1][0]) / 2, (p[m][1] + p[m + 1][1]) / 2];
};

/**
 * 처음 화면: 실내기 · 분기와 층을 건너지 않는 구간의 범위(여백 15%). 층을 건너는 구간과 실외기가
 * 멀리 있어도 실내기가 서로 떨어져 보이게 한다. 그런 점이 없으면 계통 전체
 */
function homeVb(a: Analysis, nodes: Record<string, PlanNode>): VB {
  const pts: [number, number][] = a.nodes.filter((n) => n.kind !== 'OU').map((n) => [n.x, n.y]);
  for (const it of a.reviewItems) if (!it.crossesFloors && (it.points || (nodes[it.from] && nodes[it.to]))) pts.push(...segPoints(it, nodes));
  for (const pp of a.pipes ?? []) pts.push(...pp.points); // 이어지지 않은 배관도 처음에 보이게
  if (!pts.length) return FULL;
  const xs = pts.map((p) => p[0]);
  const ys = pts.map((p) => p[1]);
  const bw = Math.max(...xs) - Math.min(...xs);
  const bh = Math.max(...ys) - Math.min(...ys);
  const w = Math.min(1000, clampW(Math.max(bw, bh / 0.7) * 1.3));
  const cx = (Math.max(...xs) + Math.min(...xs)) / 2;
  const cy = (Math.max(...ys) + Math.min(...ys)) / 2;
  return { x: cx - w / 2, y: cy - (w * 0.7) / 2, w, h: w * 0.7 };
}

export function CadViewer({ analysis, selected, onSelect, focusKey, children, marks, compact }: {
  analysis: Analysis; selected: string | null;
  /** 없으면 구간을 바꾸지 않는 뷰어다: 지금 선택된 구간의 층 이동 표식만 반대쪽 끝으로 옮기고, 다른 구간 누르기는 무시한다 */
  onSelect?: (id: string) => void; focusKey: number; children?: ReactNode;
  /** 확인할 구간 표시 (itemId → 필수 누락 · 검토 필요). 구간 가운데에 번호 표식을 그린다 */
  marks?: Record<string, 'missing' | 'review'>;
  /** 좁은 자리(카드 · 시트)에 넣을 때: 범례 · 레이어 패널을 숨긴다 */
  compact?: boolean;
}) {
  const svg = useRef<SVGSVGElement>(null);
  const wrap = useRef<HTMLDivElement>(null);
  const [vb, setVb] = useState<VB>(FULL);
  const [layers, setLayers] = useState<Record<LayerKey, boolean>>({ arch: true, pipe: true, br: true, unit: true, lbl: true, other: true });
  const [lyrOpen, setLyrOpen] = useState(false);
  const appTheme = useTheme((s) => s.resolved);
  const [cadTheme, setCadTheme] = useState(cadThemeStore.get);
  const dark = (cadTheme ?? appTheme) === 'dark';
  const toggleCadTheme = () => {
    const next = dark ? 'light' : 'dark';
    setCadTheme(next);
    cadThemeStore.set(next);
  };
  const [flow, setFlow] = useState(flowStore.get);
  const toggleFlow = () => {
    setFlow(!flow);
    flowStore.set(!flow);
  };
  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const drag = useRef<{ x: number; y: number; vb: VB; moved: boolean; pinch?: number; id?: string; end?: 0 | 1; transition?: number } | null>(null);
  const nodes = Object.fromEntries(analysis.nodes.map((n) => [n.id, n]));
  const regions = analysis.floorRegions ?? [];
  const [floor, setFloor] = useState('all');
  const home = useMemo(() => (analysis.isDemo || analysis.floorRegions?.length ? FULL : homeVb(analysis, Object.fromEntries(analysis.nodes.map((n) => [n.id, n])))), [analysis]);
  const unknownPoints = useMemo(() => {
    const allPoints: Point[] = [...analysis.nodes.map(n => [n.x, n.y] as Point), ...(analysis.pipes ?? []).flatMap(p => p.points),
      ...analysis.reviewItems.flatMap(i => [...(i.points ?? []), ...(i.floorTransitions ?? []).flatMap(t => [t.from.point, t.to.point])])];
    const unresolved = analysis.reviewItems.flatMap(i => (i.floorTransitions ?? []).flatMap(t => [t.from,t.to])
      .filter(step => !step.floorId).map(step => step.point));
    return analysis.floorRegions?.length ? [...allPoints.filter(p => !regionAt(analysis.floorRegions!, p)), ...unresolved] : [];
  }, [analysis]);
  const opacity = (pts: Point[]) => floorMatches(regions, floor, pts) ? 1 : 0.18;
  const floorFit = (points: Point[]) => {
    if (!points.length) return;
    const [x0, y0, x1, y1] = pointBounds(points);
    const w = clampW(Math.max(x1-x0, (y1-y0)/0.7) * 1.25, 20);
    setVb({ x: (x0+x1-w)/2, y: (y0+y1-w*0.7)/2, w, h: w*0.7 });
  };
  const selectFloor = (id: string) => {
    setFloor(id);
    if (id === 'all') setVb(FULL);
    else floorFit(id === 'unknown' ? unknownPoints : regions.find(r => r.id === id)?.outline ?? []);
  };
  const minW = Math.min(20, home.w / 2);
  const minWRef = useRef(minW);
  minWRef.current = minW;
  // 기호 · 글자는 화면 크기가 고정이다. 뷰어 좌표 1단위가 아니라 이 배율로 줄여 그린다
  const s = vb.w / FULL.w;
  // 장비 글자만 처음 화면보다 확대하면 같이 커진다(2배까지). 맞춤 보기처럼 처음 화면보다 넓으면 1
  const g = Math.min(MAX_LABEL_SCALE, Math.max(1, home.w / vb.w));
  /** 층 이동 구간 표식으로 옮긴 구간과, 화면이 가 있는 쪽 끝(0 첫 점, 1 끝 점) */
  /** 표식을 누른 직후 부모가 focusKey를 올려도 반대쪽 끝으로 옮긴 화면을 구간 전체 맞춤으로 덮지 않게 적어 둔다 */
  const pendingJump = useRef<{ id: string; end: 0 | 1 } | null>(null);
  const [riserSide, setRiserSide] = useState<{ id: string; end: 0 | 1; transition: number } | null>(null);
  // 배경은 배관 · 장비와 따로 불러온다. 불러오는 중이거나 실패해도 배관과 장비는 먼저 그린다
  const bg = useBackground(analysis.analysisId, !!analysis.hasBackground);

  const zoom = useCallback((f: number, cx?: number, cy?: number) => {
    setVb((v) => {
      const w = clampW(v.w * f, minWRef.current);
      const k = w / v.w;
      const px = cx ?? v.x + v.w / 2;
      const py = cy ?? v.y + v.h / 2;
      return { x: px - (px - v.x) * k, y: py - (py - v.y) * k, w, h: w * 0.7 };
    });
  }, []);

  // 실제 분석은 실내기가 모인 곳에서 시작한다(분석이나 계통이 바뀔 때만). Mock 도면은 전체
  useEffect(() => {
    if (!analysis.isDemo) setVb(home);
    setFloor('all');
    setRiserSide(null);
    pendingJump.current = null;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [analysis.analysisId, analysis.systemKey]);

  // 선택 구간으로 이동
  useEffect(() => {
    if (!selected || !focusKey) return;
    const it = analysis.reviewItems.find((i) => i.itemId === selected);
    if (!it) return;
    if (pendingJump.current?.id === selected) { pendingJump.current = null; return; }
    // 층 이동 구간은 목록에서 골라도 양 끝 연결선이 보이게 한다(화면은 구간 전체 맞춤, 말풍선은 첫 점)
    setRiserSide(it.crossesFloors ? { id: selected, end: 0, transition: 0 } : null);
    const p = segPoints(it, nodes);
    if (regions.length && floor !== 'all' && !floorMatches(regions, floor, p)) setFloor('all');
    const xs = p.map((a) => a[0]);
    const ys = p.map((a) => a[1]);
    const w = Math.min(1000, clampW(Math.max((Math.max(...xs) - Math.min(...xs)) * 2.4, ((Math.max(...ys) - Math.min(...ys)) / 0.7) * 1.4, 60)));
    const mx = (Math.min(...xs) + Math.max(...xs)) / 2;
    const my = (Math.min(...ys) + Math.max(...ys)) / 2;
    setVb({ x: mx - w / 2, y: my - (w * 0.7) / 2, w, h: w * 0.7 });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusKey]);

  // 휠 확대 (passive: false 필요)
  useEffect(() => {
    const el = svg.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const r = el.getBoundingClientRect();
      setVb((v) => {
        const px = v.x + ((e.clientX - r.left) / r.width) * v.w;
        const py = v.y + ((e.clientY - r.top) / r.height) * v.h;
        const f = e.deltaY > 0 ? 1.15 : 0.87;
        const w = clampW(v.w * f, minWRef.current);
        const k = w / v.w;
        return { x: px - (px - v.x) * k, y: py - (py - v.y) * k, w, h: w * 0.7 };
      });
    };
    el.addEventListener('wheel', onWheel, { passive: false });
    return () => el.removeEventListener('wheel', onWheel);
  }, []);

  const onDown = (e: RPointerEvent) => {
    pendingJump.current = null;
    (e.currentTarget as Element).setPointerCapture(e.pointerId);
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const pts = [...pointers.current.values()];
    // 포인터를 잡으면 뗄 때 target이 svg가 되므로, 누른 요소의 id를 미리 적어 둔다
    const hit = (e.target as Element).closest?.('[data-id]') as SVGElement | null;
    const id = hit?.dataset.id;
    const end = hit?.dataset.end;
    drag.current = { x: e.clientX, y: e.clientY, vb, moved: false, id, end: end === undefined ? undefined : (Number(end) as 0 | 1),
      transition: Number(hit?.dataset.transition ?? 0), pinch: pts.length === 2 ? Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y) : undefined };
  };
  const onMove = (e: RPointerEvent) => {
    if (!drag.current || !svg.current) return;
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const r = svg.current.getBoundingClientRect();
    const pts = [...pointers.current.values()];
    if (pts.length === 2 && drag.current.pinch) {
      const d = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y);
      const f = drag.current.pinch / d;
      const s = drag.current.vb;
      const cx = s.x + (((pts[0].x + pts[1].x) / 2 - r.left) / r.width) * s.w;
      const cy = s.y + (((pts[0].y + pts[1].y) / 2 - r.top) / r.height) * s.h;
      const w = clampW(s.w * f, minW);
      const k = w / s.w;
      setVb({ x: cx - (cx - s.x) * k, y: cy - (cy - s.y) * k, w, h: w * 0.7 });
      drag.current.moved = true;
      return;
    }
    const dx = e.clientX - drag.current.x;
    const dy = e.clientY - drag.current.y;
    if (Math.abs(dx) + Math.abs(dy) > 4) drag.current.moved = true;
    const k = drag.current.vb.w / r.width;
    setVb({ ...drag.current.vb, x: drag.current.vb.x - dx * k, y: drag.current.vb.y - dy * k });
  };
  /** 층 이동 구간의 한쪽 끝 표식을 누르면 그 구간을 고르고 화면을 반대쪽 끝으로 옮긴다 */
  const goOtherEnd = (id: string, end: 0 | 1, transition = 0) => {
    const it = analysis.reviewItems.find((i) => i.itemId === id);
    if (!it || (!onSelect && id !== selected)) return;
    const pair = riserPairs(it, nodes)[transition];
    const target = end === 0 ? pair.to : pair.from;
    const [x, y] = target.point;
    const jump = { id, end: end === 0 ? 1 : 0, transition } as const;
    pendingJump.current = jump;
    setTimeout(() => { if (pendingJump.current === jump) pendingJump.current = null; }, 300);
    onSelect?.(id);
    setRiserSide(jump);
    if (regions.length && it.floorTransitions?.length) {
      if (target.floorId) selectFloor(target.floorId);
      else { setFloor('unknown'); setVb(v => ({ ...v, x: x - v.w / 2, y: y - v.h / 2 })); }
    } else setVb((v) => ({ ...v, x: x - v.w / 2, y: y - v.h / 2 }));
  };
  /** 누르기를 끝낸다. 취소(pointercancel)된 누르기는 구간을 고르지 않는다 */
  const release = (e: RPointerEvent, select: boolean) => {
    pointers.current.delete(e.pointerId);
    if (select && drag.current && !drag.current.moved && drag.current.id) {
      if (drag.current.end !== undefined) goOtherEnd(drag.current.id, drag.current.end, drag.current.transition);
      else onSelect?.(drag.current.id);
    }
    // 손가락이 남아 있으면 앞서 누른 표식이나 구간은 실행되지 않게 한다
    drag.current = pointers.current.size && drag.current ? { ...drag.current, vb, x: e.clientX, y: e.clientY, pinch: undefined, id: undefined, end: undefined, moved: true } : null;
  };

  const fullscreen = () => {
    const el = wrap.current;
    if (!el) return;
    if (document.fullscreenElement) void document.exitFullscreen();
    else void el.requestFullscreen?.();
  };

  const sel = analysis.reviewItems.find((i) => i.itemId === selected);
  const selU = sel?.to;
  // 글자는 선택 구간 양 끝, 실외기, 실내기, 분기 순으로 하나씩 놓고, 이미 놓인 글자와 화면 거리로 가까우면 숨긴다.
  // 분기 글자는 장비 글자를 숨기지 않는다. 라벨이 빈 노드는 글자가 없다
  const shownLabels = useMemo(() => {
    const near = LABEL_GAP * s * g;
    const out = new Set<string>();
    const placed: PlanNode[] = [];
    const put = (n: PlanNode) => { out.add(n.id); placed.push(n); };
    for (const id of [sel?.from, sel?.to]) {
      const n = id ? analysis.nodes.find((o) => o.id === id) : undefined;
      if (n?.label && !out.has(n.id)) put(n);
    }
    const rank = (n: PlanNode) => (n.kind === 'OU' ? 0 : n.kind === 'IDU' ? 1 : 2);
    for (const n of analysis.nodes.filter((o) => o.label).sort((a, b) => rank(a) - rank(b))) {
      if (out.has(n.id)) continue;
      if (!placed.some((o) => (n.kind === 'BRANCH' || o.kind !== 'BRANCH') && Math.hypot(o.x - n.x, o.y - n.y) < near)) put(n);
    }
    return out;
  }, [analysis.nodes, s, g, sel?.from, sel?.to]);
  /** 말풍선과 확인 표식 자리: 층 이동 구간은 가운데가 아니라 화면이 있는 쪽 끝 */
  const anchorOf = (it: ReviewItem): [number, number] => {
    const p = segPoints(it, nodes);
    if (!it.crossesFloors) return midOf(p);
    const pair = riserPairs(it, nodes)[riserSide?.id === it.itemId ? riserSide.transition : 0];
    return riserSide?.id === it.itemId && riserSide.end === 1 ? pair.to.point : pair.from.point;
  };

  return (
    <div className={`viewer ${dark ? 'cad-dark' : 'cad-light'} ${compact ? 'compact' : ''} ${regions.length ? 'has-floors' : ''}`} ref={wrap}>
      <svg
        id="cad"
        ref={svg}
        viewBox={`${vb.x} ${vb.y} ${vb.w} ${vb.h}`}
        role="img"
        aria-label={`계통 도면 뷰어${analysis.isDemo ? ' (가상 교육용 도면)' : ''}`}
        onPointerDown={onDown}
        onPointerMove={onMove}
        onPointerUp={(e) => release(e, true)}
        onPointerCancel={(e) => release(e, false)}
        onDoubleClick={() => selectFloor('all')}
      >
        <rect x={-2000} y={-2000} width={5000} height={5000} fill="var(--cad-bg)" />
        {/* 건축 배경(A04A): 배관 · 장비 아래 겹. 타 계통 선은 Mock 교육용 도면에서만 */}
        {layers.arch && bg.data && analysis.viewFit && <Arch bg={bg.data} fit={analysis.viewFit} s={s} />}
        {layers.other && analysis.isDemo && <g className="other"><line x1="760" y1="60" x2="760" y2="640" /></g>}
        {/* 검토 항목이 없는 배관(이어지지 않은 계통 · 연결관): 누를 수 없는 선 */}
        {layers.pipe && analysis.pipes?.map((pp) => (
          <polyline key={pp.elementId} className="seg plain" style={floor === 'all' ? undefined : { opacity: opacity(pp.points) }} points={pp.points.map((a) => a.join(',')).join(' ')}><title>{`${elementName(pp.elementId)} · 검토 항목 없음`}</title></polyline>
        ))}
        {layers.pipe && analysis.reviewItems.map((it) => {
          // 층 이동 구간은 평면에서 다른 층을 가로지르는 선이 되므로 선 대신 양 끝 표식만 그린다
          if (it.crossesFloors) return null;
          const p = segPoints(it, nodes).map((a) => a.join(',')).join(' ');
          const on = it.itemId === selected;
          return (
            <g key={it.itemId} opacity={opacity(segPoints(it, nodes))}>
              {on && <polyline className="halo" points={p} />}
              <polyline className={`seg ${it.status} ${on ? 'on' : ''}`} points={p} />
              {flow && <polyline className="flow" points={p} />}
              <polyline className="hit" data-id={it.itemId} points={p}><title>{`${itemName(it)} · ${nodes[it.from]?.label ?? '?'} → ${nodes[it.to]?.label ?? '?'}`}</title></polyline>
            </g>
          );
        })}
        {layers.other && layers.pipe && analysis.isDemo && <circle className="xing" cx="760" cy="365" r="9" />}
        {layers.br && analysis.nodes.filter((n) => n.kind === 'BRANCH').map((n) => (
          <rect key={n.id} className="br" opacity={opacity([[n.x,n.y]])} x={-4} y={-4} width="8" height="8" transform={`translate(${n.x} ${n.y}) scale(${s}) rotate(45)`} />
        ))}
        {layers.unit && analysis.nodes.map((n) =>
          n.kind === 'IDU' ? (
            <g key={n.id} opacity={opacity([[n.x,n.y]])} className={`unit ${selU === n.id ? 'on' : ''}`} transform={`translate(${n.x} ${n.y}) scale(${s})`}>
              <rect className="o" x={-10} y={-10} width="20" height="20" rx="3" />
              <rect className="i" x={-4.5} y={-4.5} width="9" height="9" rx="1.5" />
            </g>
          ) : n.kind === 'OU' ? (
            <g key={n.id} opacity={opacity([[n.x,n.y]])} className="ou" transform={`translate(${n.x} ${n.y}) scale(${s})`}><rect x={-12} y={-12} width="24" height="24" rx="3" /><circle r="7" fill="none" stroke="#fff" strokeWidth="2" /></g>
          ) : null,
        )}
        {layers.lbl && analysis.nodes.filter((n) => shownLabels.has(n.id)).map((n) => (
          <text key={n.id} opacity={opacity([[n.x,n.y]])} className="lbl" transform={`translate(${n.x} ${n.y}) scale(${s}) translate(${n.kind === 'BRANCH' ? 9 : 0} ${n.kind === 'OU' ? 26 : n.kind === 'IDU' ? (n.y < 365 ? -16 : 24) : -7}) scale(${g})`} textAnchor={n.kind === 'BRANCH' ? 'start' : 'middle'} style={n.kind === 'BRANCH' ? { fontSize: 10 } : undefined}>{n.label}</text>
        ))}
        {layers.pipe && sel?.crossesFloors && riserSide?.id === sel.itemId && (() => {
          const pair = riserPairs(sel, nodes)[riserSide.transition];
          return <polyline className="riser-link" points={`${pair.from.point.join(',')} ${pair.to.point.join(',')}`} />;
        })()}
        {layers.pipe && (() => {
          // 같은 끝 점을 공유하는 층 이동 구간의 표식은 순서대로 아래로 비켜 놓아 모두 누를 수 있게 한다
          const taken = new Map<string, number>();
          return analysis.reviewItems.filter((it) => it.crossesFloors && (it.points || (nodes[it.from] && nodes[it.to]))).flatMap((it) => {
            return riserPairs(it, nodes).flatMap((pair, transition) => ([0, 1] as const).map((end) => {
              const step = end === 0 ? pair.from : pair.to;
              const point = step.point;
              const [x, y] = point;
              const at = `${Math.round(x)},${Math.round(y)}`;
              const slot = taken.get(at) ?? 0;
              taken.set(at, slot + 1);
              const top = end === (pair.from.point[1] <= pair.to.point[1] ? 0 : 1);
              const names = [pair.from, ...pair.through, pair.to].map(step => step.floor ?? UNKNOWN_FLOOR);
              const label = it.floorTransitions?.length ? names.join(' → ') : '층 이동 구간';
              const width = Math.max(86, label.length * 10 + 12);
              return (
                <g
                  key={`${it.itemId}-${transition}-${end}`}
                  opacity={it.floorTransitions?.length ? (floor === 'all' || floor === (step.floorId ?? 'unknown') ? 1 : 0.18) : opacity([point])}
                  className={`riser-end ${it.itemId === selected ? 'on' : ''}`}
                  data-id={it.itemId}
                  data-end={end}
                  data-transition={transition}
                  role="button"
                  tabIndex={0}
                  aria-label={`${itemName(it)} 층 이동 구간 ${it.floorTransitions?.length ? label : top ? '위쪽' : '아래쪽'} 끝, 누르면 반대쪽 끝으로`}
                  onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); goOtherEnd(it.itemId, end, transition); svg.current?.querySelector<SVGElement>(`.riser-end[data-id="${CSS.escape(it.itemId)}"][data-transition="${transition}"][data-end="${1 - end}"]`)?.focus({ preventScroll: true }); } }}
                  transform={`translate(${x} ${y}) scale(${s}) translate(0 ${slot * 24})`}
                >
                  <rect x="24" y="2" width={width} height="20" rx="4" />
                  <text x={24 + width/2} y="16" textAnchor="middle">{label}</text>
                </g>
              );
            }));
          });
        })()}
        {marks && Object.entries(marks).map(([id, t]) => {
          const it = analysis.reviewItems.find((i) => i.itemId === id);
          if (!it || !nodes[it.from] || !nodes[it.to]) return null;
          const [x, y] = anchorOf(it);
          return (
            <g key={id} className={`mark ${t} ${id === selected ? 'on' : ''}`} data-id={id} transform={`translate(${x} ${y}) scale(${s})`}>
              <circle r={id === selected ? 17 : 13} />
              <text y="5" textAnchor="middle">{t === 'missing' ? '!' : '?'}</text>
              <title>{`${itemName(it)} · ${t === 'missing' ? '필수 누락' : '검토 필요'}`}</title>
            </g>
          );
        })}
        {layers.lbl && sel && (() => {
          const [x, y] = anchorOf(sel);
          return (
            <g transform={`translate(${x} ${y}) scale(${s}) translate(0 -34)`}>
              <rect x="-58" y="-16" width="116" height="28" rx="7" fill="var(--cad-sel)" />
              <text x="0" y="3" textAnchor="middle" style={{ font: '700 14px Inter', fill: '#fff' }}>{itemName(sel)} · {(sel.adoptedLengthM ?? sel.planLengthM).toFixed(2)} m</text>
            </g>
          );
        })()}
      </svg>
      <FloorPicker regions={regions} selected={floor} unknown={!!unknownPoints.length} onChange={selectFloor} />
      <div className="vtag">
        {analysis.isDemo && <span className="badge s-DEMO"><Icon name="i-info" />Mock · 가상 교육용 도면</span>}
        <span className="zoomv">{Math.round((1000 / vb.w) * 100)}%</span>
      </div>
      <div className="vt">
        <button onClick={() => zoom(0.8)} aria-label="확대"><Icon name="i-zin" /></button>
        <button onClick={() => zoom(1.25)} aria-label="축소"><Icon name="i-zout" /></button>
        <button onClick={() => selectFloor(floor)} aria-label="맞춤 보기"><Icon name="i-fit" /></button>
        {!compact && <button onClick={() => setLyrOpen(!lyrOpen)} aria-label="레이어" aria-pressed={lyrOpen}><Icon name="i-layers" /></button>}
        {!compact && (
          <button onClick={toggleCadTheme} aria-pressed={dark} aria-label={dark ? '도면 라이트 모드로' : '도면 다크 모드로'} title={dark ? '도면 다크 모드 · 누르면 라이트' : '도면 라이트 모드 · 누르면 다크'}>
            {dark
              ? <svg className="ico" viewBox="0 0 24 24" aria-hidden><path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z" /></svg>
              : <Icon name="i-sun" />}
          </button>
        )}
        <button onClick={toggleFlow} aria-pressed={flow} aria-label={flow ? '배관 흐름 표시 끄기' : '배관 흐름 표시 켜기'} title={flow ? '흐름 표시 끄기 (눈이 피로하면 끄세요)' : '흐름 표시 켜기'}>
          <svg className="ico" viewBox="0 0 24 24" aria-hidden><path d="M3 9c3-3 6 3 9 0s6 3 9 0M3 15c3-3 6 3 9 0s6 3 9 0" />{!flow && <path d="M4 4l16 16" />}</svg>
        </button>
        <button onClick={fullscreen} aria-label="전체 화면"><Icon name="i-expand" /></button>
      </div>
      {lyrOpen && !compact && (
        <div className="lyr">
          <b style={{ fontSize: 12, color: 'var(--t2)' }}>원본 레이어</b>
          {LAYER_NAMES.map(([k, n, c]) => (
            <label key={k}><input type="checkbox" checked={layers[k]} onChange={(e) => setLayers({ ...layers, [k]: e.target.checked })} /><i style={{ background: c }} />{n}</label>
          ))}
          <label style={{ opacity: 0.55 }}><input type="checkbox" disabled /><i style={{ background: '#7C3AED' }} />AI 추천 오버레이 · P1</label>
        </div>
      )}
      {!compact && <div className="legend">
        <span><i className="dot" style={{ background: 'var(--cad-pipe)' }} />냉매 배관</span>
        <span><svg width="10" height="10"><rect x="1.5" y="1.5" width="7" height="7" transform="rotate(45 5 5)" fill="var(--cad-br)" /></svg>분기</span>
        <span><svg width="12" height="12"><circle cx="6" cy="6" r="4" fill="#fff" stroke="var(--cad-pipe)" strokeWidth="2" /></svg>단순 교차</span>
        <span><i className="dot" style={{ background: 'var(--cad-unit)', borderRadius: 2 }} />실내기</span>
        <span><i className="dot" style={{ background: 'var(--cad-sel)' }} />선택</span>
        <span style={{ color: 'var(--t2)' }}>점선 = 보류</span>
        <span style={{ color: 'var(--t2)' }}>네모 표식 = 층 이동 구간 끝</span>
        {marks && <span><b style={{ color: 'var(--err)' }}>!</b> 필수 누락 · <b style={{ color: 'var(--warn)' }}>?</b> 검토 필요</span>}
      </div>}
      {children}
    </div>
  );
}
