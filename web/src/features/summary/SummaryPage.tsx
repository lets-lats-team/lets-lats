import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { api } from '../../api/adapter';
import { ApiError, type Analysis, type PlanNode, type ReviewAction, type ReviewItem } from '../../api/contracts';
import { BusyLabel } from '../../components/Loading';
import { Guide } from '../../components/Shell';
import { Icon } from '../../components/Sprite';
import { useSaveReviews } from '../../hooks/queries';
import { go } from '../../lib/router';
import {
  inputKindOf, installationHeightNote, installationHeightWarnings, lengthOf, originalLengthLabel, pickSamples, TIER_ICON, TIER_LABEL, tierOf, triage, whyLong, whyShort, type Tier,
} from '../../lib/triage';
import { safeStorage } from '../../lib/util';
import { useSession } from '../../api/session';
import { useUi } from '../../store/uiStore';
import { CadViewer } from '../review/CadViewer';
import { useReviewReady } from '../review/ReviewPage';
import { currentSystem } from '../../lib/system';
import { itemName } from '../../lib/names';

/**
 * 검토 요약 — "위험한 것부터 보세요".
 * 100구간을 사람이 하나씩 확정하는 건 불가능하므로:
 *  1) SHD를 막는 필수 누락과 사람이 봐야 하는 검토 필요만 골라 하나씩 본다 (도면 위치로 바로 이동)
 *  2) 나머지 정상 후보는 근거 샘플 몇 개만 보고 한 번에 확정한다 (A05 일괄 요청 한 번)
 * 확정 버튼은 항상 사람이 누른다. AI 추천는 확정값처럼 보이지 않게 따로 표시한다 (AI 정의서 12장).
 */

type Nodes = Record<string, PlanNode>;
const label = (it: ReviewItem, n: Nodes) => `${n[it.from]?.label ?? it.from} → ${n[it.to]?.label ?? it.to}${it.floorPath?.length ? ` (${it.floorPath.join(' → ')})` : ''}`;

/** 층고 기본값 (현업 인터뷰: 단면도가 없으면 통상 3~4 m, 경험상 5 m로 잡는 곳도 있음). 작업마다 기억한다 */
const floorStore = safeStorage<Record<string, number>>('letslats-floor-height', {});
const FLOOR_H = [3.0, 3.6, 4.0, 5.0];
/** 견적 참고용 할증 (현업 인터뷰: 10~15%). SHD와 검토 값에는 넣지 않는다 */
const marginStore = safeStorage<number>('letslats-margin', 10);

