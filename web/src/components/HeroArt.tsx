/**
 * "도면에서 LATS까지" 배너 그림. 건물 단면에 옥상 실외기 → 입상관 → 층별 분기 → 실내기가 이어지는 개념도.
 * 실제 현장이 아니라는 표시를 붙인다 (지침: 가상 값과 실제 값을 구분).
 */
export function HeroArt({ className = 'hero-art' }: { className?: string }) {
  const floors = [70, 118, 166];
  return (
    <svg className={className} viewBox="0 0 240 200" role="img" aria-label="개념 시각화: 옥상 실외기에서 입상관과 분기를 거쳐 층별 실내기로 이어지는 냉매 배관">
      <rect x="40" y="46" width="186" height="146" rx="6" className="ha-bldg" />
      {floors.map((y) => <line key={y} x1="40" y1={y + 26} x2="226" y2={y + 26} className="ha-slab" />)}
      {/* 옥상 실외기 */}
      <rect x="182" y="16" width="38" height="26" rx="4" className="ha-ou" />
      <circle cx="194" cy="29" r="7" className="ha-fan" /><circle cx="210" cy="29" r="7" className="ha-fan" />
      <text x="201" y="11" textAnchor="middle" className="ha-tag">실외기</text>
      {/* 입상관 */}
      <path d="M201 42V180" className="ha-riser" />
      {floors.map((y, f) => (
        <g key={y}>
          <path d={`M201 ${y + 12}H62`} className="ha-pipe" style={{ animationDelay: `${f * 0.25}s` }} />
          <circle cx="201" cy={y + 12} r="3.4" className="ha-br" />
          {[78, 118, 158].map((x) => (
            <g key={x}>
              <path d={`M${x} ${y + 12}V${y + 2}`} className="ha-pipe" />
              <rect x={x - 12} y={y - 8} width="24" height="10" rx="2" className="ha-idu" />
            </g>
          ))}
          <text x="48" y={y + 5} className="ha-fl">{3 - f}F</text>
        </g>
      ))}
      {/* LATS 문서 카드 */}
      <g transform="translate(6 120)">
        <rect width="54" height="66" rx="6" className="ha-doc" />
        <text x="27" y="17" textAnchor="middle" className="ha-doc-t">.SHD</text>
        {[28, 38, 48].map((y, i) => <rect key={y} x="9" y={y} width={[36, 28, 32][i]} height="4" rx="2" className="ha-doc-l" />)}
        <path d="M36 54l5 5 9-10" className="ha-ok" />
      </g>
      <text x="236" y="198" textAnchor="end" className="ha-note">개념 시각화</text>
    </svg>
  );
}
