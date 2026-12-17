import type { CatalogModel, PlanNode, ReviewItem, ValueItem } from '../contracts';
import { buildPlan } from './data';

/**
 * Mock 검토 값 항목(A04 reviewItems 중 길이 말고 다른 값). 실제 서버처럼 값 종류마다 항목이 따로 있다.
 * - DRAWING_UNIT: 도면 단위(계통에 속하지 않음, SHD 필수)
 * - EQUIPMENT: 실외기 · 실내기마다. 도면의 다른 회사 모델과 LG 모델 후보(modelCandidates, 초안)
 * - SEGMENT_HEIGHT: 실외기에서 나가는 구간(입상)의 고저차(SHD 필수). 층고가 없어 보류로 시작한다.
 *   그 밖에 도면에서 0으로 읽은 미확인 고저차 하나(분기 뒤 첫 구간): [값이 있는 고저차 모두 확정] 시험용
 * - SEGMENT_DIAMETER: 앞 구간 두 개의 관경(새 배관이라 SHD 필수 아님)
 */

/** 전체 모델 목록(GET /api/catalog/models 초안). 실제는 955개(실외기 724개, 실내기 231개). 실외기만 series가 있다 */
export const MOCK_MODELS: CatalogModel[] = [
  { model: 'RNW072QT2S', name: '천장형 카세트 4Way', coolingKw: 7.2, kind: 'INDOOR_UNIT', shdVerified: true },
  { model: 'RNW052QT2S', name: '천장형 카세트', typeName: '천장형 카세트 4Way', coolingKw: 5.2, kind: 'INDOOR_UNIT', shdVerified: true },
  { model: 'RNW036QT2S', name: '천장형 카세트 4Way', coolingKw: 3.6, kind: 'INDOOR_UNIT', shdVerified: true },
  { model: 'RNW028QT2S', name: '천장형 카세트 4Way', coolingKw: 2.8, kind: 'INDOOR_UNIT', shdVerified: true },
  { model: 'RNW072BE2S', name: '천장형 카세트 1Way', coolingKw: 7.2, kind: 'INDOOR_UNIT', shdVerified: true },
  { model: 'RNW056DR2S', name: '덕트형', coolingKw: 5.6, kind: 'INDOOR_UNIT', shdVerified: true },
  { model: 'RNW036SV2S', name: '벽걸이형', coolingKw: 3.6, kind: 'INDOOR_UNIT', shdVerified: true },
  { model: 'RPUW200X9E', name: 'Multi V 5 실외기 20HP', coolingKw: 56, kind: 'OUTDOOR_UNIT', series: 'SUPER 5', shdVerified: true },
  { model: 'RPUW160X9E', name: 'Multi V 5 실외기 16HP', coolingKw: 45, kind: 'OUTDOOR_UNIT', series: 'SUPER 5', shdVerified: true },
  { model: 'RPUW100X9E', name: 'Multi V 5 실외기 10HP', coolingKw: 28, kind: 'OUTDOOR_UNIT', series: 'SUPER 5', shdVerified: true },
  { model: 'RPUW200A9P', name: 'MULTI V i 실외기 20HP', coolingKw: 56, kind: 'OUTDOOR_UNIT', series: 'MULTI V i (프리미엄)', shdVerified: true },
  { model: 'RPUW120A9P', name: 'MULTI V i 실외기 12HP', coolingKw: 33.6, kind: 'OUTDOOR_UNIT', series: 'MULTI V i (프리미엄)', shdVerified: true },
  { model: 'RPUQ080S9S', name: 'MULTI V S 실외기 8HP', coolingKw: 22.4, kind: 'OUTDOOR_UNIT', series: 'MULTI V S', shdVerified: true },
  { model: 'RPUG200G2S', name: 'GHP 실외기 20HP', coolingKw: 56, kind: 'OUTDOOR_UNIT', series: 'GHP', shdVerified: true },
  { model: 'RPUG200H2S', name: 'GHP HYBRID 실외기 20HP', coolingKw: 56, kind: 'OUTDOOR_UNIT', series: 'GHP HYBRID', shdVerified: true },
  { model: 'RPUW160G4E', name: 'SUPER IV GEO 실외기 16HP', coolingKw: 45, kind: 'OUTDOOR_UNIT', series: 'SUPER IV GEO', shdVerified: true },
  { model: 'RNW1101A2S', name: '듀얼베인 카세트', coolingKw: 11, kind: 'INDOOR_UNIT', shdVerified: false, shdDraft: true },
  { model: 'RPUW100G2E', name: 'SUPER II GEO 실외기 10HP', coolingKw: 28, kind: 'OUTDOOR_UNIT', series: 'SUPER II GEO', shdVerified: true },
];

