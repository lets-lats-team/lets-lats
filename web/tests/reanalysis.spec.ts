import { expect, test } from '@playwright/test';
import type { Analysis, Project } from '../src/api/contracts';
import { initialPipingMode, reanalysisBody } from '../src/lib/reanalysis';

const sug = (value: string) => ({ pipingMode: { value, evidenceText: '기존 배관을 재사용한다', sourceRefId: null } });
/** 입력과 제안만 채운 분석. layerRoles가 없으면 첫 분석 */
const make = (input: Record<string, unknown>, suggested?: Record<string, unknown> | null) =>
  ({ analysisId: 'an_1', layers: [], input, suggestedInputs: suggested ?? null }) as unknown as Analysis;

test('공사 방식 처음 값: 첫 분석이면 제안이 NEW_ROUTE 입력보다 먼저다', () => {
  expect(initialPipingMode(make({ pipingMode: 'NEW_ROUTE' }, sug('REUSE_PIPE')))).toBe('REUSE_PIPE');
  expect(initialPipingMode(make({}, sug('REUSE_ROUTE')))).toBe('REUSE_ROUTE');
  // 빈 layerRoles도 첫 분석이다
  expect(initialPipingMode(make({ pipingMode: 'NEW_ROUTE', layerRoles: {} }, sug('REPLACE_AFTER_DEMO')))).toBe('REPLACE_AFTER_DEMO');
});

test('공사 방식 처음 값: 첫 분석에 담당자가 NEW_ROUTE 아닌 값을 보냈으면 덮어쓰지 않는다', () => {
  expect(initialPipingMode(make({ pipingMode: 'REUSE_ROUTE' }, sug('REUSE_PIPE')))).toBe('REUSE_ROUTE');
});

test('공사 방식 처음 값: 역할을 확정한 뒤에는 입력이 먼저다', () => {
  const roles = { P: 'REFRIGERANT_PIPE' };
  expect(initialPipingMode(make({ pipingMode: 'NEW_ROUTE', layerRoles: roles }, sug('REUSE_PIPE')))).toBe('NEW_ROUTE');
  expect(initialPipingMode(make({ pipingMode: 'REPLACE_AFTER_DEMO', layerRoles: roles }, sug('REUSE_PIPE')))).toBe('REPLACE_AFTER_DEMO');
});

test('공사 방식 처음 값: 제안도 입력도 없거나 모르는 값이면 NEW_ROUTE', () => {
  expect(initialPipingMode(make({}))).toBe('NEW_ROUTE');
  expect(initialPipingMode(make({ pipingMode: null }, {}))).toBe('NEW_ROUTE');
  expect(initialPipingMode(make({ pipingMode: 'SOMETHING', layerRoles: { P: 'UNKNOWN' } }))).toBe('NEW_ROUTE');
  expect(initialPipingMode(make({ pipingMode: 'toString' }, sug('hasOwnProperty')))).toBe('NEW_ROUTE');
  // 모르는 제안은 없는 것으로 보고 유효한 입력을 쓴다
  expect(initialPipingMode(make({ pipingMode: 'REUSE_ROUTE' }, sug('SOMETHING')))).toBe('REUSE_ROUTE');
});

test('다시 분석 본문: change.pipingMode를 싣고, 없으면 이전 값을 싣는다', () => {
  const a = make({ pipingMode: 'REUSE_ROUTE', drawingId: 'd1', documentIds: ['doc1'], layerRoles: { P: 'REFRIGERANT_PIPE' } });
  const p = { drawing: { documentId: 'd1' }, documents: [] } as unknown as Project;
  expect(reanalysisBody(a, p, { pipingMode: 'REUSE_PIPE' }).pipingMode).toBe('REUSE_PIPE');
  expect(reanalysisBody(a, p, {}).pipingMode).toBe('REUSE_ROUTE');
});
