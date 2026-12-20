import { expect, test } from '@playwright/test';
import type { Layer, LayerAiCandidate } from '../src/api/contracts';
import { groupOf, holdText, initialRoleOf, needsCheck } from '../src/lib/layerRoles';

// API는 HELD 후보의 역할을 UNKNOWN으로 낸다(D-072)
const candidate = (over: Partial<LayerAiCandidate>): LayerAiCandidate => ({
  role: 'UNKNOWN', evidenceSamples: [], status: 'HELD', reason: '시험', holdCode: 'CAD_MIXED_LAYER', ...over,
});
const layer = (over: Partial<Layer>): Layer => ({
  name: 'L', entityCount: 1200, textSample: '', role: null, previewColor: '#000', aiCandidate: candidate({}), ...over,
});

test('섞인 레이어 후보는 확인 필요 묶음에 두고 선택 칸을 해당 없음으로 시작하며 보류 글자를 보인다', () => {
  const l = layer({});
  expect(groupOf(l, true)).toBe('check');
  expect(initialRoleOf(l)).toBe('UNKNOWN');
  expect(holdText('CAD_MIXED_LAYER')).toBe('표와 도면 본문이 섞인 레이어. 기호표로 두면 본문의 관경, 모델명 표기를, 해당 없음으로 두면 기호표의 관경 기호 풀이를 계통에 쓰지 않음');
});

test('실외기에 닿지 않는 냉매 배관 후보도 확인 필요 묶음에 두고 보류 글자를 보인다', () => {
  const l = layer({ aiCandidate: candidate({ holdCode: 'CAD_NO_OUTDOOR_LINK' }) });
  expect(groupOf(l, true)).toBe('check');
  expect(initialRoleOf(l)).toBe('UNKNOWN');
  expect(holdText('CAD_NO_OUTDOOR_LINK')).toBe('실외기 연결 없음 · 옛 도면이거나 다른 시트일 수 있음');
});

test('보류가 아닌 후보는 후보 역할을 미리 채운다', () => {
  expect(initialRoleOf(layer({ aiCandidate: candidate({ role: 'LEGEND_TABLE', status: 'SURE', holdCode: null }) }))).toBe('LEGEND_TABLE');
  expect(initialRoleOf(layer({ aiCandidate: candidate({ role: 'REFRIGERANT_PIPE', status: 'SURE', holdCode: null }) }))).toBe('REFRIGERANT_PIPE');
  expect(initialRoleOf(layer({ aiCandidate: null }))).toBe('UNKNOWN');
});

test('확신이 낮은 계통 역할도 선택하되 확인 대상으로 표시한다', () => {
  const pipe = layer({ aiCandidate: candidate({ role: 'REFRIGERANT_PIPE', status: 'UNSURE', holdCode: null }) });
  const other = layer({ aiCandidate: candidate({ role: 'UNKNOWN', status: 'UNSURE', holdCode: null }) });
  expect(initialRoleOf(pipe)).toBe('REFRIGERANT_PIPE');
  expect(groupOf(pipe, true)).toBe('check');
  expect(needsCheck(pipe)).toBe(true);
  expect(needsCheck(other)).toBe(false);
});

test('담당자가 기호표로 확정해 저장된 역할이 있으면 화면을 다시 열어도 그 역할이 먼저다', () => {
  const l = layer({ role: 'LEGEND_TABLE' });
  expect(initialRoleOf(l)).toBe('LEGEND_TABLE');
  expect(initialRoleOf(layer({ role: 'UNKNOWN' }))).toBe('UNKNOWN');
});