export function SummaryPage() {
  const { projectId, project, a, block } = useReviewReady();
  const { selectedItemId, select, notify } = useUi();
  const actor = useSession((s) => s.account?.displayName ?? '담당자');
  const save = useSaveReviews(a?.analysisId ?? null, a ?? undefined);
  const [focus, setFocus] = useState<{ ids: string[]; groups: Tier[]; start: number } | null>(null);
  const [bulk, setBulk] = useState(false);
  const [focusKey, setFocusKey] = useState(0);
  const [margin, setMargin] = useState(marginStore.get);
  const nodes = useMemo<Nodes>(() => Object.fromEntries((a?.nodes ?? []).map((n) => [n.id, n])), [a?.nodes]);

  if (block || !a) return <section className="view"><Guide view="summary" />{block}</section>;

  const t = triage(a.reviewItems);
  const todo = t.missing.length + t.review.length;
  const total = a.reviewItems.length;
  const marks: Record<string, 'missing' | 'review'> = Object.fromEntries([
    ...t.review.map((i) => [i.itemId, 'review'] as const), ...t.missing.map((i) => [i.itemId, 'missing'] as const),
  ]);

  /** A05 저장. 409면 최신값이 캐시에 들어오고, 입력값으로 자동 재시도하지 않는다 (T10) */
  const submit = async (ops: ReviewAction[], what: string) => {
    try {
      const next = await save.mutateAsync({ reviewVersion: a.reviewVersion, items: ops, actor });
      notify(`${what} · 검토 v${next.reviewVersion}`, 'ok');
      void api.sendEvent({ name: 'review_changed', projectId: projectId!, analysisId: a.analysisId, at: new Date().toISOString(), props: { count: ops.length } });
      return true;
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) notify('다른 담당자가 먼저 저장했어요. 최신 값을 불러왔으니 다시 확인해 주세요.');
      else notify(e instanceof Error ? e.message : '저장하지 못했습니다');
      return false;
    }
  };

  const openFocus = (startId?: string) => {
    const ids = [...t.missing, ...t.review].map((i) => i.itemId);
    if (!ids.length) return;
    const groups = ids.map((id) => tierOf(a.reviewItems.find((i) => i.itemId === id)!));
    setFocus({ ids, groups, start: Math.max(0, startId ? ids.indexOf(startId) : 0) });
  };
  const peek = (id: string) => {
    select(id);
    setFocusKey((k) => k + 1);
  };
  const setM = (m: number) => {
    setMargin(m);
    marginStore.set(m);
  };

  const measured = a.reviewItems.filter(i => !i.originalLengthMissing);
  const missingLengths = a.reviewItems.length - measured.length;
  const planSum = measured.reduce((s, i) => s + i.planLengthM, 0);
  const heightCalculated = a.reviewItems.some(it => it.estimated?.includes('installationHeightInput'));
  const vert = a.reviewItems.filter((i) => i.verticalLengthM != null);
  const vertSum = vert.reduce((s, i) => s + (i.verticalLengthM ?? 0), 0);
  const withMargin = (v: number) => (v * (1 + margin / 100)).toFixed(1);

  return (
    <section className="view sum-view">
      <Guide view="summary" />
      <div className="sum">
        <div className="sum-main">
          <p className="sum-k">오류 · 보류 · 확정 · {project.data?.name} · {currentSystem(a)?.name ?? ''} · 배관 {total}구간</p>
          <h1 className="sum-h">{todo ? '위험한 것부터 보세요' : t.candidate.length ? '확인할 곳은 다 봤어요' : '모든 구간을 확정했어요'}</h1>
          <p className="sum-lead">
            {todo ? <>{total}구간 중 <b>{todo}개만</b> 직접 보면 됩니다. 나머지는 근거를 확인하고 한 번에 확정해요.</>
              : t.candidate.length ? <>남은 정상 후보 {t.candidate.length}개는 근거 샘플을 보고 한 번에 확정하세요.</>
                : <>SHD를 만들 수 있어요. 확정한 값도 나중에 다시 수정할 수 있습니다.</>}
          </p>

          <div className="tiles">
            <Tile tier="missing" n={t.missing.length} sub="SHD를 막는 항목" onClick={() => openFocus(t.missing[0]?.itemId)} />
            <Tile tier="review" n={t.review.length} sub="AI 추천 · 보류 · 차이" onClick={() => openFocus(t.review[0]?.itemId)} />
            <Tile tier="candidate" n={t.candidate.length} sub="판독 및 계산값" onClick={() => t.candidate.length && setBulk(true)} />
          </div>
          <div className="sum-prog" aria-label={`확정 ${t.confirmed.length} / ${total}`}>
            <span className="bar">
              {(['confirmed', 'candidate', 'review', 'missing'] as Tier[]).map((k) => <i key={k} className={k} style={{ flex: t[k].length || 0.0001 }} />)}
            </span>
            <span className="num">확정 {t.confirmed.length} / {total}</span>
          </div>

          <ItemSection title="필수 누락" items={t.missing} nodes={nodes} hint="우선순위 순" action="입력" sel={selectedItemId}
            onRow={peek} onAct={openFocus} empty="SHD를 막는 항목이 없어요." />
          <ItemSection title="검토 필요" items={t.review} nodes={nodes} action="보기" sel={selectedItemId}
            onRow={peek} onAct={openFocus} empty="사람이 봐야 할 항목이 없어요." />

          <div className="sum-sec">
            <div className="sum-sec-h"><h2>길이 합계 <small>종류별 · 합산하지 않음</small></h2></div>
            <dl className="sum-len">
              <dt>{heightCalculated ? '판독 및 계산 길이' : '평면 계산값'}</dt><dd className="num">{measured.length ? `${planSum.toFixed(2)} m` : missingLengths ? '보류' : '0.00 m'}</dd>
              <dt>수직 보정값</dt><dd className="num">{vert.length ? `${vertSum.toFixed(2)} m · ${vert.length}구간` : '—'}</dd>
            </dl>
            {missingLengths > 0 && <p className="mut12">원본 길이가 보류된 {missingLengths}개 구간은 길이 합계와 할증에서 제외합니다.</p>}
            <div className="sum-margin">
              <span>견적 참고 할증</span>
              {[0, 10, 15].map((m) => <button key={m} className="chip" aria-pressed={margin === m} onClick={() => setM(m)}>{m}%</button>)}
              {margin > 0 && <span className="mut12 num">{heightCalculated ? '길이' : '평면'} {measured.length || !missingLengths ? `${withMargin(planSum)} m` : '보류'}{vert.length ? ` · 수직 ${withMargin(vertSum)} m` : ''}</span>}
            </div>
            <p className="mut12">할증은 견적 참고용으로만 보여 주고 검토 값과 SHD에는 넣지 않습니다.</p>
          </div>
        </div>

        <aside className="sum-map" aria-label="도면에서 위치 보기">
          <CadViewer analysis={a} selected={selectedItemId} onSelect={(id) => { select(id); if (marks[id]) openFocus(id); }}
            focusKey={focusKey} marks={marks} />
        </aside>
      </div>

      <div className="sum-bar">
        {todo ? <button className="btn b-ghost" onClick={() => openFocus()}>하나씩 검토 시작</button>
          : <button className="btn b-ghost" onClick={() => go('review', projectId)}>도면에서 전체 보기</button>}
        {t.candidate.length ? (
          <button className="btn b-pri" onClick={() => setBulk(true)}><Icon name="i-check" />정상 {t.candidate.length}개 확정</button>
        ) : (
          <button className="btn b-pri" onClick={() => go('exports', projectId)} disabled={t.missing.length > 0}
            title={t.missing.length ? '필수 누락을 먼저 채워 주세요' : ''}>SHD 출력으로 <Icon name="i-arrow" /></button>
        )}
      </div>

      {bulk && <BulkSheet a={a} nodes={nodes} cand={t.candidate} excluded={[t.missing.length, t.review.length]} busy={save.isPending}
        onClose={() => setBulk(false)}
        onConfirm={async (n) => {
          const ok = await submit(t.candidate.map((i) => ({ itemId: i.itemId, action: 'CONFIRM', reason: `정상 후보 일괄 확정 · 근거 샘플 ${n}개 확인` })), `정상 후보 ${t.candidate.length}개 확정`);
          if (ok) setBulk(false);
        }} />}
      {focus && <FocusSheet {...focus} a={a} nodes={nodes} projectId={projectId!} projectName={project.data?.name ?? ''} busy={save.isPending}
        submit={submit} candidates={t.candidate.length}
        onClose={(toBulk) => { setFocus(null); if (toBulk) setBulk(true); }} />}
    </section>
  );
}

