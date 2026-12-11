import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../api/adapter';
import { ApiError, type Analysis, type ExportJob, type Project } from '../api/contracts';

const POLL = Number(import.meta.env.VITE_POLL_MS ?? 1500);

export const qk = {
  projects: ['projects'] as const,
  project: (id: string) => ['project', id] as const,
  /** 분석 하나(계통마다 따로 둔다). ['analysis', id]로 무효화하면 모든 계통이 다시 불린다 */
  analysis: (id: string, systemKey?: string | null) => (systemKey === undefined ? ['analysis', id] as const : ['analysis', id, systemKey ?? '-'] as const),
  export: (id: string) => ['export', id] as const,
  topology: (id: string) => ['topology', id] as const,
  background: (id: string) => ['background', id] as const,
};

/**
 * A04A 건축 배경. preview.hasBackground가 true일 때만, 분석 하나에 한 번 부른다(계통이 바뀌어도 같은 값).
 * 실패해도 알림 없이 배경만 빼고 그린다(배관과 장비는 이걸 기다리지 않는다)
 */
export const useBackground = (analysisId: string | null, enabled: boolean) =>
  useQuery({
    queryKey: qk.background(analysisId ?? '-'),
    queryFn: ({ signal }) => api.getBackground(analysisId!, signal),
    enabled: !!analysisId && enabled,
    staleTime: Infinity,
    retry: false,
    refetchOnWindowFocus: false,
  });

/** 배관 잇기 데이터(초안 API). 역할을 확정한 분석이 끝난 뒤에만 부른다. 서버에 아직 없으면 null */
export const useTopology = (analysisId: string | null, enabled = true) =>
  useQuery({
    queryKey: qk.topology(analysisId ?? '-'),
    queryFn: ({ signal }) => api.getTopology(analysisId!, signal),
    enabled: !!analysisId && enabled,
    staleTime: 60_000,
    retry: false,
  });

export const useProjects = () => useQuery({ queryKey: qk.projects, queryFn: () => api.listProjects() });

export const useProject = (id: string | null) =>
  useQuery({
    queryKey: qk.project(id ?? '-'),
    queryFn: () => api.getProject(id!),
    enabled: !!id,
    // 분석 진행 중이면 요약 상태도 갱신
    refetchInterval: (q) => (q.state.data && ['QUEUED', 'RUNNING'].includes((q.state.data as Project).state) ? POLL : false),
  });

/**
 * A04 폴링. 종료 상태(REVIEW · FAILED)에서 멈추고, 대상이 바뀌면 TanStack Query가 이전 요청을 취소합니다.
 * queryKey에 analysisId가 들어가므로 이전 분석의 늦은 응답이 최신 화면을 덮어쓰지 않습니다 (T16).
 */
export const useAnalysis = (analysisId: string | null, systemKey: string | null = null) =>
  useQuery({
    queryKey: qk.analysis(analysisId ?? '-', systemKey),
    queryFn: ({ signal }) => api.getAnalysis(analysisId!, signal, systemKey),
    enabled: !!analysisId,
    // 계통을 바꾸는 동안에는 이전 계통 화면을 그대로 두어 깜빡이지 않게 한다
    placeholderData: (prev) => (prev && (prev as Analysis).analysisId === analysisId ? prev : undefined),
    refetchInterval: (q) => {
      const d = q.state.data as Analysis | undefined;
      return d && (d.state === 'REVIEW' || d.state === 'FAILED') ? false : POLL;
    },
  });

/** A07 폴링. FAILED에서 멈추고 READY는 10분마다 다시 불러온다(내려받기 주소 유효시간 15분) */
export const useExportJob = (exportId: string | null) =>
  useQuery({
    queryKey: qk.export(exportId ?? '-'),
    queryFn: ({ signal }) => api.getExport(exportId!, signal),
    enabled: !!exportId,
    refetchInterval: (q) => {
      const d = q.state.data as ExportJob | undefined;
      if (d?.state === 'READY') return 10 * 60_000;
      return d?.state === 'FAILED' ? false : POLL;
    },
  });

/**
 * A05 저장. 응답은 새 reviewVersion뿐이라 저장 뒤 A04를 다시 불러온다(모든 계통).
 * 409면 다른 곳에서 먼저 고친 것이다: 다시 불러오기만 하고 자동으로 재시도하지 않는다.
 * current는 화면 동작을 계약 모양(값 전체)으로 바꿀 때 쓰는 지금 분석
 */
export function useSaveReviews(analysisId: string | null, current?: Analysis) {
  const qc = useQueryClient();
  const reload = () => {
    void qc.invalidateQueries({ queryKey: ['analysis', analysisId] });
    void qc.invalidateQueries({ queryKey: qk.projects });
  };
  return useMutation({
    mutationFn: (body: Parameters<typeof api.saveReviews>[1]) => api.saveReviews(analysisId!, body, current),
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey: ['analysis', analysisId] });
      void qc.invalidateQueries({ queryKey: qk.projects });
    },
    onError: (e) => {
      if (e instanceof ApiError && e.status === 409) reload();
    },
  });
}
