import { useEffect, useId, useState, type FormEvent, type ReactNode } from 'react';
import { auth } from '../../api/auth';
import { ApiError } from '../../api/contracts';
import { loginIdPattern, normalizeLoginId, rememberChoice, setAccount, validPassword } from '../../api/session';
import { AuthHero } from './AuthHero';
import { BusyLabel } from '../../components/Loading';

type Mode = 'login' | 'signup' | 'find-id' | 'reset';

const TITLE: Record<Mode, string> = { login: '로그인', signup: '회원가입', 'find-id': '아이디 찾기', reset: '비밀번호 재설정' };
const LEAD: Record<Mode, string> = {
  login: '도면 검토와 SHD 산출물을 이어서 확인하세요.',
  signup: '회원가입하고 작업을 저장해 효율적으로 관리해 보세요.',
  'find-id': '가입할 때 입력한 이름으로 아이디를 찾습니다.',
  reset: '아이디와 이름을 확인한 뒤 새 비밀번호를 정합니다.',
};

const messages: Record<string, string> = {
  VALIDATION_FAILED: '입력한 내용을 확인해 주세요.',
  LOGIN_ID_TAKEN: '이미 사용 중인 아이디입니다.',
  LOGIN_FAILED: '아이디 또는 비밀번호가 올바르지 않습니다.',
  ACCOUNT_NOT_FOUND: '입력한 정보와 일치하는 계정이 없습니다.',
  RATE_LIMITED: '요청이 많습니다. 잠시 뒤 다시 시도해 주세요.',
};

const ID_RULE = '아이디는 영문 소문자와 숫자로 3~32자를 입력해 주세요.';
const PW_RULE = '비밀번호는 6자 이상이고 UTF-8 기준 72바이트 이하여야 합니다.';
const mock = import.meta.env.VITE_API_MODE !== 'real';

