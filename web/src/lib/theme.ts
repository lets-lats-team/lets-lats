import { create } from 'zustand';

/**
 * 화면 테마. 기본은 기기 설정(system)을 따르고, 사용자가 고르면 그 값을 기억한다.
 * <html data-theme="light|dark">로 CSS 토큰을 바꾼다 (styles/app.css의 [data-theme='dark']).
 * 첫 칠하기 전에 index.html의 작은 스크립트가 같은 규칙으로 먼저 정해 깜빡임을 막는다.
 */
export type ThemeMode = 'system' | 'light' | 'dark';
const KEY = 'letslats-theme';
const media = typeof matchMedia === 'function' ? matchMedia('(prefers-color-scheme: dark)') : null;

function read(): ThemeMode {
  try {
    const v = localStorage.getItem(KEY);
    return v === 'light' || v === 'dark' ? v : 'system';
  } catch {
    return 'system';
  }
}

const resolve = (m: ThemeMode): 'light' | 'dark' => (m === 'system' ? (media?.matches ? 'dark' : 'light') : m);

/** 랜딩은 다크 모드 없이 언제나 라이트로 보인다. 작업 화면으로 가면 고른 테마로 돌아간다 */
let lightOnly = false;

function paint(m: ThemeMode) {
  const t = lightOnly ? 'light' : resolve(m);
  document.documentElement.dataset.theme = t;
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', t === 'dark' ? '#121417' : '#ffffff');
}

interface ThemeState { mode: ThemeMode; resolved: 'light' | 'dark'; set: (m: ThemeMode) => void; toggle: () => void }

export const useTheme = create<ThemeState>((set, get) => ({
  mode: read(),
  resolved: resolve(read()),
  set: (mode) => {
    try {
      if (mode === 'system') localStorage.removeItem(KEY);
      else localStorage.setItem(KEY, mode);
    } catch { /* 저장 불가 환경이면 이번 화면에만 적용 */ }
    paint(mode);
    set({ mode, resolved: resolve(mode) });
  },
  /** 지금 보이는 테마의 반대로 바꾼다(라이트 ↔ 다크) */
  toggle: () => get().set(get().resolved === 'dark' ? 'light' : 'dark'),
}));

export function initTheme() {
  paint(useTheme.getState().mode);
  media?.addEventListener('change', () => {
    const { mode } = useTheme.getState();
    if (mode === 'system') {
      paint(mode);
      useTheme.setState({ resolved: resolve(mode) });
    }
  });
}

/** 랜딩에 들어오고 나갈 때 부른다 */
export function setLightOnly(on: boolean) {
  lightOnly = on;
  paint(useTheme.getState().mode);
}

export const THEME_LABEL: Record<ThemeMode, string> = { system: '기기 설정', light: '라이트', dark: '다크' };
