import type { FloorRegion, Point } from '../api/contracts';

export const UNKNOWN_FLOOR = '층 확인 필요';

// 외곽선 위의 점도 영역에 포함하며 겹친 영역은 층을 확정하지 않는다.
export function regionAt(regions: FloorRegion[], [x, y]: Point): FloorRegion | undefined {
  const hits = regions.filter(({ outline }) => {
    let inside = false;
    for (let i = 0, j = outline.length - 1; i < outline.length; j = i++) {
      const [a, b] = outline[j], [c, d] = outline[i];
      const dx = c - a, dy = d - b;
      const len = Math.hypot(dx, dy);
      if (len > 0 && Math.abs(dx * (y - b) - dy * (x - a)) / len < 0.001 &&
        (x - a) * (x - c) + (y - b) * (y - d) <= 0) return true;
      if ((b > y) !== (d > y) && x < (c - a) * (y - b) / (d - b) + a) inside = !inside;
    }
    return inside;
  });
  return hits.length === 1 && hits[0].purpose !== 'UNKNOWN' ? hits[0] : undefined;
}

export const floorMatches = (regions: FloorRegion[], selected: string, points: Point[]) =>
  selected === 'all' || points.some(p => (regionAt(regions, p)?.id ?? 'unknown') === selected);

export const pointBounds = (points: Point[]) => {
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const [x,y] of points) {
    minX = Math.min(minX,x);
    minY = Math.min(minY,y);
    maxX = Math.max(maxX,x);
    maxY = Math.max(maxY,y);
  }
  return [minX,minY,maxX,maxY] as const;
};
