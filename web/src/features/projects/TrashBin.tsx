import { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { api } from '../../api/adapter';
import { MockApiAdapter } from '../../api/mock/mockAdapter';
import { Modal } from '../../components/ui';
import { BusyLabel } from '../../components/Loading';
import { Icon } from '../../components/Sprite';
import { qk } from '../../hooks/queries';
import { useUserKey } from '../../hooks/useResume';
import { go } from '../../lib/router';
import { ago } from '../../lib/util';
import { useHiddenLayers, useTrash, useTrashedProjects } from '../../store/trashStore';
import { useUi } from '../../store/uiStore';
import { useRemoveProject } from './DeleteProjectData';

/**
 * 휴지통 아이콘. 누르면 휴지통이 열려 지운 작업과 지운 레이어를 보고 되돌릴 수 있다.
 * current가 있으면(작업 화면) 이 작업을 휴지통으로 옮기는 단추도 보인다
 */
export function TrashButton({ current }: { current?: { projectId: string; name: string } }) {
  const [open, setOpen] = useState(false);
  const userKey = useUserKey();
  const count = useTrashedProjects(userKey).length;
  return (
    <span className="del-inline">
      <button type="button" className="trashb" aria-label={`휴지통 열기${count ? ` · 작업 ${count}개` : ''}`} title="휴지통 · 지운 작업과 레이어 보기"
        onClick={() => setOpen(true)}>
        <Icon name="i-trash" />
        {count > 0 && <i className="trash-n num" aria-hidden>{count}</i>}
      </button>
      {open && <TrashBin current={current} onClose={() => setOpen(false)} />}
    </span>
  );
}

function TrashBin({ current, onClose }: { current?: { projectId: string; name: string }; onClose: () => void }) {
  const qc = useQueryClient();
  const userKey = useUserKey();
  const notify = useUi((s) => s.notify);
  const trashed = useTrashedProjects(userKey);
  const { trashProject, untrashProject, restoreLayers } = useTrash();
  const layers = useHiddenLayers(current?.projectId ?? null);
  const remove = useRemoveProject();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState('');
  /** 영구 삭제를 한 번 더 확인할 작업 */
  const [ask, setAsk] = useState<string | null>(null);
  const mock = api instanceof MockApiAdapter ? api : null;
  const [seeds, setSeeds] = useState(() => mock?.missingSeedProjects() ?? []);
  const inTrash = !!current && trashed.some((t) => t.projectId === current.projectId);

  const moveCurrent = () => {
    if (!current) return;
    trashProject(userKey, current);
    notify('휴지통으로 옮겼습니다. 휴지통에서 되돌릴 수 있습니다.', 'ok');
    onClose();
    go('projects');
  };
  const restore = (projectId: string, name: string) => {
    untrashProject(userKey, projectId);
    void qc.invalidateQueries({ queryKey: qk.projects });
    notify(`${name || '작업'}을(를) 되돌렸습니다.`, 'ok');
  };
  const purge = async (projectId: string) => {
    setBusy(projectId);
    setError('');
    const failed = await remove(projectId);
    setBusy(null);
    setAsk(null);
    if (failed) return setError(failed);
    untrashProject(userKey, projectId);
    if (mock) setSeeds(mock.missingSeedProjects());
    notify('영구 삭제했습니다.', 'ok');
    if (current?.projectId === projectId) { onClose(); go('projects'); }
  };
  const restoreSeeds = async (ids: string[]) => {
    if (!mock) return;
    setBusy('seeds');
    await mock.restoreSeedProjects(ids);
    await qc.invalidateQueries({ queryKey: qk.projects });
    setSeeds(mock.missingSeedProjects());
    setBusy(null);
    notify(`예시 작업 ${ids.length}개를 되돌렸습니다.`, 'ok');
  };

  return (
    <Modal open onClose={() => !busy && onClose()} label="휴지통">
      <div className="trash-h">
        <h2 className="del-title">휴지통</h2>
        <button type="button" className="vg-x" aria-label="휴지통 닫기" disabled={!!busy} onClick={onClose}><Icon name="i-x" /></button>
      </div>
      <p className="mut13">휴지통의 작업은 목록에서만 빠져 있고 서버에는 그대로 남아 있습니다. [되돌리기]로 꺼낼 수 있고, [영구 삭제]를 눌러야 도면 관련 데이터가 지워집니다.</p>
      {error && <p className="info err del-error" role="alert">{error}</p>}

      {current && !inTrash && (
        <div className="trash-sec">
          <b>지금 작업</b>
          <div className="trash-row">
            <span className="trash-name">{current.name || '이름 없는 작업'}</span>
            <button type="button" className="btn b-danger sm" onClick={moveCurrent}><Icon name="i-trash" />휴지통으로 옮기기</button>
          </div>
        </div>
      )}

      <div className="trash-sec">
        <b>지운 작업 <span className="num">{trashed.length}</span>개</b>
        {trashed.length ? <ul>
          {trashed.map((t) => (
            <li key={t.projectId} className="trash-row">
              <span className="trash-name">{t.name || '이름 없는 작업'}<small className="mut12">{ago(t.at)} 지움</small></span>
              {ask === t.projectId ? <>
                <span className="mut12" role="alert">서버에서 지우고 되돌릴 수 없습니다.</span>
                <button type="button" className="btn b-ghost sm" disabled={!!busy} onClick={() => setAsk(null)}>취소</button>
                <button type="button" className="btn b-danger sm" disabled={!!busy} onClick={() => purge(t.projectId)}>{busy === t.projectId ? <BusyLabel>삭제 중</BusyLabel> : '영구 삭제'}</button>
              </> : <>
                <button type="button" className="btn b-sec sm" disabled={!!busy} aria-label={`${t.name} 되돌리기`} onClick={() => restore(t.projectId, t.name)}>되돌리기</button>
                <button type="button" className="btn b-ghost sm" disabled={!!busy} aria-label={`${t.name} 영구 삭제`} onClick={() => setAsk(t.projectId)}>영구 삭제</button>
              </>}
            </li>
          ))}
        </ul> : <p className="mut12">휴지통에 넣은 작업이 없습니다.</p>}
      </div>

      {current && layers.length > 0 && (
        <div className="trash-sec">
          <b>이 작업에서 지운 레이어 <span className="num">{layers.length}</span>개</b>
          <ul>
            {layers.map((n) => (
              <li key={n} className="trash-row">
                <span className="trash-name num">{n}<small className="mut12">해당 없음으로 보냄</small></span>
                <button type="button" className="btn b-sec sm" aria-label={`${n} 레이어 되돌리기`} onClick={() => restoreLayers(current.projectId, [n])}>되돌리기</button>
              </li>
            ))}
          </ul>
          <button type="button" className="btn b-ghost sm" onClick={() => restoreLayers(current.projectId, layers)}>레이어 모두 되돌리기</button>
        </div>
      )}

      {seeds.length > 0 && (
        <div className="trash-sec">
          <b>지운 예시 작업 <span className="num">{seeds.length}</span>개 <span className="mut12">Mock</span></b>
          <p className="mut12">Mock 체험에서 처음부터 있던 예시 작업은 지웠어도 처음 상태로 다시 만들 수 있습니다.</p>
          <ul>
            {seeds.map((s) => (
              <li key={s.projectId} className="trash-row">
                <span className="trash-name">{s.name}</span>
                <button type="button" className="btn b-sec sm" disabled={!!busy} aria-label={`${s.name} 예시 작업 되돌리기`} onClick={() => restoreSeeds([s.projectId])}>되돌리기</button>
              </li>
            ))}
          </ul>
          {seeds.length > 1 && <button type="button" className="btn b-ghost sm" disabled={!!busy} onClick={() => restoreSeeds(seeds.map((s) => s.projectId))}>
            {busy === 'seeds' ? <BusyLabel>되돌리는 중</BusyLabel> : '예시 작업 모두 되돌리기'}</button>}
        </div>
      )}

    </Modal>
  );
}
