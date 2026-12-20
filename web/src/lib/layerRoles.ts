import { LAYER_ROLE_LABEL, SYSTEM_ROLES, type Layer, type LayerAiCandidate, type LayerRole } from '../api/contracts';

/**
 * 레이어 역할 화면이 쓰는 규칙. 레이어 이름으로 나누지 않고 서버가 준 role과 aiCandidate만 본다
 * (도면마다 레이어 이름 · 개수 · 표기 방식이 다르다).
 */

/** 보일 AI 후보. 서버 role이 아직 null인 레이어만(역할을 정한 새 분석에 다시 온 후보는 보이지 않는다). UNKNOWN 후보도 후보다 */
export const candidateOf = (l: Layer): LayerAiCandidate | null => (l.role === null ? l.aiCandidate : null);

/** 화면을 열 때 선택 칸에 채우는 값: 서버 역할 → AI 후보 → 해당 없음 */
export const initialRoleOf = (l: Layer): LayerRole => l.role ?? candidateOf(l)?.role ?? 'UNKNOWN';

export const HOLD_LABEL: Record<string, string> = {
  AI_NO_EVIDENCE: '근거 글자가 글자 예시에 없음',
  AI_OUT_OF_DOMAIN: '역할에 맞는 개체가 없음',
  AI_DISAGREE: '두 AI의 답이 다름',
  AI_NO_RESPONSE: 'AI 하나가 답하지 못함',
  CAD_NO_INDOOR_LINK: '실내기와 이어진 선이 없음',
  CAD_NO_OUTDOOR_LINK: '실외기 연결 없음 · 옛 도면이거나 다른 시트일 수 있음',
  CAD_MIXED_LAYER: '표와 도면 본문이 섞인 레이어. 기호표로 두면 본문의 관경, 모델명 표기를, 해당 없음으로 두면 기호표의 관경 기호 풀이를 계통에 쓰지 않음',
};
/** 보류 코드 글자. 모르는 코드(새로 생긴 값)나 없음은 "확인 필요" */
export const holdText = (code: string | null | undefined) => (code && HOLD_LABEL[code]) || '확인 필요';

/** 보류 후보와 계통에 쓸 역할을 추천했지만 확신이 낮은 후보 */
export const needsCheck = (l: Layer) => {
  const c = candidateOf(l);
  return c?.status === 'HELD' || (c?.status === 'UNSURE' && SYSTEM_ROLES.includes(c.role));
};

/** 두 AI가 낸 역할 가운데 화면이 아는 것만(모르는 값이 와도 깨지지 않게) */
export const disagreedOf = (l: Layer): LayerRole[] =>
  (candidateOf(l)?.disagreedRoles ?? []).filter((r): r is LayerRole => r in LAYER_ROLE_LABEL);

/** 레이어를 어느 묶음에 보일지. check: 위(계통에 쓰는 역할과 확인 필요), unsure: AI 판단 재료 없음, rest: 접어 두는 나머지 */
export type LayerGroup = 'check' | 'unsure' | 'rest';

/**
 * 묶음은 화면을 열 때 값으로 정한다(담당자가 바꿔도 줄이 다른 묶음으로 옮겨 가지 않게).
 * aiOn: AI를 켠 작업의 첫 분석. 이때 개체가 있는데 후보가 없으면 담당자가 직접 봐야 한다
 */
export function groupOf(l: Layer, aiOn: boolean): LayerGroup {
  const c = candidateOf(l);
  if (SYSTEM_ROLES.includes(initialRoleOf(l))) return 'check';
  if (c?.status === 'HELD') return 'check';
  if (!c && aiOn && l.role === null && l.entityCount > 0) return 'check';
  if (c?.status === 'UNSURE') return 'unsure';
  return 'rest';
}

/** 후보 표시 글자. 해당 없음은 "해당 없음 · AI 후보", 그 밖은 "AI 후보: 냉매 배관" */
export function candidateLabel(c: Pick<LayerAiCandidate, 'role'>): string {
  return c.role === 'UNKNOWN' ? `${LAYER_ROLE_LABEL.UNKNOWN} · AI 후보` : `AI 후보: ${LAYER_ROLE_LABEL[c.role] ?? c.role}`;
}

const ENTITY_LABEL: Record<string, string> = {
  LINE: '선', LWPOLYLINE: '폴리선', POLYLINE: '폴리선', TEXT: '글자', MTEXT: '글자',
  INSERT: '블록 삽입', ATTRIB: '속성 글자', ATTDEF: '속성 정의', CIRCLE: '원', ARC: '호',
  DIMENSION: '치수', LEADER: '지시선', MLEADER: '지시선', HATCH: '해치', POINT: '점',
  ELLIPSE: '타원', SPLINE: '곡선', SOLID: '채움', ACAD_TABLE: '표',
};

/** 이름의 뜻을 추정하지 않고 개체의 수와 실제 글자 예시를 설명한다. */
export function describeLayerContent(layer: Layer): string {
  const grouped = new Map<string, number>();
  for (const [kind, count] of Object.entries(layer.entityCounts ?? {})) {
    if (!Number.isFinite(count) || count <= 0) continue;
    const label = Object.prototype.hasOwnProperty.call(ENTITY_LABEL, kind) ? ENTITY_LABEL[kind] : kind;
    grouped.set(label, (grouped.get(label) ?? 0) + count);
  }
  const sorted = [...grouped].sort((a, b) => b[1] - a[1]);
  const shown = sorted.filter(([label], index) => index < 3 || label === '블록 삽입');
  const other = sorted.filter(([label]) => !shown.some(([selected]) => selected === label));
  const parts = shown.map(([label, count]) => `${label} ${count.toLocaleString('ko-KR')}개`);
  if (other.length) parts.push(`그 외 ${other.length}종 ${other.reduce((sum, [, count]) => sum + count, 0).toLocaleString('ko-KR')}개`);
  const counts = parts.length ? parts.join(', ') : `개체 ${layer.entityCount.toLocaleString('ko-KR')}개`;
  const samples = (layer.textSamples ?? [layer.textSample]).map(s => s.replace(/\s+/g, ' ').trim()).filter(s => s && s !== '—');
  if (!samples.length) return counts;
  const examples = samples.slice(0, 2).map(sample => {
    const chars = Array.from(sample);
    return chars.length > 48
      ? `“${chars.slice(0, 48).join('')}…” (${(chars.length - 48).toLocaleString('ko-KR')}자 생략)`
      : `“${sample}”`;
  });
  return `${counts} / 글자 예시 ${examples.join(', ')}${samples.length > 2 ? ` 외 ${samples.length - 2}개` : ''}`;
}
