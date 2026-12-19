import { useTopology } from '../../hooks/queries';
import { go } from '../../lib/router';
import { connectionGroups, unlinkedOf } from '../../lib/topology';
import { Icon } from '../../components/Sprite';

/** 연결을 확인하거나 수정할 수 있는 분석에서 배관 잇기 화면으로 안내한다. */
export function LinkBanner({ projectId, analysisId }: { projectId: string; analysisId: string }) {
  const t = useTopology(analysisId).data;
  const n = t ? unlinkedOf(t).length : 0;
  const groups = t ? connectionGroups(t).size : 0;
  const automatic = t?.fragments.reduce((count, fr) => count + (fr.automaticLinks?.length ?? 0), 0) ?? 0;
  const rootOnly = t?.fragments.filter((fr) => fr.holdReason != null && !fr.indoorUnitCount
    && [...fr.units, ...fr.terminals].some((u) => u.kind === 'OUTDOOR')).length ?? 0;
  if (!n && !groups && !automatic && !rootOnly) return null;
  return (
    <div className="link-banner" role="status">
      <Icon name="i-branch" />
      {groups ? <span>연결 후보가 <b className="num">{groups}</b>묶음 있습니다. 도면에서 접속 위치를 확인해 주세요.</span>
        : n ? <span>자동으로 잇지 못한 배관이 <b className="num">{n}</b>묶음 있습니다. 실외기와 이어 주면 계통이 완성됩니다.</span>
        : rootOnly ? <span>실내기가 이어지지 않은 실외기 묶음이 <b className="num">{rootOnly}</b>개 있습니다. 배관 잇기에서 확인해 주세요.</span>
        : <span>자동으로 이은 곳이 <b className="num">{automatic}</b>개 있습니다. 배관 잇기에서 근거를 확인해 주세요.</span>}
      <button type="button" className="btn b-pri sm" onClick={() => go('link', projectId)}>배관 잇기</button>
    </div>
  );
}
