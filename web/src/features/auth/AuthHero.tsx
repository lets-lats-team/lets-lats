/* 로그인 왼쪽 패널 장식: 건물 입면이 그려지고, 냉매 배관에 흐름이 돌고, 스캔선이 지나가며 실내기를 검출한다.
   스캔 주기(SCAN_S)와 검출 박스 지연은 같은 좌표계(y 20→440)로 맞춘다. */
import type { CSSProperties } from 'react';

const SCAN_S = 6;
const SCAN_FROM = 20;
const SCAN_TO = 440;
const scanDelay = (y: number) => `${(((y - SCAN_FROM) / (SCAN_TO - SCAN_FROM)) * SCAN_S).toFixed(2)}s`;

const TOWER_FLOORS = [96, 132, 168, 204, 240, 276, 312, 348, 384];
const TOWER_MULLIONS = [236, 272, 308, 344];
const WING_FLOORS = [276, 312, 348, 384];
const WING_MULLIONS = [420, 460];

// 층별 냉매 분기: y, 끝 x, 실내기 x 목록
const BRANCHES: { y: number; end: number; units: number[] }[] = [
  { y: 114, end: 366, units: [262, 330] },
  { y: 186, end: 366, units: [262, 330] },
  { y: 258, end: 366, units: [262, 330] },
  { y: 330, end: 488, units: [262, 330, 430, 474] },
];

// 스캔선이 지나갈 때 켜지는 검출 박스
const DETECTIONS = [
  { x: 330, y: 186, label: 'IDU-07' },
  { x: 262, y: 258, label: 'BR-04' },
  { x: 474, y: 330, label: 'IDU-12' },
];

const draw = (i: number): CSSProperties => ({ ['--d' as string]: `${(i * 0.05).toFixed(2)}s` });

export function AuthHero() {
  return (
    <svg className="auth-hero" viewBox="150 20 410 440" preserveAspectRatio="xMaxYMax meet" aria-hidden="true" focusable="false">
      <defs>
        <linearGradient id="ah-scan" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#FF4D8A" stopOpacity="0" />
          <stop offset="1" stopColor="#FF4D8A" stopOpacity=".14" />
        </linearGradient>
        <linearGradient id="ah-fade" x1="0" y1="0" x2="0" y2="1">
          <stop offset=".55" stopColor="#fff" />
          <stop offset="1" stopColor="#fff" stopOpacity=".15" />
        </linearGradient>
        <mask id="ah-mask"><rect width="560" height="460" fill="url(#ah-fade)" /></mask>
        <clipPath id="ah-clip"><rect x="0" y="0" width="560" height="440" /></clipPath>
      </defs>

      <g className="ah-float" mask="url(#ah-mask)">
        {/* 건물 입면: 선이 차례로 그려진다 */}
        <g className="ah-lines">
          <path pathLength={1} style={draw(0)} className="ah-strong" d="M200 420V60H380V420" />
          <path pathLength={1} style={draw(1)} className="ah-strong" d="M190 60H390M190 54H390" />
          <path pathLength={1} style={draw(2)} className="ah-strong" d="M380 240H500V420" />
          <path pathLength={1} style={draw(3)} className="ah-strong" d="M372 240H508" />
          <path pathLength={1} style={draw(4)} className="ah-strong" d="M30 420H530" />
          {TOWER_FLOORS.map((y, i) => <path key={'tf' + y} pathLength={1} style={draw(5 + i)} d={`M200 ${y}H380`} />)}
          {WING_FLOORS.map((y, i) => <path key={'wf' + y} pathLength={1} style={draw(8 + i)} d={`M380 ${y}H500`} />)}
          {TOWER_MULLIONS.map((x, i) => <path key={'tm' + x} pathLength={1} style={draw(12 + i)} className="ah-faint" d={`M${x} 60V420`} />)}
          {WING_MULLIONS.map((x, i) => <path key={'wm' + x} pathLength={1} style={draw(15 + i)} className="ah-faint" d={`M${x} 240V420`} />)}
          {/* 치수선 */}
          <path pathLength={1} style={draw(18)} className="ah-faint" d="M168 60V420M162 60H174M162 420H174" />
          <path pathLength={1} style={draw(19)} className="ah-faint" d="M200 440H500M200 434V446M500 434V446" />
          {/* 옥상 실외기 */}
          <path pathLength={1} style={draw(20)} className="ah-strong" d="M222 54V34H262V54M276 54V34H316V54" />
          <circle cx="242" cy="44" r="6" pathLength={1} style={draw(21)} />
          <circle cx="296" cy="44" r="6" pathLength={1} style={draw(21)} />
        </g>

        {/* 냉매 배관: 바탕선 + 흐르는 점선 */}
        <g className="ah-pipes">
          <path className="ah-pipe-base" d={`M242 54V66H214V${BRANCHES[BRANCHES.length - 1].y}`} />
          <path className="ah-pipe-flow" d={`M242 54V66H214V${BRANCHES[BRANCHES.length - 1].y}`} />
          {BRANCHES.map((b) => (
            <g key={b.y}>
              <path className="ah-pipe-base" d={`M214 ${b.y}H${b.end}`} />
              <path className="ah-pipe-flow" d={`M214 ${b.y}H${b.end}`} />
              <rect className="ah-node" x={208} y={b.y - 6} width={12} height={12} transform={`rotate(45 214 ${b.y})`} />
              {b.units.map((x) => <rect key={x} className="ah-unit" x={x - 11} y={b.y + 5} width={22} height={11} rx={2} />)}
            </g>
          ))}
        </g>
      </g>

      {/* 스캔선 */}
      <g clipPath="url(#ah-clip)">
        <g className="ah-scan" style={{ ['--scan' as string]: `${SCAN_S}s`, ['--from' as string]: `${SCAN_FROM}px`, ['--to' as string]: `${SCAN_TO}px` }}>
          <rect x="20" y="-60" width="520" height="60" fill="url(#ah-scan)" />
          <rect x="20" y="-1" width="520" height="1.5" fill="#FF4D8A" />
        </g>
      </g>

      {/* 검출 박스 */}
      {DETECTIONS.map((d) => (
        <g key={d.label} className="ah-detect" style={{ animationDuration: `${SCAN_S}s`, animationDelay: scanDelay(d.y) }}>
          <path d={`M${d.x - 20} ${d.y - 6}v-8h8M${d.x + 12} ${d.y - 14}h8v8M${d.x + 20} ${d.y + 16}v8h-8M${d.x - 12} ${d.y + 24}h-8v-8`} />
          <g transform={`translate(${d.x + 24} ${d.y - 22})`}>
            <rect width="58" height="18" rx="4" />
            <text x="8" y="12.5">{d.label} ✓</text>
          </g>
        </g>
      ))}
    </svg>
  );
}
