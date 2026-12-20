import { expect, test } from '@playwright/test';
import type { components } from '../src/api/generated/openapi';
import { fromAnalysisView } from '../src/api/real/analysisMapping';
import { installationHeightNote, installationHeightWarnings, originalLengthLabel } from '../src/lib/triage';

type View = components['schemas']['AnalysisView'];


const base: View = {
  analysisId: 'a1', projectId: 'p1', attemptNo: 1, maxAttempts: 3, state: 'REVIEW', stage: 'LAYER_ROLES',
  compareVersion: 0, reviewVersion: 0, reviewItems: [], systems: [],
  input: { documentIds: [], drawingId: 'd1', pipingMode: 'NEW_ROUTE', scope: {} } as unknown as View['input'],
  layers: [
    { name: 'DVM_PIPE', entityCounts: { LINE: 1200, LWPOLYLINE: 125 }, textSamples: ['ø9.52', 'ø15.88'], role: 'REFRIGERANT_PIPE' },
    { name: '0', entityCounts: {}, textSamples: [], role: null },
    { name: 'DRAIN', entityCounts: { LINE: 3 }, textSamples: ['D'], role: 'DRAIN_PIPE' },
  ],
};

test('A04 레이어: 개체 종류별 수와 글자 예시를 합계 및 첫 값과 함께 유지한다', () => {
  const a = fromAnalysisView(base);
  expect(a.stage).toBe('LAYER_ROLES');
  expect(a.layerRolesApplied).toBe(false);
  expect(a.layers).toEqual([
    { name: 'DVM_PIPE', entityCount: 1325, entityCounts: { LINE: 1200, LWPOLYLINE: 125 }, textSample: 'ø9.52', textSamples: ['ø9.52', 'ø15.88'], role: 'REFRIGERANT_PIPE', previewColor: '#0E7490', aiCandidate: null },
    // 서버 role이 null이면 null 그대로 둔다("아직 정하지 않음"과 "미지정으로 확정"을 구분)
    { name: '0', entityCount: 0, entityCounts: {}, textSample: '', textSamples: [], role: null, previewColor: '#a8a29e', aiCandidate: null },
    { name: 'DRAIN', entityCount: 3, entityCounts: { LINE: 3 }, textSample: 'D', textSamples: ['D'], role: 'DRAIN_PIPE', previewColor: '#0891B2', aiCandidate: null },
  ]);
  // 화면이 멈췄던 자리: 숫자여야 toLocaleString이 된다
  expect(a.layers.map((l) => l.entityCount.toLocaleString())).toEqual(['1,325', '0', '3']);
});

test('A04 검토 단계: 계통 · 노드 · 구간 길이 행으로 바꾼다', () => {
  const cad = { kind: 'CAD', sourceRefId: 's1', documentId: 'd1', handle: '2F3A', layer: 'DVM_PIPE', unit: 'mm', x: 10, y: 20 } as const;
  const a = fromAnalysisView({
    ...base,
    stage: null,
    reviewVersion: 3,
    systems: [{ systemKey: 'OAC-5-1', outdoorUnitTag: 'OAC-5-1', segmentCount: 1, indoorUnitCount: 2, heldCount: 0, pendingCount: 1, shdRequiredUnconfirmedCount: 1, lengthSummaries: [] }],
    preview: {
      systemKey: 'OAC-5-1', hasBackground: false, bounds: { minX: 0, minY: 0, maxX: 100, maxY: 100 } as never,
      elements: [
        { elementId: 'ou-1', elementKind: 'OUTDOOR_UNIT', points: [[0, 0]], tag: 'OAC-5-1' },
        { elementId: 'br-1', elementKind: 'BRANCH_FITTING', points: [[50, 0]], tag: 'BR-1' },
        { elementId: 'seg-1', elementKind: 'PIPE_SEGMENT', points: [[0, 0], [50, 0]], fromNodeId: 'ou-1', toNodeId: 'br-1', riserElbowsEstimated: true },
      ],
    },
    reviewItems: [
      { itemId: 'i-len', kind: 'CAD_VALUE', targetKey: 'OAC-5-1:seg-1:length', systemKey: 'OAC-5-1', elementId: 'seg-1', status: 'PENDING', shdRequired: true,
        original: { valueType: 'SEGMENT_LENGTH', lengthKind: 'PLANAR', lengthM: 4.75 }, sourceRefs: [cad] },
      { itemId: 'i-dia', kind: 'CAD_VALUE', targetKey: 'OAC-5-1:seg-1:diameter', systemKey: 'OAC-5-1', elementId: 'seg-1', status: 'PENDING', shdRequired: true,
        original: { valueType: 'SEGMENT_DIAMETER', gasMm: 15.88, liquidMm: 9.52 }, sourceRefs: [cad] },
      { itemId: 'i-height', kind: 'CAD_VALUE', targetKey: 'OAC-5-1:seg-1:height', systemKey: 'OAC-5-1', elementId: 'seg-1', status: 'PENDING', shdRequired: true,
        original: { valueType: 'SEGMENT_HEIGHT', heightDiffM: -3.5 }, adopted: { valueType: 'SEGMENT_HEIGHT', heightDiffM: 0 }, sourceRefs: [cad] },
    ],
  });
  expect(a.stage).toBe('SYSTEM_REVIEW');
  expect(a.layerRolesApplied).toBe(true);
  expect(a.systems).toEqual([{ systemId: 'OAC-5-1', name: 'OAC-5-1', segmentCount: 1, indoorCount: 2, shdRequiredUnconfirmedCount: expect.any(Number) }]);
  expect(a.nodes.map((n) => [n.id, n.kind])).toEqual([['ou-1', 'OU'], ['br-1', 'BRANCH']]);
  expect(a.reviewItems).toHaveLength(1);
  expect(a.reviewItems[0]).toMatchObject({
    itemId: 'i-len', systemId: 'OAC-5-1', from: 'ou-1', to: 'br-1', diameterMm: '15.88/9.52', planLengthM: 4.75,
    adoptedLengthM: null, verticalLengthM: 0, lengthType: '평면 계산값', riserElbowsEstimated: true,
    sourceRef: { handle: '2F3A', layer: 'DVM_PIPE', x: 10, y: 20 }, source: 'CAD',
  });
});

