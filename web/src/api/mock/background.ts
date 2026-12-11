import type { PreviewBackground, ViewFit } from '../contracts';

/**
 * Mock A04A 건축 배경. 실제 서버처럼 좌표는 mm, y 위쪽이다.
 * Mock 노드는 이미 뷰어 좌표(1000 × 700, y 아래쪽)라서 뷰어 y를 뒤집어 y 위쪽으로 둔다(MOCK_VIEW_FIT으로 다시 뒤집으면 같은 자리).
 * 방 이름은 기본 샘플 도면에만 있다(다른 도면은 방 이름 레이어가 없는 경우를 보인다)
 */
export const MOCK_VIEW_FIT: ViewFit = { minX: 0, maxY: 700, k: 1, ox: 0, oy: 0 };

const up = (x: number, y: number): [number, number] => [x, 700 - y];
const line = (a: number, b: number, c: number, d: number) => [up(a, b), up(c, d)];

export function mockBackground(withRooms: boolean): PreviewBackground {
  const polylines = [
    // 바깥 벽
    [up(40, 40), up(960, 40), up(960, 660), up(40, 660), up(40, 40)],
    // 복도
    line(40, 330, 960, 330),
    line(40, 400, 960, 400),
    // 방 벽
    ...[230, 420, 610, 780].map((x) => line(x, 40, x, 330)),
    ...[260, 470, 700].map((x) => line(x, 400, x, 660)),
  ];
  const rooms: [number, number, string][] = withRooms
    ? [[135, 90, '강의실 501'], [325, 90, '강의실 502'], [515, 90, '강의실 503'], [695, 90, '연구실 504'], [870, 90, '연구실 505'], [150, 620, '강의실 506'], [365, 620, '세미나실'], [585, 620, '강의실 508'], [830, 620, '강의실 509']]
    : [];
  return { polylines, rooms: rooms.map(([x, y, text]) => { const [ux, uy] = up(x, y); return { text, x: ux, y: uy }; }) };
}