function Tile({ tier, n, sub, onClick }: { tier: Tier; n: number; sub: string; onClick: () => void }) {
  return (
    <button className={`tile ${tier} ${n ? '' : 'zero'}`} onClick={onClick} disabled={!n}>
      <span className="tile-k"><Icon name={TIER_ICON[tier]} />{TIER_LABEL[tier]}</span>
      <b className="num">{n}</b>
      <small>{sub}</small>
    </button>
  );
}

function ItemSection({ title, items, nodes, hint, action, sel, onRow, onAct, empty }: {
  title: string; items: ReviewItem[]; nodes: Nodes; hint?: string; action: string; sel: string | null; empty: string;
  onRow: (id: string) => void; onAct: (id: string) => void;
}) {
  return (
    <div className="sum-sec">
      <div className="sum-sec-h"><h2>{title} <span className="num">{items.length}</span></h2>{hint && <span className="mut12">{hint}</span>}</div>
      {items.length ? (
        <ul className="ilist">
          {items.map((it) => {
            const tier = tierOf(it);
            return (
              <li key={it.itemId} className={it.itemId === sel ? 'sel' : ''}>
                <button className="ilist-row" onClick={() => { onRow(it.itemId); if (innerWidth < 1100) onAct(it.itemId); }}>
                  <span className={`ic ${tier} ${it.source === 'AI' ? 'ai' : ''}`}>
                    <Icon name={tier === 'missing' ? (it.holdCode === 'NO_VERTICAL_EVIDENCE' ? 'i-pen' : 'i-xc') : it.source === 'AI' ? 'i-info' : 'i-alert'} />
                  </span>
                  <span className="ilist-t">
                    <b><span className="num">{itemName(it)}</span> {label(it, nodes)}</b>
                    <span className={`why ${tier} ${it.source === 'AI' ? 'ai' : ''}`}>{whyShort(it)}</span>
                  </span>
                </button>
                <button className="ilist-act" onClick={() => onAct(it.itemId)}>{action}</button>
              </li>
            );
          })}
        </ul>
      ) : <p className="mut13 sum-empty"><Icon name="i-ok" />{empty}</p>}
    </div>
  );
}

