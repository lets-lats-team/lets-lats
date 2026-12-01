import { http } from './real/realAdapter';
import type { Account } from './session';

export interface LoginInput { loginId: string; password: string; /** 로그인 상태 유지. false면 브라우저(앱)를 닫을 때 세션이 끝난다 */ remember?: boolean }
export interface SignupInput { loginId: string; password: string; displayName: string }
/** 아이디 찾기: 가입 때 쓴 이름으로 확인한다 */
export interface FindIdInput { displayName: string }
/** 비밀번호 재설정: 아이디와 이름이 모두 맞아야 바꾼다 */
export interface ResetPasswordInput { loginId: string; displayName: string; newPassword: string }

export const auth = {
  me: (signal?: AbortSignal) => http<Account>('GET', '/api/auth/me', undefined, signal),
  signup: (body: SignupInput) => http<{ userId: string }>('POST', '/api/auth/signup', body),
  login: (body: LoginInput) => http<Account>('POST', '/api/auth/login', body),
  logout: () => http<void>('POST', '/api/auth/logout'),
  /** 가려진 아이디 목록 (예: te**r). Assumption: 백엔드 계약 전 — 목 서버에만 있음 */
  findId: (body: FindIdInput) => http<{ loginIds: string[] }>('POST', '/api/auth/find-id', body),
  /** Assumption: 백엔드 계약 전 — 목 서버에만 있음. 성공하면 그 계정의 기존 세션은 모두 끝난다 */
  resetPassword: (body: ResetPasswordInput) => http<void>('POST', '/api/auth/password-reset', body),
};
