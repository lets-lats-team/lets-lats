import type { FloorRegion } from '../api/contracts';
import { UNKNOWN_FLOOR } from '../lib/floors';
import { useEffect, useRef } from 'react';

export function FloorPicker({ regions, selected, unknown, onChange }: {
  regions: FloorRegion[]; selected: string; unknown: boolean; onChange: (id: string) => void;
}) {
  const group = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const bar = group.current;
    const button = bar?.querySelector<HTMLElement>('[aria-pressed="true"]');
    if (!bar || !button) return;
    if (button.offsetLeft < bar.scrollLeft) bar.scrollLeft = button.offsetLeft;
    else if (button.offsetLeft + button.offsetWidth > bar.scrollLeft + bar.clientWidth) {
      bar.scrollLeft = button.offsetLeft + button.offsetWidth - bar.clientWidth;
    }
  }, [selected, regions]);
  if (!regions.length) return null;
  const choices = [{ id: 'all', label: '전체' }, ...regions.filter(r => r.purpose !== 'UNKNOWN'),
    ...(unknown ? [{ id: 'unknown', label: UNKNOWN_FLOOR }] : [])];
  return <div ref={group} className="floor-picker" role="group" aria-label="도면 층 선택">
    {choices.map(r => <button type="button" className="btn b-sec sm" aria-pressed={selected === r.id}
      key={r.id} onClick={() => onChange(r.id)}>
      {r.label}{'indoorCount' in r && r.indoorCount != null &&
        <span className="floor-count"> 실내기 {r.indoorCount}대, 실외기 {r.outdoorCount ?? 0}대</span>}
    </button>)}
  </div>;
}
