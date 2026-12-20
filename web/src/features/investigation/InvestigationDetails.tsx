import type { SuggestedInputs } from '../../api/contracts';

type Investigation = NonNullable<SuggestedInputs['investigation']>;

export function InvestigationDetails({ result }: { result: Investigation }) {
  return <details className="card pad20" style={{ overflowWrap: 'anywhere' }}>
    <summary><b>AI 조사 과정</b> ({result.steps.length}회)</summary>
    <ol className="mut12">
      {result.steps.map((step, index) => <li key={index}>{step.fact}</li>)}
    </ol>
    {!!result.stops.length && <><b>추가 확인할 곳</b>
      <ul className="mut12">{result.stops.map((stop, index) => <li key={index}>{stop.target} {stop.reason}</li>)}</ul>
    </>}
    {result.unvisitedCount > 0 && <p className="mut12">원본 근거를 직접 조회하지 못한 대상이 {result.unvisitedCount}곳 남았습니다.</p>}
    {result.status === 'BUDGET' && <p className="mut12">조사 상한에 도달했습니다. 확인한 제안은 남아 있습니다.</p>}
    {result.status === 'NO_RESPONSE' && <p className="mut12">모델이 응답하지 않아 조사까지 완료하지 못했습니다.</p>}
    {result.status === 'REPEATED' && <p className="mut12">같은 도구 요청이 반복돼 조사를 종료했습니다.</p>}
  </details>;
}
