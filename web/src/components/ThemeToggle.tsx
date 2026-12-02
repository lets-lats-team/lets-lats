import { THEME_LABEL, useTheme } from '../lib/theme';

/** 기기 설정 → 라이트 → 다크 순서로 바꾸는 버튼. 현재 모드를 아이콘과 이름(title · aria)으로 알린다 */
export function ThemeToggle({ className = 'themeb' }: { className?: string }) {
  const { mode, cycle } = useTheme();
  const next = ({ system: 'light', light: 'dark', dark: 'system' } as const)[mode];
  return (
    <button type="button" className={className} onClick={cycle}
      aria-label={`화면 테마: ${THEME_LABEL[mode]}. 누르면 ${THEME_LABEL[next]}`} title={`테마 · ${THEME_LABEL[mode]} (누르면 ${THEME_LABEL[next]})`}>
      {mode === 'dark' ? (
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z" /></svg>
      ) : mode === 'light' ? (
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden><circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" /></svg>
      ) : (
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden><rect x="3" y="4" width="18" height="12" rx="2" /><path d="M8 20h8M12 16v4" /><path d="M12 7v6a3 3 0 0 0 0-6z" fill="currentColor" /></svg>
      )}
    </button>
  );
}