/** A동 도면은 계통이 둘이다(계통을 바꿔 보는 시험용). 두 번째 계통은 노드 · 구간 ID가 겹치지 않게 앞에 붙인다 */
export function secondSystem(): { name: string; nodes: PlanNode[]; items: ReviewItem[] } {
  const p = buildPlan('B계통_실외기2.dwg', 1.2e6);
  const nodes = p.nodes.map((n) => ({ ...n, id: `b2-${n.id}`, label: n.kind === 'OU' ? 'OAC-B-2' : n.label }));
  // 계통을 바꿔 끝까지 확정해 보는 시험용이라 보류 행 없이 모두 미확인으로 시작한다
  const items = p.items.map((it) => ({
    ...it, itemId: `B-${it.itemId}`, systemId: 'SYS-2', from: `b2-${it.from}`, to: `b2-${it.to}`,
    status: 'PENDING' as const, holdCode: null, holdReason: '', holdNote: '', adoptedLengthM: null,
  }));
  return { name: 'OAC-B-2', nodes, items };
}

const OTHER_BRAND: Record<string, [string, number]> = { OU: ['SAM-DVM-20HP', 56], IDU: ['AM072JNGDBH1', 7.2] };

/** 계통 하나의 값 항목(처음 상태). confirmed면 이미 확정된 작업(예시 "완료" 작업)으로 만든다 */
export function defaultValues(systemKey: string, nodes: PlanNode[], rows: ReviewItem[], confirmed = false): ValueItem[] {
  const status = confirmed ? 'CONFIRMED' as const : 'PENDING' as const;
  const base = { systemKey, holdCode: null, holdReason: '', status, adopted: null };
  const out: ValueItem[] = [];
  nodes.filter((n) => n.kind === 'OU' || n.kind === 'IDU').forEach((n) => {
    const [model, kw] = OTHER_BRAND[n.kind];
    const ou = n.kind === 'OU';
    const cand = MOCK_MODELS.filter((m) => m.kind === (ou ? 'OUTDOOR_UNIT' : 'INDOOR_UNIT') && m.coolingKw === kw)
      .map((m) => ({ model: m.model, name: m.name, coolingKw: m.coolingKw, reason: 'SAME_CAPACITY' }));
    const original = { valueType: 'EQUIPMENT' as const, elementKind: ou ? 'OUTDOOR_UNIT' as const : 'INDOOR_UNIT' as const, model, capacityKw: kw, tag: n.label };
    out.push({
      ...base, itemId: `EQ-${n.id}`, elementId: n.id, valueType: 'EQUIPMENT', original, shdRequired: true, modelCandidates: cand,
      ...(confirmed ? { adopted: { ...original, model: cand[0]?.model ?? model } } : {}),
    });
  });
  rows.filter((r) => nodes.find((n) => n.id === r.from)?.kind === 'OU').forEach((r) => {
    out.push({
      ...base, itemId: `H-${r.itemId}`, elementId: r.itemId, valueType: 'SEGMENT_HEIGHT', shdRequired: true, modelCandidates: [],
      original: { valueType: 'SEGMENT_HEIGHT', heightDiffM: null },
      ...(confirmed ? { adopted: { valueType: 'SEGMENT_HEIGHT', heightDiffM: 3.6 } } : { status: 'HELD', holdCode: 'NEEDS_FLOOR_HEIGHT', holdReason: '' }),
    });
  });
  const flat = rows.find((r) => nodes.find((n) => n.id === r.from)?.kind !== 'OU');
  if (flat) {
    out.push({
      ...base, itemId: `H-${flat.itemId}`, elementId: flat.itemId, valueType: 'SEGMENT_HEIGHT', shdRequired: true, modelCandidates: [],
      original: { valueType: 'SEGMENT_HEIGHT', heightDiffM: 0 },
      ...(confirmed ? { adopted: { valueType: 'SEGMENT_HEIGHT', heightDiffM: 0 } } : {}),
    });
  }
  rows.slice(0, 2).forEach((r) => {
    const [g, l] = r.diameterMm.split('/').map(Number);
    out.push({
      ...base, itemId: `D-${r.itemId}`, elementId: r.itemId, valueType: 'SEGMENT_DIAMETER', shdRequired: false, modelCandidates: [],
      original: { valueType: 'SEGMENT_DIAMETER', gasMm: g || null, liquidMm: l || null },
    });
  });
  return out;
}

