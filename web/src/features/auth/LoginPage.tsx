import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { auth } from '../../api/auth';
import { ApiError } from '../../api/contracts';
import { loginIdPattern, normalizeLoginId, rememberChoice, setAccount, validPassword } from '../../api/session';
import { AuthHero } from './AuthHero';
import { BusyLabel } from '../../components/Loading';

type Mode = 'login' | 'signup';

const TITLE: Record<Mode, string> = { login: '로그인', signup: '회원가입' };
const LEAD: Record<Mode, string> = {
  login: '도면 검토와 SHD 산출물을 이어서 확인하세요.',
  signup: '회원가입하고 작업을 저장해 효율적으로 관리해 보세요.',
};

const messages: Record<string, string> = {
  VALIDATION_FAILED: '입력한 내용을 확인해 주세요.',
  LOGIN_ID_TAKEN: '이미 사용 중인 아이디입니다.',
  LOGIN_FAILED: '아이디 또는 비밀번호가 올바르지 않습니다.',
  RATE_LIMITED: '요청이 많습니다. 잠시 뒤 다시 시도해 주세요.',
};
const CODE_INVALID = '가입 코드가 맞지 않거나 지금은 가입을 받지 않습니다.';

const ID_RULE = '아이디는 영문 소문자, 숫자, ., _, -로 4~32자를 입력해 주세요.';
const PW_RULE = '비밀번호는 10자 이상이고 UTF-8 기준 72바이트 이하여야 합니다.';
const mock = import.meta.env.VITE_API_MODE !== 'real';

/** #login?mode=signup이면 회원가입 탭을 연다(랜딩의 [회원가입] 버튼) */
export const SIGNUP_HREF = '#login?mode=signup';
const modeFromHash = (): Mode => new URLSearchParams(location.hash.split('?')[1] ?? '').get('mode') === 'signup' ? 'signup' : 'login';

function Field({ label, hint, error, children }: { label: string; hint?: ReactNode; error?: string; children: (id: string) => ReactNode }) {
  const id = useId();
  return <div className="af">
    <label htmlFor={id}>{label}</label>
    {children(id)}
    {hint && <small>{hint}</small>}
    {error && <small className="af-error" role="alert">{error}</small>}
  </div>;
}

function PasswordInput({ id, value, onChange, disabled, autoComplete }: {
  id: string; value: string; onChange: (v: string) => void; disabled: boolean; autoComplete: string;
}) {
  const [shown, setShown] = useState(false);
  return <div className="af-pw">
    <input id={id} type={shown ? 'text' : 'password'} required autoComplete={autoComplete} value={value} disabled={disabled}
      onChange={(e) => onChange(e.target.value)} />
    <button type="button" className="af-eye" aria-label={shown ? '입력 문자 숨기기' : '입력 문자 보기'} aria-pressed={shown}
      onClick={() => setShown(!shown)} tabIndex={-1}>
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12Z" /><circle cx="12" cy="12" r="3" />
        {shown && <path d="M4 4l16 16" />}
      </svg>
    </button>
  </div>;
}

