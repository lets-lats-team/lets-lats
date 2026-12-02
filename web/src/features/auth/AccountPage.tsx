import { useState } from 'react';
import { api } from '../../api/adapter';
import { auth } from '../../api/auth';
import { rememberChoice, sessionEnabled, setAccount, useSession } from '../../api/session';
import { Badge } from '../../components/ui';
import { BusyLabel, LoaderGrid } from '../../components/Loading';
import { useProject } from '../../hooks/queries';
import { useLastWork, useResumeHref } from '../../hooks/useResume';
import { VIEW_LABEL, type View } from '../../lib/router';
import { ago } from '../../lib/util';
import { useUi } from '../../store/uiStore';

const ROLE_LABEL: Record<string, string> = { USER: '설계 담당', VERIFIER: '검증 담당' };

function Row({ k, children }: { k: string; children: React.ReactNode }) {
  return <div className="acct-row"><dt>{k}</dt><dd>{children}</dd></div>;
}

/** 내 정보: 로그인한 계정, 이 기기의 로그인 유지 상태, 이어서 할 작업 */
export function AccountPage() {
  const account = useSession((s) => s.account);
  const last = useLastWork();
  const resume = useResumeHref();
  const lastProject = useProject(last?.projectId ?? null);
  const [busy, setBusy] = useState(false);
  const remember = rememberChoice.get();

  async function logout() {
    if (busy) return;
    setBusy(true);
    try {
      await auth.logout();
      location.replace('#login');
      setAccount(null);
    } catch (cause) {
      useUi.getState().notify((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="view acct">
      <div className="vh">
        <div>
          <h1>내 정보</h1>
          <p>로그인한 계정과 이 기기의 로그인 상태를 확인합니다.</p>
        </div>
      </div>

      {!account ? (
        <div className="card pad20">
          <b>로그인 기능이 아직 연결되지 않았습니다.</b>
          <p className="mut13">{sessionEnabled ? '로그인 상태를 확인하는 중입니다.' : '지금은 서버의 시드 사용자 한 명으로 동작합니다. 로그인은 W2에서 연결합니다.'}</p>
        </div>
      ) : (
        <div className="acct-grid">
          <div className="card acct-profile">
            <span className="acct-avatar" aria-hidden="true">{Array.from(account.displayName)[0] ?? '?'}</span>
            <div className="acct-id">
              <b>{account.displayName}</b>
              <span className="num">@{account.loginId}</span>
            </div>
            <span className="badge s-REVIEW">{ROLE_LABEL[account.role] ?? account.role}</span>
          </div>

          <div className="card pad20">
            <h2 className="acct-h">계정</h2>
            <dl className="acct-list">
              <Row k="아이디"><span className="num">{account.loginId}</span></Row>
              <Row k="이름">{account.displayName}</Row>
              <Row k="역할">{ROLE_LABEL[account.role] ?? account.role}{account.role === 'VERIFIER' && <small> · LATS 실물 검증 기록을 등록할 수 있습니다</small>}</Row>
              <Row k="사용자 ID"><code className="num acct-code">{account.userId}</code></Row>
            </dl>
          </div>

          <div className="card pad20">
            <h2 className="acct-h">이 기기의 로그인</h2>
            <dl className="acct-list">
              <Row k="로그인 상태 유지">
                {remember === null ? '알 수 없음' : remember ? '켜짐 · 14일 동안 유지' : '꺼짐 · 브라우저나 앱을 닫으면 로그아웃'}
              </Row>
              <Row k="연결 서버">{api.mode === 'mock' ? <Badge s="DEMO" text="Mock · 이 브라우저에만 저장" /> : '실제 API'}</Row>
            </dl>
            <p className="mut12 acct-note">비밀번호를 바꾸려면 로그아웃한 뒤 로그인 화면의 [비밀번호 재설정]을 이용하세요.</p>
            <button type="button" className="btn b-sec sm" disabled={busy} onClick={logout}>{busy ? <BusyLabel>로그아웃 중</BusyLabel> : '로그아웃'}</button>
          </div>

          <div className="card pad20">
            <h2 className="acct-h">이어서 할 작업</h2>
            {last ? (
              <a className="acct-resume" href={resume}>
                <span>
                  <b>{lastProject.data?.name || (lastProject.isLoading ? <span className="row" style={{ gap: 6, display: 'inline-flex' }}><LoaderGrid />불러오는 중</span> : '열 수 없는 작업')}</b>
                  <small>{VIEW_LABEL[last.view as View] ?? last.view} · {ago(last.at)}</small>
                </span>
                <span aria-hidden="true">→</span>
              </a>
            ) : (
              <p className="mut13">아직 연 작업이 없습니다. <a href="#projects">작업 목록</a>에서 시작하세요.</p>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
