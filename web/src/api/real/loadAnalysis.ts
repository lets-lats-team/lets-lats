import type { components } from '../generated/openapi';
import type { Analysis, CreateExportBody } from '../contracts';
import { fromAnalysisView } from './analysisMapping';

type View = components['schemas']['AnalysisView'];

/**
 * A04를 계통 기준으로 끝까지 불러온다. systemKey가 없으면 서버는 계통의 검토 항목을 주지 않으므로
 * 계통이 있으면 고른 계통(없거나 이 분석에 없는 계통이면 첫 계통)으로 다시 부르고, nextCursor가 있으면 이어 받는다(쪽당 200개).
 * 미리보기 · 계통 · 레이어는 첫 쪽 값을 쓴다. get은 경로를 받아 A04 응답을 돌려준다(네트워크와 떼어 시험한다)
 */
export async function loadAnalysis(get: (path: string) => Promise<View>, analysisId: string, systemKey?: string | null): Promise<Analysis> {
  const url = (key: string, cursor?: string) =>
    `/api/analyses/${analysisId}?systemKey=${encodeURIComponent(key)}&limit=200${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`;
  let first = await get(systemKey ? url(systemKey) : `/api/analyses/${analysisId}`);
  const keys = (first.systems ?? []).map((s) => s.systemKey);
  const key = systemKey && keys.includes(systemKey) ? systemKey : keys[0] ?? null;
  if (!key) return fromAnalysisView(first, null);
  if (key !== systemKey) first = await get(url(key));
  const items = [...first.reviewItems];
  let cursor = first.nextCursor;
  for (let n = 0; cursor && n < 50; n++) {
    const page = await get(url(key, cursor));
    items.push(...page.reviewItems);
    cursor = page.nextCursor;
  }
  return fromAnalysisView({ ...first, reviewItems: items, nextCursor: null }, key);
}

/** A06 본문. 계약은 systemKey로 받고, 시연에서는 SHD만 보낸다 */
export const shdExportBody = (b: CreateExportBody): components['schemas']['ShdExportRequest'] => ({
  ...(b.draftAcknowledged === true ? { draftAcknowledged: true } : {}),
  format: 'SHD', requestId: b.requestId, reviewVersion: b.reviewVersion, systemKey: b.systemKey, targetVersion: b.targetVersion,
});
