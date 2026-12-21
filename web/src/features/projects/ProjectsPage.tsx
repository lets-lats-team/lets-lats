import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { api } from '../../api/adapter';
import { ApiError, type Project } from '../../api/contracts';
import { Badge, Empty, ErrorBox, Info, Skeleton } from '../../components/ui';
import { BusyLabel, LoaderGrid } from '../../components/Loading';
import { HeroArt } from '../../components/HeroArt';
import { Guide } from '../../components/Shell';
import { Icon } from '../../components/Sprite';
import { qk, useProjects } from '../../hooks/queries';
import { useLastWork } from '../../hooks/useResume';
import { go, VIEW_LABEL, type View } from '../../lib/router';
import { ago } from '../../lib/util';
import { failureShort } from '../../lib/analysisFailure';
import { useUi } from '../../store/uiStore';
import { useTrash, useTrashedProjects } from '../../store/trashStore';
import { useUserKey } from '../../hooks/useResume';

/** 목록 탭. 담당자가 먼저 알아야 하는 것(확인할 곳이 남은 작업)을 앞에 둔다 */
type Tab = 'all' | 'todo' | 'running' | 'done' | 'error';
const TABS: [Tab, string][] = [['all', '전체'], ['todo', '확인 필요'], ['running', '판독 중'], ['done', '완료'], ['error', '오류']];

function tabOf(p: Project): Tab {
  if (p.state === 'FAILED') return 'error';
  if (p.state === 'QUEUED' || p.state === 'RUNNING') return 'running';
  const s = p.shdProgress;
  if (s && s.targetSystems > 0 && s.unconnectedSystems === 0 && s.downloadedSystems === s.targetSystems) return 'done';
  return 'todo';
}

/** 카드를 누르면 그 작업에서 지금 해야 할 화면으로 바로 간다 */
function nextView(p: Project): View {
  if (p.state === 'DRAFT' || p.state === 'RUNNING' || p.state === 'QUEUED' || p.state === 'FAILED') return 'register';
  if (p.stageLabel === '역할 지정 대기') return 'layers';
  if (tabOf(p) === 'done') return 'exports';
  return 'review';
}