export function LoginPage() {
  const [mode, setMode] = useState<Mode>(modeFromHash);
  const modeRef = useRef(mode);
  const [signupCode, setSignupCode] = useState('');
  const [codeError, setCodeError] = useState('');
  const [loginId, setLoginId] = useState('');
  const [password, setPassword] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [remember, setRemember] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => { document.title = TITLE[mode] + " · LET'S LATS"; }, [mode]);

  function switchMode(next: Mode, keepNotice = false) {
    modeRef.current = next;
    setMode(next); setPassword(''); setSignupCode(''); setCodeError(''); setError('');
    if (!keepNotice) setNotice('');
  }

  // 로그인 화면에 머문 채 [로그인]·[회원가입] 주소로 옮겨 와도 탭을 맞춘다
  useEffect(() => {
    const on = () => { const next = modeFromHash(); if (next !== modeRef.current) switchMode(next); };
    addEventListener('hashchange', on);
    return () => removeEventListener('hashchange', on);
  }, []);

  async function run(task: () => Promise<void>) {
    setBusy(true);
    try {
      await task();
    } catch (cause) {
      if (cause instanceof ApiError && cause.code === 'SIGNUP_CODE_INVALID') setCodeError(CODE_INVALID);
      else setError(cause instanceof ApiError ? messages[cause.code] ?? cause.message : '요청을 완료하지 못했습니다. 다시 시도해 주세요.');
    } finally {
      setBusy(false);
    }
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (busy) return;
    setError(''); setNotice(''); setCodeError('');
    const id = normalizeLoginId(loginId);
    setLoginId(id);

    if (mode === 'signup') {
      const name = displayName.trim();
      const code = signupCode.trim();
      if (!code) return setCodeError('운영자에게 받은 가입 코드를 입력해 주세요.');
      if (!name || Array.from(name).length > 40) return setError('이름은 1~40자로 입력해 주세요.');
      if (!loginIdPattern.test(id)) return setError(ID_RULE);
      if (!validPassword(password)) return setError(PW_RULE);
      // 가입 코드는 결과와 상관없이 화면에 남기지 않는다
      setSignupCode('');
      return run(async () => {
        await auth.signup({ signupCode: code, loginId: id, password, displayName: name });
        switchMode('login', true);
        setNotice('회원가입을 마쳤습니다. 방금 만든 아이디로 로그인해 주세요.');
      });
    }

    // 로그인 탭에는 형식 검사를 걸지 않는다. 판단은 서버가 한다
    if (!id || !password) return setError('아이디와 비밀번호를 입력해 주세요.');
    return run(async () => {
      const account = await auth.login({ loginId: id, password, remember });
      rememberChoice.set(remember);
      setAccount(account);
    });
  }

  const signup = mode === 'signup';
  const codeField = <Field label="가입 코드" hint="운영자에게 받은 가입 코드" error={codeError}>
    {(id) => <input id={id} type="password" required autoComplete="off" autoCapitalize="none" spellCheck={false}
      value={signupCode} disabled={busy} aria-invalid={!!codeError || undefined} onChange={(e) => setSignupCode(e.target.value)} />}
  </Field>;
  const nameField = <Field label="이름">
    {(id) => <input id={id} required autoComplete="nickname" value={displayName} disabled={busy} onChange={(e) => setDisplayName(e.target.value)} />}
  </Field>;
  const idField = <Field label="아이디" hint={signup ? '영문 소문자, 숫자, . _ - 4~32자' : undefined}>
    {(id) => <input id={id} required autoComplete="username" autoCapitalize="none" spellCheck={false} inputMode="email"
      value={loginId} disabled={busy} onChange={(e) => setLoginId(e.target.value)} />}
  </Field>;
  const pwField = <Field label="비밀번호" hint={signup ? '10자 이상 · UTF-8 기준 최대 72바이트' : undefined}>
    {(id) => <PasswordInput id={id} value={password} onChange={setPassword} disabled={busy} autoComplete={signup ? 'new-password' : 'current-password'} />}
  </Field>;

  return <main className="auth-screen">
    <aside className="auth-brand">
      <a className="auth-logo" href="#top" title="처음 화면으로"><span className="mk" aria-hidden="true"><i /><i /><i /></span>LET'S LATS</a>
      <div className="auth-brand-copy" aria-hidden="true">
        <p className="auth-kicker">HVAC 설계 검토 플랫폼</p>
        <p className="auth-tagline">도면에서 SHD까지,<br />근거와 함께 확정합니다.</p>
      </div>
      {/* 단계 목록은 왼쪽, 건물 그림은 오른쪽에 겹쳐 놓아 세로 공간을 그림에 몰아준다 */}
      <div className="auth-stage" aria-hidden="true">
        <ol className="auth-steps">
          <li><b>01</b>도면 · 문서 등록</li>
          <li><b>02</b>오류 중심 검토</li>
          <li><b>03</b>SHD 산출물</li>
        </ol>
        <AuthHero />
      </div>
      <small aria-hidden="true">LG AX SCHOOL · TEAM 03</small>
    </aside>

    <section className="auth-panel">
      <div className="auth-card" aria-labelledby="auth-title">
        <a className="auth-logo sm" href="#top" title="처음 화면으로"><span className="mk"><i /><i /><i /></span>LET'S LATS</a>

        <h1 id="auth-title">{TITLE[mode]}</h1>
        <p className="auth-lead">{LEAD[mode]}</p>

        <div className="auth-tabs" role="group" aria-label="계정 메뉴">
          <button type="button" aria-pressed={!signup} disabled={busy} onClick={() => switchMode('login')}>로그인</button>
          <button type="button" aria-pressed={signup} disabled={busy} onClick={() => switchMode('signup')}>회원가입</button>
        </div>

        <form className="auth-form" onSubmit={submit} noValidate>
          {signup && codeField}
          {signup && nameField}
          {idField}
          {pwField}

          {!signup && (
            <div className="auth-row">
              <label className="auth-check">
                <input type="checkbox" checked={remember} disabled={busy} onChange={(e) => setRemember(e.target.checked)} />
                로그인 상태 유지
              </label>
            </div>
          )}

          {error && <p className="auth-error" role="alert">{error}</p>}
          {notice && <p className="auth-notice" role="status">{notice}</p>}
          <button className="btn b-pri auth-submit" disabled={busy}>{busy ? <BusyLabel>처리 중</BusyLabel> : signup ? '회원가입하기' : '로그인하기'}</button>
        </form>

        {mock && <p className="auth-demo">{signup
          ? <>Mock 가입 코드 <code>mock-signup-code</code></>
          : <>내 계정 <code>123</code> / <code>123456</code></>}</p>}
      </div>
    </section>
  </main>;
}
