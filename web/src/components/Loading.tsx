import { useEffect, useState } from 'react';

/* 오래 걸리는 작업용 픽셀 격자 로더
 *  Drive — 사각 칸, 오른쪽으로 달리는 셰브런 물결 (650ms 주기라 물결 두 개가 늘 진행 중)
 *  Dots  — 같은 물결, 원형 칸
 *  Orbit — 격자 테두리를 도는 혜성
 * 반짝이는 문구와 경과 시간(고정폭 숫자)을 함께 보여 줍니다.
 * 동작 줄이기 설정이면 legacy.css 규칙으로 격자가 멈추고, 경과 시간은 계속 갑니다. */

const chevron = Array.from({ length: 9 }, (_, i) => (i % 3 + Math.abs(Math.floor(i / 3) - 1)) * 90);
const ORBIT_ORDER = [0, 1, 2, 5, 8, 7, 6, 3];
const orbit = Array.from({ length: 9 }, (_, i) => {
  const k = ORBIT_ORDER.indexOf(i);
  return k === -1 ? null : k * 110;
});

export type LoaderVariant = 'Drive' | 'Dots' | 'Orbit';
const PATTERNS: Record<LoaderVariant, { delays: (number | null)[]; dur: number; round: boolean }> = {
  Drive: { delays: chevron, dur: 650, round: false },
  Dots: { delays: chevron, dur: 650, round: true },
  Orbit: { delays: orbit, dur: 950, round: false },
};

/** 격자만 (버튼 안 등 좁은 자리) */
export function LoaderGrid({ variant = 'Drive' }: { variant?: LoaderVariant }) {
  const { delays, dur, round } = PATTERNS[variant];
  return (
    <span aria-hidden className={`ld-grid${round ? ' round' : ''}`}>
      {delays.map((delay, i) => (
        <span
          key={i}
          style={delay === null
            ? { opacity: 0.07 }
            : { animation: `ld-pixel ${dur}ms ease-in-out ${delay}ms infinite` }}
        />
      ))}
    </span>
  );
}

function useElapsed() {
  const [ds, setDs] = useState(0);
  useEffect(() => {
    const t = setInterval(() => setDs((d) => d + 1), 100);
    return () => clearInterval(t);
  }, []);
  const total = ds / 10;
  return total < 60 ? `${total.toFixed(1)}s` : `${Math.floor(total / 60)}m ${(total % 60).toFixed(1)}s`;
}

/** 격자 + 반짝이는 문구 + 경과 시간 */
export function Loading({ label = '불러오는 중', variant = 'Drive', timer = true, hint }: {
  label?: string; variant?: LoaderVariant; timer?: boolean; hint?: string;
}) {
  return (
    <div role="status" aria-live="polite" className="ld">
      <span className="ld-row">
        <LoaderGrid variant={variant} />
        <span className="ld-label">{label}</span>
        {timer && <Elapsed />}
      </span>
      {hint && <span className="ld-hint">{hint}</span>}
    </div>
  );
}

function Elapsed() {
  return <span className="ld-time" aria-hidden>{useElapsed()}</span>;
}

/** 화면 한가운데를 차지하는 대기 카드 (분석 · 출력처럼 서버 작업을 기다릴 때) */
export function LoadingPanel(props: Parameters<typeof Loading>[0]) {
  return <div className="card ld-panel"><Loading {...props} /></div>;
}

/** 서버 분석 단계 → 로딩 문구 */
export const STAGE_LABEL: Record<string, string> = {
  QUEUED: '대기열에서 순서 기다리는', CONVERTING: 'DWG → DXF 변환', EXTRACTING: '레이어 · 개체 추출',
  LAYER_ROLES: '레이어 정리', SYSTEM_REVIEW: '계통 분석',
};

/** 진행 중인 버튼 내용: 격자 + 문구 */
export function BusyLabel({ children }: { children: string }) {
  return <><LoaderGrid />{children}</>;
}
