import type { Analysis, LayerRole, Project, StartAnalysisBody, TopologyHints } from '../api/contracts';
import { newRequestId } from './util';

/**
 * 같은 작업을 다시 분석(A03)할 본문. 지금 분석의 A04 input(drawingId, documentIds, scope, unit, scale, pipingMode,
 * floorCount, floorHeightM, layerRoles, topologyHints)을 그대로 다시 보내고 바꿀 것만 덮어쓴다.
 * 하나라도 빠지면 서버는 그 값 없이 분석한다. layerRoles가 없으면 첫 분석으로 돌아가므로 늘 채운다.
 * 덮어쓸 값에 undefined를 주면 지금 값을 쓰고, null을 주면 뺀다(층 수 · 층고를 비운 경우)
 */
export function reanalysisBody(a: Analysis, p: Project, change: {
  layerRoles?: Record<string, LayerRole>;
  floorCount?: number | null;
  floorHeightM?: number | null;
  /** 도면 단위 MM · M. null이면 보내지 않는다(자동) */
  unit?: string | null;
  topologyHints?: TopologyHints | null;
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
    pipingMode: i.pipingMode ?? undefined,
    floorCount: pick(change.floorCount, i.floorCount),
    floorHeightM: pick(change.floorHeightM, i.floorHeightM),
    layerRoles: roles,
    ...(hints && (hints.links.length || hints.units.length) ? { topologyHints: hints } : {}),
    requestId: newRequestId(),
  };
}

/**
 * 실제 서버로 보낼 A03 본문. 서버에 topologyHints가 올라갔다는 연락 전(hintsReady=false)에는 빼고 보낸다.
 * 값이 없는 선택 입력(null · undefined)은 보내지 않는다
 */
export function a03Body(body: StartAnalysisBody, hintsReady: boolean): StartAnalysisBody {
  const out = Object.fromEntries(Object.entries(body).filter(([, v]) => v !== undefined && v !== null)) as unknown as StartAnalysisBody;
  if (!hintsReady || !out.topologyHints || (!out.topologyHints.links.length && !out.topologyHints.units.length)) delete out.topologyHints;
  return out;
}