test('설치 높이 적용 구간에서 기록 길이, 보류 길이 및 좌표 없는 이전 구간을 구분한다', () => {
  const original = (id: string, lengthM: number | null): View['reviewItems'][number] => ({
    itemId: id, kind: 'CAD_VALUE', targetKey: `S:${id}:length`, systemKey: 'S', elementId: id,
    status: lengthM == null ? 'HELD' : 'PENDING', shdRequired: true, sourceRefs: [],
    original: { valueType: 'SEGMENT_LENGTH', lengthKind: 'DWG_RECORDED', lengthM },
  });
  const a = fromAnalysisView({
    ...base, reviewItems: [original('recorded', 5), original('held', null), original('legacy', 4)],
    preview: { systemKey: 'S', hasBackground: false, bounds: { minX: 0, minY: 0, maxX: 5, maxY: 1 },
      elements: [
        { elementId: 'recorded', elementKind: 'PIPE_SEGMENT', points: [[0, 0], [5, 0]], estimated: ['installationHeightInput', 'recordedLengthUnchanged'] },
        { elementId: 'held', elementKind: 'PIPE_SEGMENT', points: [[0, 1], [5, 1]], estimated: ['installationHeightInput', 'installationLengthHeld'] },
      ],
    },
  });
  const [recorded, held, legacy] = a.reviewItems;
  expect(recorded.lengthType).toBe('도면 기록값');
  expect(originalLengthLabel(recorded)).toBe('도면 기록값');
  expect(held.originalLengthMissing).toBe(true);
  expect(installationHeightNote(held)).toContain('길이 보류');
  expect(installationHeightNote(legacy)).toContain('출처 확인 필요');
  expect(installationHeightWarnings([legacy])[0]).toContain('높이 출처를 확인할 수 없는 구간 1개');
  expect(originalLengthLabel({ ...legacy, estimated: ['floorHeightProfile', 'installationHeightMissing'] })).toBe('층고 반영 길이');
});

