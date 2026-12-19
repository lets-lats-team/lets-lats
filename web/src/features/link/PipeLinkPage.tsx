import { useEffect, useMemo, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { api } from '../../api/adapter';
import type { Point, TopologyFragment, TopologyHints, TopologyLink } from '../../api/contracts';
import { Empty, ErrorBox, Info, Modal, Skeleton } from '../../components/ui';
import { BusyLabel, LoadingPanel, STAGE_LABEL } from '../../components/Loading';
import { Icon } from '../../components/Sprite';
import { useCurrent } from '../../hooks/useCurrent';
import { qk, useTopology } from '../../hooks/queries';
import { failureMessage, retryNote } from '../../lib/analysisFailure';
import { go } from '../../lib/router';
import { reanalysisBody } from '../../lib/reanalysis';
import { canAddLinks, groupSelected, holdLabel, linkScope, linkSummary, ptKey } from '../../lib/topology';
import { useUi } from '../../store/uiStore';
import { TopologyViewer, type PickRef } from './TopologyViewer';
import { confirmedCount } from '../../lib/names';

const EMPTY: TopologyHints = { links: [], units: [], excludedAutoLinks: [] };

/**
 * 배관 잇기: 자동으로 못 이은 배관 묶음의 열린 끝을 담당자가 실외기나 다른 열린 끝과 잇는다.
 * 지정은 모아 두었다가 [적용]으로 한 번에 보낸다(A03 topologyHints, 지금까지 지정한 것 전부).
 * 역할이 이미 확정된 분석이라 AI는 다시 부르지 않는다.
 */
export function PipeLinkPage() {
  const { projectId, project, analysis } = useCurrent();
  const a = analysis.data;
  const ready = !!a && a.state === 'REVIEW' && a.stage !== 'LAYER_ROLES';
  const topo = useTopology(a?.analysisId ?? null, ready);
  const qc = useQueryClient();
  const notify = useUi((s) => s.notify);

  const [hints, setHints] = useState<TopologyHints>(EMPTY);
  const [pick, setPick] = useState<PickRef | null>(null);
  /** 종류를 모르는 장비를 여러 대 골라 한 번에 정한다. 장비를 누를 때마다 넣고 빼며, 끝을 고르면 비운다 */
  const [unitPicks, setUnitPicks] = useState<PickRef[]>([]);
  const [focus, setFocus] = useState<{ f: number; points?: Point[] } | null>(null);
  const [scopeKey, setScopeKey] = useState('');
  /** 층 수를 물어볼 잇기 */
  const [ask, setAsk] = useState<{ from: Point; to: Point; toOutdoor: boolean; label: string } | null>(null);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const [mtab, setMtab] = useState<'list' | 'draw' | 'hints'>('draw');
  /** 실내기 연결이 없는 묶음 접힘. 도면에서 그 묶음을 고르면 연다 */
  const [zeroOpen, setZeroOpen] = useState(false);

  // 이전에 적용한 지정(A04 input.topologyHints)부터 시작한다. 분석은 매번 처음부터 하므로 전부 다시 보낸다
  const applied = a?.input.topologyHints ?? null;
  useEffect(() => {
    setHints({ links: [...(applied?.links ?? [])], units: [...(applied?.units ?? [])], excludedAutoLinks: [...(applied?.excludedAutoLinks ?? [])] });
    setPick(null);
    setUnitPicks([]);
    setZeroOpen(false);
    setScopeKey('');
    setFocus(null);
    setAsk(null);
    setConfirm(false);
  }, [a?.analysisId]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === 'Escape' && !ask && !confirm) { setPick(null); setUnitPicks([]); } };
    addEventListener('keydown', k);
    return () => removeEventListener('keydown', k);
  }, [ask, confirm]);

  const scope = useMemo(() => topo.data && linkScope(topo.data, scopeKey), [topo.data, scopeKey]);
  /** 이미 이은 열린 끝. 한 끝은 한 번만 잇는다 */
  const used = useMemo(() => {
    const s = new Set<string>();
    hints.links.forEach((l) => { s.add(ptKey(...l.from)); s.add(ptKey(...l.to)); });
    hints.units.forEach((u) => s.add(ptKey(u.x, u.y)));
    return s;
  }, [hints]);

  if (!projectId) return <section className="view"><Empty title="열린 작업이 없습니다." /></section>;
  if (project.isLoading || analysis.isLoading) return <section className="view"><Skeleton rows={6} /></section>;
  if (!a) return <section className="view"><Empty title="아직 분석이 없습니다." /></section>;
  if (a.state === 'FAILED') return <section className="view"><Info kind="err">{failureMessage(a.errorCode)}</Info></section>;
  if (a.state !== 'REVIEW') {
    return (
      <section className="view">
        <LoadingPanel label={retryNote(a) ?? `${STAGE_LABEL[a.stage] ?? '분석'} 중`} hint="배관 잇기를 적용하면 DWG 변환부터 다시 분석합니다. 끝나면 결과가 이 화면에 나옵니다." />
      </section>
    );
  }
  if (a.stage === 'LAYER_ROLES') {
    return (
      <section className="view">
        <Info kind="warn">레이어 역할을 확정한 분석이 끝난 뒤에 배관을 이을 수 있습니다.
          <div><button className="btn b-sec sm" style={{ marginTop: 8 }} onClick={() => go('layers', projectId)}>레이어 역할 지정으로 →</button></div></Info>
      </section>
    );
  }
  if (topo.isLoading) return <section className="view"><Skeleton rows={6} /></section>;
  if (topo.error) return <section className="view"><ErrorBox error={topo.error} onRetry={() => void topo.refetch()} /></section>;
  if (!scope) {
    return (
      <section className="view">
        <Info kind="warn">서버가 아직 배관 잇기 정보를 주지 않습니다. 서버에 올라가면 이 화면을 쓸 수 있습니다.</Info>
        <button className="btn b-sec sm" onClick={() => go('review', projectId)}>계통 · 도면으로</button>
      </section>
    );
  }

  const { topology: t, groups, primary, related, unknown, readOnly, options } = scope;
  const frags = t.fragments;
  const changeScope = (value: string) => {
    setScopeKey(value);
    setPick(null);
    setUnitPicks([]);
    setFocus(null);
    setZeroOpen(!!value);
  };
  const cancelGroup = (key: string) => setHints({ ...hints, links: hints.links.filter((l) => l.candidate !== key) });
  const list = frags.map((fr, f) => ({ fr, f })).filter(({ f }) => !scopeKey || primary.has(f) || related.has(f));
  const pending = list.reduce((sum, { fr }) => sum + fr.terminals.filter((t) => t.kind === 'PENDING_UNIT').length, 0);
  const open = list.filter(({ fr }) => fr.holdReason !== null && fr.indoorUnitCount > 0).sort((x, y) => y.fr.indoorUnitCount - x.fr.indoorUnitCount);
  const zero = list.filter(({ fr }) => fr.holdReason !== null && fr.indoorUnitCount === 0);
  const hasKind = (fr: TopologyFragment, kind: string) => fr.units.some((x) => x.kind === kind) || fr.terminals.some((x) => x.kind === kind);
  const zeroGroups: [string, typeof zero][] = [
    ['실외기 기호가 있는 묶음', zero.filter(({ fr }) => hasKind(fr, 'OUTDOOR'))],
    ['종류 모르는 장비가 있는 묶음', zero.filter(({ fr }) => !hasKind(fr, 'OUTDOOR') && hasKind(fr, 'UNIT'))],
    ['장비 없는 배관 조각', zero.filter(({ fr }) => !hasKind(fr, 'OUTDOOR') && !hasKind(fr, 'UNIT'))],
  ];
  const done = list.filter(({ fr }) => fr.holdReason === null);
  const sum = linkSummary(t);
  const excluded = hints.excludedAutoLinks ?? [];
  const changed = JSON.stringify(hints) !== JSON.stringify({ links: applied?.links ?? [], units: applied?.units ?? [], excludedAutoLinks: applied?.excludedAutoLinks ?? [] });
  const total = hints.links.length + hints.units.length + excluded.length;

  const nameOf = (p: Point, kind: 'end' | 'outdoor') => {
    const k = ptKey(...p);
    for (const fr of frags) {
      if (kind === 'end' && fr.terminals.some((x) => x.kind === 'OPEN' && ptKey(x.x, x.y) === k)) return `${fr.systemKey} 끝`;
      if (kind === 'end' && fr.units.some((x) => ptKey(x.x, x.y) === k)) return `${fr.systemKey} 장비`;
      if (kind === 'outdoor' && fr.units.some((x) => ptKey(x.x, x.y) === k)) return `${fr.systemKey} 실외기`;
    }
    return kind === 'end' ? '열린 끝' : '실외기';
  };
  const isOutdoorAt = (p: Point) => frags.some((fr) => fr.units.some((x) => x.kind === 'OUTDOOR' && ptKey(x.x, x.y) === ptKey(...p)));

  const canPick = (p: PickRef) => {
    const fr = frags[p.f];
    if (!fr || readOnly) return false;
    const unit = p.kind === 'unit' ? fr.units[p.i] : null;
    const end = p.kind === 'terminal' ? fr.terminals[p.i] : null;
    if (end && (end.kind !== 'OPEN' || fr.holdReason === null || used.has(ptKey(end.x, end.y)))) return false;
    if (unit?.kind === 'INDOOR') return false;
    if (unit?.kind === 'OUTDOOR') {
      if (pick?.kind !== 'terminal') return false;
      if (scopeKey === 'unknown') return true;
    }
    if (!scopeKey) return true;
    if (fr.holdReason === null) return false;
    if (unit?.kind === 'UNIT') return primary.has(p.f);
    if (pick?.kind !== 'terminal') return primary.has(p.f) || unknown.has(p.f);
    // 한쪽은 반드시 선택한 범위에 있어야 한다.
    if (!primary.has(pick.f)) return primary.has(p.f) || (!!end && pick.f === p.f && pick.i === p.i);
    return scopeKey === 'unknown' || primary.has(p.f) || unknown.has(p.f);
  };
  const onPick = (p: PickRef) => {
    if (!canPick(p)) return;
    const fr = frags[p.f];
    if (!fr) return;
    if (p.kind === 'unit') {
      const un = fr.units[p.i];
      if (un.kind === 'UNIT') {
        // 같은 장비를 다시 누르면 뺀다. 끝을 고른 중이었으면 그 고름을 버리고 장비 고르기로 바꾼다
        const on = unitPicks.some((x) => x.f === p.f && x.i === p.i);
        const next = on ? unitPicks.filter((x) => !(x.f === p.f && x.i === p.i)) : [...(pick?.kind === 'terminal' ? [] : unitPicks), p];
        setUnitPicks(next);
        setPick(next[next.length - 1] ?? null);
        return;
      }
      // 실외기는 두 번째로만 고른다(이어질 상대)
      if (!pick || pick.kind !== 'terminal') return notify('먼저 이을 열린 끝을 누르세요.');
      const from = frags[pick.f].terminals[pick.i];
      const suffix = fr.holdReason === null ? ' (완성된 계통)' : '';
      setAsk({ from: [from.x, from.y], to: [un.x, un.y], toOutdoor: true, label: `${frags[pick.f].systemKey} 끝 → ${fr.systemKey} 실외기${suffix}` });
      return;
    }
    const term = fr.terminals[p.i];
    if (term.kind !== 'OPEN' || used.has(ptKey(term.x, term.y))) return;
    if (!pick || pick.kind !== 'terminal') { setPick(p); setUnitPicks([]); return; }
    const from = frags[pick.f].terminals[pick.i];
    if (from.x === term.x && from.y === term.y) { setPick(null); return; }
    setAsk({ from: [from.x, from.y], to: [term.x, term.y], toOutdoor: false, label: `${frags[pick.f].systemKey} 끝 → ${fr.systemKey} 끝` });
  };
  const addLink = (floors: number) => {
    if (!ask) return;
    if (hints.links.length >= 500) return notify('배관 연결은 500곳까지 지정할 수 있습니다.');
    setHints({ ...hints, links: [...hints.links, { from: ask.from, to: ask.to, floors }] });
    setAsk(null);
    setPick(null);
  };
  const outdoorHere = () => {
    if (!pick || pick.kind !== 'terminal' || (scopeKey && !primary.has(pick.f))) return;
    if (hints.units.length >= 500) return notify('장비는 500대까지 지정할 수 있습니다.');
    const term = frags[pick.f].terminals[pick.i];
    setHints({ ...hints, units: [...hints.units, { x: term.x, y: term.y, kind: 'OUTDOOR' }] });
    setPick(null);
  };
  /** 고른 장비 모두에 같은 종류를 정한다 */
  const unitKind = (kind: 'OUTDOOR' | 'INDOOR') => {
    const sel = unitPicks.length ? unitPicks : pick?.kind === 'unit' ? [pick] : [];
    const uns = sel.map((p) => frags[p.f]?.units[p.i]).filter(Boolean);
    if (!uns.length) return;
    const keys = new Set(uns.map((un) => ptKey(un.x, un.y)));
    const units = [...hints.units.filter((h) => !keys.has(ptKey(h.x, h.y))), ...uns.map((un) => ({ x: un.x, y: un.y, kind }))];
    if (units.length > 500) return notify('장비는 500대까지 지정할 수 있습니다.');
    setHints({ ...hints, units });
    setPick(null);
    setUnitPicks([]);
  };
  const focusOn = (f: number, points?: Point[]) => { setFocus({ f, points }); setMtab('draw'); };
  const showLinks = (links: TopologyLink[]) => focusOn(-1, links.flatMap((l) => [l.from, l.to]));
  const singleGroup = scopeKey && groups.size === 1 ? [...groups.values()][0] : null;
  const focusDrawing = (f: number) => {
    if (scopeKey && !primary.has(f) && (readOnly || (!related.has(f) && !unknown.has(f)))) return;
    setFocus({ f });
    if (frags[f]?.holdReason !== null && frags[f]?.indoorUnitCount === 0) setZeroOpen(true);
  };

  const submit = async () => {
    const p = project.data;
    if (!p?.drawing) return;
    setBusy(true);
    setErr(null);
    try {
      // A04 input 전부와 지금까지 지정한 것 전부를 한 번에 보낸다
      await api.startAnalysis(projectId, reanalysisBody(a, p, { topologyHints: hints }));
      setConfirm(false);
      await qc.invalidateQueries({ queryKey: qk.project(projectId) });
      await qc.invalidateQueries({ queryKey: qk.projects });
      notify('새 분석을 시작했습니다. 끝나면 결과가 이 화면에 나옵니다.', 'ok');
    } catch (e) {
      setErr(e);
    } finally {
      setBusy(false);
    }
  };

  const picked = pick && (pick.kind === 'terminal' ? { fr: frags[pick.f], what: '끝' } : { fr: frags[pick.f], what: '장비' });

  return (
    <section className="view lk-view">
      <div className="vh">
        <div>
          <h1>배관 잇기</h1>
          <p>자동으로 잇지 못한 배관의 열린 끝을 실외기나 다른 끝과 이어 주세요. 모아서 [적용]을 한 번 누르면 새 분석으로 계통을 다시 찾습니다. AI는 다시 부르지 않습니다.</p>
        </div>
        <span className="sp" />
        <button className="btn b-ghost sm" onClick={() => go('review', projectId)}>계통 · 도면으로</button>
        <button className="btn b-pri sm" disabled={!changed} onClick={() => setConfirm(true)}>적용 · 새 분석 ({total})</button>
      </div>

      {applied && (applied.links.length > 0 || applied.units.length > 0 || !!applied.excludedAutoLinks?.length) && (
        <Info kind={sum.unlinked ? 'warn' : 'ok'}>
          <b>완성된 계통 {sum.systems}개, 아직 못 이은 배관 {sum.unlinked}묶음</b>
          {sum.unmatched > 0 && <> · 지정 {sum.unmatched}개는 맞는 배관을 찾지 못했습니다. 아래 목록에서 지우고 다시 지정해 주세요.</>}
        </Info>
      )}
      {err != null && <ErrorBox error={err} />}

      <div className="lk-scope">
        <label>작업 계통
          <select value={scopeKey} onChange={(e) => changeScope(e.target.value)} disabled={!!ask || confirm || busy}>
            <option value="">전체 계통</option>
            {Array.from(options, ([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select>
        </label>
        {singleGroup && <button type="button" className="btn b-sec sm" onClick={() => showLinks(singleGroup.links)}>연결 위치 확대</button>}
        <span className="mut12" role="status">
          {!scopeKey ? '계통을 고르면 관련 배관과 연결 후보를 함께 볼 수 있습니다.'
            : readOnly ? '완성된 계통입니다. 다른 배관을 이으려면 작업 계통을 바꾸세요.'
            : related.size ? <>점선으로 표시한 연결 상대는 <b>{[...new Set([...related].map((f) => frags[f].systemKey))].join(', ')}</b>입니다.</>
            : groups.size ? '접속 위치를 확인한 뒤 묶음 전체를 선택하세요.'
            : '연결 후보가 없습니다. 소속 미확인 배관을 확인하세요.'}
          {scopeKey && !readOnly && ' 다른 배관끼리 이으려면 전체 계통을 선택하세요.'}
        </span>
      </div>

      {pending > 0 && <Info kind="warn">
        장비 접속이 의심되는 {pending}곳은 도면에 ×로 표시했습니다. 이 위치는 이을 수 없습니다. 레이어 역할에서 장비가 그려진 레이어를 확인해 주세요.
      </Info>}
      <div className="mtabs lk-tabs">
        {(['list', 'draw', 'hints'] as const).map((m) => (
          <button key={m} className="chip" aria-pressed={mtab === m} onClick={() => setMtab(m)}>{{ list: groups.size ? `연결 후보 ${groups.size}` : `못 이은 배관 ${open.length}`, draw: '도면', hints: `지정 ${total}` }[m]}</button>
        ))}
      </div>

      <div className="lk" data-m={mtab}>
        <aside className="lk-list card" aria-label="못 이은 배관 묶음">
          {groups.size > 0 && <>
            <b className="lk-h">연결 후보 {groups.size}묶음</b>
            <span className="mut12">위치를 확인한 뒤 선택해 주세요. 빈 구간의 길이는 적용 후 직접 확인해야 합니다.</span>
            {Array.from(groups, ([key, { members, links }]) => {
              const selected = groupSelected(links, hints.links);
              const stale = !selected && hints.links.some((l) => l.candidate === key);
              const blocked = links.some((l) => used.has(ptKey(...l.from)) || used.has(ptKey(...l.to)));
              return <div key={key}>
                <button type="button" className={`lk-item ${selected ? 'on' : ''}`} onClick={() => showLinks(links)}>
                  <b>{[...new Set([...members].map((f) => frags[f].systemKey))].join(' ↔ ')} {key.startsWith('CONTACT-') ? '실외기 접속' : '배관 공백'} 보기</b>
                  {links.map(({ from, to }) => <span className="mut12" key={ptKey(...from)}>
                    {Math.hypot(to[0]-from[0], to[1]-from[1]).toFixed(3)} mm
                    <br />({from.map(Math.round).join(', ')}) → ({to.map(Math.round).join(', ')})
                  </span>)}
                </button>
                {stale && <p className="mut12">이전 지정이 현재 후보와 다릅니다. 지우고 다시 선택해 주세요.</p>}
                <button type="button" className="btn b-sec sm" disabled={!selected && !stale && (blocked || !canAddLinks(hints.links.length, links))}
                  onClick={() => {
                    if (selected || stale) cancelGroup(key);
                    else setHints({ ...hints, links: [...hints.links, ...links] });
                    setPick(null);
                    setUnitPicks([]);
                  }}>
                  {stale ? '이전 지정 지우기' : selected ? '선택 취소' : links.length > 1 ? `접속 ${links.length}곳 함께 선택` : '연결 선택'}
                </button>
              </div>;
            })}
          </>}
          <b className="lk-h">이어야 할 묶음 <span className="num">{open.length}</span>개 <span className="mut12">실내기 많은 순</span></b>
          <ul>
            {open.map(({ fr, f }) => <FragmentItem key={f} fr={fr} on={focus?.f === f} used={used} onClick={() => focusOn(f)} />)}
          </ul>
          {zero.length > 0 && (
            <details className="lk-zero" open={zeroOpen} onToggle={(e) => setZeroOpen(e.currentTarget.open)}>
              <summary>실내기 연결이 없는 묶음 {zero.length}개</summary>
              {zeroGroups.filter(([, g]) => g.length > 0).map(([name, g]) => (
                <div key={name}>
                  <b className="lk-h">{name} <span className="num">{g.length}</span></b>
                  <ul>{g.map(({ fr, f }) => <FragmentItem key={f} fr={fr} on={focus?.f === f} used={used} onClick={() => focusOn(f)} />)}</ul>
                </div>
              ))}
            </details>
          )}
          {!scopeKey && done.length > 0 && <p className="mut12">완성된 계통 {new Set(done.map(({ fr }) => fr.systemKey)).size}개는 도면에 흐리게 보입니다.</p>}
        </aside>

        <div className="lk-draw">
          <div className="lk-step" role="status">
            {readOnly ? <span>완성된 계통은 조회만 가능합니다.</span>
              : !picked ? <span><b>1.</b> <b>빨간 점</b>을 누르세요. 빨간 점은 아직 이어지지 않은 배관 끝입니다. 종류를 모르는 장비(마름모)를 누르면 종류를 정할 수 있습니다.</span>
              : pick!.kind === 'terminal' ? <>
                <span><b>2.</b> <b>{picked.fr.systemKey}</b>의 끝을 골랐습니다. 이을 다른 <b>빨간 점</b>이나 <b>실외기</b>(채운 사각형)를 누르세요. 배관 선 중간에는 이을 수 없습니다.</span>
                {(!scopeKey || primary.has(pick!.f)) && <button type="button" className="btn b-sec sm" onClick={outdoorHere}>여기에 실외기</button>}
                <button type="button" className="btn b-ghost sm" onClick={() => setPick(null)}>취소 (Esc)</button>
              </> : <>
                {unitPicks.length > 1
                  ? <span>종류를 모르는 장비 <b className="num">{unitPicks.length}</b>대를 골랐습니다. 모두 무엇인가요? <span className="mut12">다른 장비를 누르면 더하고, 다시 누르면 뺍니다.</span></span>
                  : <span><b>{picked.fr.systemKey}</b>의 종류를 모르는 장비입니다. 무엇인가요? <span className="mut12">다른 장비를 더 누르면 함께 정합니다.</span></span>}
                <button type="button" className="btn b-sec sm" onClick={() => unitKind('OUTDOOR')}>{unitPicks.length > 1 ? `${unitPicks.length}대 모두 ` : ''}실외기</button>
                <button type="button" className="btn b-sec sm" onClick={() => unitKind('INDOOR')}>{unitPicks.length > 1 ? `${unitPicks.length}대 모두 ` : ''}실내기</button>
                <button type="button" className="btn b-ghost sm" onClick={() => { setPick(null); setUnitPicks([]); }}>취소 (Esc)</button>
              </>}
          </div>
          <TopologyViewer topology={t} analysisId={a.analysisId} hasBackground={!!a.hasBackground} hints={hints} used={used} pick={pick} picks={unitPicks} focus={focus}
            scope={scopeKey ? scope : undefined} canPick={canPick} onPick={onPick} onSelectFragment={focusDrawing} />
        </div>

        <aside className="lk-hints card" aria-label="지정한 목록">
          {list.some(({ fr }) => fr.automaticLinks?.length) && <b className="lk-h">자동 연결 근거</b>}
          {list.flatMap(({ fr }) => (fr.automaticLinks ?? []).map((link) => (
            <div key={link.id}>
              <button type="button" className="lk-item" onClick={() => showLinks([link])}>
                <b>{fr.systemNames?.join(', ') || fr.systemKey}</b>
                <span className="lk-why">{link.reason}</span>
              </button>
              <button type="button" className="btn b-sec sm" disabled={!excluded.includes(link.id) && excluded.length >= 500}
                onClick={() => setHints({ ...hints, excludedAutoLinks: excluded.includes(link.id) ? excluded.filter((id) => id !== link.id) : [...excluded, link.id] })}>
                {excluded.includes(link.id) ? '해제 취소' : '자동 연결 해제'}
              </button>
            </div>
          )))}
          {excluded.filter((id) => !frags.some((fr) => fr.automaticLinks?.some((link) => link.id === id))).map((id) => {
            const fragment = frags.find((fr) => fr.excludedAutomaticLinks?.some((link) => link.id === id));
            const link = fragment?.excludedAutomaticLinks?.find((item) => item.id === id);
            return <div key={id}>
              {link && fragment ? <button type="button" className="lk-item" onClick={() => showLinks([link])}>
                <b>{fragment.systemNames?.join(', ') || fragment.systemKey}</b>
                <span className="lk-why">{link.reason}</span>
              </button> : <span className="lk-why">해제한 연결 {id.slice(-6)}</span>}
              <button type="button" className="btn b-sec sm" onClick={() => setHints({ ...hints, excludedAutoLinks: excluded.filter((key) => key !== id) })}>해제한 자동 연결 다시 허용</button>
            </div>;
          })}
          <b className="lk-h">지정 <span className="num">{total}</span>개 {changed && <span className="mut12">적용 전</span>}</b>
          {total === 0 && <p className="mut12">아직 지정한 것이 없습니다.</p>}
          <ul>
            {hints.links.map((l, i) => (
              <li key={'l' + i}>
                {l.candidate ? <span><b>{l.candidate.startsWith('CONTACT-') ? '실외기 접속' : '배관 공백'}</b>
                  <small>({l.from.map(Math.round).join(', ')}) → ({l.to.map(Math.round).join(', ')})</small>
                  <small>지우면 같은 묶음의 선택도 취소됩니다.</small></span>
                  : <span><b>{nameOf(l.from, 'end')}</b> → {isOutdoorAt(l.to) ? nameOf(l.to, 'outdoor') : nameOf(l.to, 'end')}<small className="mut12">{floorsText(l.floors, isOutdoorAt(l.to))}</small></span>}
                <button type="button" className="btn b-ghost sm" aria-label={`잇기 ${i + 1} 지우기`} onClick={() => l.candidate ? cancelGroup(l.candidate) : setHints({ ...hints, links: hints.links.filter((_, j) => j !== i) })}><Icon name="i-x" /></button>
              </li>
            ))}
            {hints.units.map((u, i) => (
              <li key={'u' + i}>
                <span><b>{nameOf([u.x, u.y], 'end')}</b> → {u.kind === 'OUTDOOR' ? '실외기로 지정' : '실내기로 지정'}</span>
                <button type="button" className="btn b-ghost sm" aria-label={`지정 ${i + 1} 지우기`} onClick={() => setHints({ ...hints, units: hints.units.filter((_, j) => j !== i) })}><Icon name="i-x" /></button>
              </li>
            ))}
          </ul>
        </aside>
      </div>

      <FloorsDialog ask={ask} repeated={!!ask?.toOutdoor && used.has(ptKey(...ask.to))} onCancel={() => setAsk(null)} onDone={addLink} />

      <Modal open={confirm} onClose={() => !busy && setConfirm(false)} label="배관 잇기 적용">
        <h2>배관 잇기를 적용할까요?</h2>
        <p><b>이은 곳 {hints.links.length}개, 실외기 및 장비 지정 {hints.units.length}개, 자동 연결 해제 {excluded.length}개</b>를 모두 보내 새 분석을 시작합니다.</p>
        <p className="mut13">DWG 변환부터 다시 하므로 시간이 걸립니다. 이전 분석은 그대로 남고, 레이어 역할이 확정된 분석이라 AI는 다시 부르지 않습니다.</p>
        {confirmedCount(a) > 0 && <p className="info warn" role="note">지금까지 확정한 값은 새 분석으로 이어지지 않습니다. 다시 확정해야 합니다.</p>}
        <div className="mact">
          <button className="btn b-ghost sm" onClick={() => setConfirm(false)} disabled={busy}>취소</button>
          <button className="btn b-pri sm" onClick={submit} disabled={busy}>{busy ? <BusyLabel>요청 중</BusyLabel> : '적용'}</button>
        </div>
      </Modal>
    </section>
  );
}

function FragmentItem({ fr, on, used, onClick }: { fr: TopologyFragment; on: boolean; used: Set<string>; onClick: () => void }) {
  const ends = fr.terminals.filter((x) => x.kind === 'OPEN');
  const linked = ends.filter((x) => used.has(ptKey(x.x, x.y))).length;
  return (
    <li>
      <button type="button" className={`lk-item ${on ? 'on' : ''}`} onClick={onClick} aria-label={`${fr.systemKey} 묶음 보기`}>
        <span className="lk-name"><b>{fr.systemKey}</b><span className="mut12">실내기 {fr.indoorUnitCount}대</span></span>
        <span className="lk-why">{holdLabel(fr.holdReason)}{ends.length > 0 && <> · 열린 끝 {ends.length}{linked ? ` (이음 ${linked})` : ''}</>}</span>
        {fr.connectionReasons?.map((reason) => <span className="lk-why" key={reason}>{reason}</span>)}
      </button>
    </li>
  );
}

/** 실외기가 위면 양수, 같은 층 0, 아래면 음수. 기본값 없이 꼭 받는다(빈 값을 0으로 보내면 배관 길이가 조용히 짧아진다) */
function FloorsDialog({ ask, repeated, onCancel, onDone }: { ask: { toOutdoor: boolean; label: string } | null; repeated: boolean; onCancel: () => void; onDone: (n: number) => void }) {
  const [v, setV] = useState('');
  const [error, setError] = useState('');
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    setV(''); setError('');
    // 확인 창은 첫 단추에 초점을 두므로, 그 뒤에 입력 칸으로 옮긴다
    const t = setTimeout(() => input.current?.focus(), 60);
    return () => clearTimeout(t);
  }, [ask]);
  if (!ask) return null;
  const q = ask.toOutdoor ? '실외기가 몇 층 위에 있나요?' : '이어질 끝이 몇 층 위에 있나요?';
  const ok = () => {
    const s = v.trim();
    if (!/^-?\d+$/.test(s)) return setError('층 수를 정수로 입력해 주세요. 같은 층이면 0, 아래면 음수입니다.');
    onDone(Number(s));
  };
  return (
    <Modal open onClose={onCancel} label="층 차이">
      <h2>{q}</h2>
      <p className="mut13">{ask.label}</p>
      {repeated && <p className="info warn" role="alert">이미 지정한 실외기입니다. 같은 접속점에 여러 배관을 이으면 재분석에서 해당 연결이 모두 보류될 수 있습니다.</p>}
      <label className="f">층 차이
        <input ref={input} type="text" inputMode="numeric" value={v} placeholder="예: 3" aria-invalid={!!error || undefined}
          onChange={(e) => { setV(e.target.value); setError(''); }} onKeyDown={(e) => { if (e.key === 'Enter') ok(); }} />
      </label>
      <p className="mut12">{ask.toOutdoor ? '실외기' : '이어질 끝'}이 위면 양수, 같은 층이면 0, 아래면 음수입니다.</p>
      {error && <p className="info err del-error" role="alert">{error}</p>}
      <div className="mact">
        <button className="btn b-ghost sm" onClick={onCancel}>취소</button>
        <button className="btn b-pri sm" onClick={ok}>잇기</button>
      </div>
    </Modal>
  );
}

const floorsText = (n: number, outdoor: boolean) => {
  const who = outdoor ? '실외기' : '끝';
  return n > 0 ? `${who}가 ${n}층 위` : n < 0 ? `${who}가 ${-n}층 아래` : '같은 층';
};

