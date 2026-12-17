import type { components } from '../api/generated/openapi';
import { systemChecks, type Section } from './shdxChecks';
import { diameter } from './shdxValues';

export type Comparison = components['schemas']['ExportComparison'];
type Obj = Record<string, unknown>;
type Value = number | string | null;
export interface ComparisonRow {
  segment: string;
  label: string;
  drawing: Value;
  source?: string | null;
  confirmed: Value;
  checked: Value;
}

const mismatch = '출력 당시 계통과 장비 또는 배관 경로가 다릅니다. 같은 SHD에서 검사한 파일을 선택하세요.';
const invalid = 'SHDX의 내용이나 구조를 읽을 수 없습니다. 한 계통만 다시 내보내세요.';
const tooMany = '계통의 장비와 분지관 및 방은 합계 2048개까지 대조할 수 있습니다.';

function requireMatch(condition: unknown, message = mismatch): asserts condition {
  if (!condition) throw new Error(message);
}

function obj(value: unknown): Obj {
  requireMatch(value !== null && typeof value === 'object' && !Array.isArray(value), invalid);
  return value as Obj;
}

// JSON.parse는 같은 이름의 앞 항목을 덮는다. 원문에서 객체별로 키를 대조한다.
function read(text: string): Obj {
  let data: unknown;
  try { data = JSON.parse(text); } catch { throw new Error(invalid); }
  const stack: Set<string>[] = [];
  let nodes = 0;
  const integer = /\s*(?:0|[1-9]\d*)(?:\.0+)?\s*[,}]/y;
  for (const match of text.matchAll(/"(?:[^"\\]|\\.)*"\s*:?|[{}\[\]]/g)) {
    const token = match[0];
    if (token === '{' || token === '[') {
      requireMatch(stack.length < 256, 'SHDX의 중첩 깊이가 허용 범위인 256단계를 넘었습니다.');
      stack.push(new Set());
    } else if (token === '}' || token === ']') stack.pop();
    else if (token.endsWith(':')) {
      const keys = stack[stack.length - 1];
      const key = JSON.parse(token.slice(0, -1));
      requireMatch(!keys.has(key), 'SHDX에 같은 항목이 중복되어 대조할 수 없습니다.');
      keys.add(key);
      if (key === 'm_dUnitType') requireMatch(++nodes <= 2048, tooMany);
      // 소수가 정수로 반올림돼 검사 완료나 엘보 수가 일치하는 일을 막는다.
      if (['m_bSystemcheck', 'm_dElbowCount', 'm_dUnitType', 'm_dChildCount'].includes(key)) {
        integer.lastIndex = match.index! + token.length;
        requireMatch(integer.test(text), key === 'm_bSystemcheck' ? '시스템체크 완료 여부를 확인할 수 없습니다.' : invalid);
      }
    }
  }
  return obj(data);
}

function children(unit: Obj, count: number): Obj[] {
  const outdoor = unit.m_dUnitType === 0;
  // LATS는 실외기의 자식 한 개를 1번에 두고 개수를 2로 기록하기도 한다.
  requireMatch(unit.m_dChildCount === count || (outdoor && unit.m_dChildCount === 2));
  const entries = Object.entries(obj(unit.Child === undefined && !count ? {} : unit.Child))
    .sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0);
  requireMatch(entries.length === count);
  return entries.map(([key, raw], index) => {
    const node = obj(raw);
    requireMatch(typeof node.m_strUnitID === 'string' && (node.m_strUnitID || node.m_dUnitType === 4));
    requireMatch(key === index + '_' + node.m_strUnitID || (outdoor && key === '1_' + node.m_strUnitID));
    return node;
  });
}

export function compareShdx(text: string, ref: Comparison) {
  const data = read(text);
  requireMatch(ref.targetVersion === '1.9.14.0' && obj(data.ProjectInfo).sVer === ref.targetVersion,
    '출력 대상과 같은 LATS-HVAC 1.9.14.0에서 내보낸 파일을 선택하세요.');
  requireMatch(Object.keys(data).length === 2, invalid);
  const system = obj(data['000_' + ref.systemName]);
  requireMatch(system.m_sSystemName === ref.systemName);
  requireMatch(system.m_bSystemcheck === 1, system.m_bSystemcheck === 0
    ? 'LATS에서 시스템체크를 먼저 실행하고 SHDX를 다시 내보내세요.'
    : '시스템체크 완료 여부를 확인할 수 없습니다.');
  const outdoor = obj(system.UnitObject);
  requireMatch(outdoor.m_dUnitType === 0 && outdoor.m_strUnitModelName === ref.outdoorModel);
  const rows: ComparisonRow[] = [];
  const sections = new Map<string, Section>();
  const warnings: string[] = [];
  requireMatch(ref.segments.length <= 2048, tooMany);
  const segments = new Map(ref.segments.map(s => [s.path, s]));
  requireMatch(segments.size === ref.segments.length);
  function visit(unit: Obj, path: string) {
    const s = segments.get(path);
    requireMatch(s && s.segmentKey);
    segments.delete(path);
    const indoor = s.tag != null;
    requireMatch(unit.m_dUnitType === (indoor ? 3 : 2));
    const pipe = obj(unit.Pipe);
    const length = pipe.m_fRealPipeLength;
    requireMatch(typeof length === 'number' && length >= 0 && Math.abs(length - s.lengthM) <= 0.01 + 1e-9);
    requireMatch(pipe.m_dElbowCount === s.elbows && Number.isInteger(s.elbows) && s.elbows >= 0);
    const segment = indoor ? s.segmentKey + ' / ' + s.tag + '번 ' + s.indoorModel : s.segmentKey;
    if (indoor) {
      requireMatch(s.indoorModel && unit.m_strUnitModelName === s.indoorModel && unit.m_sUserTag === s.tag);
      const [room] = children(unit, 1);
      requireMatch(room.m_dUnitType === 4 && room.m_strUnitModelName === 'Room');
      children(room, 0);
      for (const [label, value] of [['전력', unit.m_fRatedPower], ['전류', unit.m_fFLA]] as const) {
        const problem = value == null ? '누락' : value === 0 ? '0'
          : typeof value !== 'number' || !Number.isFinite(value) || value < 0 ? '값 오류' : null;
        if (problem) warnings.push(s.tag + '번 ' + s.indoorModel + ' ' + label + ' ' + problem);
      }
    } else {
      const model = unit.m_strUnitModelName;
      rows.push({ segment, label: '분지관', source: s.branchSource, drawing: s.branchModel ?? null, confirmed: null,
        checked: typeof model === 'string' && model.trim() && model.length <= 80 ? model.trim() : null });
    }
    const liquid = diameter(unit.m_strLiquidDiameter), gas = diameter(unit.m_strGasDiameter);
    sections.set(path, { unit, pipe, segment, length, liquid, gas });
    rows.push(
      { segment, label: '액관', source: s.liquidSource, drawing: diameter(s.drawingLiquidMm),
        confirmed: diameter(s.confirmedLiquidMm), checked: liquid },
      { segment, label: '가스관', source: s.gasSource, drawing: diameter(s.drawingGasMm),
        confirmed: diameter(s.confirmedGasMm), checked: gas },
    );
    if (!indoor) children(unit, 2).forEach((child, index) => visit(child, path + index));
  }
  visit(children(outdoor, 1)[0], '0');
  requireMatch(segments.size === 0);
  const checks = systemChecks(ref.targetVersion, outdoor, sections, warnings);
  return { rows, warnings, checks };
}
