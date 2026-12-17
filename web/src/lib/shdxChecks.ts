import catalog from './shdxCatalog.json' with { type: 'json' };
import { close, valid } from './shdxValues';

type Unit = Record<string, unknown>;
type Model = { id: string; kw: number; parts: Record<string, number> };
type Indoor = Model & { power: number | null; current: number | null; cf: number | null };
type Outdoor = (typeof catalog.outdoor)[keyof typeof catalog.outdoor];
type Status = '일치' | '확인 필요' | '미확인' | '참고';
export interface Check { label: string; value: string; status: Status; detail: string }
export interface Section {
  unit: Unit;
  pipe: Unit;
  segment: string;
  length: number;
  liquid: number | null;
  gas: number | null;
}

// 실측한 실외기와 실내기 ID 조합에만 R410A 추가량 계산식을 적용한다. 같은 모델의 대수도 구분한다.
const measured = new Set([
  'DODU_1097:1975,1977,1979,1979,1981',
  'DODU_1108:1974,1977,1977,1977,1977,1977,1977,1977,1977,1979,1979,2109',
  'DODU_1112:1973,1978,1978,1979,1979,1979,1979,1979,1979,1981,1981',
  'DODU_1113:1974,1974,1978,1978,1978,1979,1979,1979,1979,1981,1981,1981',
  'DODU_1103:1974,1974,1978,1978,1978,1978,1981,1981',
  'DODU_1113:1974,1977,1977,1977,1977,1978,1978,1979,1979,1980,1980,1980,1980',
  'DODU_1692:1978,1978,1980',
  'MODU_5352:1973,1974,1975,1978,1986',
  'DODU_1099:1973,1974,1978,1978,1978,1978,2107,2108,2108,2108,2108',
  'DODU_1100:1974,1974,1974,1976,1976,1976,1976,1976,1976,1976',
  'DODU_1094:1977,1978,1978,2108',
  'DODU_1097:1979,1979,1981,1981',
]);

function lookup<T>(table: Record<string, T>, key: unknown): T | undefined {
  return typeof key === 'string' && Object.prototype.hasOwnProperty.call(table, key) ? table[key] : undefined;
}

function model<T extends Model>(table: Record<string, T>, unit: Unit) {
  const row = lookup(table, unit.m_strUnitModelName);
  return row && row.id === unit.m_strUnitID && unit.m_iRefType === 2 && close(unit.m_fNominalCapa, row.kw) ? row : undefined;
}

function size(id: unknown) {
  return Number.isSafeInteger(id) ? lookup<number[]>(catalog.pipes, String(id)) : undefined;
}

function fits(section: Section, dimensions: number[]) {
  return dimensions.length === 2 && close(section.liquid, dimensions[0]) && close(section.gas, dimensions[1]);
}

function sizeText(diameters: number[]) {
  return diameters[0] + '/' + diameters.slice(1).join('+') + ' mm';
}

function portFits(s: Section, [liquid, gas]: number[][]) {
  return liquid.some(v => close(s.liquid, v)) && gas.some(v => close(s.gas, v));
}

function branchCheck(inlet: Section, left: Section, right: Section) {
  const part = lookup(catalog.branches, inlet.unit.m_strUnitID);
  if (!part || part.model !== inlet.unit.m_strUnitModelName ||
    [inlet, left, right].some(s => s.liquid == null || s.gas == null)) return '규격 미확인';
  const [entry, a, b] = part.ports;
  if (!portFits(inlet, entry)) return '입구 확인 필요';
  if ((portFits(left, a) && portFits(right, b)) || (portFits(left, b) && portFits(right, a))) return '';
  return '출구 확인 필요 (' + sizeText([left.liquid!, left.gas!]) + ', ' + sizeText([right.liquid!, right.gas!]) + ')';
}

function summary(label: string, count: number, suffix: string, issues: string[], missing: number): Check {
  const status = issues.length > missing ? '확인 필요' : missing ? '미확인' : '일치';
  const value = (count - issues.length) + ' / ' + count + suffix + (issues.length ? ' 일치' : '');
  return { label, value, status, detail: issues.join(', ') };
}