/** 도면 단위(계통에 속하지 않음). 단위를 직접 넣었으면(A03 unit) 그 값을, 아니면 mm로 읽은 값 */
export function unitItem(unit: string | null | undefined, confirmed = false): ValueItem {
  return {
    itemId: 'UNIT-1', systemKey: null, elementId: null, valueType: 'DRAWING_UNIT', shdRequired: true, modelCandidates: [],
    original: { valueType: 'DRAWING_UNIT', unit: unit === 'M' ? 'M' : 'MM', scale: 100 },
    adopted: null, status: confirmed ? 'CONFIRMED' : unit ? 'PENDING' : 'HELD', holdCode: confirmed || unit ? null : 'NEEDS_UNIT', holdReason: '',
  };
}

/**
 * 문서 대조 Mock(계통에 속하지 않음, 실제 서버처럼 판정 · 원본 위치가 있다).
 * - 모델로 센 줄(일치), 내역서에 모델 없이 "냉방기준: 6.0kw"처럼 용량만 적혀 (종류, 냉방 kW)별 대수로 센 줄 둘(#66)
 * - 시방서의 용량 조건을 어긴 장비(조건 미충족 후보), 내역서에서 장비 행을 찾지 못한 경우(비교 보류)
 */
export function comparisonItems(): ValueItem[] {
  const base = { systemKey: null, elementId: null, valueType: 'COMPARISON' as const, adopted: null, holdReason: '', shdRequired: false, modelCandidates: [] };
  const xlsx = (cell: string) => ({ kind: 'XLSX' as const, documentId: 'mock-boq', sourceRefId: `ref-${cell}`, sheet: '공내역서', cell });
  const row = (id: string, verdict: ValueItem['verdict'], v: { kind: string | null; model?: string | null; capacityKw?: number | null; drawingValue?: string | null; documentValue?: string | null; difference?: string | null; unit?: string | null; reason?: string | null },
    refs: ValueItem['sourceRefs'], held = false) => ({
    ...base, itemId: `CMP-${id}`, verdict, sourceRefs: refs,
    status: held ? 'HELD' as const : 'PENDING' as const, holdCode: null,
    original: { valueType: 'COMPARISON' as const, model: null, capacityKw: null, drawingValue: null, documentValue: null, difference: null, unit: '대', reason: null, ...v } as ValueItem['original'],
  });
  return [
    row('IDU-6', 'DIFFERENT', { kind: 'INDOOR_UNIT', capacityKw: 6, drawingValue: '4', documentValue: '5', difference: '1' }, [xlsx('F27')]),
    row('RULE-OU', 'CONDITION_UNMET', { kind: 'OUTDOOR_UNIT', model: 'SAM-DVM-20HP', drawingValue: '56 kW', documentValue: '≥ 61.6 kW', unit: null, reason: '시방서의 실외기 냉방 용량 조건보다 작습니다' },
      [{ kind: 'PDF', documentId: 'mock-spec', sourceRefId: 'ref-spec', page: 12, clauseNo: '3.2.1', area: null }]),
    row('DUCT', 'NOT_COMPARABLE', { kind: 'INDOOR_UNIT', documentValue: '3', reason: '내역서의 장비 모델을 확인할 수 없음' }, [xlsx('F31')], true),
    row('OU', 'MATCH', { kind: 'OUTDOOR_UNIT', model: 'SAM-DVM-20HP', capacityKw: 56, drawingValue: '1', documentValue: '1', difference: '0' }, [xlsx('F12')]),
    row('IDU-7.2', 'MATCH', { kind: 'INDOOR_UNIT', capacityKw: 7.2, drawingValue: '2', documentValue: '2', difference: '0' }, [xlsx('F28')]),
  ];
}