/* ---------------- 정상 후보 일괄 확정 ---------------- */

function Sheet({ label: aria, onClose, children, className = '' }: { label: string; onClose: () => void; children: ReactNode; className?: string }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const k = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    addEventListener('keydown', k);
    const prev = document.activeElement as HTMLElement | null;
    setTimeout(() => box.current?.querySelector<HTMLElement>('[data-autofocus], button')?.focus(), 30);
    return () => { removeEventListener('keydown', k); prev?.focus?.(); };
  }, [onClose]);
  return (
    <div className="sheet-bg" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <div className={`sheet ${className}`} role="dialog" aria-modal="true" aria-label={aria} ref={box}>
        <span className="sheet-grip" aria-hidden />
        {children}
      </div>
    </div>
  );
}

function BulkSheet({ a, nodes, cand, excluded, busy, onClose, onConfirm }: {
  a: Analysis; nodes: Nodes; cand: ReviewItem[]; excluded: [number, number]; busy: boolean;
  onClose: () => void; onConfirm: (samples: number) => void;
}) {
  const samples = useMemo(() => pickSamples(cand, 5), [cand]);
  const warnings = installationHeightWarnings(cand);
  const [tab, setTab] = useState<'sample' | 'all' | 'out'>('sample');
  const [peek, setPeek] = useState<string | null>(null);
  const [checked, setChecked] = useState(false);
  const [fk, setFk] = useState(0);
  const out = a.reviewItems.filter((i) => tierOf(i) === 'missing' || tierOf(i) === 'review');
  const rows = tab === 'sample' ? samples : tab === 'all' ? cand : out;
  const open = (id: string) => {
    setPeek(id);
    setFk((k) => k + 1);
  };
  return (
    <Sheet label="정상 후보 일괄 확정" onClose={onClose} className="bulk">
      <h2>정상 후보 {cand.length}개를 확정할까요?</h2>
      <p className="mut13">보류, AI 추천, 차이가 없는 판독 및 계산값입니다.</p>
      {warnings.map(w => <p key={w} className="info warn" role="alert">{w}</p>)}
      {peek && (
        <div className="bulk-peek">
          <CadViewer analysis={a} selected={peek} onSelect={open} focusKey={fk} compact />
          <button className="btn b-ghost sm" onClick={() => setPeek(null)}><Icon name="i-x" />도면 닫기</button>
        </div>
      )}
      <div className="seg-tabs" role="tablist">
        <button role="tab" aria-selected={tab === 'sample'} onClick={() => setTab('sample')}>근거 샘플 {samples.length}</button>
        <button role="tab" aria-selected={tab === 'all'} onClick={() => setTab('all')}>전체 {cand.length}</button>
        <button role="tab" aria-selected={tab === 'out'} onClick={() => setTab('out')}>제외 {out.length}</button>
      </div>
      <ul className="bulk-rows">
        {rows.map((it) => (
          <li key={it.itemId}>
            <button onClick={() => open(it.itemId)} aria-pressed={peek === it.itemId} title="도면에서 위치 보기">
              <Icon name={tab === 'out' ? TIER_ICON[tierOf(it)] : 'i-ok'} className={`ico ${tab === 'out' ? tierOf(it) : 'cand'}`} />
              <b className="num">{itemName(it)}</b>
              <span><span>{label(it, nodes)}</span><small>{tab === 'out' ? whyShort(it) : installationHeightNote(it) ?? `CAD · ${it.sourceRef.layer} · 핸들 ${it.sourceRef.handle}`}</small></span>
              <em className="num">{it.originalLengthMissing && it.adoptedLengthM == null ? '보류' : `${lengthOf(it).toFixed(2)} m`}</em>
            </button>
          </li>
        ))}
      </ul>
      <p className="bulk-link"><Icon name="i-pin" />각 행을 누르면 도면에서 위치를 보여 줘요</p>
      <div className="bulk-note">
        제외되는 {excluded[0] + excluded[1]}개(필수 누락 {excluded[0]} · 검토 필요 {excluded[1]})는 그대로 남아요. 확정한 값도 나중에 다시 수정할 수 있어요.
      </div>
      <label className="bulk-check">
        <input type="checkbox" checked={checked} onChange={(e) => setChecked(e.target.checked)} data-autofocus />
        샘플 근거를 확인했습니다{warnings.length > 0 && ' (설치 높이 확인이 필요한 구간 포함)'}
      </label>
      <div className="sheet-act">
        <button className="btn b-ghost" onClick={onClose}>취소</button>
        <button className="btn b-pri" disabled={!checked || busy} onClick={() => onConfirm(samples.length)}>
          {busy ? <BusyLabel>확정 중</BusyLabel> : <><Icon name="i-check" />{cand.length}개 확정 (v{a.reviewVersion} → v{a.reviewVersion + 1})</>}
        </button>
      </div>
    </Sheet>
  );
}

