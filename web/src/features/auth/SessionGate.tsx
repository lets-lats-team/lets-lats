import { Fragment, useEffect, useState, type ReactNode } from 'react';
import { auth } from '../../api/auth';
import { ApiError } from '../../api/contracts';
import { sessionEnabled, setAccount, useSession } from '../../api/session';
import { useRoute } from '../../lib/router';
import { LoginPage } from './LoginPage';
import { Loading } from '../../components/Loading';

export function SessionGate({ children }: { children: ReactNode }) {
  const { account, checked } = useSession();
  const route = useRoute();
  const [attempt, setAttempt] = useState(0);
  const [error, setError] = useState('');
  const onLoginPage = route.section === 'login';
  // 랜딩(route.view가 없는 화면)은 누구나 본다. 작업 화면만 로그인이 필요하다
  const needsLogin = route.view !== null;

  useEffect(() => {
    if (!sessionEnabled) return;
    let controller: AbortController;
    async function refresh() {
      controller?.abort();
      controller = new AbortController();
      const { signal } = controller;
      const generation = useSession.getState().generation;
      const current = () => !signal.aborted && generation === useSession.getState().generation;
      try {
        const user = await auth.me(signal);
        if (current()) { setError(''); setAccount(user); }
      } catch (cause) {
        if (!current()) return;
        if (cause instanceof ApiError && cause.status === 401) { setError(''); setAccount(null); }
        else setError((cause as Error).message);
      }
    }
    void refresh();
    const onVisible = () => { if (document.visibilityState === 'visible') void refresh(); };
    document.addEventListener('visibilitychange', onVisible);
    return () => { controller?.abort(); document.removeEventListener('visibilitychange', onVisible); };
  }, [attempt]);

  useEffect(() => {
    if (!sessionEnabled || !checked) return;
    if (!account && needsLogin) location.replace('#login');
    // 로그인을 마치면 언제나 처음 화면(랜딩)으로 간다
    if (account && onLoginPage) location.replace('#top');
  }, [account, checked, needsLogin, onLoginPage, route]);

  if (!sessionEnabled) return <>{children}</>;
  if (!checked) return <main className="auth-screen">
    {error ? <div role="status">{error} <button className="btn b-sec sm" onClick={() => { setError(''); setAttempt(attempt + 1); }}>다시 시도</button></div>
      : <Loading label="로그인 상태 확인 중" />}
  </main>;
  if (onLoginPage || (!account && needsLogin)) return <LoginPage />;
  return <Fragment key={account?.userId ?? 'guest'}>{children}</Fragment>;
}
