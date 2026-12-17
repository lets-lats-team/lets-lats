import { useTopology } from '../../hooks/queries';
import { go } from '../../lib/router';
import { connectionGroups, unlinkedOf } from '../../lib/topology';
import { Icon } from '../../components/Sprite';

/** 역할을 확정한 분석에 못 이은 배관이 있으면 검토 화면 위에 안내와 [배관 잇기]. 서버가 아직 주지 않으면(null) 숨긴다 */
export function LinkBanner({ projectId, analysisId }: { projectId: string; analysisId: string }) {
  const t = useTopology(analysisId).data;
  const n = t ? unlinkedOf(t).length : 0;
  const groups = t ? connectionGroups(t).size : 0;
  if (!n && !groups) return null;
  return (
    <div className="link-banner" role="status">
      <Icon name="i-branch" />
      {groups ? <span>연결 후보가 <b className="num">{groups}</b>묶음 있습니다. 도면에서 접속 위치를 확인해 주세요.</span>
        : <span>자동으로 잇지 못한 배관이 <b className="num">{n}</b>묶음 있습니다. 실외기와 이어 주면 계통이 완성됩니다.</span>}
      <button type="button" className="btn b-pri sm" onClick={() => go('link', projectId)}>배관 잇기</button>
    </div>
  );
}