export function ProjectsPage() {
  const q = useProjects();
  const { currentProjectId, setProject, notify } = useUi();
  const last = useLastWork();
  const qc = useQueryClient();
  const sample = useMutation({
    mutationFn: () => api.createProject({ name: '새 작업', aiEnabled: true }),
    onSuccess: (p) => {
      void qc.invalidateQueries({ queryKey: qk.projects });
      setProject(p.projectId);
      go('register', p.projectId);
    },
    onError: (e) => notify(e.message),
  });
  const [text, setText] = useState('');
  const [tab, setTab] = useState<Tab>('all');

  const open = (p: Project) => {
    setProject(p.projectId);
    go(nextView(p), p.projectId);
  };

  // 휴지통에 넣은 작업은 목록에서 뺀다(서버에는 남아 있고 휴지통에서 되돌릴 수 있다)
  const userKey = useUserKey();
  const trashed = useTrashedProjects(userKey);
  const trashProject = useTrash((s) => s.trashProject);
  const toTrash = (p: Project) => {
    trashProject(userKey, { projectId: p.projectId, name: p.name });
    notify('휴지통으로 옮겼습니다. 위쪽 휴지통 아이콘에서 되돌릴 수 있습니다.', 'ok');
  };
  const all = (q.data ?? []).filter((p) => !trashed.some((t) => t.projectId === p.projectId));
  const count = (t: Tab) => (t === 'all' ? all.length : all.filter((p) => tabOf(p) === t).length);
  const rows = all.filter((p) => (tab === 'all' || tabOf(p) === tab)
    && (!text || `${p.name} ${p.siteKey} ${p.drawing?.fileName ?? ''}`.toLowerCase().includes(text.toLowerCase())));
  const lastProject = last && all.find((p) => p.projectId === last.projectId);

  return (
    <section className="view work">
      <Guide view="projects" />
      <div className="vh">
        <div>
          <h1>내 작업</h1>
          <p>대상 계통의 SHD 다운로드 진행 상태를 확인하세요</p>
        </div>
        <span className="sp" />
        {api.mode === 'mock' && <button className="btn b-sec sm hide-s" disabled={sample.isPending}
          onClick={() => sample.mutate()}>{sample.isPending ? <BusyLabel>준비 중</BusyLabel> : '상세 등록 체험'}</button>}
        <button className="btn b-pri sm" onClick={() => go('register')}>+ 새 작업</button>
      </div>

      <div className="work-banner card">
        <div className="wb-text">
          <b>도면에서<br />LATS까지 연결</b>
          <span>DWG/DXF 판독부터 원본 근거 검토까지. 확인할 곳만 골라 드려요.</span>
          <button className="btn b-pri sm" onClick={() => go('register')}>새 작업 등록 <Icon name="i-arrow" /></button>
        </div>
        <HeroArt />
      </div>

      {lastProject && (
        <a className="work-resume card" href={`#${last!.view}?p=${encodeURIComponent(last!.projectId)}`}>
          <Icon name="i-ref" />
          <span><small>이어서 하기 · {ago(last!.at)}</small><b>{lastProject.name}</b></span>
          <em>{VIEW_LABEL[last!.view as View] ?? '작업'} <Icon name="i-right" /></em>
        </a>
      )}

      <div className="work-tools">
        <label className="work-search">
          <svg viewBox="0 0 24 24" aria-hidden><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></svg>
          <input type="search" placeholder="현장명, 파일명 검색" value={text} onChange={(e) => setText(e.target.value)} aria-label="작업 검색" />
        </label>
        <div className="work-tabs" role="tablist" aria-label="작업 상태">
          {TABS.map(([t, l]) => (
            <button key={t} role="tab" aria-selected={tab === t} onClick={() => setTab(t)}>{l}<span className="num">{count(t)}</span></button>
          ))}
        </div>
      </div>

      {q.isLoading ? (
        <Skeleton rows={5} label="작업 목록 불러오는 중" />
      ) : q.error instanceof ApiError && q.error.status === 501 ? (
        <Info kind="demo">서버의 작업 목록(A10)이 아직 준비 중입니다. 새 작업에서 도면을 등록할 수 있습니다.</Info>
      ) : q.error ? (
        <ErrorBox error={q.error} onRetry={() => q.refetch()} />
      ) : rows.length === 0 ? (
        <Empty title={all.length ? '조건에 맞는 작업이 없습니다.' : '아직 작업이 없습니다.'}>
          {all.length ? '검색어나 탭을 바꿔 보세요.' : '[+ 새 작업]으로 도면을 올리면 판독을 시작합니다.'}
        </Empty>
      ) : (
        <ul className="work-list">
          {rows.map((p) => (
            <li key={p.projectId} className="work-item">
              <button className={`work-card ${p.projectId === currentProjectId ? 'sel' : ''}`} onClick={() => open(p)}>
                <span className="wc-body">
                  <span className="wc-top"><b>{p.name || '새 작업'}</b><time className="mut12">{ago(p.updatedAt)}</time></span>
                  <span className="wc-file">
                    <span className="wc-file-name" title={p.drawing?.fileName}>{p.drawing?.fileName ?? '도면 미등록'}</span>
                    {p.revision && <span className="wc-revision"> · 개정 {p.revision}</span>}
                    {p.isDemo && <span> · 예시</span>}
                  </span>
                  <StatusLine p={p} />
                  {p.shdProgress && p.shdProgress.targetSystems > 0 && (
                    <span className="wc-prog" aria-label={`SHD 다운로드 ${p.shdProgress.downloadedSystems} / ${p.shdProgress.targetSystems}`}>
                      <i style={{ width: `${(p.shdProgress.downloadedSystems / p.shdProgress.targetSystems) * 100}%` }} />
                    </span>
                  )}
                </span>
              </button>
              <span className="del-inline">
                <button type="button" className="trashb" aria-label={`휴지통으로 옮기기: ${p.name || '새 작업'}`} title="휴지통으로 옮기기" onClick={() => toTrash(p)}>
                  <Icon name="i-trash" />
                </button>
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** 카드 한 줄 상태: 무엇을 해야 하는지를 숫자로 */
function StatusLine({ p }: { p: Project }) {
  const s = p.summary;
  if (p.state === 'FAILED') return <span className="wc-st err"><Icon name="i-xc" />{failureShort(p.errorCode)}</span>;
  if (p.state === 'QUEUED' || p.state === 'RUNNING') return <span className="wc-st"><LoaderGrid />{p.stageLabel}</span>;
  if (p.state === 'DRAFT') return <span className="wc-st mut"><Icon name="i-pen" />{p.drawing ? p.stageLabel : '도면 등록 전'}</span>;
  if (p.stageLabel === '역할 지정 대기') return <span className="wc-st warn"><Icon name="i-alert" />레이어 지정 전</span>;
  const shd = p.shdProgress;
  if (shd) {
    const done = tabOf(p) === 'done';
    return <span className={`wc-st ${done ? 'ok' : 'warn'}`}>
      <Icon name={done ? 'i-ok' : 'i-alert'} />SHD 다운로드 {shd.downloadedSystems}/{shd.targetSystems}계통
      {shd.draftDownloadedSystems > 0 && <span className="wc-units">초안 {shd.draftDownloadedSystems}</span>}
      {shd.unconnectedSystems > 0 && <span className="wc-units">미연결 {shd.unconnectedSystems}</span>}
      {shd.excludedFragments > 0 && <span className="wc-units">장비 없는 배관 {shd.excludedFragments}</span>}
      {s && s.missing + s.review > 0 && <span className="wc-units">확인할 곳 {s.missing + s.review}{s.missing ? ` (필수 ${s.missing})` : ''}</span>}
      {s && s.missing + s.review === 0 && s.confirmed < s.total && <span className="wc-units">정상 후보 {s.candidate}개 확정 필요</span>}
    </span>;
  }
  if (!s) return <span className="wc-st"><Badge s={p.state} text={p.stageLabel} /></span>;
  const units = <span className="wc-units">실외기 {s.outdoor} · 실내기 {s.indoor}</span>;
  if (s.confirmed === s.total) {
    return <span className="wc-st ok"><Icon name="i-ok" />확인 완료 · {s.shdSaved ? 'SHD 저장됨' : 'SHD 출력 전'}<span className="wc-units num">{s.planTotalM.toFixed(1)} m</span></span>;
  }
  const todo = s.missing + s.review;
  if (!todo) return <span className="wc-st"><Icon name="i-check" />정상 후보 {s.candidate}개 · 확정만 남음{units}</span>;
  return (
    <span className={`wc-st ${s.missing ? 'err' : 'warn'}`}>
      <Icon name={s.missing ? 'i-xc' : 'i-alert'} />확인할 곳 {todo}{s.missing ? ` (필수 ${s.missing})` : ''}{units}
    </span>
  );
}
