import { http } from './real/realAdapter';
import type { Account } from './session';

export interface LoginInput { loginId: string; password: string; /** 로그인 상태 유지. false면 브라우저(앱)를 닫을 때 세션이 끝난다 */ remember?: boolean }
/** A12 가입. signupCode는 운영자에게 받은 베타 가입 코드(D-036). 비었거나 틀리면 403 SIGNUP_CODE_INVALID */
export interface SignupInput { signupCode: string; loginId: string; password: string; displayName: string }

export const auth = {
  me: (signal?: AbortSignal) => http<Account>('GET', '/api/auth/me', undefined, signal),
  signup: (body: SignupInput) => http<{ userId: string }>('POST', '/api/auth/signup', body),
  login: (body: LoginInput) => http<Account>('POST', '/api/auth/login', body),
  logout: () => http<void>('POST', '/api/auth/logout'),
};
