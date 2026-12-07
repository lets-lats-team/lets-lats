import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import { safeStorage } from '../lib/util';

/**
 * 휴지통. 서버에는 되돌리기 API가 없으므로 먼저 화면에서만 빼 두고(되돌릴 수 있음),
 * [영구 삭제]를 눌러야 A16으로 서버에서 지운다. 레이어는 도면에서 나온 목록이라 서버에서 지우지 않고
 * 목록에서만 빼며 역할은 해당 없음(UNKNOWN)으로 보낸다.
 */
export interface TrashedProject { projectId: string; name: string; at: string }

interface TrashState {
  /** 계정(userKey)별 휴지통에 넣은 작업 */
  projects: Record<string, TrashedProject[]>;
  /** 작업(projectId)별 목록에서 지운 레이어 이름 */
  layers: Record<string, string[]>;
  trashProject: (userKey: string, p: { projectId: string; name: string }) => void;
  /** 휴지통에서 빼기(되돌리기와 영구 삭제 뒤에 쓴다) */
  untrashProject: (userKey: string, projectId: string) => void;
  hideLayers: (projectId: string, names: string[]) => void;
  restoreLayers: (projectId: string, names: string[]) => void;
}

/** 이 저장소가 생기기 전에 레이어 화면이 쓰던 키. 처음 한 번 옮겨 온다 */
const legacyHidden = safeStorage<Record<string, string[]>>('letslats-hidden-layers', {});

export const useTrash = create<TrashState>()(
  persist(
    (set) => ({
      projects: {},
      layers: legacyHidden.get(),
      trashProject: (userKey, p) => set((s) => ({
        projects: {
          ...s.projects,
          [userKey]: [{ projectId: p.projectId, name: p.name, at: new Date().toISOString() }, ...(s.projects[userKey] ?? []).filter((x) => x.projectId !== p.projectId)],
        },
      })),
      untrashProject: (userKey, projectId) => set((s) => ({
        projects: { ...s.projects, [userKey]: (s.projects[userKey] ?? []).filter((x) => x.projectId !== projectId) },
      })),
      hideLayers: (projectId, names) => set((s) => ({
        layers: { ...s.layers, [projectId]: [...new Set([...(s.layers[projectId] ?? []), ...names])] },
      })),
      restoreLayers: (projectId, names) => set((s) => ({
        layers: { ...s.layers, [projectId]: (s.layers[projectId] ?? []).filter((n) => !names.includes(n)) },
      })),
    }),
    { name: 'letslats-trash' },
  ),
);

const NONE: never[] = [];
export const useTrashedProjects = (userKey: string) => useTrash((s) => s.projects[userKey] ?? NONE);
export const useHiddenLayers = (projectId: string | null) => useTrash((s) => (projectId ? s.layers[projectId] ?? NONE : NONE));
