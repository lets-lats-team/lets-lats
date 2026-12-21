import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent as RPointerEvent } from 'react';
import type { Point, Topology, TopologyHints, TopologySuggestion, ViewFit } from '../../api/contracts';
import { Icon } from '../../components/Sprite';
import { useBackground } from '../../hooks/queries';
import { pipeNoteLabel, ptKey, type PickRef } from '../../lib/topology';
import { Arch } from '../review/Arch';
import { FloorPicker } from '../../components/FloorPicker';
import { floorMatches, pointBounds, regionAt, UNKNOWN_FLOOR } from '../../lib/floors';

/**
 * 배관 잇기 도면. 실제 도면 좌표(mm, y 위쪽, -518560 같은 큰 값)를 bounds 기준으로 옮겨 그린다:
 * x' = x - minX, y' = maxY - y. 큰 좌표를 SVG에 그대로 넣으면 확대할 때 선이 떨리기 때문이다.
 * 확대 한도는 bounds 크기와 화면 픽셀 기준으로 정한다. 점과 선 굵기는 화면에서 같은 크기다(누르는 범위 44px).
 * 실제 건축 배경(A04A 건물 선 · 방 이름)을 배관 아래에 그린다. A04A와 topology는 같은 좌표계라 같은 자리에 겹친다. 배경이 없거나 실패하면 배관만 그린다.
 */

interface VB { x: number; y: number; w: number; h: number }

