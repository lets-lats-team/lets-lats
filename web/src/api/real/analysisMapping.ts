import type { components } from '../generated/openapi';
import { pointBounds } from '../../lib/floors';
import type {
  Analysis, AnalysisErrorCode, AnalysisStage, FloorRegion, FloorStep, FloorTransition, Layer, LayerRole, LengthType, PlainPipe, PlanNode, PreviewBackground, ReviewItem, SourceRef, SystemSummary, TopologyHints, ValueItem, ModelCandidate, ViewFit,
} from '../contracts';

/**
 * A04 계약 응답(AnalysisView)을 화면이 쓰는 Analysis로 바꿉니다.
 * 화면 전체를 생성 타입으로 바꾸는 작업(W2~W4)이 끝나면 projectMapping.ts와 함께 지웁니다.
 */
type Schemas = components['schemas'];
type View = Schemas['AnalysisView'];

/** 계약에는 색이 없어 역할로 미리보기 색을 정한다(Mock 레이어 색과 같다) */
const ROLE_COLOR: Record<LayerRole, string> = {
  REFRIGERANT_PIPE: '#0E7490', DRAIN_PIPE: '#0891B2', BRANCH_FITTING: '#BE185D', UNIT_LABEL: '#1D4ED8', PIPE_TAG: '#4b4650',
  LEGEND_TABLE: '#7C3AED', DEMOLITION: '#B91C1C', ROOM_NAME: '#8b848a', ARCH_BACKGROUND: '#BDB6B0', ANNOTATION: '#9ca3af',
  TITLE_BLOCK: '#9ca3af', UNKNOWN: '#a8a29e',
};

const LENGTH_TYPE: Record<Schemas['LengthKind'], LengthType> = {
  PLANAR: '평면 계산값', DWG_RECORDED: '수직 보정값', DESIGN_ACTUAL: '설계 실장', EQUIVALENT: '상당장', FIELD_INPUT: '현장 입력값',
};

const NODE_KIND: Partial<Record<Schemas['ElementKind'], PlanNode['kind']>> = {
  OUTDOOR_UNIT: 'OU', INDOOR_UNIT: 'IDU', BRANCH_FITTING: 'BRANCH',
};

/**
 * 종류별 개수와 글자 예시는 레이어 설명에 쓰며 기존 합계와 첫 예시도 유지한다.
 * role은 서버 값 그대로 둔다(null = 아직 정하지 않음). 선택 칸 기본값(UNKNOWN)은 화면이 정한다
 */
export function toLayer(l: Schemas['Layer']): Layer {
  const role = (l.role ?? null) as LayerRole | null;
  const candidate = l.aiCandidate;
  return {
    name: l.name,
    entityCount: Object.values(l.entityCounts ?? {}).reduce((sum, n) => sum + (Number.isFinite(n) ? n : 0), 0),
    entityCounts: l.entityCounts ?? {},
    textSample: l.textSamples?.[0] ?? '',
    textSamples: l.textSamples ?? [],
    role,
    previewColor: ROLE_COLOR[role ?? 'UNKNOWN'] ?? ROLE_COLOR.UNKNOWN,
    aiCandidate: candidate
      ? {
        role: (candidate.role ?? 'UNKNOWN') as LayerRole,
        evidenceSamples: (candidate.evidenceSamples ?? []).filter(Boolean),
        status: candidate.status ?? 'SURE',
        ...(candidate.status == null ? { statusInferred: true } : {}),
        reason: candidate.reason?.trim() || null,
        holdCode: candidate.holdCode ?? null,
        disagreedRoles: candidate.disagreedRoles?.filter(Boolean) ?? null,
      }
      : null,
  };
}

function toSystem(s: Schemas['SystemSummary']): SystemSummary {
  return {
    comparisonKey: s.comparisonKey,
    systemId: s.systemKey, name: s.outdoorUnitTag || s.systemKey, segmentCount: s.segmentCount, indoorCount: s.indoorUnitCount,
    shdRequiredUnconfirmedCount: s.shdRequiredUnconfirmedCount,
    floorNames: s.floorNames,
  };
}