function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: (id: string) => ReactNode }) {
  const id = useId();
  return <div className="af">
    <label htmlFor={id}>{label}</label>
    {children(id)}
    {hint && <small>{hint}</small>}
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
  const [mode, setMode] = useState<Mode>('login');
  const [loginId, setLoginId] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [remember, setRemember] = useState(true);
  const [foundIds, setFoundIds] = useState<string[] | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => { document.title = TITLE[mode] + " · LET'S LATS"; }, [mode]);

  function switchMode(next: Mode, keepNotice = false) {
    setMode(next); setPassword(''); setConfirm(''); setError(''); setFoundIds(null);
    if (!keepNotice) setNotice('');
  }

  async function run(task: () => Promise<void>) {
    setBusy(true);
    try {
      await task();
    } catch (cause) {
      setError(cause instanceof ApiError ? messages[cause.code] ?? cause.message : '요청을 완료하지 못했습니다. 다시 시도해 주세요.');
    } finally {
      setBusy(false);
    }
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (busy) return;
    setError(''); setNotice('');
    const name = displayName.trim();

    if (mode === 'find-id') {
      if (!name) return setError('이름을 입력해 주세요.');
      return run(async () => setFoundIds((await auth.findId({ displayName: name })).loginIds));
    }

    const id = normalizeLoginId(loginId);
    setLoginId(id);
    if (!loginIdPattern.test(id)) return setError(ID_RULE);

    if (mode === 'reset') {
      if (!name) return setError('이름을 입력해 주세요.');
      if (!validPassword(password)) return setError(PW_RULE);
      if (password !== confirm) return setError('새 비밀번호와 확인 값이 다릅니다.');
      return run(async () => {
        await auth.resetPassword({ loginId: id, displayName: name, newPassword: password });
        switchMode('login', true);
        setNotice('비밀번호를 바꿨습니다. 새 비밀번호로 로그인해 주세요.');
      });
    }

    if (!validPassword(password)) return setError(PW_RULE);
    if (mode === 'signup') {
      if (!name || Array.from(name).length > 40) return setError('이름은 1~40자로 입력해 주세요.');
      return run(async () => {
        await auth.signup({ loginId: id, password, displayName: name });
        switchMode('login', true);
        setNotice('회원가입을 마쳤습니다. 방금 만든 아이디로 로그인해 주세요.');
      });
    }
    return run(async () => {
      const account = await auth.login({ loginId: id, password, remember });
      rememberChoice.set(remember);
      setAccount(account);
    });
  }

  const nameField = <Field label="이름">
    {(id) => <input id={id} required autoComplete="nickname" value={displayName} disabled={busy} onChange={(e) => setDisplayName(e.target.value)} />}
  </Field>;
  const idField = <Field label="아이디" hint={mode === 'signup' ? '영문 소문자와 숫자 3~32자' : undefined}>
    {(id) => <input id={id} required autoComplete="username" autoCapitalize="none" spellCheck={false} inputMode="email"
      value={loginId} disabled={busy} onChange={(e) => setLoginId(e.target.value)} />}
  </Field>;
  const pwLabel = mode === 'reset' ? '새 비밀번호' : '비밀번호';
  const pwField = <Field label={pwLabel} hint={mode === 'login' ? undefined : '6자 이상 · UTF-8 기준 최대 72바이트'}>
    {(id) => <PasswordInput id={id} value={password} onChange={setPassword} disabled={busy} autoComplete={mode === 'login' ? 'current-password' : 'new-password'} />}
  </Field>;

  const primary = { login: '로그인하기', signup: '회원가입하기', 'find-id': '아이디 찾기', reset: '비밀번호 바꾸기' }[mode];

  return <main className="auth-screen">
    <aside className="auth-brand" aria-hidden="true">
      <span className="auth-logo"><span className="mk"><i /><i /><i /></span>LET'S LATS</span>
      <div className="auth-brand-copy">
        <p className="auth-kicker">HVAC 설계 검토 플랫폼</p>
        <p className="auth-tagline">도면에서 SHD까지,<br />근거와 함께 확정합니다.</p>
      </div>
      {/* 단계 목록은 왼쪽, 건물 그림은 오른쪽에 겹쳐 놓아 세로 공간을 그림에 몰아준다 */}
      <div className="auth-stage">
        <ol className="auth-steps">
          <li><b>01</b>도면 · 문서 등록</li>
          <li><b>02</b>오류 중심 검토</li>
          <li><b>03</b>SHD 산출물</li>
        </ol>
        <AuthHero />
      </div>
      <small>LG AX SCHOOL · TEAM 03</small>
    </aside>

    <section className="auth-panel">
      <div className="auth-card" aria-labelledby="auth-title">
        <span className="auth-logo sm"><span className="mk"><i /><i /><i /></span>LET'S LATS</span>

        {(mode === 'find-id' || mode === 'reset') && (
          <button type="button" className="auth-back" disabled={busy} onClick={() => switchMode('login')}>← 로그인으로</button>
        )}
        <h1 id="auth-title">{TITLE[mode]}</h1>
        <p className="auth-lead">{LEAD[mode]}</p>

        {(mode === 'login' || mode === 'signup') && (
          <div className="auth-tabs" role="group" aria-label="계정 메뉴">
            <button type="button" aria-pressed={mode === 'login'} disabled={busy} onClick={() => switchMode('login')}>로그인</button>
            <button type="button" aria-pressed={mode === 'signup'} disabled={busy} onClick={() => switchMode('signup')}>회원가입</button>
          </div>
        )}

        {mode === 'find-id' && foundIds ? (
          <div className="auth-result" role="status">
            <p>일치하는 아이디 {foundIds.length}개를 찾았습니다.</p>
            <ul>{foundIds.map((id) => <li key={id} className="num">{id}</li>)}</ul>
            <small>개인정보 보호를 위해 아이디 일부를 가렸습니다.</small>
            <button type="button" className="btn b-pri auth-submit" onClick={() => switchMode('login')}>로그인하러 가기</button>
            <button type="button" className="auth-link" onClick={() => switchMode('reset')}>비밀번호도 잊으셨나요?</button>
          </div>
        ) : (
          <form className="auth-form" onSubmit={submit} noValidate>
            {mode !== 'login' && nameField}
            {mode !== 'find-id' && idField}
            {mode !== 'find-id' && pwField}
            {mode === 'reset' && <Field label="새 비밀번호 확인">
              {(id) => <PasswordInput id={id} value={confirm} onChange={setConfirm} disabled={busy} autoComplete="new-password" />}
            </Field>}

            {mode === 'login' && (
              <div className="auth-row">
                <label className="auth-check">
                  <input type="checkbox" checked={remember} disabled={busy} onChange={(e) => setRemember(e.target.checked)} />
                  로그인 상태 유지
                </label>
                <span className="auth-links">
                  <button type="button" className="auth-link" disabled={busy} onClick={() => switchMode('find-id')}>아이디 찾기</button>
                  <i aria-hidden="true" />
                  <button type="button" className="auth-link" disabled={busy} onClick={() => switchMode('reset')}>비밀번호 재설정</button>
                </span>
              </div>
            )}

            {error && <p className="auth-error" role="alert">{error}</p>}
            {notice && <p className="auth-notice" role="status">{notice}</p>}
            <button className="btn b-pri auth-submit" disabled={busy}>{busy ? <BusyLabel>처리 중</BusyLabel> : primary}</button>
          </form>
        )}

        {mock && mode === 'login' && (
          <p className="auth-demo">내 계정 <code>123</code> / <code>123456</code></p>
        )}
      </div>
    </section>
  </main>;
}