const round = (n: number, digits = 3) => Number(n.toFixed(digits));

export function systemChecks(version: string, outdoor: Unit, sections: Map<string, Section>, warnings: string[]) {
  const checks: Check[] = [];
  function add(label: string, value: string, status: Status, detail = '') {
    checks.push({ label, value, status, detail });
  }
  if (version !== catalog.version) {
    add('카탈로그', '버전 불일치', '미확인');
    return checks;
  }
  const matched = model<Outdoor>(catalog.outdoor, outdoor);
  const odu = matched?.code === outdoor.m_iCheckCode ? matched : undefined;
  const indoors: Indoor[] = [];
  const heights: number[] = [];
  const paths = new Map<string, { real: number; equivalent: number }>();
  const pipes: string[] = [], branches: string[] = [], unknown: string[] = [];
  let missingPipes = 0, missingBranches = 0, branchCount = 0, count = 0, missingRatings = 0;
  let total = 0, longest = 0, equivalent = 0, charge = 0;
  if (!odu) unknown.push('실외기');
  for (const [path, s] of sections) {
    const { unit, pipe, segment, length } = s;
    const parent = paths.get(path.slice(0, -1));
    const real = (parent?.real ?? 0) + length;
    const eq = pipe.m_fPipeLength;
    const cumulative = valid(eq) && round(eq) >= round(length) ? (parent?.equivalent ?? 0) + eq : NaN;
    paths.set(path, { real, equivalent: cumulative });
    total += length;
    longest = Math.max(longest, real);
    equivalent = Math.max(equivalent, cumulative);

    const code = pipe.m_dPipeModelID;
    const dimensions = size(code);
    if (!dimensions || dimensions.length !== 2 || !size(unit.m_iDiameterID) || !s.liquid || !s.gas) {
      pipes.push(segment + ' 규격 미확인');
      missingPipes++;
    } else if (code !== unit.m_iDiameterID || !fits(s, dimensions)) {
      pipes.push(segment + ' 코드 ' + code + ' 기준 ' + sizeText(dimensions) + ' / 장비 코드 ' + unit.m_iDiameterID);
    }
    const rate = dimensions && lookup<number>(catalog.rates, String(dimensions[0]));
    charge += length * (rate ?? NaN);
    if (unit.m_dUnitType === 2) {
      branchCount++;
      const issue = branchCheck(s, sections.get(path + '0')!, sections.get(path + '1')!);
      if (issue) branches.push(segment + ' ' + issue);
      if (issue === '규격 미확인') missingBranches++;
      continue;
    }
    count++;
    const h = unit.m_fHeightDiff, dir = unit.m_iHeightDiv;
    if (valid(h) && (dir === 0 || dir === 1)) heights.push(dir === 0 ? -h : h);
    const idu = model<Indoor>(catalog.indoor, unit);
    if (!idu) {
      unknown.push(segment);
      continue;
    }
    indoors.push(idu);
    charge += idu.cf ?? NaN;
    if (!idu.power || !idu.current) missingRatings++;
    for (const [label, value, expected, suffix] of [
      ['전력', unit.m_fRatedPower, idu.power, ' kW'], ['전류', unit.m_fFLA, idu.current, ' A'],
    ] as const) {
      if (valid(value) && value && expected && !close(value, expected)) {
        warnings.push(segment + ' ' + label + ' ' + round(value, 5) + suffix + ' / 정격 ' + round(expected, 5) + suffix);
      }
    }
  }
  if (unknown.length) add('장비 대조', '모델, ID, 냉매 또는 용량 확인', '미확인', unknown.join(', '));
  const rated = indoors.length - missingRatings;
  add('실내기 정격', rated + ' / ' + count + '대 기준 확보', warnings.length ? '확인 필요' : rated === count ? '일치' : '미확인');
  checks.push(summary('관경 코드', sections.size, '구간', pipes, missingPipes));
  if (branchCount) checks.push(summary('분지관', branchCount, '개', branches, missingBranches));
  const root = sections.get('0')!;
  const normal = size(odu?.normal), large = size(odu?.large);
  if (odu && normal && large) {
    const boundary = round(equivalent) === odu.threshold;
    const expanded = round(equivalent) > odu.threshold;
    const expected = expanded ? large : normal;
    const same = odu.normal === odu.large;
    const detail = (same ? '기본과 확대 규격 동일 ' + sizeText(normal)
      : '기본 ' + sizeText(normal) + ', 확대 ' + sizeText(large)) + ', 상당 길이 기준 ' + odu.threshold + ' m';
    const status = !valid(equivalent) || !root.liquid || !root.gas || expected.length !== 2 ? '미확인'
      : boundary || !fits(root, expected) ? '확인 필요' : '참고';
    const selection = status === '참고' && !same ? (expanded ? '확대 ' : '기본 ') : '';
    add('주배관', root.liquid && root.gas ? selection + sizeText([root.liquid, root.gas]) : '규격 미확인', status,
      detail + (boundary ? ' (경계값)' : ''));
  } else add('주배관', '기준 없음', '미확인');

  function limit(label: string, amount: number, max?: number, suffix = ' m') {
    const value = valid(amount) ? round(amount) : null;
    add(label, value == null ? '값 없음' : value + suffix, value == null || !max ? '미확인' :
      value > max ? '확인 필요' : '참고', max ? '기준 ' + max + suffix : '기준 없음');
  }
  limit('총 실길이', total, odu?.total);
  limit('최장 실길이', longest, odu?.longest);
  limit('최장 상당 길이', equivalent, odu?.equivalent);
  if (branchCount) limit('첫 분지 이후 최장 실길이', longest - root.length, odu?.after);
  const low = heights.length === count ? Math.min(...heights) : NaN;
  const high = heights.length === count ? Math.max(...heights) : NaN;
  const height = Math.max(Math.abs(low), Math.abs(high));
  add('실외기 기준 실내기 높이', valid(height) ? round(low) + ' ~ ' + round(high) + ' m' : '방향 또는 높이 누락',
    !odu || !valid(height) ? '미확인' : round(height) > Math.min(odu.above, odu.below) ? '확인 필요' : '참고',
    odu ? '상부 기준 ' + odu.above + ' m, 하부 기준 ' + odu.below + ' m' : '');
  limit('실내기 간 고저차', high - low, odu?.spread);
  limit('실내기 대수', count, odu?.count, '대');
  if (odu && !unknown.length) {
    const ratio = indoors.reduce((sum, m) => sum + m.kw, 0) / odu.kw;
    add('조합비', round(ratio * 100, 2) + '%', ratio < odu.low - 1e-9 || ratio > odu.high + 1e-9 ? '확인 필요' : '참고',
      '기준 ' + round(odu.low * 100) + ' ~ ' + round(odu.high * 100) + '%');
    const totals = new Map<string, number>();
    for (const item of [odu, ...indoors]) {
      for (const [name, qty] of Object.entries(item.parts)) totals.set(name, (totals.get(name) ?? 0) + qty);
    }
    add('기본 부속', [...totals].map(([name, qty]) => name + ' ' + qty + '개').join(', ') || '기본 등록 없음',
      '참고', '카탈로그 기본 수량입니다. 발주 전에 내역서와 중복 여부를 확인하세요.');
  } else {
    for (const label of ['조합비', '기본 부속']) add(label, '장비 확인 필요', '미확인');
  }
  const key = odu?.id + ':' + indoors.map(m => m.id.replace(/^MIDU_/, '')).sort().join(',');
  const actual = outdoor.m_fAddRef;
  const value = valid(actual) ? '검사 후 ' + round(actual, 4) + ' kg' : '검사값 없음';
  if (!unknown.length && measured.has(key) && valid(charge) && !pipes.length && valid(actual)) {
    add('추가 냉매량', value, close(actual, charge, 0.0001) ? '일치' : '확인 필요',
      'R410A 액관별 실길이와 실내기 CF 합산 ' + round(charge, 4) + ' kg (기본 충전량 제외)');
  } else add('추가 냉매량', value, '미확인', '실측한 R410A 장비 조합과 관경, 계수 및 검사값이 모두 필요합니다.');
  return checks;
}