/** 길이 말고 다른 값 항목(고저차 · 관경 · 장비 · 도면 단위 · 내역서 대조). 기호표는 아직 화면이 없어 뺀다 */
const VALUE_TYPES = ['SEGMENT_HEIGHT', 'SEGMENT_DIAMETER', 'EQUIPMENT', 'DRAWING_UNIT', 'COMPARISON'];
function toValueItems(v: View): ValueItem[] {
  return v.reviewItems.filter((it) => VALUE_TYPES.includes(it.original.valueType)).map((it) => {
    const candidates: ModelCandidate[] = (it.modelCandidates ?? []).filter((c) => c && c.model);
    const rev = it.lastRevision;
    return {
      itemId: it.itemId, systemKey: it.systemKey ?? null, elementId: it.elementId ?? null, valueType: it.original.valueType,
      original: it.original, adopted: it.adopted ?? null, status: it.status, holdCode: it.holdCode ?? null, holdReason: it.holdReason ?? '',
      shdRequired: it.shdRequired, modelCandidates: candidates,
      typeText: it.typeText, requirements: it.requirements,
      lastBy: rev?.changedBy?.displayName, lastAt: rev?.changedAt, lastReason: rev?.reason,
      verdict: it.verdict ?? null, sourceRefs: it.sourceRefs ?? [],
    };
  });
}

/** 미리보기의 장비 요소(중심 1점)를 도면 노드로 쓴다. 배관 구간은 노드가 아니다 */
function toNodes(preview: View['preview']): PlanNode[] {
  return (preview?.elements ?? []).flatMap((e) => {
    const kind = NODE_KIND[e.elementKind];
    const [x, y] = e.points?.[0] ?? [];
    if (!kind || !Number.isFinite(x) || !Number.isFinite(y)) return [];
    return [{ id: e.elementId, label: e.tag || e.elementId, kind, x, y }];
  });
}

const mm = (n: number | null | undefined) => (n == null ? '' : String(n));

function toSourceRef(refs: Schemas['SourceRef'][]): SourceRef {
  const cad = refs.find((r): r is Schemas['CadSourceRef'] => r.kind === 'CAD');
  return cad ? { handle: cad.handle, layer: cad.layer, x: cad.x, y: cad.y } : { handle: '', layer: '', x: 0, y: 0 };
}

/**
 * 계약은 값 종류마다 항목이 따로 있다(길이 · 관경 · 고저차 · 장비 …). 화면의 검토 행은 배관 구간 하나라서
 * 구간 길이(SEGMENT_LENGTH) 항목을 행으로 삼고, 같은 구간의 관경(SEGMENT_DIAMETER) 값을 붙인다.
 * Assumption: 그 밖의 종류(고저차 · 장비 · 기호표 · 문서 대조)는 화면 행이 생길 때(W2~W4) 옮긴다.
 */
function toReviewItems(v: View): ReviewItem[] {
  const segments = new Map((v.preview?.elements ?? []).map((e) => [e.elementId, e]));
  const diameterOf = new Map<string, string>();
  const heightOf = new Map<string, number>();
  const diameterRequired = new Set<string>();
  for (const it of v.reviewItems) {
    const value = (it.adopted ?? it.original);
    if (it.elementId && value.valueType === 'SEGMENT_DIAMETER') {
      if (it.shdRequired) diameterRequired.add(`${it.systemKey ?? ''}|${it.elementId}`);
      const pair = [mm(value.gasMm), mm(value.liquidMm)].filter(Boolean).join('/');
      if (pair) diameterOf.set(`${it.systemKey ?? ''}|${it.elementId}`, pair);
    }
    if (it.elementId && value.valueType === 'SEGMENT_HEIGHT' && value.heightDiffM != null) {
      heightOf.set(`${it.systemKey ?? ''}|${it.elementId}`, value.heightDiffM);
    }
  }
  return v.reviewItems.flatMap((it): ReviewItem[] => {
    const original = it.original;
    if (original.valueType !== 'SEGMENT_LENGTH') return [];
    const adopted = it.adopted?.valueType === 'SEGMENT_LENGTH' ? it.adopted : null;
    const segment = it.elementId ? segments.get(it.elementId) : undefined;
    const points = segment?.points?.filter((p) => p.length >= 2).map(([x, y]) => [x, y] as [number, number]);
    const revision = it.lastRevision;
    const source = it.sourceRefs[0]?.kind;
    const estimated = [...(segment?.estimated ?? [])];
    const floorTransitions = segment?.floorTransitions?.map((t): FloorTransition => ({
      from: floorStep(t.from), to: floorStep(t.to), through: (t.through ?? []).map(floorStep),
    }));
    if (!estimated.some(flag => flag.startsWith('installationHeight'))) estimated.push('installationHeightUnverified');
    let lengthType = LENGTH_TYPE[(adopted ?? original).lengthKind] ?? '평면 계산값';
    if (!adopted || adopted.lengthM === original.lengthM) {
      if (estimated.includes('recordedLengthUnchanged')) lengthType = '도면 기록값';
      else if (estimated.includes('installationHeightInput') && !estimated.includes('installationLengthHeld')) lengthType = '설치 높이 반영값';
    }
    return [{
      itemId: it.itemId,
      systemId: it.systemKey ?? '',
      from: segment?.fromNodeId ?? '',
      to: segment?.toNodeId ?? '',
      diameterMm: diameterOf.get(`${it.systemKey ?? ''}|${it.elementId ?? ''}`) ?? '',
      diameterRequired: diameterRequired.has(`${it.systemKey ?? ''}|${it.elementId ?? ''}`),
      planLengthM: original.lengthM ?? 0,
      originalLengthMissing: original.lengthM == null,
      verticalLengthM: heightOf.get(`${it.systemKey ?? ''}|${it.elementId ?? ''}`) ?? null,
      adoptedLengthM: adopted?.lengthM ?? null,
      lengthType,
      status: it.status,
      holdCode: (it.holdCode ?? null) as ReviewItem['holdCode'],
      holdReason: it.holdReason ?? '',
      holdNote: '',
      shdRequired: it.shdRequired,
      sourceRef: toSourceRef(it.sourceRefs),
      points: points?.length ? points : undefined,
      elementId: it.elementId ?? undefined,
      elbowCount: (adopted ?? original).elbowCount ?? null,
      riserElbowsEstimated: segment?.riserElbowsEstimated ?? false,
      estimated,
      crossesFloors: floorTransitions != null ? floorTransitions.length > 0 : original.lengthKind === 'FIELD_INPUT',
      floorPath: segment?.floorPath ?? undefined,
      floorTransitions,
      history: revision ? [{ who: revision.changedBy?.displayName ?? '', what: revision.reason, at: revision.changedAt }] : [],
      updatedBy: revision?.changedBy?.displayName,
      updatedAt: revision?.changedAt,
      source: source === 'CAD' || source === 'AI' || source === 'MANUAL' ? source : undefined,
    }];
  });
}