test('A04 레이어: aiCandidate(L1 후보)와 시도 번호를 넘긴다', () => {
  const a = fromAnalysisView({
    ...base,
    attemptNo: 2,
    layers: [
      { name: 'DVM_PIPE', entityCounts: { LWPOLYLINE: 125 }, textSamples: ['ø9.52'], role: null,
        aiCandidate: { role: 'REFRIGERANT_PIPE', evidenceSamples: ['ø9.52'] } },
      { name: 'EMPTY', entityCounts: {}, textSamples: [], role: null, aiCandidate: null },
      { name: '12', entityCounts: { LINE: 4 }, textSamples: [], role: null,
        aiCandidate: { role: 'UNKNOWN', evidenceSamples: [], status: 'UNSURE', reason: ' 이름이 숫자이고 글자가 없음 ', holdCode: null } },
      { name: 'P-TXT', entityCounts: { TEXT: 9 }, textSamples: ['L=4.2'], role: null,
        aiCandidate: { role: 'UNKNOWN', evidenceSamples: ['L=4.2m'], status: 'HELD', reason: '', holdCode: 'AI_NO_EVIDENCE' } },
      { name: 'PIPE', entityCounts: { LINE: 2 }, textSamples: [], role: null,
        aiCandidate: { role: 'REFRIGERANT_PIPE', evidenceSamples: [], status: 'SURE' } },
    ],
  });
  expect(a.attemptNo).toBe(2);
  expect(a.maxAttempts).toBe(3);
  expect(a.layers[0].role).toBeNull();
  // 과거 응답에서 보충한 SURE는 역할 변경 경고의 기준으로 쓰지 않는다.
  expect(a.layers[0].aiCandidate).toEqual({ role: 'REFRIGERANT_PIPE', evidenceSamples: ['ø9.52'], status: 'SURE', statusInferred: true, reason: null, holdCode: null, disagreedRoles: null });
  expect(a.layers[1].aiCandidate).toBeNull();
  expect(a.layers[2].aiCandidate).toEqual({ role: 'UNKNOWN', evidenceSamples: [], status: 'UNSURE', reason: '이름이 숫자이고 글자가 없음', holdCode: null, disagreedRoles: null });
  expect(a.layers[3].aiCandidate).toMatchObject({ role: 'UNKNOWN', status: 'HELD', reason: null, holdCode: 'AI_NO_EVIDENCE' });
  expect(a.layers[4].aiCandidate).toEqual({ role: 'REFRIGERANT_PIPE', evidenceSamples: [], status: 'SURE', reason: null, holdCode: null, disagreedRoles: null });
});

test('A04 입력과 제안: input 전부(다시 분석할 때 그대로 보낸다)와 suggestedInputs를 넘긴다', () => {
  const empty = fromAnalysisView(base);
  expect(empty.input).toMatchObject({ floorCount: null, floorHeightM: null, drawingId: 'd1', documentIds: [], pipingMode: 'NEW_ROUTE', scope: {}, topologyHints: null });
  expect(empty.suggestedInputs).toBeNull();
  const a = fromAnalysisView({
    ...base,
    input: { ...base.input, floorCount: 3, floorHeightM: 3.6 },
    suggestedInputs: { floorCount: { value: 3, evidenceText: '1층, 2층, 3층, 지붕층', sourceRefId: null } },
  });
  expect(a.input).toMatchObject({ floorCount: 3, floorHeightM: 3.6 });
  const full = fromAnalysisView({
    ...base,
    input: { ...base.input, unit: 'MM', scale: 100, layerRoles: { P: 'REFRIGERANT_PIPE' }, topologyHints: { links: [{ from: [1, 2], to: [3, 4], floors: 3 }], units: [] } } as unknown as View['input'],
  });
  expect(full.input).toMatchObject({ unit: 'MM', scale: 100, layerRoles: { P: 'REFRIGERANT_PIPE' }, topologyHints: { links: [{ from: [1, 2], to: [3, 4], floors: 3 }], units: [] } });
  expect(a.suggestedInputs?.floorCount?.value).toBe(3);
});

test('A04 레이어: 두 AI의 답(disagreedRoles)을 넘기고, 둘 · 하나 · 없음 · 모르는 값에도 깨지지 않는다', async () => {
  const { disagreedOf, holdText } = await import('../src/lib/layerRoles');
  const held = (disagreedRoles: unknown, holdCode = 'AI_DISAGREE') => ({
    name: 'L', entityCounts: { TEXT: 2 }, textSamples: ['2'], role: null,
    aiCandidate: { role: 'UNKNOWN', evidenceSamples: ['2'], status: 'HELD', reason: '관경을 가리키는 번호로 봄', holdCode, disagreedRoles },
  });
  const a = fromAnalysisView({
    ...base,
    layers: [held(['PIPE_TAG', 'ANNOTATION']), held(['UNIT_LABEL']), held(null, 'AI_NO_RESPONSE'), held(['PIPE_TAG', 'NEW_ROLE']), held(undefined, 'AI_WHATEVER')] as never,
  });
  expect(a.layers.map((l) => l.aiCandidate?.disagreedRoles)).toEqual([['PIPE_TAG', 'ANNOTATION'], ['UNIT_LABEL'], null, ['PIPE_TAG', 'NEW_ROLE'], null]);
  expect(a.layers.map(disagreedOf)).toEqual([['PIPE_TAG', 'ANNOTATION'], ['UNIT_LABEL'], [], ['PIPE_TAG'], []]);
  expect(a.layers.every((l) => l.aiCandidate?.role === 'UNKNOWN')).toBe(true);
  expect([holdText('AI_DISAGREE'), holdText('AI_NO_RESPONSE'), holdText('AI_WHATEVER'), holdText(null)]).toEqual(['두 AI의 답이 다름', 'AI 하나가 답하지 못함', '확인 필요', '확인 필요']);
});
