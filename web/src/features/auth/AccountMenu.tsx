import { useState } from 'react';
import { auth } from '../../api/auth';
import { leaveAfterLogout, setAccount, useSession } from '../../api/session';
import { useUi } from '../../store/uiStore';
import { BusyLabel } from '../../components/Loading';

export function AccountMenu() {
  const account = useSession((s) => s.account);
  const [busy, setBusy] = useState(false);
  if (!account) return null;
  async function logout() {
    if (busy) return;
    setBusy(true);
    try {
      await auth.logout();
      leaveAfterLogout();
      setAccount(null);
    } catch (cause) {
      useUi.getState().notify((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return <div className="account-menu">
    <a href="#account" title={`${account.displayName} · 내 정보`}>{account.displayName}</a>
    <button type="button" disabled={busy} onClick={logout}>{busy ? <BusyLabel>로그아웃 중</BusyLabel> : '로그아웃'}</button>
  </div>;
}
