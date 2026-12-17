import { useEffect, useRef, useState } from 'react';
import { api } from '../../api/adapter';
import type { ExportJob } from '../../api/contracts';
import type { compareShdx, ComparisonRow } from '../../lib/shdx';
import { close } from '../../lib/shdxValues';
import './shdx.css';

const sources: Record<string, string> = {
  LABEL: '도면 표기', LEGEND: '범례', ATTRIBUTE: '블록 속성', XDATA: '확장 데이터', CONFLICT: '근거 충돌',
};

function verdict(value: ComparisonRow['drawing'], checked: ComparisonRow['checked']) {
  if (value == null || checked == null) return '확인 불가';
  if (typeof value === 'number' && typeof checked === 'number') return close(value, checked) ? '일치' : '차이';
  return value === checked ? '일치' : '차이';
}

function Value({ value, checked }: { value: ComparisonRow['drawing']; checked: ComparisonRow['checked'] }) {
  const status = verdict(value, checked);
  return <span className={status === '차이' ? 'shdx-diff' : undefined}>{status}</span>;
}

function Result({ rows, warnings, checks }: ReturnType<typeof compareShdx>) {
  const [all, setAll] = useState(false);
  const differences = rows.filter(r => verdict(r.drawing, r.checked) === '차이' || verdict(r.confirmed, r.checked) === '차이');
  const missing = rows.filter(r => r.drawing == null || r.checked == null).length;
  const visible = all || !differences.length ? rows : differences;
  const attention = checks.filter(c => c.status === '확인 필요').map(c => c.label);
  return <>
    {warnings.length ? <aside className="shdx-warning">
      <b>실내기 전기 사양 확인</b>
      <ul>{warnings.map((w, i) => <li key={i}>{w}</li>)}</ul>
      값이 없거나 0이면 LATS에서 해당 실내기의 속성을 열고 값 변경 없이 확인을 누르세요. 정격과 다르면 모델과 전원을 확인하세요. 시스템체크 후 다시 내보내면 관경이 바뀔 수 있습니다.
    </aside> : null}
    <section className="shdx-checks" aria-label="카탈로그 기준 대조">
      <b>카탈로그 기준 대조</b>
      {attention.length > 0 && <p className="shdx-diff">확인 필요 항목은 {attention.join(', ')}입니다.</p>}
      <p>관경은 액관/가스관 순서입니다. 분지관은 입구와 두 출구의 직접 접속 규격만 비교합니다. 현장 적합성과 추가 부속은 별도 확인이 필요합니다.</p>
      <dl tabIndex={0}>{checks.map(({ label, value, status, detail }) => <div key={label}>
        <dt>{label}</dt>
        <dd><strong>{value}</strong> <span className={status === '확인 필요' || status === '미확인' ? 'shdx-diff' : undefined}>{status}</span>
          {detail && <small>{detail}</small>}
        </dd>
      </div>)}</dl>
    </section>
    <div role="status">총 {rows.length}항목 중 <b>차이 {differences.length}건</b> / 도면 대조 불가 {missing}건</div>
    {differences.length > 0 && differences.length < rows.length &&
      <button className="btn b-ghost sm" onClick={() => setAll(!all)}>{all ? '차이만 보기' : '전체 항목 보기'}</button>}
    <div className="shdx-list" role="region" aria-label="배관 규격 대조 결과" tabIndex={0}>
      {visible.map(r => <div key={r.segment + r.label} className="shdx-item">
        <b>{r.segment} / {r.label}{r.label === '분지관' ? '' : ' (mm)'}</b>
        <div className="shdx-values">
          <div>도면<strong>{r.drawing ?? '미확인'}</strong>
            <Value value={r.drawing} checked={r.checked} /><small>{sources[r.source ?? ''] ?? '근거 없음'}</small></div>
          {r.label !== '분지관' && <div>검토 확정<strong>{r.confirmed ?? '미확정'}</strong>
            <Value value={r.confirmed} checked={r.checked} /></div>}
          <div>검사 후<strong>{r.checked ?? '미확인'}</strong></div>
        </div>
      </div>)}
    </div>
  </>;
}

export function ShdxComparison({ job }: { job: ExportJob }) {
  const active = useRef<AbortController | null>(null);
  const [result, setResult] = useState<ReturnType<typeof compareShdx>>();
  const [message, setMessage] = useState('');
  const [name, setName] = useState('');
  useEffect(() => () => active.current?.abort(), []);

  async function select(file?: File) {
    active.current?.abort();
    setResult(undefined);
    setName(file?.name ?? '');
    setMessage('');
    if (!file || !api.getExportComparison) return;
    if (!/\.shdx$/i.test(file.name) || !file.size || file.size > 5 * 1024 * 1024) {
      setMessage('5MiB 이하의 비어 있지 않은 SHDX 파일을 선택하세요.');
      return;
    }
    const request = new AbortController();
    active.current = request;
    const { signal } = request;
    setMessage('검사 결과를 대조하고 있습니다.');
    try {
      const ref = await api.getExportComparison(job.exportId, signal);
      if (signal.aborted) return;
      if (ref.exportId !== job.exportId || ref.targetVersion !== job.targetVersion) {
        setMessage('선택한 출력과 대조 기준이 다릅니다. 출력을 다시 여세요.');
        return;
      }
      const [{ compareShdx }, buffer] = await Promise.all([import('../../lib/shdx'), file.arrayBuffer()]);
      if (signal.aborted) return;
      const text = new TextDecoder('utf-8', { fatal: true }).decode(buffer);
      try {
        setResult(compareShdx(text, ref));
        setMessage('');
      } catch (e) {
        setMessage(e instanceof Error && e.constructor === Error ? e.message : 'SHDX의 구조를 확인하세요.');
      }
    } catch {
      if (!signal.aborted) setMessage('출력 기준 또는 파일을 읽을 수 없습니다. 접근 권한과 파일 형식을 확인하세요.');
    }
  }

  return <section className="card pad20 shdx" aria-label="LATS 검사 결과 대조">
    <b>도면과 LATS 검사 결과 대조</b>
    <p>{job.systemId} / 검토 버전 {job.reviewVersion}</p>
    <p>이 SHD를 LATS에서 시스템체크한 뒤 한 계통만 SHDX로 내보내세요. 파일은 이 브라우저에서만 읽습니다.</p>
    <label className="shdx-picker">검사 후 SHDX 선택
      <input type="file" aria-label="검사 후 SHDX 선택" accept=".shdx" onChange={e => {
        const file = e.currentTarget.files?.[0];
        e.currentTarget.value = '';
        void select(file);
      }} />
    </label>
    {name && <p>{name}</p>}
    <p className="mut12">계통 정보로 대조한 참고 결과입니다. 파일 출처를 인증하거나 실물 검증 상태를 변경하지 않습니다.</p>
    {message && <div role="status">{message}</div>}
    {result && <Result {...result} />}
  </section>;
}