/* ---------------- 하나씩 검토 ---------------- */

function FocusSheet({ ids, groups, start, a, nodes, projectId, projectName, busy, submit, candidates, onClose }: {
  ids: string[]; groups: Tier[]; start: number; a: Analysis; nodes: Nodes; projectId: string; projectName: string; busy: boolean;
  candidates: number; submit: (ops: ReviewAction[], what: string) => Promise<boolean>; onClose: (toBulk?: boolean) => void;
}) {
  const [idx, setIdx] = useState(start);
  const [fk, setFk] = useState(1);
  const it = idx < ids.length ? a.reviewItems.find((i) => i.itemId === ids[idx]) ?? null : null;
  useEffect(() => setFk((k) => k + 1), [idx]);
  // 확정된 항목은 건너뛴다. 방금 확정한 항목과 '같은 값 적용'으로 함께 확정된 항목 모두 여기서 넘어간다
  useEffect(() => {
    if (it?.status === 'CONFIRMED') setIdx((i) => i + 1);
  }, [it?.status, it?.itemId]);
  const next = () => setIdx((i) => i + 1);
  const group = groups[idx];
  const inGroup = groups.filter((g) => g === group).length;
  const posInGroup = groups.slice(0, idx + 1).filter((g) => g === group).length;
  const left = a.reviewItems.filter((i) => tierOf(i) === 'missing').length;

  return (
    <Sheet label="하나씩 검토" onClose={() => onClose()} className="focus">
      <div className="focus-h">
        <button className="iconb" onClick={() => onClose()} aria-label="목록으로 돌아가기"><Icon name="i-left" /></button>
        <div>
          <b>{it ? `${TIER_LABEL[group]} ${posInGroup} / ${inGroup}` : '확인 끝'}</b>
          <span>{projectName} · {it ? `전체 ${idx + 1} / ${ids.length}` : `${ids.length}개 확인`}</span>
        </div>
      </div>
      {it ? (
        <>
          <div className="focus-map">
            <CadViewer analysis={a} selected={it.itemId} focusKey={fk} compact
              marks={{ [it.itemId]: group === 'missing' ? 'missing' : 'review' }} />
          </div>
          <FocusItem key={it.itemId + a.reviewVersion} it={it} a={a} nodes={nodes} busy={busy} submit={submit} onNext={next}
            nextLabel={idx + 1 < ids.length ? `확정하고 다음 (${idx + 2}/${ids.length})` : '확정하고 마치기'} />
        </>
      ) : (
        <div className="focus-done">
          <span className={`done-ic ${left ? 'warn' : 'ok'}`}><Icon name={left ? 'i-alert' : 'i-ok'} /></span>
          <h2>{left ? `필수 누락 ${left}개가 아직 남았어요` : '확인할 곳을 모두 봤어요'}</h2>
          <p className="mut13">{left ? '나중에로 넘긴 항목은 목록에 그대로 남아 있어요. SHD는 필수 누락을 채운 뒤 만들 수 있어요.'
            : candidates ? `이제 정상 후보 ${candidates}개를 근거 샘플만 보고 한 번에 확정하면 됩니다.` : 'SHD를 만들 수 있어요.'}</p>
          <div className="sheet-act">
            <button className="btn b-ghost" onClick={() => onClose()}>요약으로</button>
            {candidates ? <button className="btn b-pri" onClick={() => onClose(true)}><Icon name="i-check" />정상 {candidates}개 확정하기</button>
              : !left && <button className="btn b-pri" onClick={() => go('exports', projectId)}>SHD 출력으로 <Icon name="i-arrow" /></button>}
          </div>
        </div>
      )}
    </Sheet>
  );
}