const floorStep = (s: Schemas['FloorStep']): FloorStep => ({ ...s, point: [s.point[0], s.point[1]] });

export const floorRegions = (rows: Schemas['FloorRegion'][] = []): FloorRegion[] =>
  rows.map(r => ({ ...r, outline: r.outline.map(([x, y]) => [x, y]) }));

/**
 * 검토 항목이 없는 배관 구간도 그린다(누를 수 없는 선). 이어지지 않은 계통은 구간 항목이 없어
 * 이걸 그리지 않으면 빈 화면이 된다. 점이 없으면 양 끝 장비 위치로 잇는다
 */
function toPipes(v: View, items: ReviewItem[]): PlainPipe[] {
  const reviewed = new Set(items.map((i) => i.elementId).filter(Boolean));
  const elements = v.preview?.elements ?? [];
  const at = new Map(elements.map((e) => [e.elementId, e.points?.[0]]));
  return elements.flatMap((e): PlainPipe[] => {
    if (e.elementKind !== 'PIPE_SEGMENT' || reviewed.has(e.elementId)) return [];
    let pts = (e.points ?? []).filter((p) => p.length >= 2 && Number.isFinite(p[0]) && Number.isFinite(p[1])).map(([x, y]) => [x, y] as [number, number]);
    if (pts.length < 2) {
      const a = e.fromNodeId ? at.get(e.fromNodeId) : undefined;
      const b = e.toNodeId ? at.get(e.toNodeId) : undefined;
      pts = a && b ? [[a[0], a[1]], [b[0], b[1]]] : [];
    }
    return pts.length >= 2 ? [{ elementId: e.elementId, points: pts }] : [];
  });
}

/** A04 응답 → 화면 Analysis */
export function fromAnalysisView(v: View, systemKey: string | null = null): Analysis {
  // stage는 LAYER_ROLES일 때만 온다. 그 뒤의 검토 단계는 화면 값 SYSTEM_REVIEW로 둔다
  const stage = (v.stage ?? (v.state === 'REVIEW' ? 'SYSTEM_REVIEW' : '')) as AnalysisStage;
  return {
    analysisId: v.analysisId,
    projectId: v.projectId,
    requestId: '',
    state: v.state,
    stage,
    errorCode: (v.errorCode ?? null) as AnalysisErrorCode | null,
    attemptNo: v.attemptNo ?? 1,
    maxAttempts: v.maxAttempts ?? 3,
    layers: (v.layers ?? []).map(toLayer),
    layerRolesApplied: v.state === 'REVIEW' && stage !== 'LAYER_ROLES',
    systems: (v.systems ?? []).map(toSystem),
    systemKey,
    valueItems: toValueItems(v),
    ...(() => { const items = toReviewItems(v); return fitToViewer(toNodes(v.preview), items, toPipes(v, items), floorRegions(v.preview?.floorRegions)); })(),
    hasBackground: v.preview?.hasBackground ?? false,
    reviewVersion: v.reviewVersion,
    compareVersion: v.compareVersion,
    reference: null,
    input: toInput(v.input),
    suggestedInputs: v.suggestedInputs ?? null,
    isDemo: false,
    createdAt: '',
  };
}

