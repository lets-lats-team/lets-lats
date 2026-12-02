import { newRequestId } from '../../lib/util';
import { compare, hash } from 'bcryptjs';
import { openDB, type DBSchema } from 'idb';
import { http, HttpResponse } from 'msw';
import { loginIdPattern, readCookie, validPassword, type Account } from '../session';
import type { FindIdInput, LoginInput, ResetPasswordInput, SignupInput } from '../auth';
import { mockSessionCookie as sessionCookie } from './config';

const maxAge = 14 * 24 * 60 * 60;
type MockUser = { account: Account; passwordHash: string };
type MockSession = { loginId: string; csrf: string; expiresAt: number };
interface MockDB extends DBSchema {
  users: { key: string; value: MockUser };
  sessions: { key: string; value: MockSession };
}
const db = openDB<MockDB>('lets-lats-auth-mock', 1, {
  upgrade(database) {
    database.createObjectStore('users');
    database.createObjectStore('sessions');
  },
});

/** age가 없으면 세션 쿠키(브라우저·앱을 닫으면 사라짐) */
function cookie(name: string, value: string, age?: number) {
  // MSW runs in the browser. The actual API issues the HttpOnly session cookie.
  const life = age === undefined ? '' : `; Max-Age=${age}`;
  document.cookie = `${name}=${encodeURIComponent(value)}; Path=/${life}; SameSite=Lax${location.protocol === 'https:' ? '; Secure' : ''}`;
}

/** 아이디 가리기: 앞 절반만 보이고 나머지는 * (예: 123 → 12*, testuser → test****) */
export function maskLoginId(id: string) {
  const keep = Math.max(1, Math.ceil(id.length / 2));
  return id.slice(0, keep) + '*'.repeat(id.length - keep);
}
const sameName = (a: string, b: string) => a.trim().normalize('NFC') === b.trim().normalize('NFC');

export function authProblem(status: number, code: string): Response {
  return HttpResponse.json({ status, code, title: code, detail: code, type: 'about:blank' }, { status });
}

async function currentSession() {
  const id = readCookie(sessionCookie);
  if (!id) return null;
  const session = await (await db).get('sessions', id);
  if (!session || session.expiresAt <= Date.now()) return null;
  return session;
}

// 목 모드 기본 계정: 아이디 123 / 비밀번호 123456
const seedLoginId = '123';
let seeded: Promise<void> | undefined;
function seedUser() {
  seeded ??= (async () => {
    const database = await db;
    const existing = await database.get('users', seedLoginId);
    // 예전 이름('시험 계정')으로 저장된 기본 계정은 새 이름으로 바꿔 둔다
    if (existing) {
      if (existing.account.displayName === '시험 계정')
        await database.put('users', { ...existing, account: { ...existing.account, displayName: '내 계정' } }, seedLoginId);
      return;
    }
    const account: Account = { userId: '00000000-0000-0000-0000-000000000123', loginId: seedLoginId, displayName: '내 계정', role: 'USER' };
    await database.put('users', { account, passwordHash: await hash('123456', 10) }, seedLoginId);
  })();
  return seeded;
}