export function TopologyViewer({ topology, analysisId, hasBackground, hints, used, pick, picks = [], focus, preview, previewMembers, ranks = [], scope, scopeFit, canPick, onPick, onSelectFragment }: {
  topology: Topology;
  analysisId: string | null;
  hasBackground: boolean;
  hints: TopologyHints;
  /** 이미 이은 열린 끝(좌표 키). 다시 고르지 못한다 */
  used: Set<string>;
  pick: PickRef | null;
  /** 함께 고른 장비(종류를 한 번에 정할 때). pick과 같은 고리로 표시한다 */
  picks?: PickRef[];
  focus: { f: number; points?: Point[]; noteId?: string; keepView?: boolean } | null;
  preview?: TopologySuggestion[];
  previewMembers?: Set<number>;
  ranks?: PickRef[];
  scope?: { primary: Set<number>; related: Set<number> };
  scopeFit: number;
  canPick: (p: PickRef) => boolean;
  onPick: (p: PickRef) => void;
  onSelectFragment: (f: number) => void;
}) {
  const regions = topology.floorRegions ?? [];
  const focusedNote = topology.pipeNotes?.find(n => n.id === focus?.noteId);
  const [floor, setFloor] = useState('all');
  const [minX, minY, maxX, maxY] = pointBounds([
    [topology.bounds.minX, topology.bounds.minY], [topology.bounds.maxX, topology.bounds.maxY], ...regions.flatMap(r => r.outline),
    ...(!topology.fragments.length && !regions.length ? (topology.pipeNotes ?? []).map(n => n.point) : []),
  ]);
  const bw = Math.max(1, maxX - minX);
  const bh = Math.max(1, maxY - minY);
  const L = useCallback((x: number, y: number): Point => [x - minX, maxY - y], [minX, maxY]);
  const span = Math.max(bw, bh);
  const minFitDimension = span / 100;
  const minUnitsPerPixel = span / (400 * 800);
  const maxUnitsPerPixel = span * 4 / 800;
  const zoomWidth = useCallback((width: number, factor: number, screenWidth: number) => {
    const proposed = width * factor;
    return factor < 1
      ? Math.min(width, Math.max(minUnitsPerPixel * screenWidth, proposed))
      : Math.max(width, Math.min(maxUnitsPerPixel * screenWidth, proposed));
  }, [minUnitsPerPixel, maxUnitsPerPixel]);

  const svg = useRef<SVGSVGElement>(null);
  /** 좁은 화면에서만 쓰는 [기호 설명] 펼침 */
  const [legendOpen, setLegendOpen] = useState(false);
  const [px, setPx] = useState({ w: 800, h: 560 });
  /** 숨긴 모바일 탭은 다시 보인 실제 크기로 위치 요청을 처리한다 */
  const [measured, setMeasured] = useState(false);
  const [vb, setVb] = useState<VB>({ x: 0, y: 0, w: bw, h: bh });
  const fitted = useRef<{ bounds: [number, number, number, number]; pad: number } | null>(null);
  const lastSize = useRef<{ w: number; h: number; windowW: number; windowH: number } | null>(null);
  const lastRequest = useRef<{ analysisId: string | null; scopeFit: number; focus: typeof focus } | null>(null);
  const aspect = px.h / px.w;

  /** 화면 비율에 맞춰 영역(로컬 좌표)이 다 들어오게 */
  const fitTo = useCallback((x0: number, y0: number, x1: number, y1: number, pad = 0.08, whole = false) => {
    fitted.current = whole ? { bounds: [x0, y0, x1, y1], pad } : null;
    const w0 = Math.max(x1 - x0, minFitDimension);
    const h0 = Math.max(y1 - y0, minFitDimension);
    const w = Math.max(w0, h0 / aspect) * (1 + pad * 2);
    const h = w * aspect;
    setVb({ x: (x0 + x1) / 2 - w / 2, y: (y0 + y1) / 2 - h / 2, w, h });
  }, [aspect, minFitDimension]);
  const fitAll = useCallback(() => { setFloor('all'); fitTo(0, 0, bw, bh, 0.08, true); }, [fitTo, bw, bh]);
  const unknownPoints = useMemo(() => regions.length ? topology.fragments.flatMap(fr => [
    ...fr.pipes.flatMap(p => p.points), ...[...fr.units, ...fr.terminals].map(p => [p.x,p.y] as Point),
  ]).filter(p => !regionAt(regions, p)) : [], [topology, regions]);
  const opacity = (pts: Point[]) => floorMatches(regions, floor, pts) ? 1 : 0.18;
  const selectFloor = (id: string) => {
    if (id === 'all') return fitAll();
    const points = id === 'unknown' ? unknownPoints : regions.find(r => r.id === id)?.outline ?? [];
    if (points.length) fitTo(...pointBounds(points.map(p => L(...p))), 0.12);
    setFloor(id);
  };

  useLayoutEffect(() => {
    const el = svg.current;
    if (!el) return;
    const ro = new ResizeObserver(([{ contentRect: { width, height } }]) => {
      if (!width || !height) { setMeasured(false); return; }
      setPx(p => p.w === width && p.h === height ? p : { w: width, h: height });
      setMeasured(true);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  // 패널과 안내 줄 크기가 달라져도 실제 배율과 중심을 유지한다. 창 자체를 바꿀 때의 전체 맞춤은 존중한다.
  useLayoutEffect(() => {
    if (!measured) return;
    const previous = lastSize.current;
    const next = { ...px, windowW: window.innerWidth, windowH: window.innerHeight };
    lastSize.current = next;
    if (!previous || (previous.w === next.w && previous.h === next.h)) return;
    if (fitted.current && (previous.windowW !== next.windowW || previous.windowH !== next.windowH)) {
      fitTo(...fitted.current.bounds, fitted.current.pad, true);
      return;
    }
    setVb(v => {
      const scale = v.w / previous.w;
      const w = next.w * scale, h = next.h * scale;
      return { x: v.x + (v.w - w) / 2, y: v.y + (v.h - h) / 2, w, h };
    });
  }, [px, measured, fitTo]);

  // 화면이 보일 때만 작업 범위나 사용자가 고른 위치에 맞춘다.
  useEffect(() => {
    const rect = svg.current?.getBoundingClientRect();
    if (!measured || !rect || !rect.width || !rect.height || Math.abs(rect.width - px.w) > 1 || Math.abs(rect.height - px.h) > 1) return;
    const before = lastRequest.current;
    lastRequest.current = { analysisId, scopeFit, focus };
    const newAnalysis = !before || before.analysisId !== analysisId;
    const newScope = before?.scopeFit !== scopeFit;
    const newPosition = !!focus && focus !== before?.focus && !focus.keepView;
    if (!newAnalysis && !newScope && !newPosition) return;
    const target = focus?.keepView ? null : focus;
    if (!target && !scope) return fitAll();
    let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
    const include = (x: number, y: number) => {
      x0 = Math.min(x0, x); x1 = Math.max(x1, x);
      y0 = Math.min(y0, y); y1 = Math.max(y1, y);
    };
    if (target?.points) target.points.forEach(([x, y]) => include(x, y));
    else topology.fragments.forEach((fr, f) => {
      if (target ? target.f !== f : !scope?.primary.has(f) && !scope?.related.has(f)) return;
      fr.pipes.forEach((p) => p.points.forEach(([x, y]) => include(x, y)));
      fr.terminals.forEach((p) => include(p.x, p.y));
      fr.units.forEach((p) => include(p.x, p.y));
    });
    if (x0 === Infinity) return fitAll();
    if (focusedNote) setFloor(regionAt(regions, focusedNote.point)?.id ?? 'all');
    else if (floor !== 'all' && !floorMatches(regions, floor, [[x0,y0],[x1,y1]])) setFloor('all');
    const evidenceFocus = focus?.points?.some((p) => preview?.some((l) => l.evidence?.some((q) => ptKey(...q) === ptKey(...p))));
    fitTo(...L(x0, y1), ...L(x1, y0), evidenceFocus ? 0.45 : 0.25);
  }, [focus, scope, scopeFit, measured, px, analysisId, topology]); // eslint-disable-line react-hooks/exhaustive-deps
  const emphasis = (f: number) => previewMembers?.size ? (previewMembers.has(f) ? 'primary' : 'muted')
    : !scope ? '' : scope.primary.has(f) ? 'primary' : scope.related.has(f) ? 'related' : 'muted';
  const zoomPreviewEnd = (side: 'from' | 'to') => {
    if (!preview?.length) return;
    if (regions.length) {
      const ids = new Set(preview.map(link => regionAt(regions, link[side])?.id ?? 'unknown'));
      setFloor(ids.size === 1 ? [...ids][0] : 'all');
    }
    const points = preview.map((link) => L(...link[side]));
    fitTo(Math.min(...points.map(p => p[0])), Math.min(...points.map(p => p[1])),
      Math.max(...points.map(p => p[0])), Math.max(...points.map(p => p[1])), 0.3);
  };
  const previewRisers = regions.length ? (preview ?? []).filter(l => l.floors !== 0) : [];
  const jumpRiser = (index: number, end: number) => {
    const link = previewRisers[index];
    if (!link) return;
    const point = end === 0 ? link.to : link.from;
    const region = regionAt(regions, point);
    if (region) selectFloor(region.id);
    else {
      setFloor('unknown');
      const [x,y] = L(...point);
      fitTo(x,y,x,y,0.3);
    }
  };

  const zoomAt = useCallback((f: number, cx?: number, cy?: number) => {
    fitted.current = null;
    setVb((v) => {
      const w = zoomWidth(v.w, f, px.w);
      const k = w / v.w;
      const ox = cx ?? v.x + v.w / 2;
      const oy = cy ?? v.y + v.h / 2;
      return { x: ox - (ox - v.x) * k, y: oy - (oy - v.y) * k, w, h: w * aspect };
    });
  }, [zoomWidth, px.w, aspect]);

  useEffect(() => {
    const el = svg.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      fitted.current = null;
      const r = el.getBoundingClientRect();
      setVb((v) => {
        const cx = v.x + ((e.clientX - r.left) / r.width) * v.w;
        const cy = v.y + ((e.clientY - r.top) / r.height) * v.h;
        const w = zoomWidth(v.w, e.deltaY > 0 ? 1.15 : 0.87, r.width);
        const k = w / v.w;
        return { x: cx - (cx - v.x) * k, y: cy - (cy - v.y) * k, w, h: w * aspect };
      });
    };
    el.addEventListener('wheel', onWheel, { passive: false });
    return () => el.removeEventListener('wheel', onWheel);
  }, [zoomWidth, aspect]);

  // 끌어서 이동, 두 손가락으로 확대. 거의 움직이지 않았으면 누른 것으로 본다
  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const drag = useRef<{ x: number; y: number; vb: VB; moved: boolean; pinch?: number } | null>(null);
  const onDown = (e: RPointerEvent) => {
    (e.currentTarget as Element).setPointerCapture(e.pointerId);
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const pts = [...pointers.current.values()];
    drag.current = { x: e.clientX, y: e.clientY, vb, moved: false, pinch: pts.length === 2 ? Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y) : undefined };
  };
  const onMove = (e: RPointerEvent) => {
    if (!drag.current || !svg.current) return;
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const r = svg.current.getBoundingClientRect();
    const pts = [...pointers.current.values()];
    if (pts.length === 2 && drag.current.pinch) {
      fitted.current = null;
      const s = drag.current.vb;
      const d = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y);
      const cx = s.x + (((pts[0].x + pts[1].x) / 2 - r.left) / r.width) * s.w;
      const cy = s.y + (((pts[0].y + pts[1].y) / 2 - r.top) / r.height) * s.h;
      const w = zoomWidth(s.w, drag.current.pinch / d, r.width);
      const k = w / s.w;
      setVb({ x: cx - (cx - s.x) * k, y: cy - (cy - s.y) * k, w, h: w * aspect });
      drag.current.moved = true;
      return;
    }
    const dx = e.clientX - drag.current.x;
    const dy = e.clientY - drag.current.y;
    if (Math.abs(dx) + Math.abs(dy) > 5) drag.current.moved = true;
    if (!drag.current.moved) return;
    fitted.current = null;
    const k = drag.current.vb.w / r.width;
    setVb({ ...drag.current.vb, x: drag.current.vb.x - dx * k, y: drag.current.vb.y - dy * k });
  };
  const onUp = (e: RPointerEvent) => {
    pointers.current.delete(e.pointerId);
    if (drag.current && !drag.current.moved && svg.current) {
      const target = document.elementFromPoint(e.clientX, e.clientY);
      const marker = target?.closest<SVGElement>('[data-riser-jump]');
      if (marker?.dataset.riserJump) {
        const [i,end] = marker.dataset.riserJump.split(':').map(Number);
        jumpRiser(i,end);
        drag.current = null;
        return;
      }
      // 누른 자리에서 22px(누르는 범위 44px) 안의 가장 가까운 점을 고른다. 점이 가까이 붙어 있어도 서로 가리지 않는다
      const matrix = svg.current.getScreenCTM();
      const local = matrix && new DOMPoint(e.clientX, e.clientY).matrixTransform(matrix.inverse());
      const near = local && matrix ? nearestPick(local.x, local.y, 22 / Math.hypot(matrix.a, matrix.b)) : null;
      if (near) onPick(near);
      else {
        const el = document.elementFromPoint(e.clientX, e.clientY)?.closest?.('[data-frag]') as SVGElement | null;
        if (el?.dataset.frag) onSelectFragment(Number(el.dataset.frag));
      }
    }
    drag.current = pointers.current.size ? { ...drag.current!, vb, x: e.clientX, y: e.clientY, pinch: undefined } : null;
  };
  const onCancel = (e: RPointerEvent) => { pointers.current.delete(e.pointerId); drag.current = null; };
  /** 고를 수 있는 점(이을 수 있는 열린 끝, 실외기, 종류 모르는 장비) 가운데 반경 안의 가장 가까운 것 */
  const nearestPick = (lx: number, ly: number, radius: number): PickRef | null => {
    let best: PickRef | null = null;
    let bd = radius;
    const consider = (p: PickRef, x: number, y: number) => {
      if (!canPick(p)) return;
      const [px, py] = L(x, y);
      const d = Math.hypot(px - lx, py - ly);
      if (d > bd || (d === bd && best && scope?.primary.has(best.f) && !scope.primary.has(p.f))) return;
      bd = d;
      best = p;
    };
    topology.fragments.forEach((fr, f) => {
      fr.terminals.forEach((t, i) => consider({ kind: 'terminal', f, i }, t.x, t.y));
      fr.units.forEach((un, i) => consider({ kind: 'unit', f, i }, un.x, un.y));
    });
    return best;
  };
  const onKey = (p: PickRef) => (e: KeyboardEvent) => {
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onPick(p); }
  };

  /** 화면 1px이 로컬 좌표로 얼마인지. 점 크기를 확대와 상관없이 같게 그린다 */
  const u = vb.w / px.w;
  const bg = useBackground(analysisId, hasBackground);
  const archFit = useMemo<ViewFit>(() => ({ minX, maxY, k: 1, ox: 0, oy: 0 }), [minX, maxY]);
  const R = { open: 9 * u, hit: 22 * u, small: 4 * u, unit: 7 * u, ring: 15 * u };
  const pickPt = pick && (pick.kind === 'terminal' ? topology.fragments[pick.f]?.terminals[pick.i] : topology.fragments[pick.f]?.units[pick.i]);
  const evidencePoints = new Set<string>();
  const evidenceLabels = new Map<string, { point: Point; count: number }>();
  preview?.[0]?.evidence?.forEach((point, i) => {
    const key = ptKey(...point);
    if (!focus?.points?.some((q) => ptKey(...q) === key)) return;
    evidencePoints.add(key);
    const label = preview[0].evidenceLabels?.[i] ?? '계통도 근거';
    const previous = evidenceLabels.get(label);
    if (previous) previous.count += 1;
    else evidenceLabels.set(label, { point, count: 1 });
  });

  /** 실외기 · 종류를 모르는 장비(누를 수 있음) */
  const unitLayer = topology.fragments.map((fr, f) => (
    <g key={'U' + f} className={pick?.kind === 'terminal' && fr.units.some((_, i) => canPick({ kind: 'unit', f, i })) ? 'target' : emphasis(f)}>
      {fr.units.map((un, i) => {
        if (un.kind === 'INDOOR') return null;
        const [x, y] = L(un.x, un.y);
        const label = un.kind === 'OUTDOOR' ? `${fr.systemKey} 실외기` : `${fr.systemKey} 종류를 모르는 장비`;
        const size = R.unit;
        const live = canPick({ kind: 'unit', f, i });
        return (
          <g key={'u' + i} style={floor === 'all' ? undefined : { opacity: opacity([[un.x,un.y]]) }} className={`tv-unit k-${un.kind} ${fr.holdReason === null ? 'done' : ''} ${pick?.kind === 'terminal' && !live ? 'unavailable' : ''}`}
            {...(live ? { 'data-pick': `unit:${f}:${i}`, tabIndex: 0, role: 'button', 'aria-label': label, onKeyDown: onKey({ kind: 'unit', f, i }) } : { 'aria-hidden': true })}>
            <circle cx={x} cy={y} r={R.hit} className="tv-hit" />
            {un.kind === 'UNIT'
              ? <rect x={x - size} y={y - size} width={size * 2} height={size * 2} transform={`rotate(45 ${x} ${y})`} />
              : <rect x={x - size} y={y - size} width={size * 2} height={size * 2} rx={size * 0.25} />}
            <title>{label}</title>
          </g>
        );
      })}
    </g>
  ));
  /** 열린 끝(누를 수 있음). 이미 이었거나 완성된 계통의 끝은 누르지 못한다 */
  const openLayer = topology.fragments.map((fr, f) => {
    const opens = fr.terminals.filter((x) => x.kind === 'OPEN');
    return (
      <g key={'O' + f} className={pick?.kind === 'terminal' && fr.terminals.some((_, i) => canPick({ kind: 'terminal', f, i })) ? 'target' : emphasis(f)}>
        {fr.terminals.map((t, i) => {
          const [x, y] = L(t.x, t.y);
          if (t.kind === 'PENDING_UNIT') {
            const label = `${fr.systemKey} 장비 접속 의심`;
            const r = R.unit;
            return <path key={'t' + i} opacity={opacity([[t.x,t.y]])} className="tv-pending" role="img" aria-label={label}
              stroke="var(--cad-sel)" strokeWidth={2.5} vectorEffect="non-scaling-stroke"
              d={`M${x-r} ${y-r}l${2*r} ${2*r}m0 ${-2*r}l${-2*r} ${2*r}`}><title>{label}</title></path>;
          }
          if (t.kind === 'EXISTING_PIPE' || t.kind === 'FUTURE_END') {
            const label = pipeNoteLabel(t.kind === 'EXISTING_PIPE' ? 'EXISTING_CONNECTION' : 'FUTURE_END');
            return <g key={'t' + i} opacity={opacity([[t.x,t.y]])} className="tv-note-end" role="img" aria-label={label}>
              <circle cx={x} cy={y} r={R.unit} />
              <text x={x + 12*u} y={y - 8*u} fontSize={11*u}>{label}</text>
              <title>{label}</title>
            </g>;
          }
          if (t.kind !== 'OPEN') return null;
          const taken = used.has(ptKey(t.x, t.y));
          const live = canPick({ kind: 'terminal', f, i });
          const unavailable = !live && !taken;
          const no = opens.length > 1 ? ` ${opens.indexOf(t) + 1}` : '';
          const label = `${fr.systemKey} 열린 끝${no}${taken ? ' · 이음' : ''}`;
          return (
            <g key={'t' + i} style={floor === 'all' ? undefined : { opacity: opacity([[t.x,t.y]]) * (unavailable ? 0.2 : 1) }} className={`tv-open ${taken ? 'taken' : ''} ${live ? 'live' : ''} ${fr.holdReason === null ? 'done' : ''} ${unavailable ? 'unavailable' : ''}`}
              {...(live ? { 'data-pick': `terminal:${f}:${i}`, tabIndex: 0, role: 'button', 'aria-label': label, onKeyDown: onKey({ kind: 'terminal', f, i }) } : { 'aria-hidden': true })}>
              {live && <circle cx={x} cy={y} r={R.hit} className="tv-hit" />}
              <circle cx={x} cy={y} r={R.open} />
              <title>{label}</title>
            </g>
          );
        })}
      </g>
    );
  });
  // 끝을 고른 뒤에는 상대(실외기)를 누르기 쉽게 실외기를 위에, 그 전에는 열린 끝을 위에 둔다(가까이 붙어 있을 때)
  const targetsOnTop = pick?.kind === 'terminal';

  return (
    <div className={`tv ${regions.length ? 'has-floors' : ''} ${floor !== 'all' ? 'floor-active' : ''} ${preview?.length ? 'has-preview' : ''}`}>
      <svg ref={svg} className="tv-svg" viewBox={`${vb.x} ${vb.y} ${vb.w} ${vb.h}`} role="group" aria-label="배관 잇기 도면 · 배관과 열린 끝"
        // 터치는 pointerup에서 처리한다. 뒤따르는 클릭이 새 확인 창을 닫지 않게 막는다.
        onTouchEnd={(e) => e.preventDefault()}
        onPointerDown={onDown} onPointerMove={onMove} onPointerUp={onUp} onPointerCancel={onCancel} onDoubleClick={fitAll}>
        <rect x={vb.x - vb.w} y={vb.y - vb.h} width={vb.w * 3} height={vb.h * 3} className="tv-bg" />
        {bg.data && <Arch bg={bg.data} fit={archFit} s={u} />}
        {/* 묶음마다 나눠 그린다: 완성된 계통은 흐리게 */}
        {topology.fragments.map((fr, f) => (
          <g key={fr.systemKey + f} className={`tv-frag ${fr.holdReason === null ? 'done' : ''} ${focusOn(focus, f) ? 'on' : ''} ${emphasis(f)}`} data-frag={f}>
            {fr.pipes.map((p, i) => <polyline key={i} opacity={opacity(p.points)} points={p.points.map(([x, y]) => L(x, y).join(',')).join(' ')} className="tv-pipe" />)}
            {fr.pipes.map((p, i) => <polyline key={'h' + i} points={p.points.map(([x, y]) => L(x, y).join(',')).join(' ')} className="tv-pipe-hit" />)}
            {(fr.automaticLinks ?? []).filter((link) => !hints.excludedAutoLinks?.includes(link.id)).map((link) => {
              const [x1, y1] = L(...link.from);
              const [x2, y2] = L(...link.to);
              return <line key={link.id} opacity={opacity([link.from,link.to])} x1={x1} y1={y1} x2={x2} y2={y2} className="tv-link"><title>{link.reason}{regions.length > 0 && ` (${regionAt(regions, link.from)?.floor ?? UNKNOWN_FLOOR} → ${regionAt(regions, link.to)?.floor ?? UNKNOWN_FLOOR})`}</title></line>;
            })}
            {fr.units.filter((un) => un.kind === 'INDOOR').map((un, i) => {
              const [x, y] = L(un.x, un.y);
              const size = R.small * 1.6;
              return <rect key={'u' + i} opacity={opacity([[un.x,un.y]])} x={x - size} y={y - size} width={size * 2} height={size * 2} rx={size * 0.25} className="tv-unit-in" />;
            })}
            {fr.terminals.map((t, i) => {
              if (t.kind !== 'INDOOR') return null;
              const [x, y] = L(t.x, t.y);
              return <circle key={'t' + i} opacity={opacity([[t.x,t.y]])} cx={x} cy={y} r={R.small} className="tv-end" />;
            })}
          </g>
        ))}
        {targetsOnTop ? <>{openLayer}{unitLayer}</> : <>{unitLayer}{openLayer}</>}
        {focus?.points?.filter((p) => !preview?.some((l) => ptKey(...l.from) === ptKey(...p) || ptKey(...l.to) === ptKey(...p))).map(([x, y], i) => (
          <circle key={i} cx={x - minX} cy={maxY - y} r={evidencePoints.has(ptKey(x, y)) ? R.unit : R.ring} className="tv-ring" />
        ))}
        {focusedNote && <g className="tv-note-end" role="img" aria-label="도면 원문 위치">
          <circle cx={L(...focusedNote.point)[0]} cy={L(...focusedNote.point)[1]} r={R.unit} />
          <text x={L(...focusedNote.point)[0] + 12*u} y={L(...focusedNote.point)[1] - 8*u} fontSize={12*u}>원문 위치</text>
        </g>}
        {preview?.map((l, i) => {
          const [x1, y1] = L(...l.from), [x2, y2] = L(...l.to);
          return <g key={i} className="tv-preview"><line x1={x1} y1={y1} x2={x2} y2={y2} className="tv-link" />
            <circle cx={x1} cy={y1} r={R.ring} className="tv-ring" /><circle cx={x2} cy={y2} r={R.ring} className="tv-ring" /></g>;
        })}
        {previewRisers.flatMap((link, i) => [link.from,link.to].map((point,end) => {
          const [x,y] = L(...point);
          const label = `${regionAt(regions, link.from)?.floor ?? UNKNOWN_FLOOR} → ${regionAt(regions, link.to)?.floor ?? UNKNOWN_FLOOR}`;
          const width = Math.max(90, label.length*10+12);
          return <g key={`riser-${i}-${end}`} transform={`translate(${x} ${y}) scale(${u})`}
            className="tv-riser" opacity={opacity([point])} data-riser-jump={`${i}:${end}`} role="button" tabIndex={0}
            aria-label={`${label} 반대쪽 층으로 이동`}
            onKeyDown={e => { if (['Enter',' '].includes(e['key'])) { e.preventDefault(); jumpRiser(i,end); } }}>
            <rect x="18" y="0" width={width} height="22" rx="5" />
            <text x={18+width/2} y="15" textAnchor="middle">{label}</text>
          </g>;
        }))}
        {Array.from(evidenceLabels, ([label, { point, count }]) => {
          const [x, y] = L(...point);
          return <text key={label} x={x} y={y-12*u} fontSize={12*u} className="tv-evidence">{label}{count > 1 && ` × ${count}`}</text>;
        })}
        {ranks.map((ref, i) => {
          const fr = topology.fragments[ref.f];
          const p = ref.kind === 'unit' ? fr.units[ref.i] : fr.terminals[ref.i];
          const [x, y] = L(p.x, p.y);
          return <g key={i} className="tv-rank" pointerEvents="none"><circle cx={x+16*u} cy={y-16*u} r={11*u} /><text x={x+16*u} y={y-16*u} fontSize={13*u} textAnchor="middle" dominantBaseline="central">{i+1}</text></g>;
        })}
        {/* 지정한 잇기: 점선 */}
        {hints.links.map((l, i) => {
          const [x1, y1] = L(...l.from);
          const [x2, y2] = L(...l.to);
          return <line key={i} x1={x1} y1={y1} x2={x2} y2={y2} className="tv-link" />;
        })}
        {/* 실외기로 지정한 끝 */}
        {hints.units.map((h, i) => {
          const [x, y] = L(h.x, h.y);
          return <rect key={i} x={x - R.unit * 1.3} y={y - R.unit * 1.3} width={R.unit * 2.6} height={R.unit * 2.6} rx={R.unit * 0.3} className={`tv-hint k-${h.kind}`} />;
        })}
        {pickPt && (() => { const [x, y] = L(pickPt.x, pickPt.y); return <circle cx={x} cy={y} r={R.ring} className="tv-ring" />; })()}
        {picks.map((p) => {
          const un = p.kind === 'unit' ? topology.fragments[p.f]?.units[p.i] : undefined;
          if (!un) return null;
          const [x, y] = L(un.x, un.y);
          return <circle key={`m${p.f}:${p.i}`} cx={x} cy={y} r={R.ring} className="tv-ring" />;
        })}
      </svg>
      <FloorPicker regions={regions} selected={floor} unknown={!!unknownPoints.length} onChange={selectFloor} />
      <div className="tv-tools">
        <button type="button" onClick={() => zoomAt(0.75)} aria-label="확대" title="확대"><Icon name="i-zin" /></button>
        <button type="button" onClick={() => zoomAt(1.33)} aria-label="축소" title="축소"><Icon name="i-zout" /></button>
        <button type="button" onClick={fitAll} aria-label="전체 보기" title="전체 보기 (더블클릭)"><Icon name="i-fit" /></button>
        {!!preview?.length && <div className="tv-ends-nav" role="group" aria-label="추천 접속점 확대">
          <button type="button" className="tv-end-tool" onClick={() => zoomPreviewEnd('from')}>
            <span className="tv-end-symbol" aria-hidden="true"><i /><Icon name="i-arrow" /></span>출발 끝 확대
          </button>
          <button type="button" className="tv-end-tool" onClick={() => zoomPreviewEnd('to')}>
            <span className="tv-end-symbol" aria-hidden="true"><Icon name="i-arrow" /><i /></span>도착 끝 확대
          </button>
        </div>}
      </div>
      <button type="button" className="tv-legend-btn" aria-expanded={legendOpen} onClick={() => setLegendOpen(!legendOpen)}>기호 설명</button>
      <div className="tv-legend" data-open={legendOpen} aria-hidden={!legendOpen}>
        <span><i className="lg-open" />이을 배관 끝</span><span><i className="lg-ou" />실외기</span><span><i className="lg-in" />실내기</span><span><i className="lg-end" />실내기 연결점</span><span><i className="lg-unit" />종류 확인 필요 장비</span><span><i className="lg-link" />직접 이은 곳</span><span><i className="lg-done" />완성된 계통</span>
      </div>
    </div>
  );
}

const focusOn = (focus: { f: number } | null, f: number) => !!focus && focus.f === f;