/** A04 input 전부. 다시 분석할 때 그대로 다시 보낸다 */
function toInput(i: View['input'] | undefined): Analysis['input'] {
  const hints: TopologyHints | null = (i?.topologyHints as TopologyHints | null | undefined) ?? null;
  return {
    floorCount: i?.floorCount ?? null,
    floorHeightM: i?.floorHeightM ?? null,
    floorHeights: i?.floorHeights ?? null,
    branchHeightM: i?.branchHeightM ?? null,
    indoorHeightM: i?.indoorHeightM ?? null,
    drawingId: i?.drawingId,
    documentIds: i?.documentIds ?? [],
    comparisonSystemKeys: i?.comparisonSystemKeys,
    scope: i?.scope ?? null,
    unit: i?.unit ?? null,
    scale: i?.scale ?? null,
    pipingMode: i?.pipingMode ?? null,
    layerRoles: (i?.layerRoles ?? null) as Record<string, LayerRole> | null,
    topologyHints: hints,
  };
}

/**
 * 실제 미리보기 좌표(mm, y 위쪽, -518560 같은 큰 값)를 도면 뷰어 좌표(1000 × 700, y 아래쪽)에 맞춘다.
 * 비율을 지키고 여백 30을 두며, 큰 값을 그대로 SVG에 넣으면 확대할 때 선이 떨리므로 옮겨서 넣는다.
 * 원본 위치(sourceRef)는 바꾸지 않는다
 */
export function fitToViewer(nodes: PlanNode[], items: ReviewItem[], pipes: PlainPipe[] = [], regions: FloorRegion[] = []): { nodes: PlanNode[]; reviewItems: ReviewItem[]; pipes: PlainPipe[]; viewFit: ViewFit | null; floorRegions?: FloorRegion[] } {
  const pts: [number, number][] = [...nodes.map((n) => [n.x, n.y] as [number, number]), ...items.flatMap((i) => i.points ?? []), ...pipes.flatMap((p) => p.points), ...regions.flatMap(r => r.outline)];
  if (!pts.length) return { nodes, reviewItems: items, pipes, viewFit: null };
  const [minX,minY,maxX,maxY] = pointBounds(pts);
  const w = Math.max(maxX - minX, 1);
  const h = Math.max(maxY - minY, 1);
  const k = Math.min(940 / w, 640 / h);
  const ox = 30 + (940 - w * k) / 2;
  const oy = 30 + (640 - h * k) / 2;
  const viewFit: ViewFit = { minX, maxY, k, ox, oy };
  const f = (p: [number, number]) => toViewer(viewFit, p);
  const step = (s: FloorStep): FloorStep => ({ ...s, point: f(s.point) });
  return {
    viewFit,
    nodes: nodes.map((n) => { const [x, y] = f([n.x, n.y]); return { ...n, x, y }; }),
    reviewItems: items.map(i => ({ ...i, ...(i.points ? { points: i.points.map(f) } : {}),
      ...(i.floorTransitions ? { floorTransitions: i.floorTransitions.map(t => ({ from: step(t.from), to: step(t.to), through: t.through.map(step) })) } : {}) })),
    pipes: pipes.map((p) => ({ ...p, points: p.points.map(f) })),
    ...(regions.length ? { floorRegions: regions.map(r => ({ ...r, outline: r.outline.map(f) })) } : {}),
  };
}

/** 미리보기 좌표 한 점을 뷰어 좌표로(소수 둘째 자리) */
export const toViewer = (t: ViewFit, [x, y]: [number, number]): [number, number] =>
  [+(t.ox + (x - t.minX) * t.k).toFixed(2), +(t.oy + (t.maxY - y) * t.k).toFixed(2)];

/** A04A 응답 → 화면 배경. 점이 2개 안 되는 선, 숫자가 아닌 점, 이름 없는 방은 버린다 */
export function fromBackground(b: Schemas['PreviewBackground']): PreviewBackground {
  const ok = (n: unknown): n is number => typeof n === 'number' && Number.isFinite(n);
  const rooms = b.rooms ?? [];
  return {
    polylines: (b.polylines ?? []).flatMap((l) => {
      const pts = (l.points ?? []).filter((p) => ok(p?.[0]) && ok(p?.[1])).map(([x, y]) => [x, y] as [number, number]);
      return pts.length >= 2 ? [pts] : [];
    }),
    rooms: rooms.flatMap((r) => (r?.text?.trim() && ok(r.x) && ok(r.y) ? [{ text: r.text.trim(), x: r.x, y: r.y }] : [])),
  };
}
