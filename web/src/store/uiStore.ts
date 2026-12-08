import { create } from 'zustand';
import { persist } from 'zustand/middleware';

export type ToastKind = 'ok' | 'info';

/**
 * 클라이언트 전용 UI 상태 (Zustand).
 * 서버 데이터(작업 · 분석 · 출력)는 TanStack Query가 관리하고 여기에는 두지 않습니다.
 */
/** 마지막으로 보던 작업 화면. 사용자마다 따로 기억한다 */
export interface LastWork { view: string; projectId: string; at: string }

interface UiState {
  currentProjectId: string | null;
  /** 분석마다 고른 계통(systemKey). 도면 · 요약 · 배관 상세표 · 산출물이 함께 쓴다 */
  systemOf: Record<string, string>;
  setSystem: (analysisId: string, systemKey: string) => void;
  selectedItemId: string | null;
  railCollapsed: boolean;
  guideClosed: Record<string, boolean>;
  /** 작업 등록 폼에 저장하지 않은 변경이 있는지 */
  dirty: boolean;
  /** ok: 저장 · 확정 · 삭제처럼 해낸 일(앞에 초록 체크). info: 그 밖의 안내 · 실패 */
  toast: { id: number; text: string; kind: ToastKind } | null;
  /** userId → 마지막 작업 화면 (랜딩의 [내 작업]이 여기로 이동) */
  lastWork: Record<string, LastWork>;

  setProject: (id: string | null) => void;
  select: (itemId: string | null) => void;
  toggleRail: () => void;
  setGuide: (view: string, closed: boolean) => void;
  setDirty: (d: boolean) => void;
  /** 알림. 해낸 일이면 kind를 'ok'로 넘긴다(기본 info) */
  notify: (text: string, kind?: ToastKind) => void;
  setLastWork: (userKey: string, work: LastWork) => void;
  /** 지운 작업을 열린 작업과 [이어서 할 작업]에서 뺀다 */
  forgetProject: (projectId: string) => void;
}

export const useUi = create<UiState>()(
  persist(
    (set) => ({
      currentProjectId: null,
      selectedItemId: null,
      railCollapsed: false,
      guideClosed: {},
      dirty: false,
      toast: null,
      lastWork: {},
      setProject: (id) => set({ currentProjectId: id, selectedItemId: null, dirty: false }),
      systemOf: {},
      setSystem: (analysisId, systemKey) => set((s) => ({ systemOf: { ...s.systemOf, [analysisId]: systemKey }, selectedItemId: null })),
      select: (itemId) => set({ selectedItemId: itemId }),
      toggleRail: () => set((s) => ({ railCollapsed: !s.railCollapsed })),
      setGuide: (view, closed) => set((s) => ({ guideClosed: { ...s.guideClosed, [view]: closed } })),
      setDirty: (dirty) => set({ dirty }),
      notify: (text, kind = 'info') => set({ toast: { id: Date.now(), text, kind } }),
      setLastWork: (userKey, work) => set((s) => ({ lastWork: { ...s.lastWork, [userKey]: work } })),
      forgetProject: (projectId) => set((s) => ({
        currentProjectId: s.currentProjectId === projectId ? null : s.currentProjectId,
        selectedItemId: s.currentProjectId === projectId ? null : s.selectedItemId,
        lastWork: Object.fromEntries(Object.entries(s.lastWork).filter(([, w]) => w.projectId !== projectId)),
      })),
    }),
    {
      name: 'letslats-ui',
      partialize: (s) => ({ currentProjectId: s.currentProjectId, railCollapsed: s.railCollapsed, guideClosed: s.guideClosed, lastWork: s.lastWork, systemOf: s.systemOf }),
    },
  ),
);
