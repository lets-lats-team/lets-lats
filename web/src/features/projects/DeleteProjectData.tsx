import { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { api } from '../../api/adapter';
import { ApiError, type Project } from '../../api/contracts';
import { Modal } from '../../components/ui';
import { BusyLabel } from '../../components/Loading';
import { Icon } from '../../components/Sprite';
import { qk } from '../../hooks/queries';
import { go } from '../../lib/router';
import { useUi } from '../../store/uiStore';

const FAIL: Record<string, string> = {
  PROJECT_BUSY: '분석이나 출력이 진행 중입니다. 끝난 뒤 다시 지우세요.',
  STORAGE_DELETE_FAILED: '파일을 지우지 못했습니다. 잠시 뒤 다시 시도하세요. 자료는 그대로 남아 있습니다.',
};

/**
 * A16 도면 관련 데이터 삭제. 작업 하나와 그 도면 · 문서 · 분석 · 검토 · 출력 파일을 즉시 지운다(D-053).
 * 204와 404(이미 지움)는 같은 결과로 보고 작업 목록으로 간다. [취소]는 요청을 보내지 않는다.
 * variant: zone은 산출물 화면 아래의 삭제 칸, icon은 내 작업 카드와 상단 바의 휴지통 버튼. 확인 창은 같다
 */
export function DeleteProjectData({ projectId, projectName, onDeleted, variant = 'zone' }: {
  projectId: string; projectName: string; onDeleted?: () => void; variant?: 'zone' | 'icon';
}) {
  const qc = useQueryClient();
  const { notify, forgetProject } = useUi();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const close = () => { if (!busy) { setOpen(false); setError(''); } };

  async function remove() {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      await api.deleteProject(projectId);
    } catch (cause) {
      if (!(cause instanceof ApiError && cause.status === 404)) {
        setError(cause instanceof ApiError ? FAIL[cause.code] ?? cause.message : '삭제하지 못했습니다. 다시 시도해 주세요.');
        setBusy(false);
        return;
      }
    }
    // 지운 작업은 목록과 캐시에서 바로 빼고, 열린 작업과 [이어서 할 작업]에서도 뺀다
    qc.setQueryData<Project[]>(qk.projects, (list) => list?.filter((p) => p.projectId !== projectId));
    qc.removeQueries({ queryKey: qk.project(projectId) });
    void qc.invalidateQueries({ queryKey: qk.projects });
    forgetProject(projectId);
    onDeleted?.();
    setBusy(false);
    setOpen(false);
    notify('삭제했습니다.');
    go('projects');
  }

  const name = projectName || '이름 없는 작업';
  const dialog = (
      <Modal open={open} onClose={close} label="도면 관련 데이터 삭제">
        <h2 className="del-title">도면 관련 데이터를 삭제할까요?</h2>
        <p className="del-name"><b>{name}</b></p>
        <p className="mut13">올린 도면과 문서, 분석과 검토 결과, 출력 파일이 모두 지워지고 되돌릴 수 없습니다. 이 작업은 내 작업 목록에서도 사라집니다.</p>
        {error && <p className="info err del-error" role="alert">{error}</p>}
        <div className="del-actions">
          <button type="button" className="btn b-ghost" disabled={busy} onClick={close}>취소</button>
          <button type="button" className="btn b-danger" disabled={busy} onClick={remove}>{busy ? <BusyLabel>삭제 중</BusyLabel> : '삭제'}</button>
        </div>
      </Modal>
  );

  if (variant === 'icon') {
    return (
      <span className="del-inline">
        <button type="button" className="trashb" aria-label={`작업 삭제: ${name}`} title="작업 삭제 (도면 관련 데이터 삭제)"
          onClick={(e) => { e.stopPropagation(); setOpen(true); }}>
          <Icon name="i-trash" />
        </button>
        {dialog}
      </span>
    );
  }
  return (
    <div className="card pad20 del-zone">
      <div className="del-zone-body">
        <b>도면 관련 데이터 삭제</b>
        <p className="mut13">이 작업에 올린 도면과 문서, 분석과 검토 결과, 출력 파일을 서버에서 모두 지웁니다. 지우면 되돌릴 수 없습니다.</p>
      </div>
      <button type="button" className="btn b-danger sm" onClick={() => setOpen(true)}>도면 관련 데이터 삭제</button>
      {dialog}
    </div>
  );
}
