import { useSession } from '../api/session';
import { useUi, type LastWork } from '../store/uiStore';

/** 로그인 기능이 꺼진 실제 API 모드(시드 사용자)에서 쓰는 키 */
const ANON = 'anon';

export function useUserKey() {
  return useSession((s) => s.account?.userId ?? ANON);
}

/** 마지막으로 보던 작업 화면. 없으면 null */
export function useLastWork(): LastWork | null {
  const key = useUserKey();
  return useUi((s) => s.lastWork[key] ?? null);
}

/** [내 작업] 링크: 마지막 작업 화면으로, 없으면 작업 목록으로 */
export function useResumeHref() {
  const w = useLastWork();
  return w ? `#${w.view}?p=${encodeURIComponent(w.projectId)}` : '#projects';
}
