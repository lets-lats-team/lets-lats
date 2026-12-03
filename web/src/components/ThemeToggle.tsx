import { THEME_LABEL, useTheme } from '../lib/theme';

/** 라이트 ↔ 다크를 바꾸는 버튼. 지금 화면이 라이트면 해, 다크면 달을 보인다. 고르기 전에는 기기 설정을 따른다 */
export function ThemeToggle({ className = 'themeb' }: { className?: string }) {
  const { resolved, toggle } = useTheme();
  const next = resolved === 'dark' ? 'light' : 'dark';
  return (
    <button type="button" className={className} onClick={toggle}
      aria-label={`화면 테마: ${THEME_LABEL[resolved]}. 누르면 ${THEME_LABEL[next]}`} title={`테마 · ${THEME_LABEL[resolved]} (누르면 ${THEME_LABEL[next]})`}>
      {resolved === 'dark' ? (
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z" /></svg>
      ) : (
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden><circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" /></svg>
      )}
    </button>
  );
}
