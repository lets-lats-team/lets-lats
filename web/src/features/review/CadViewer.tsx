import { useCallback, useEffect, useMemo, useRef, useState, type PointerEvent as RPointerEvent, type ReactNode } from 'react';
import type { Analysis, PlanNode, PreviewBackground, ReviewItem, ViewFit } from '../../api/contracts';
import { toViewer } from '../../api/real/analysisMapping';
import { useBackground } from '../../hooks/queries';
import { Icon } from '../../components/Sprite';
import { safeStorage } from '../../lib/util';
import { useTheme } from '../../lib/theme';
import { elementName, itemName } from '../../lib/names';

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
/** 확대 한도: 너비 20(5000%)부터 4000(25%)까지 */
const clampW = (w: number) => Math.min(4000, Math.max(20, w));
/** 장비 글자끼리 이 거리(화면 단위, 뷰어 거리 / 배율) 안에 있으면 하나만 보인다 */
const LABEL_GAP = 36;
/** 같은 이름의 방 글자가 도면에서 이 거리(mm) 안에 있으면 한 번만 그린다(원본 도면에 겹쳐 있는 경우) */
const SAME_ROOM_MM = 5000;

export const segPoints = (it: ReviewItem, nodes: Record<string, PlanNode>): [number, number][] =>
  it.points ?? [[nodes[it.from].x, nodes[it.from].y], [nodes[it.to].x, nodes[it.to].y]];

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
  analysis: Analysis; selected: string | null; onSelect: (id: string) => void; focusKey: number; children?: ReactNode;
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
  const drag = useRef<{ x: number; y: number; vb: VB; moved: boolean; pinch?: number; id?: string } | null>(null);
  const nodes = Object.fromEntries(analysis.nodes.map((n) => [n.id, n]));
  // 기호 · 글자는 화면 크기가 고정이다. 뷰어 좌표 1단위가 아니라 이 배율로 줄여 그린다
  const s = vb.w / FULL.w;
  // 배경은 배관 · 장비와 따로 불러온다. 불러오는 중이거나 실패해도 배관과 장비는 먼저 그린다
  const bg = useBackground(analysis.analysisId, !!analysis.hasBackground);

  const zoom = useCallback((f: number, cx?: number, cy?: number) => {
    setVb((v) => {
      const w = clampW(v.w * f);
      const k = w / v.w;
      const px = cx ?? v.x + v.w / 2;
      const py = cy ?? v.y + v.h / 2;
      return { x: px - (px - v.x) * k, y: py - (py - v.y) * k, w, h: w * 0.7 };
    });
  }, []);

  // 실제 분석은 실내기가 모인 곳에서 시작한다(분석이나 계통이 바뀔 때만). Mock 도면은 전체
  useEffect(() => {
    if (!analysis.isDemo) setVb(homeVb(analysis, nodes));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [analysis.analysisId, analysis.systemKey]);

  // 선택 구간으로 이동
  useEffect(() => {
    if (!selected || !focusKey) return;
    const it = analysis.reviewItems.find((i) => i.itemId === selected);
    if (!it) return;
    const p = segPoints(it, nodes);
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
        const w = clampW(v.w * f);
        const k = w / v.w;
        return { x: px - (px - v.x) * k, y: py - (py - v.y) * k, w, h: w * 0.7 };
      });
    };
    el.addEventListener('wheel', onWheel, { passive: false });
    return () => el.removeEventListener('wheel', onWheel);
  }, []);

  const onDown = (e: RPointerEvent) => {
    (e.currentTarget as Element).setPointerCapture(e.pointerId);
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const pts = [...pointers.current.values()];
    // 포인터를 잡으면 뗄 때 target이 svg가 되므로, 누른 요소의 id를 미리 적어 둔다
    const id = ((e.target as Element).closest?.('[data-id]') as SVGElement | null)?.dataset.id;
    drag.current = { x: e.clientX, y: e.clientY, vb, moved: false, id, pinch: pts.length === 2 ? Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y) : undefined };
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
      const w = clampW(s.w * f);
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
  const onUp = (e: RPointerEvent) => {
    pointers.current.delete(e.pointerId);
    if (drag.current && !drag.current.moved && drag.current.id) onSelect(drag.current.id);
    drag.current = pointers.current.size ? { ...drag.current!, vb, x: e.clientX, y: e.clientY, pinch: undefined } : null;
  };

  const fullscreen = () => {
    const el = wrap.current;
    if (!el) return;
    if (document.fullscreenElement) void document.exitFullscreen();
    else void el.requestFullscreen?.();
  };

  const sel = analysis.reviewItems.find((i) => i.itemId === selected);
  const selU = sel?.to;
  // 화면 거리로 다른 장비가 가까우면 그 장비 글자는 숨긴다. 선택 구간 양 끝 장비 글자는 늘 보인다
  const shownLabels = useMemo(() => {
    const near = LABEL_GAP * s;
    const ns = analysis.nodes;
    const out = new Set<string>();
    for (const n of ns) if (!ns.some((o) => o !== n && Math.hypot(o.x - n.x, o.y - n.y) < near)) out.add(n.id);
    return out;
  }, [analysis.nodes, s]);

  return (
    <div className={`viewer ${dark ? 'cad-dark' : 'cad-light'} ${compact ? 'compact' : ''}`} ref={wrap}>
      <svg
        id="cad"
        ref={svg}
        viewBox={`${vb.x} ${vb.y} ${vb.w} ${vb.h}`}
        role="img"
        aria-label={`계통 도면 뷰어${analysis.isDemo ? ' (가상 교육용 도면)' : ''}`}
        onPointerDown={onDown}
        onPointerMove={onMove}
        onPointerUp={onUp}
        onPointerCancel={onUp}
        onDoubleClick={() => setVb(FULL)}
      >
        <rect x={-2000} y={-2000} width={5000} height={5000} fill="var(--cad-bg)" />
        {/* 건축 배경(A04A): 배관 · 장비 아래 겹. 타 계통 선은 Mock 교육용 도면에서만 */}
        {layers.arch && bg.data && analysis.viewFit && <Arch bg={bg.data} fit={analysis.viewFit} s={s} />}
        {layers.other && analysis.isDemo && <g className="other"><line x1="760" y1="60" x2="760" y2="640" /></g>}
        {/* 검토 항목이 없는 배관(이어지지 않은 계통 · 연결관): 누를 수 없는 선 */}
        {layers.pipe && analysis.pipes?.map((pp) => (
          <polyline key={pp.elementId} className="seg plain" points={pp.points.map((a) => a.join(',')).join(' ')}><title>{`${elementName(pp.elementId)} · 검토 항목 없음`}</title></polyline>
        ))}
        {layers.pipe && analysis.reviewItems.map((it) => {
          const p = segPoints(it, nodes).map((a) => a.join(',')).join(' ');
          const on = it.itemId === selected;
          return (
            <g key={it.itemId}>
              {on && <polyline className="halo" points={p} />}
              <polyline className={`seg ${it.status} ${on ? 'on' : ''} ${it.crossesFloors ? 'riser' : ''}`} points={p} />
              {flow && <polyline className="flow" points={p} />}
              <polyline className="hit" data-id={it.itemId} points={p}><title>{`${itemName(it)} · ${nodes[it.from]?.label ?? '?'} → ${nodes[it.to]?.label ?? '?'}`}</title></polyline>
            </g>
          );
        })}
        {layers.other && layers.pipe && analysis.isDemo && <circle className="xing" cx="760" cy="365" r="9" />}
        {layers.br && analysis.nodes.filter((n) => n.kind === 'BRANCH').map((n) => (
          <rect key={n.id} className="br" x={-4} y={-4} width="8" height="8" transform={`translate(${n.x} ${n.y}) scale(${s}) rotate(45)`} />
        ))}
        {layers.unit && analysis.nodes.map((n) =>
          n.kind === 'IDU' ? (
            <g key={n.id} className={`unit ${selU === n.id ? 'on' : ''}`} transform={`translate(${n.x} ${n.y}) scale(${s})`}>
              <rect className="o" x={-10} y={-10} width="20" height="20" rx="3" />
              <rect className="i" x={-4.5} y={-4.5} width="9" height="9" rx="1.5" />
            </g>
          ) : n.kind === 'OU' ? (
            <g key={n.id} className="ou" transform={`translate(${n.x} ${n.y}) scale(${s})`}><rect x={-12} y={-12} width="24" height="24" rx="3" /><circle r="7" fill="none" stroke="#fff" strokeWidth="2" /></g>
          ) : null,
        )}
        {layers.lbl && analysis.nodes.filter((n) => shownLabels.has(n.id) || n.id === sel?.from || n.id === sel?.to).map((n) => (
          <text key={n.id} className="lbl" transform={`translate(${n.x} ${n.y}) scale(${s})`} x={n.kind === 'BRANCH' ? 9 : 0} y={n.kind === 'OU' ? 26 : n.kind === 'IDU' ? (n.y < 365 ? -16 : 24) : -7} textAnchor={n.kind === 'BRANCH' ? 'start' : 'middle'} style={n.kind === 'BRANCH' ? { fontSize: 10 } : undefined}>{n.label}</text>
        ))}
        {layers.lbl && layers.pipe && analysis.reviewItems.filter((it) => it.crossesFloors && (it.points || (nodes[it.from] && nodes[it.to]))).map((it) => {
          const [x, y] = midOf(segPoints(it, nodes));
          return <text key={it.itemId} className="lbl" transform={`translate(${x} ${y}) scale(${s})`} x="22" y="4">층 이동</text>;
        })}
        {marks && Object.entries(marks).map(([id, t]) => {
          const it = analysis.reviewItems.find((i) => i.itemId === id);
          if (!it || !nodes[it.from] || !nodes[it.to]) return null;
          const [x, y] = midOf(segPoints(it, nodes));
          return (
            <g key={id} className={`mark ${t} ${id === selected ? 'on' : ''}`} data-id={id} transform={`translate(${x} ${y}) scale(${s})`}>
              <circle r={id === selected ? 17 : 13} />
              <text y="5" textAnchor="middle">{t === 'missing' ? '!' : '?'}</text>
              <title>{`${itemName(it)} · ${t === 'missing' ? '필수 누락' : '검토 필요'}`}</title>
            </g>
          );
        })}
        {layers.lbl && sel && (() => {
          const [x, y] = midOf(segPoints(sel, nodes));
          return (
            <g transform={`translate(${x} ${y}) scale(${s}) translate(0 -34)`}>
              <rect x="-58" y="-16" width="116" height="28" rx="7" fill="var(--cad-sel)" />
              <text x="0" y="3" textAnchor="middle" style={{ font: '700 14px Inter', fill: '#fff' }}>{itemName(sel)} · {(sel.adoptedLengthM ?? sel.planLengthM).toFixed(2)} m</text>
            </g>
          );
        })()}
      </svg>
      <div className="vtag">
        {analysis.isDemo && <span className="badge s-DEMO"><Icon name="i-info" />Mock · 가상 교육용 도면</span>}
        <span className="zoomv">{Math.round((1000 / vb.w) * 100)}%</span>
      </div>
      <div className="vt">
        <button onClick={() => zoom(0.8)} aria-label="확대"><Icon name="i-zin" /></button>
        <button onClick={() => zoom(1.25)} aria-label="축소"><Icon name="i-zout" /></button>
        <button onClick={() => setVb(FULL)} aria-label="맞춤 보기"><Icon name="i-fit" /></button>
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
        <span style={{ color: 'var(--t2)' }}>굵은 점선 = 층 이동</span>
        {marks && <span><b style={{ color: 'var(--err)' }}>!</b> 필수 누락 · <b style={{ color: 'var(--warn)' }}>?</b> 검토 필요</span>}
      </div>}
      {children}
    </div>
  );
}

/**
 * 건축 배경. 선은 수천 개일 수 있어 <path> 하나로 묶어 그린다. 좌표는 배관과 같은 변환(viewFit)으로 옮긴다.
 * 방 이름은 화면 글자 크기가 고정이다. 글자 상자(너비 = 글자 수 × 10, 높이 14, 화면 단위)가 이미 보이는 이름과 겹치면 숨기고(확대하면 다시 보인다),
 * 도면에 같은 이름이 가까이(5 m 안) 두 번 있으면 확대해도 하나만 그린다
 */
function Arch({ bg, fit, s }: { bg: PreviewBackground; fit: ViewFit; s: number }) {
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