let attempts: number[] = [];
export const authHandlers = [
  http.all('/api/auth/*', async () => {
    await seedUser();
    const now = Date.now();
    attempts = attempts.filter((time) => now - time < 60_000);
    if (attempts.length >= 10) return new HttpResponse('Too Many Requests', { status: 429 });
    attempts.push(now);
  }),
  http.post('/api/auth/signup', async ({ request }): Promise<Response> => {
    const input = await request.json() as SignupInput;
    if (!loginIdPattern.test(input.loginId) || !validPassword(input.password) ||
        !input.displayName.trim() || Array.from(input.displayName.trim()).length > 40)
      return authProblem(400, 'VALIDATION_FAILED');
    const account: Account = { userId: newRequestId(), loginId: input.loginId, displayName: input.displayName.trim(), role: 'USER' };
    const database = await db;
    const passwordHash = await hash(input.password, 10);
    const tx = database.transaction('users', 'readwrite');
    if (await tx.store.getKey(account.loginId)) return authProblem(409, 'LOGIN_ID_TAKEN');
    await tx.store.add({ account, passwordHash }, account.loginId);
    await tx.done;
    return HttpResponse.json({ userId: account.userId }, { status: 201 });
  }),
  http.post('/api/auth/login', async ({ request }): Promise<Response> => {
    const input = await request.json() as LoginInput;
    const database = await db;
    const user = await database.get('users', input.loginId);
    const valid = await compare(input.password, user?.passwordHash ?? '$2b$10$C6UzMDM.H6dfI/f/IKcEe.yrqCs6IvS4mI3X8mN34W.yFgbppFRU2');
    if (!valid || !user) return authProblem(401, 'LOGIN_FAILED');
    const id = newRequestId();
    const csrf = newRequestId();
    const tx = database.transaction('sessions', 'readwrite');
    await tx.store.delete(readCookie(sessionCookie));
    // 로그인 유지를 끄면 쿠키는 세션 쿠키로, 서버 쪽 만료는 12시간으로 둔다
    const remember = input.remember !== false;
    const age = remember ? maxAge : undefined;
    await tx.store.put({ loginId: input.loginId, csrf, expiresAt: Date.now() + (remember ? maxAge : 12 * 60 * 60) * 1000 }, id);
    await tx.done;
    cookie(sessionCookie, id, age);
    cookie('XSRF-TOKEN', csrf, age);
    return HttpResponse.json(user.account);
  }),
  http.post('/api/auth/find-id', async ({ request }): Promise<Response> => {
    const input = await request.json() as FindIdInput;
    if (!input.displayName?.trim()) return authProblem(400, 'VALIDATION_FAILED');
    const users = await (await db).getAll('users');
    const found = users.filter((u) => sameName(u.account.displayName, input.displayName)).map((u) => maskLoginId(u.account.loginId));
    if (!found.length) return authProblem(404, 'ACCOUNT_NOT_FOUND');
    return HttpResponse.json({ loginIds: found.sort() });
  }),
  http.post('/api/auth/password-reset', async ({ request }): Promise<Response> => {
    const input = await request.json() as ResetPasswordInput;
    if (!validPassword(input.newPassword)) return authProblem(400, 'VALIDATION_FAILED');
    const database = await db;
    const user = await database.get('users', input.loginId);
    if (!user || !sameName(user.account.displayName, input.displayName)) return authProblem(404, 'ACCOUNT_NOT_FOUND');
    const passwordHash = await hash(input.newPassword, 10);
    const tx = database.transaction(['users', 'sessions'], 'readwrite');
    await tx.objectStore('users').put({ ...user, passwordHash }, input.loginId);
    // 비밀번호를 바꾸면 그 계정의 기존 로그인은 모두 끝낸다
    let cursor = await tx.objectStore('sessions').openCursor();
    while (cursor) {
      if (cursor.value.loginId === input.loginId) await cursor.delete();
      cursor = await cursor.continue();
    }
    await tx.done;
    return new HttpResponse(null, { status: 204 });
  }),
  http.get('/api/auth/me', async (): Promise<Response> => {
    const session = await currentSession();
    const user = session && await (await db).get('users', session.loginId);
    if (!session || !user) return authProblem(401, 'UNAUTHENTICATED');
    cookie('XSRF-TOKEN', session.csrf, Math.ceil((session.expiresAt - Date.now()) / 1000));
    return HttpResponse.json(user.account);
  }),
  // Matching handlers below run only after session and CSRF checks pass.
  http.all('/api/*', async ({ request }) => {
    const session = await currentSession();
    if (!session) return authProblem(401, 'UNAUTHENTICATED');
    if (!['GET', 'HEAD', 'OPTIONS'].includes(request.method) && request.headers.get('X-XSRF-TOKEN') !== session.csrf)
      return authProblem(403, 'CSRF_INVALID');
  }),
  http.post('/api/auth/logout', async () => {
    await (await db).delete('sessions', readCookie(sessionCookie));
    cookie(sessionCookie, '', 0);
    cookie('XSRF-TOKEN', '', 0);
    return new HttpResponse(null, { status: 204 });
  }),
];

export async function ownsProject(owners: Map<string, string>, id: string) {
  const session = await currentSession();
  return !!session && owners.get(id) === session.loginId;
}

export async function projectOwner() {
  return (await currentSession())?.loginId;
}
