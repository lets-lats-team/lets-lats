import { PIPING_MODE_LABEL, type Analysis, type FloorHeightInput, type LayerRole, type PipingMode, type Project, type StartAnalysisBody, type TopologyHints } from '../api/contracts';
import { newRequestId } from './util';

/**
 * 같은 작업을 다시 분석(A03)할 본문. 지금 분석의 A04 input(drawingId, documentIds, scope, unit, scale, pipingMode,
 * floorCount, floorHeightM, branchHeightM, indoorHeightM, layerRoles, topologyHints)을 그대로 다시 보내고 바꿀 것만 덮어쓴다.
 * 하나라도 빠지면 서버는 그 값 없이 분석한다. layerRoles가 없으면 첫 분석으로 돌아가므로 늘 채운다.
 * 덮어쓸 값에 undefined를 주면 지금 값을 쓰고, null을 주면 뺀다(층 수 · 층고를 비운 경우)
 */
export function reanalysisBody(a: Analysis, p: Project, change: {
  layerRoles?: Record<string, LayerRole>;
  floorCount?: number | null;
  floorHeightM?: number | null;
  floorHeights?: FloorHeightInput[] | null;
  branchHeightM?: number | null;
  indoorHeightM?: number | null;
  /** 도면 단위 MM · M. null이면 보내지 않는다(자동) */
  unit?: string | null;
  /** 공사 방식. undefined면 지금 분석의 값을 다시 보낸다 */
  pipingMode?: PipingMode;
  topologyHints?: TopologyHints | null;
  comparisonSystemKeys?: string[] | null;
}): StartAnalysisBody {
  const i = a.input;
  const pick = <T,>(v: T | null | undefined, cur: T | null | undefined) => (v === undefined ? cur ?? undefined : v ?? undefined);
  const roles = change.layerRoles ?? i.layerRoles ?? Object.fromEntries(a.layers.filter((l) => l.role).map((l) => [l.name, l.role!]));
  const hints = change.topologyHints === undefined ? i.topologyHints : change.topologyHints;
  return {
    drawingId: i.drawingId ?? p.drawing!.documentId,
    documentIds: i.documentIds?.length ? i.documentIds : p.documents.map((d) => d.documentId),
    scope: i.scope ?? undefined,
    unit: pick(change.unit, i.unit),
    scale: i.scale ?? undefined,
    pipingMode: change.pipingMode ?? i.pipingMode ?? undefined,
    floorCount: pick(change.floorCount, i.floorCount),
    floorHeightM: pick(change.floorHeightM, i.floorHeightM),
    floorHeights: pick(change.floorHeights, i.floorHeights),
    branchHeightM: pick(change.branchHeightM, i.branchHeightM),
    indoorHeightM: pick(change.indoorHeightM, i.indoorHeightM),
    layerRoles: roles,
    comparisonSystemKeys: pick(change.comparisonSystemKeys, i.comparisonSystemKeys),
    ...(hints && (hints.links.length || hints.units.length || hints.excludedAutoLinks?.length) ? { topologyHints: hints } : {}),
    requestId: newRequestId(),
  };
}

export const isPipingMode = (v: unknown): v is PipingMode => Object.keys(PIPING_MODE_LABEL).includes(v as string);
const asPipingMode = (v: unknown): PipingMode | null => (isPipingMode(v) ? v : null);

/**
 * 레이어 역할 화면의 공사 방식 처음 값. 네 값 밖의 글자는 없는 것으로 본다.
 * A03은 공사 방식이 없으면 NEW_ROUTE로 저장하므로 첫 분석(layerRoles 없음 · 빈 객체)의 NEW_ROUTE 입력은 정한 값이 아니다.
 * 그때만 공고문 · 시방서 제안을 먼저 쓰고, 그 밖에는 담당자가 보낸 입력을 덮어쓰지 않는다
 */
export function initialPipingMode(a: Analysis): PipingMode {
  const input = asPipingMode(a.input.pipingMode);
  const suggested = asPipingMode(a.suggestedInputs?.pipingMode?.value);
  const first = !a.input.layerRoles || Object.keys(a.input.layerRoles).length === 0;
  if (first && suggested && (!input || input === 'NEW_ROUTE')) return suggested;
  return input ?? 'NEW_ROUTE';
}

/**
 * 실제 서버로 보낼 A03 본문. 값이 없는 선택 입력(null · undefined)과 빈 배관 잇기 지정은 보내지 않는다
 */
export function a03Body(body: StartAnalysisBody): StartAnalysisBody {
  const out = Object.fromEntries(Object.entries(body).filter(([, v]) => v !== undefined && v !== null)) as unknown as StartAnalysisBody;
  if (!out.topologyHints || (!out.topologyHints.links.length && !out.topologyHints.units.length && !out.topologyHints.excludedAutoLinks?.length)) delete out.topologyHints;
  return out;
}
