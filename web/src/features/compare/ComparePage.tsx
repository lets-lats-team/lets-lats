import { useMemo, useState } from 'react';
import type { Analysis, DocumentMeta, ReviewValue, ValueItem, Verdict } from '../../api/contracts';
import { Badge, Info } from '../../components/ui';
import { Guide } from '../../components/Shell';
import { comparisonLabel } from '../../lib/catalog';
import { sourceText, VERDICT_CLASS, VERDICT_LABEL, VERDICT_ORDER } from '../../lib/compare';
import { go } from '../../lib/router';
import { holdText } from '../../lib/triage';
import { useReviewReady } from '../review/ReviewPage';

type Comparison = Extract<ReviewValue, { valueType: 'COMPARISON' }>;

/**
 * UI-03 문서 대조. A04 검토 항목 중 문서 대조(COMPARISON) 항목을 보인다.
 * 내역서의 장비 대수 · 모델과 도면의 차이(DIFFERENT), 공고문 · 시방서의 모델 · 용량 조건을 어긴 장비(CONDITION_UNMET)를 찾는다.
 * 판정과 검토 상태는 따로 보인다. 대조 항목은 SHD 필수가 아니라 문서 대조 없이도 SHD를 만들 수 있다.
 */
export function ComparePage() {
  const { projectId, project, a, block } = useReviewReady();
  if (block || !a) return <section className="view"><Guide view="compare" />{block}</section>;
  return <Compare a={a} projectId={projectId!} docs={project.data?.documents ?? []} />;
}

function Compare({ a, projectId, docs }: { a: Analysis; projectId: string; docs: DocumentMeta[] }) {
  const [only, setOnly] = useState<Verdict | 'ALL'>('ALL');
  const rows = useMemo(() => (a.valueItems ?? [])
    .filter((v) => v.valueType === 'COMPARISON')
    .sort((x, y) => rank(x) - rank(y)), [a]);
  const count = (k: Verdict) => rows.filter((r) => r.verdict === k).length;
  const shown = only === 'ALL' ? rows : rows.filter((r) => r.verdict === only);

  return (
    <section className="view cmp-view">
      <Guide view="compare" />
      <div className="vh">
        <div>
          <h1>문서 대조</h1>
          <p>내역서의 장비 대수 · 모델과 공고문 · 시방서의 조건을 도면에서 읽은 장비와 비교합니다. 판정과 검토 상태는 따로 봅니다.</p>
        </div>
        <span className="sp" />
        <button className="btn b-sec sm" onClick={() => go('exports', projectId)}>산출물로 →</button>
      </div>

      {!rows.length ? (
        <Info>
          {docs.length
            ? <>이 분석에는 대조 결과가 없습니다. 등록한 문서({docs.map((d) => d.fileName).join(', ')})는 문서를 올린 뒤 새로 분석해야 대조합니다.</>
            : <>대조할 문서가 없습니다. 작업 등록에서 내역서 · 시방서 · 공고문을 올리고 분석하면 대조합니다.</>}
          <div><button className="btn b-sec sm" style={{ marginTop: 8 }} onClick={() => go('register', projectId)}>작업 등록으로</button></div>
        </Info>
      ) : (
        <>
          <div className="chips cmp-filter" role="group" aria-label="판정 거르기">
            <button type="button" className="chip" aria-pressed={only === 'ALL'} onClick={() => setOnly('ALL')}>전체 {rows.length}</button>
            {VERDICT_ORDER.map((k) => (
              <button key={k} type="button" className="chip" aria-pressed={only === k} disabled={!count(k)} onClick={() => setOnly(k)}>{VERDICT_LABEL[k]} {count(k)}</button>
            ))}
          </div>
          <div className="card hide-m" style={{ overflow: 'auto' }}>
            <table className="t cmp-table">
              <thead><tr><th>항목</th><th>도면</th><th>문서</th><th>차이</th><th>판정</th><th>검토</th><th>원본 위치</th></tr></thead>
              <tbody>
                {shown.map((v) => {
                  const c = v.original as Comparison;
                  return (
                    <tr key={v.itemId}>
                      <td><b>{comparisonLabel(c)}</b>{why(v) && <div className="mut12">{why(v)}</div>}</td>
                      <td className="num">{val(c.drawingValue, c.unit)}</td>
                      <td className="num">{val(c.documentValue, c.unit)}</td>
                      <td className="num">{diff(c)}</td>
                      <td><Judge v={v} /></td>
                      <td><Badge s={v.status} /></td>
                      <td className="mut12"><Sources v={v} docs={docs} /></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <div className="mcards show-m">
            {shown.map((v) => {
              const c = v.original as Comparison;
              return (
                <div key={v.itemId} className="mcard">
                  <span className="mcard-h"><b>{comparisonLabel(c)}</b><Judge v={v} /></span>
                  <span className="mkv"><span>도면<b className="num">{val(c.drawingValue, c.unit)}</b></span><span>문서<b className="num">{val(c.documentValue, c.unit)}</b></span><span>차이<b className="num">{diff(c)}</b></span></span>
                  {why(v) && <span className="mut12">{why(v)}</span>}
                  <span className="row"><Badge s={v.status} /><span className="mut12"><Sources v={v} docs={docs} /></span></span>
                </div>
              );
            })}
          </div>
          <p className="mut12" style={{ marginTop: 10 }}>대조 항목은 SHD 필수가 아니어서, 차이가 있어도 SHD는 만들 수 있습니다.</p>
        </>
      )}
    </section>
  );
}

const rank = (v: ValueItem) => (v.verdict ? VERDICT_ORDER.indexOf(v.verdict) : VERDICT_ORDER.length);
const val = (x: string | null | undefined, unit: string | null | undefined) => (x == null || x === '' ? '—' : `${x}${unit ? ` ${unit}` : ''}`);
/** 차이(문서 빼기 도면). 0이거나 없으면 — */
const diff = (c: Comparison) => (!c.difference || c.difference === '0' ? '—' : val(c.difference, c.unit));
/** 판정 이유(서버 문구) 또는 보류 이유 */
const why = (v: ValueItem) => (v.original as Comparison).reason?.trim() || (v.status === 'HELD' && v.holdCode ? holdText(v.holdCode, v.holdReason) : '');

function Judge({ v }: { v: ValueItem }) {
  if (!v.verdict) return <span className="mut12">—</span>;
  return <span className={`jd ${VERDICT_CLASS[v.verdict]}`}>{VERDICT_LABEL[v.verdict]}</span>;
}

function Sources({ v, docs }: { v: ValueItem; docs: DocumentMeta[] }) {
  const list = (v.sourceRefs ?? []).map((r) => sourceText(r, docs)).filter(Boolean);
  if (!list.length) return <>—</>;
  return <>{list.map((t, i) => <div key={i}>{t}</div>)}</>;
}
