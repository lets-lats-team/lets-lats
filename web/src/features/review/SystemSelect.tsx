import type { Analysis } from '../../api/contracts';
import { currentSystem } from '../../lib/system';
import { useUi } from '../../store/uiStore';

/** 계통 고르기. 고르면 A04를 그 계통으로 다시 불러오고 도면 · 요약 · 배관 상세표 · 산출물이 함께 바뀐다 */
export function SystemSelect({ a, compact = false }: { a: Analysis; compact?: boolean }) {
  const setSystem = useUi((s) => s.setSystem);
  const cur = currentSystem(a);
  if (!a.systems.length) return null;
  return (
    <select value={cur?.systemId ?? ''} onChange={(e) => setSystem(a.analysisId, e.target.value)} aria-label="계통 선택"
      style={compact ? { maxWidth: '100%' } : { width: 'auto', maxWidth: '100%', padding: '6px 10px', fontWeight: 700 }}>
      {a.systems.map((s) => (
        <option key={s.systemId} value={s.systemId}>
          {s.name}{s.floorNames && s.floorNames.length > 1 ? ` (${s.floorNames.join(', ')})` : ''} · {s.segmentCount}구간 · 실내기 {s.indoorCount}{s.shdRequiredUnconfirmedCount != null ? ` · 남은 필수 ${s.shdRequiredUnconfirmedCount}` : ''}
        </option>
      ))}
    </select>
  );
}
