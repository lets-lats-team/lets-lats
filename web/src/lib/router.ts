import { useMemo, useSyncExternalStore } from 'react';

/**
 * 기존 웹사이트와 같은 해시 URL을 유지합니다 (#projects, #register, #review …).
 * 작업별 URL: #review?p=<projectId>  — 새로고침 · 뒤로 가기 시 같은 작업으로 복원됩니다.
 */
export const VIEWS = ['projects', 'register', 'layers', 'summary', 'review', 'values', 'link', 'table', 'compare', 'exports', 'account'] as const;
export type View = (typeof VIEWS)[number];
/** 작업 단계 순서([뒤로] 버튼용). 내 정보(account)는 단계가 아니라 빠진다 */
export const ORDER: View[] = ['projects', 'register', 'layers', 'review', 'values', 'table', 'summary', 'compare', 'exports'];
/** 작업(projectId)과 묶이는 화면. 배관 잇기(link)는 단계가 아니라 계통 · 도면에서 들어간다 */
export const WORK_VIEWS: View[] = [...ORDER, 'link'];

export interface Route { view: View | null; section: string; projectId: string | null }

export function parseHash(hash = location.hash): Route {
  const h = hash.replace(/^#/, '');
  const [path, query] = h.split('?');
  const p = new URLSearchParams(query ?? '').get('p');
  const view = (VIEWS as readonly string[]).includes(path) ? (path as View) : null;
  return { view, section: view ? '' : path || 'top', projectId: p };
}

export function go(view: View | string, projectId?: string | null, system?: string) {
  location.hash = projectId ? `${view}?p=${encodeURIComponent(projectId)}${system ? `&system=${encodeURIComponent(system)}` : ''}` : view;
}

function subscribeHash(onChange: () => void) {
  addEventListener('hashchange', onChange);
  return () => removeEventListener('hashchange', onChange);
}

const readHash = () => location.hash;

export function useRoute(): Route {
  const hash = useSyncExternalStore(subscribeHash, readHash);
  return useMemo(() => parseHash(hash), [hash]);
}

export const VIEW_LABEL: Record<View, string> = {
  projects: '내 작업', register: '작업 등록', layers: '레이어 역할', summary: '오류 · 보류 · 확정', review: '계통 · 도면', values: 'SHD 값 확인', link: '배관 잇기', table: '배관 상세표', compare: '문서 대조', exports: '산출물', account: '내 정보',
};
