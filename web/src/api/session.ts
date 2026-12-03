import { create } from 'zustand';
import type { UserRole } from './contracts';
import { useUi } from '../store/uiStore';
import { parseHash } from '../lib/router';

export interface Account {
  userId: string;
  loginId: string;
  displayName: string;
  role: UserRole;
}

// 기존 6B 이미지는 시드 사용자를 쓴다. PR 8 API와 함께 실제 세션 모드를 켠다.
export const sessionEnabled = import.meta.env.VITE_API_MODE !== 'real' || import.meta.env.VITE_SESSION_AUTH === 'true';
/** A12 가입 아이디: 영문 소문자, 숫자, ., _, -로 4~32자 */
export const loginIdPattern = /^[a-z0-9._-]{4,32}$/;
/** 세션 없이 부르는 인증 경로. 401을 세션 만료로 보지 않고 XSRF 토큰도 붙이지 않는다 */
export const PUBLIC_AUTH_PATHS = ['/api/auth/login', '/api/auth/signup'];
export const normalizeLoginId = (id: string) => id.trim().toLowerCase();
/** A12 가입 비밀번호: 10자 이상, UTF-8 72바이트 이하. 공백을 자르지 않는다 */
export const validPassword = (value: string) => Array.from(value).length >= 10 && new TextEncoder().encode(value).length <= 72;

/** 이 기기에서 마지막 로그인 때 [로그인 상태 유지]를 골랐는지. 내 정보 화면 표시용 */
export const rememberChoice = {
  get: (): boolean | null => { try { const v = localStorage.getItem('letslats-remember'); return v === null ? null : v === 'true'; } catch { return null; } },
  set: (v: boolean) => { try { localStorage.setItem('letslats-remember', String(v)); } catch { /* 저장 불가 */ } },
};

type Session = { account: Account | null; checked: boolean; generation: number };
export const useSession = create<Session>(() => ({ account: null, checked: false, generation: 0 }));

export function setAccount(account: Account | null) {
  const previous = useSession.getState();
  const changed = previous.account?.userId !== account?.userId;
  if (changed || (!previous.checked && !account)) useUi.getState().setProject(null);
  useSession.setState({ account, checked: true, generation: previous.generation + Number(changed) });
}

/**
 * 로그아웃 뒤 화면. 랜딩이면 그대로 두고, 로그인이 필요한 작업 화면(#projects 등)에 있었으면 랜딩으로 간다
 * Assumption: 작업 화면에 남으면 로그인 화면으로 보내야 해서 랜딩을 고름
 */
export function leaveAfterLogout() {
  if (parseHash().view) location.replace('#top');
}

export function readCookie(name: string) {
  const item = document.cookie.split('; ').find((part) => part.startsWith(name + '='));
  if (!item) return '';
  try { return decodeURIComponent(item.slice(name.length + 1)); } catch { return ''; }
}
