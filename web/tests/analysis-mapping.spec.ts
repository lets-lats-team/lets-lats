import { expect, test } from '@playwright/test';
import type { components } from '../src/api/generated/openapi';
import { fromAnalysisView } from '../src/api/real/analysisMapping';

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

test('A04 레이어: entityCounts 합과 textSamples 첫 값으로 바꾼다', () => {
  const a = fromAnalysisView(base);
  expect(a.stage).toBe('LAYER_ROLES');
  expect(a.layerRolesApplied).toBe(false);
  expect(a.layers).toEqual([
    { name: 'DVM_PIPE', entityCount: 1325, textSample: 'ø9.52', role: 'REFRIGERANT_PIPE', previewColor: '#0E7490' },
    { name: '0', entityCount: 0, textSample: '', role: 'UNKNOWN', previewColor: '#d4a017' },
    { name: 'DRAIN', entityCount: 3, textSample: 'D', role: 'DRAIN_PIPE', previewColor: '#0891B2' },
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
        { elementId: 'seg-1', elementKind: 'PIPE_SEGMENT', points: [[0, 0], [50, 0]], fromNodeId: 'ou-1', toNodeId: 'br-1' },
      ],
    },
    reviewItems: [
      { itemId: 'i-len', kind: 'CAD_VALUE', targetKey: 'OAC-5-1:seg-1:length', systemKey: 'OAC-5-1', elementId: 'seg-1', status: 'PENDING', shdRequired: true,
        original: { valueType: 'SEGMENT_LENGTH', lengthKind: 'PLANAR', lengthM: 4.75 }, sourceRefs: [cad] },
      { itemId: 'i-dia', kind: 'CAD_VALUE', targetKey: 'OAC-5-1:seg-1:diameter', systemKey: 'OAC-5-1', elementId: 'seg-1', status: 'PENDING', shdRequired: true,
        original: { valueType: 'SEGMENT_DIAMETER', gasMm: 15.88, liquidMm: 9.52 }, sourceRefs: [cad] },
    ],
  });
  expect(a.stage).toBe('SYSTEM_REVIEW');
  expect(a.layerRolesApplied).toBe(true);
  expect(a.systems).toEqual([{ systemId: 'OAC-5-1', name: 'OAC-5-1', segmentCount: 1, indoorCount: 2 }]);
  expect(a.nodes.map((n) => [n.id, n.kind])).toEqual([['ou-1', 'OU'], ['br-1', 'BRANCH']]);
  expect(a.reviewItems).toHaveLength(1);
  expect(a.reviewItems[0]).toMatchObject({
    itemId: 'i-len', systemId: 'OAC-5-1', from: 'ou-1', to: 'br-1', diameterMm: '15.88/9.52', planLengthM: 4.75,
    adoptedLengthM: null, lengthType: '평면 계산값', sourceRef: { handle: '2F3A', layer: 'DVM_PIPE', x: 10, y: 20 }, source: 'CAD',
  });
});