type Method = 'floor' | 'field' | 'riser' | 'estimate' | 'dim' | 'plan' | 'mark' | 'ai' | 'other';

function FocusItem({ it, a, nodes, busy, submit, onNext, nextLabel }: {
  it: ReviewItem; a: Analysis; nodes: Nodes; busy: boolean; nextLabel: string;
  submit: (ops: ReviewAction[], what: string) => Promise<boolean>; onNext: () => void;
}) {
  const tier = tierOf(it);
  const kind = inputKindOf(it);
  const projectId = a.projectId;
  /** 이어지지 않은 계통(서버가 확정을 받지 않음) · 층고가 없어 길이와 고저차가 함께 빈 구간: 값을 넣지 않고 다른 화면으로 보낸다 */
  const redirect = kind === 'LINK' ? { view: 'link', label: '배관 잇기' } : kind === 'FLOOR_HEIGHT' ? { view: 'layers', label: '층고 입력하러 가기' } : null;
  const [floorH, setFloorH] = useState(() => floorStore.get()[projectId] ?? 3.6);
  const [floors, setFloors] = useState(1);
  const marked = it.check?.match(/L=([\d.]+)/)?.[1];
  const prev = a.reviewItems.find((i) => i.to === it.from);
  const diaOptions = [...new Set([prev?.diameterMm, it.diameterMm, '9.52/6.35', '12.70/6.35', '15.88/9.52', '19.05/9.52'].filter(Boolean) as string[])];

  // 무엇을 입력하는 항목인지에 따라 기본 방법과 값을 채워 둔다 (현업 인터뷰: 빈칸보다 추정값이라도 채워 주는 쪽을 선호)
  const initial: Method = tier === 'review'
    ? it.status === 'HELD' ? 'plan' : it.source === 'AI' ? 'ai' : marked ? 'mark' : 'plan'
    : kind === 'VERTICAL' ? 'floor' : kind === 'DIAMETER' ? 'other' : 'estimate';
  const [method, setMethod] = useState<Method>(initial);
  const [value, setValue] = useState(() => initial === 'floor' ? (floorH * floors).toFixed(2) : it.originalLengthMissing ? '' : it.planLengthM.toFixed(2));
  const [dia, setDia] = useState(prev?.diameterMm ?? it.diameterMm);
  const sameRiser = a.reviewItems.filter((i) => i.itemId !== it.itemId && tierOf(i) === 'missing' && i.holdCode === 'NO_VERTICAL_EVIDENCE');
  const [applyAll, setApplyAll] = useState(sameRiser.length > 0);
  const reasonFor = (m: Method, h = floorH, n = floors) => ({
    floor: `공사 조건 층고 ${h.toFixed(1)} m × ${n}개 층 적용`, field: '현장 실측값', riser: '입상도 치수 확인',
    estimate: '도면 1:100 가정 추정값 확인', dim: '도면 치수 표기 확인', plan: '평면 계산값 원본 확인',
    mark: `도면 표기 L=${marked} m 채택`, ai: '원본 표기와 AI 추천 일치 확인', other: prev ? `앞 구간(${itemName(prev)})과 같은 관경` : '원본 표기 확인',
  }[m]);
  const [reason, setReason] = useState(reasonFor(initial));

  const pick = (m: Method) => {
    setMethod(m);
    setReason(reasonFor(m));
    if (m === 'floor') setValue((floorH * floors).toFixed(2));
    if (m === 'field' || m === 'riser') setValue('');
    if (m === 'estimate' || m === 'plan') setValue(it.originalLengthMissing ? '' : it.planLengthM.toFixed(2));
    if (m === 'mark' && marked) setValue(marked);
  };
  const setFloor = (h: number, n: number) => {
    setFloorH(h);
    setFloors(n);
    setValue((h * n).toFixed(2));
    setReason(reasonFor('floor', h, n));
    floorStore.set({ ...floorStore.get(), [projectId]: h });
  };

  const v = parseFloat(value);
  const needsValue = kind !== 'DIAMETER' && !(tier === 'review' && (method === 'ai' || (method === 'plan' && it.status !== 'HELD')));
  const canSave = !busy && reason.trim().length > 0 && (!needsValue || v > 0);

  const confirm = async () => {
    if (!canSave) return;
    const ops: ReviewAction[] = [];
    const evidence = reason;
    if (kind === 'DIAMETER' || method === 'other') {
      if (dia !== it.diameterMm || it.status === 'HELD') ops.push({ itemId: it.itemId, action: 'EDIT', diameter: dia, evidence, reason });
    } else if (needsValue) {
      const valueKind = kind === 'VERTICAL' ? 'VERTICAL' : 'ADOPTED';
      ops.push({ itemId: it.itemId, action: 'EDIT', valueKind, value: v, evidence, reason });
    }
    ops.push({ itemId: it.itemId, action: 'CONFIRM', reason });
    let what = `${itemName(it)} 확정`;
    if (method === 'floor' && applyAll && sameRiser.length) {
      for (const o of sameRiser) {
        ops.push({ itemId: o.itemId, action: 'EDIT', valueKind: 'VERTICAL', value: v, evidence, reason }, { itemId: o.itemId, action: 'CONFIRM', reason });
      }
      what = `입상 구간 ${sameRiser.length + 1}개 확정`;
    }
    // 저장되면 항목이 확정 상태가 되고, FocusSheet가 다음 항목으로 넘긴다
    await submit(ops, what);
  };
  const hold = async () => {
    // 이미 보류된 항목은 저장 없이 넘긴다 (요약에 그대로 남는다)
    if (it.status === 'HELD') return onNext();
    if (await submit([{ itemId: it.itemId, action: 'HOLD', reason: reason.trim() || '현장 확인 필요', evidence: reason }], `${itemName(it)} 보류`)) onNext();
  };

  const chips: [Method, string][] = tier === 'review'
    ? it.source === 'AI' ? [['ai', `AI 추천 Ø${it.diameterMm} 맞음`], ['other', '다른 관경']]
      : it.status === 'HELD' ? [['plan', '냉매 배관 맞음'], ['field', '현장 실측']]
        : [['plan', `${originalLengthLabel(it)} ${it.planLengthM.toFixed(2)} m`], ...(marked ? [['mark', `도면 표기 ${marked} m`]] as [Method, string][] : []), ['field', '현장 실측']]
    : kind === 'VERTICAL' ? [['floor', `층고 ${floorH.toFixed(1)} m × ${floors}개 층`], ['field', '현장 실측'], ['riser', '입상도']]
      : kind === 'DIAMETER' ? [] : [['estimate', '추정값 (1:100 가정)'], ['dim', '도면 치수 표기'], ['field', '현장 실측']];

  return (
    <div className="focus-body">
      <div className="focus-title">
        <div>
          <b><span className="num">{itemName(it)}</span> · {label(it, nodes)}</b>
          <span className="mut13">관경 Ø{it.diameterMm} · {originalLengthLabel(it)} {it.originalLengthMissing ? '보류' : `${it.planLengthM.toFixed(2)} m`}{it.source === 'AI' ? ' · AI 추천' : ''}</span>
        </div>
        <span className={`tier-pill ${tier}`}><Icon name={TIER_ICON[tier]} />{TIER_LABEL[tier]}</span>
      </div>
      <div className={`focus-why ${tier}`}>{whyLong(it)}</div>
      {installationHeightNote(it) && <p className="info warn">{installationHeightNote(it)}</p>}

      {it.source === 'AI' && method === 'ai' && (
        <div className="ai-card">
          <span className="ai-tag">AI 추천 · 확정값 아님</span>
          <b className="num">Ø{it.diameterMm}</b>
          <span className="mut12">주담당 {it.aiModel ?? 'AI'} · 원본 핸들 {it.sourceRef.handle}</span>
        </div>
      )}

      {redirect ? (
        <>
          {kind === 'FLOOR_HEIGHT' && <p className="mut13">층고를 넣고 다시 분석하면 서버가 구간 길이와 고저차를 함께 계산합니다. 지금까지 확정한 값은 새 분석으로 이어지지 않습니다.</p>}
          <div className="sheet-act focus-act">
            <button className="btn b-ghost" onClick={hold} disabled={busy}><Icon name="i-hold" />{it.status === 'HELD' ? '나중에' : '보류'}</button>
            <button className="btn b-pri" onClick={() => go(redirect.view, projectId)}>{redirect.label} <Icon name="i-arrow" /></button>
          </div>
        </>
      ) : <>
      {kind === 'VERTICAL' && tier === 'missing' && <label className="focus-lbl" htmlFor="fv">수직 보정값</label>}
      {kind === 'LENGTH' && tier === 'missing' && <label className="focus-lbl" htmlFor="fv">길이 (채택값)</label>}
      {needsValue && method !== 'other' && (
        <div className="focus-input">
          <input id="fv" type="number" inputMode="decimal" step="0.01" min="0" value={value} onChange={(e) => setValue(e.target.value)}
            placeholder={method === 'field' ? '현장에서 잰 값' : '0.00'} onKeyDown={(e) => e.key === 'Enter' && void confirm()} data-autofocus />
          <span>m</span>
        </div>
      )}
      {(kind === 'DIAMETER' || method === 'other') && (
        <div className="focus-dia" role="radiogroup" aria-label="관경 선택">
          {diaOptions.map((d) => (
            <button key={d} role="radio" aria-checked={dia === d} className="chip" onClick={() => setDia(d)}>
              Ø{d}{d === prev?.diameterMm ? <small>앞 구간</small> : null}
            </button>
          ))}
        </div>
      )}
      {chips.length > 0 && (
        <div className="focus-chips">
          {chips.map(([m, l]) => <button key={m} className="chip big" aria-pressed={method === m} onClick={() => pick(m)}>{l}</button>)}
        </div>
      )}
      {method === 'floor' && (
        <div className="floor-row">
          <span className="mut12">층고</span>
          {FLOOR_H.map((h) => <button key={h} className="chip" aria-pressed={floorH === h} onClick={() => setFloor(h, floors)}>{h.toFixed(1)} m</button>)}
          <span className="mut12">층 수</span>
          <span className="stepper">
            <button onClick={() => setFloor(floorH, Math.max(1, floors - 1))} aria-label="층 수 줄이기">−</button>
            <b className="num">{floors}</b>
            <button onClick={() => setFloor(floorH, Math.min(10, floors + 1))} aria-label="층 수 늘리기">+</button>
          </span>
        </div>
      )}
      {method === 'floor' && sameRiser.length > 0 && (
        <label className="apply-all">
          <input type="checkbox" checked={applyAll} onChange={(e) => setApplyAll(e.target.checked)} />
          <span>남은 입상 구간 <b>{sameRiser.length}개</b>({sameRiser.map((i) => itemName(i)).join(', ')})에도 같은 값 적용</span>
        </label>
      )}
      <label className="focus-reason">
        <span>사유</span>
        <input value={reason} onChange={(e) => setReason(e.target.value)} aria-label="사유" />
      </label>

      <div className="sheet-act focus-act">
        <button className="btn b-ghost" onClick={hold} disabled={busy}><Icon name="i-hold" />{it.status === 'HELD' ? '나중에' : '보류'}</button>
        <button className="btn b-pri" onClick={confirm} disabled={!canSave}>{busy ? <BusyLabel>저장 중</BusyLabel> : nextLabel}</button>
      </div>
      </>}
    </div>
  );
}
