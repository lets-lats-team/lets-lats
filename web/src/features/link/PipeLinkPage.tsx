import { useEffect, useMemo, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { api } from '../../api/adapter';
import type { Point, TopologyFragment, TopologyHints, TopologyLink, TopologyPipeNote, TopologySuggestion } from '../../api/contracts';
import { InvestigationDetails } from '../investigation/InvestigationDetails';
import { Empty, ErrorBox, Info, Modal, Skeleton } from '../../components/ui';
import { BusyLabel, LoadingPanel, STAGE_LABEL } from '../../components/Loading';
import { Icon } from '../../components/Sprite';
import { useCurrent } from '../../hooks/useCurrent';
import { qk, useTopology } from '../../hooks/queries';
import { failureMessage, retryNote } from '../../lib/analysisFailure';
import { go } from '../../lib/router';
import { reanalysisBody } from '../../lib/reanalysis';
import { canAddLinks, canPickTopology, connectionPartners, fragmentName, groupSelected, holdAction, holdLabel, linkScope, linkSummary, pipeNoteLabel, plainLink, pointOwner, ptKey, sameLink, type PickRef } from '../../lib/topology';
import { useUi } from '../../store/uiStore';
import { TopologyViewer } from './TopologyViewer';
import { confirmedCount } from '../../lib/names';
import { regionAt, UNKNOWN_FLOOR } from '../../lib/floors';

const EMPTY: TopologyHints = { links: [], units: [], excludedAutoLinks: [] };

/**
 * 배관 잇기: 자동으로 못 이은 배관 묶음의 열린 끝을 담당자가 실외기나 다른 열린 끝과 잇는다.
 * 지정은 모아 두었다가 [적용]으로 한 번에 보낸다(A03 topologyHints, 지금까지 지정한 것 전부).
 * 확정된 레이어 역할을 사용하고 필요한 문구 판독만 다시 한다.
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
  const [focus, setFocus] = useState<{ f: number; points?: Point[]; noteId?: string; keepView?: boolean } | null>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const [history, setHistory] = useState<TopologyHints[]>([]);
  const [scopeKey, setScopeKey] = useState('');
  const [scopeFit, setScopeFit] = useState(0);
  /** 층 수를 물어볼 잇기 */
  const [ask, setAsk] = useState<{ from: Point; to: Point; fromLevel?: number | null; toLevel?: number | null; toOutdoor: boolean; label: string; fromLabel: string; toLabel: string } | null>(null);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const [mtab, setMtab] = useState<'list' | 'draw' | 'recommend' | 'hints'>('draw');
  const [leftCollapsed, setLeftCollapsed] = useState(false);
  const [rightCollapsed, setRightCollapsed] = useState(false);
  const drawing = useRef<HTMLDivElement>(null);
  /** 실내기 연결이 없는 묶음 접힘. 도면에서 그 묶음을 고르면 연다 */
  const [zeroOpen, setZeroOpen] = useState(false);

  // 이전에 적용한 지정(A04 input.topologyHints)부터 시작한다. 분석은 매번 처음부터 하므로 전부 다시 보낸다
  const applied = a?.input.topologyHints ?? null;
  useEffect(() => {
    setHints({ links: [...(applied?.links ?? [])], units: [...(applied?.units ?? [])], excludedAutoLinks: [...(applied?.excludedAutoLinks ?? [])] });
    setPick(null);
    setUnitPicks([]);
    setZeroOpen(false);
    const key = new URLSearchParams(location.hash.split('?')[1]).get('system');
    setScopeKey(key ? `open:${key}` : '');
    setScopeFit(n => n + 1);
    setPreview(null);
    setHistory([]);
    setFocus(null);
    setAsk(null);
    setConfirm(false);
  }, [a?.analysisId]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === 'Escape' && !ask && !confirm) { setPick(null); setUnitPicks([]); } };
    addEventListener('keydown', k);
    return () => removeEventListener('keydown', k);
  }, [ask, confirm]);

  useEffect(() => {
    if (focus && mtab === 'draw' && window.matchMedia('(max-width: 980px)').matches) {
      drawing.current?.scrollIntoView({ block: 'start' });
    }
  }, [focus, mtab]);

  const scope = useMemo(() => topo.data && linkScope(topo.data, scopeKey), [topo.data, scopeKey]);
  useEffect(() => {
    if (!scope || !scopeKey || scope.options.has(scopeKey)) return;
    const completed = scopeKey.replace(/^open:/, 'done:');
    setScopeKey(scope.options.has(completed) ? completed : '');
  }, [scope, scopeKey]);
  /** 이미 이은 열린 끝. 한 끝은 한 번만 잇는다 */
  const used = useMemo(() => {
    const s = new Set<string>();
    hints.links.forEach((l) => { s.add(ptKey(...l.from)); s.add(ptKey(...l.to)); });
    hints.units.forEach((u) => s.add(ptKey(u.x, u.y)));
    scope?.aliases.forEach((alias, key) => { if (s.has(key)) s.add(alias); });
    return s;
  }, [hints, scope]);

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
  const notes = t.pipeNotes ?? [];
  const focusedNote = notes.find(n => n.id === focus?.noteId);
  const updateHints = (next: TopologyHints) => {
    setHistory((prior) => [...prior, hints]);
    setHints(next);
  };
  const undo = () => {
    if (!history.length) return;
    setHints(history[history.length - 1]);
    setHistory(history.slice(0, -1));
    setPick(null);
  };
  const changeScope = (value: string) => {
    setScopeKey(value);
    setScopeFit(n => n + 1);
    setPick(null);
    setUnitPicks([]);
    setFocus(null);
    setPreview(null);
    setZeroOpen(!!value);
  };
  const showNote = (note: TopologyPipeNote) => {
    changeScope('');
    setFocus({ f: -1, noteId: note.id, points: note.terminal ? [note.point, note.terminal] : [note.point] });
    setMtab('draw');
  };
  const cancelGroup = (key: string) => updateHints({ ...hints, links: hints.links.filter((l) => l.candidate !== key) });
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
  const restored = new Set(frags.flatMap((fr) => fr.excludedAutomaticLinks ?? []).filter((auto) => hints.links.some((l) =>
    ptKey(...l.from) === ptKey(...auto.from) && ptKey(...l.to) === ptKey(...auto.to))).map((l) => l.id));
  const visibleExcluded = excluded.filter((id) => !restored.has(id));
  const changed = JSON.stringify(hints) !== JSON.stringify({ links: applied?.links ?? [], units: applied?.units ?? [], excludedAutoLinks: applied?.excludedAutoLinks ?? [] });
  const total = hints.links.length + hints.units.length + visibleExcluded.length;

  const nameOf = (p: Point, kind: 'end' | 'outdoor', fr = pointOwner(frags, p)) => {
    const floor = t.floorRegions?.length ? `${regionAt(t.floorRegions, p)?.floor ?? UNKNOWN_FLOOR} ` : '';
    return `${floor}${(fr ? fragmentName(fr) : kind === 'outdoor' ? '실외기' : '배관 끝').slice(0, 450)} (${p.map(Math.round).join(', ')})`;
  };
  const isOutdoorAt = (p: Point) => frags.some((fr) => fr.units.some((x) => x.kind === 'OUTDOOR' && ptKey(x.x, x.y) === ptKey(...p)));

  const canPick = (p: PickRef) => canPickTopology(scope, scopeKey, used, pick, p, hints.links.length);
  const onPick = (p: PickRef) => {
    if (!canPick(p)) return;
    if (focus?.noteId || preview) setFocus(null);
    const fr = frags[p.f];
    if (!fr) return;
    setPreview(null);
    if (p.kind === 'unit') {
      const un = fr.units[p.i];
      if (un.kind === 'UNIT') {
        // 같은 장비를 다시 누르면 뺀다.
        const on = unitPicks.some((x) => x.f === p.f && x.i === p.i);
        const next = on ? unitPicks.filter((x) => !(x.f === p.f && x.i === p.i)) : [...unitPicks, p];
        setUnitPicks(next);
        setPick(next[next.length - 1] ?? null);
        return;
      }
      // 실외기는 두 번째로만 고른다(이어질 상대)
      if (!pick || pick.kind !== 'terminal') return notify('먼저 이을 열린 끝을 누르세요.');
      const from = frags[pick.f].terminals[pick.i];
      const suffix = fr.holdReason === null ? ' (완성된 계통)' : '';
      chooseLink({ from: [from.x, from.y], to: [un.x, un.y], fromLevel: from.level, toLevel: un.level,
        fromLabel: nameOf([from.x, from.y], 'end', frags[pick.f]), toLabel: nameOf([un.x, un.y], 'outdoor', fr),
        toOutdoor: true, label: `${fragmentName(frags[pick.f])} → ${fragmentName(fr)}${suffix}` });
      return;
    }
    const term = fr.terminals[p.i];
    if (term.kind !== 'OPEN' || used.has(ptKey(term.x, term.y))) return;
    if (!pick || pick.kind !== 'terminal') { setPick(p); setUnitPicks([]); return; }
    const from = frags[pick.f].terminals[pick.i];
    if (from.x === term.x && from.y === term.y) { setPick(null); return; }
    chooseLink({ from: [from.x, from.y], to: [term.x, term.y], fromLevel: from.level, toLevel: term.level,
      fromLabel: nameOf([from.x, from.y], 'end', frags[pick.f]), toLabel: nameOf([term.x, term.y], 'end', fr),
      toOutdoor: false, label: `${fragmentName(frags[pick.f])} → ${fragmentName(fr)}` });
  };
  const addLink = (floors: number, row = ask) => {
    if (!row) return;
    if (Math.abs(floors) > 100) return notify('층 차이는 100층까지 지정할 수 있습니다.');
    if (hints.links.length >= 500) return notify('배관 연결은 500곳까지 지정할 수 있습니다.');
    updateHints({ ...hints, links: [...hints.links, { from: row.from, to: row.to, floors,
      fromLabel: row.fromLabel, toLabel: row.toLabel }] });
    setAsk(null);
    setPick(null);
  };
  const chooseLink = (row: NonNullable<typeof ask>) => {
    if (row.fromLevel != null && row.toLevel != null) addLink(row.toLevel - row.fromLevel, row);
    else setAsk(row);
  };
  const outdoorHere = () => {
    if (!pick || pick.kind !== 'terminal' || (scopeKey && !primary.has(pick.f))) return;
    if (hints.units.length >= 500) return notify('장비는 500대까지 지정할 수 있습니다.');
    const term = frags[pick.f].terminals[pick.i];
    updateHints({ ...hints, units: [...hints.units, { x: term.x, y: term.y, kind: 'OUTDOOR' }] });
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
    updateHints({ ...hints, units });
    setPick(null);
    setUnitPicks([]);
  };
  const focusOn = (f: number, points?: Point[]) => { setFocus({ f, points }); setMtab('draw'); };
  const showAssigned = () => { setRightCollapsed(false); setMtab('hints'); };
  const showLinks = (links: TopologyLink[]) => focusOn(-1, links.flatMap((l) => [l.from, l.to]));
  const strong = (links: TopologySuggestion[]) => links.every((l) => !l.candidate?.startsWith('AGENT-') && (l.strong ?? !l.candidate?.startsWith('RISER-')));
  const investigation = a.suggestedInputs?.investigation?.kind === 'LINKS' ? a.suggestedInputs.investigation : null;
  const recommendations = [...groups.entries()].filter(([, group]) => !groupSelected(group.links, hints.links))
    .sort((a, b) => Number(strong(b[1].links)) - Number(strong(a[1].links)));
  const chosenKeys = new Set(hints.links.map((l) => l.candidate));
  const selectedChoices = new Set(t.fragments.flatMap((fr) => fr.suggestions ?? [])
    .filter((l) => l.choiceGroup && chosenKeys.has(l.candidate)).map((l) => l.choiceGroup));
  const choiceTaken = (links: TopologySuggestion[]) => !!links[0].choiceGroup && selectedChoices.has(links[0].choiceGroup);
  const pointsOf = (links: TopologyLink[]) => links.flatMap((l) => [ptKey(...l.from), ptKey(...l.to)]).flatMap(key => {
    const alias = scope.aliases.get(key);
    return alias === undefined ? [key] : [key, alias];
  });
  const canRecommend = (links: TopologySuggestion[]) => canAddLinks(hints.links.length, links)
    && !choiceTaken(links) && !pointsOf(links).some((p) => used.has(p));
  const wasExcluded = (links: TopologyLink[]) => frags.some((fr) => fr.excludedAutomaticLinks?.some((a) => links.some((l) =>
    ptKey(...a.from) === ptKey(...l.from) && ptKey(...a.to) === ptKey(...l.to))));
  const showRecommendation = (key: string, links: TopologySuggestion[]) => {
    setPreview(key);
    setPick(null);
    setUnitPicks([]);
    showLinks(links);
  };
  const applyRecommendations = (keys: string[]) => {
    const next = [...hints.links];
    const occupied = new Set(used);
    const choices = new Set(selectedChoices);
    for (const key of keys) {
      const group = groups.get(key);
      if (!group || !canAddLinks(next.length, group.links) || pointsOf(group.links).some((p) => occupied.has(p))) continue;
      const choice = group.links[0].choiceGroup;
      if (choice && choices.has(choice)) continue;
      next.push(...group.links.map((l) => plainLink({ ...l, fromLabel: l.fromLabel ?? nameOf(l.from, 'end'),
        toLabel: l.toLabel ?? nameOf(l.to, isOutdoorAt(l.to) ? 'outdoor' : 'end') })));
      pointsOf(group.links).forEach((p) => occupied.add(p));
      if (choice) choices.add(choice);
    }
    if (next.length === hints.links.length) return;
    updateHints({ ...hints, links: next });
    setPick(null);
    setUnitPicks([]);
    const following = recommendations.find(([, group]) => !groupSelected(group.links, next)
      && !choices.has(group.links[0].choiceGroup) && pointsOf(group.links).every((p) => !occupied.has(p)));
    setFocus(null);
    if (following) { setPreview(following[0]); setMtab('draw'); }
    else { setPreview(null); setMtab('hints'); }
  };
  const selectedRecommendation = preview ? groups.get(preview)?.links : undefined;
  const strongAvailable = recommendations.filter(([, group]) => strong(group.links) && !wasExcluded(group.links) && canRecommend(group.links));
  const batch = strongAvailable.filter(([key, group]) => !strongAvailable.some(([other, candidate]) => {
    if (key === other) return false;
    const occupied = new Set(pointsOf(candidate.links));
    return pointsOf(group.links).some((p) => occupied.has(p));
  }));
  const partners = connectionPartners(scope, scopeKey, used, pick, hints.links.length);
  const outsidePartners = scopeKey && !partners.length ? connectionPartners(scope, '', used, pick, hints.links.length) : [];
  const origin = pick?.kind === 'terminal' ? frags[pick.f].terminals[pick.i] : null;
  const evidenceRanks = new Map<string, number>();
  if (origin) {
    const first = ptKey(origin.x, origin.y);
    for (const { links } of groups.values()) for (const link of links) {
      const a = ptKey(...link.from), b = ptKey(...link.to);
      const sourceAlias = scope.aliases.get(first);
      const partner = a === first || a === sourceAlias ? b : b === first || b === sourceAlias ? a : null;
      if (partner) {
        for (const key of [partner, scope.aliases.get(partner) ?? partner]) {
          evidenceRanks.set(key, Math.max(evidenceRanks.get(key) ?? 0, link.strong ? 2 : 1));
        }
      }
    }
  }
  const evidencePartner = (p: { x: number; y: number }) => evidenceRanks.get(ptKey(p.x, p.y)) ?? 0;
  const distance = (p: { x: number; y: number; level?: number | null }) => origin && (origin.level == null || p.level === origin.level)
    ? Math.hypot(p.x-origin.x, p.y-origin.y) : Number.MAX_VALUE;
  const rank = origin ? partners.sort((a, b) => evidencePartner(b.point) - evidencePartner(a.point)
    || distance(a.point) - distance(b.point)).slice(0, 3) : [];
  const resultOf = (link: TopologyLink) => {
    for (const fr of frags) {
      const row = fr.appliedLinks?.find((l) => sameLink(l, link));
      if (row) return { row, fr };
    }
    return undefined;
  };
  const titleOf = (l: TopologySuggestion) => `${l.fromLabel ?? nameOf(l.from, 'end')} → ${l.toLabel ?? nameOf(l.to, isOutdoorAt(l.to) ? 'outdoor' : 'end')}`;
  const singleGroup = scopeKey && groups.size === 1 ? [...groups.values()][0] : null;
  const focusDrawing = (f: number) => {
    if (scopeKey && !primary.has(f) && (readOnly || (!related.has(f) && !unknown.has(f)))) return;
    setFocus({ f, keepView: true });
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
  const startAvailable = (value: string, kind: PickRef['kind']) => frags.some((fr, f) =>
    (kind === 'terminal' ? fr.terminals : fr.units).some((_, i) => canPickTopology(scope, value, used, null, { kind, f, i })));
  const openAvailable = startAvailable(scopeKey, 'terminal');
  const unitAvailable = startAvailable(scopeKey, 'unit');
  const canStartLink = openAvailable && hints.links.length < 500 && (pick?.kind === 'terminal' ? partners.length > 0 :
    frags.some((fr, f) => fr.terminals.some((_, i) => {
      const ref = { kind: 'terminal' as const, f, i };
      return canPickTopology(scope, scopeKey, used, null, ref) && connectionPartners(scope, scopeKey, used, ref, hints.links.length).length > 0;
    })));
  const otherAvailable = !picked && !openAvailable && !unitAvailable && scopeKey && !readOnly &&
    (startAvailable('', 'terminal') || startAvailable('', 'unit'));
  const directions = [recommendations.length ? '추천 근거를 확인하세요.' : '', canStartLink ? '빨간 점에서 배관 끝을 직접 이을 수 있습니다.' : '',
    unitAvailable ? '종류를 모르는 장비를 지정할 수 있습니다.' : ''].filter(Boolean).join(' ');

  return (
    <section className="view lk-view">
      <div className="vh">
        <div>
          <h1>배관 잇기</h1>
          <p>{directions || '현재 연결 상태와 기존 지정을 확인할 수 있습니다.'} [적용]하면 확정한 레이어 역할로 계통을 다시 분석합니다.</p>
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
      {notes.length > 0 && <details className="lk-note-box card">
        <summary>도면 글씨 {notes.length}개 (접속 확인 {notes.filter(n => n.status === 'ATTACHED').length}곳, 확인 필요 {notes.filter(n => n.status === 'HELD').length}개)</summary>
        <div className="lk-notes" aria-label="도면 글씨 원문 목록">
          {[...notes].sort((a, b) => ['ATTACHED', 'HELD', 'CLASSIFIED', 'IGNORED'].indexOf(a.status) - ['ATTACHED', 'HELD', 'CLASSIFIED', 'IGNORED'].indexOf(b.status)).map(note =>
            <button className="lk-item" type="button" key={note.id} aria-label={`${note.text} 원문 위치 보기`}
              onClick={e => { showNote(note); e.currentTarget.closest('details')?.removeAttribute('open'); }}>
              <NoteText note={note} />
              <span className="lk-why">원문 위치 보기</span>
            </button>)}
        </div>
      </details>}
      <div className="mtabs lk-tabs">
        {(['list', 'recommend', 'draw', 'hints'] as const).map((m) => (
          <button key={m} className="chip" aria-pressed={mtab === m} onClick={() => setMtab(m)}>{{ list: `배관 ${open.length}`, recommend: `추천 ${recommendations.length}`, draw: '도면', hints: `지정 ${total}` }[m]}</button>
        ))}
      </div>

      <div className="lk" data-m={mtab} data-left-collapsed={leftCollapsed} data-right-collapsed={rightCollapsed}>
        <aside id="lk-left-panel" className="lk-list card" aria-label="못 이은 배관 묶음">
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
        <button type="button" className="lk-panel-toggle lk-left-toggle" aria-controls="lk-left-panel" aria-expanded={!leftCollapsed}
          aria-label={leftCollapsed ? '왼쪽 배관 묶음 펼치기' : '왼쪽 배관 묶음 접기'}
          title={leftCollapsed ? '왼쪽 배관 묶음 펼치기' : '왼쪽 배관 묶음 접기'}
          onClick={() => setLeftCollapsed(v => !v)}><Icon name={leftCollapsed ? 'i-right' : 'i-left'} /></button>

        <div className="lk-draw" ref={drawing}>
          <div className="lk-step" role="status">
            {focusedNote ? <>
              <span><NoteText note={focusedNote} /></span>
              <button type="button" className="btn b-ghost sm" onClick={() => setFocus(null)}>닫기</button>
            </> : selectedRecommendation?.length ? <>
              <span><b>{titleOf(selectedRecommendation[0])}</b><br />{selectedRecommendation[0].reason ?? '배관 접속 위치를 확인해 주세요.'}</span>
              <button className="btn b-sec sm" onClick={() => showLinks(selectedRecommendation)}>연결 위치 보기</button>
              <button className="btn b-pri sm" disabled={!canRecommend(selectedRecommendation)} onClick={() => applyRecommendations([preview!])}>잇기</button>
              <button className="btn b-ghost sm" onClick={() => { setPreview(null); setFocus(null); }}>취소</button>
            </> : readOnly ? <span>완성된 계통은 조회만 가능합니다.</span>
              : !picked ? <>
                <span>{canStartLink ? <><b>1.</b> <b>빨간 점</b>을 누르세요. 빨간 점은 아직 이어지지 않은 배관 끝입니다.</>
                  : openAvailable ? hints.links.length >= 500 ? '배관 연결은 500곳까지 지정할 수 있습니다. 기존 지정을 확인해 주세요.'
                    : scopeKey ? '현재 작업 계통에 이을 수 있는 상대가 없습니다. 빨간 점을 선택하면 다른 계통의 상대나 실외기 직접 지정 여부를 확인할 수 있습니다.'
                    : '현재 이을 수 있는 다른 열린 끝이나 실외기가 없습니다. 빨간 점을 선택하면 실외기 직접 지정 여부를 확인할 수 있습니다.'
                  : '현재 선택할 수 있는 열린 끝이 없습니다.'} {unitAvailable && '종류를 모르는 장비(마름모)를 누르면 종류를 정할 수 있습니다.'}</span>
                {otherAvailable && <button type="button" className="btn b-sec sm" onClick={() => changeScope('')}>전체 계통 보기</button>}
                {!openAvailable && !unitAvailable && total > 0 && <button type="button" className="btn b-sec sm" onClick={showAssigned}>지정한 목록 보기</button>}
              </>
              : pick!.kind === 'terminal' ? <>
                <span><b>2.</b> <b>{fragmentName(picked.fr)}</b>의 끝을 골랐습니다. {partners.length
                  ? <>이을 수 있는 상대가 {partners.length}곳 있습니다. 진하게 표시된 끝이나 실외기를 누르세요. 화면 밖의 상대는 위치 보기로 이동할 수 있습니다.</>
                  : hints.links.length >= 500 ? '배관 연결은 500곳까지 지정할 수 있습니다. 기존 지정을 확인해 주세요.'
                  : outsidePartners.length ? '현재 작업 계통에 이을 수 있는 상대가 없습니다. 전체 계통에서 상대를 찾을 수 있습니다.'
                  : '현재 이을 수 있는 다른 열린 끝이나 실외기가 없습니다. 기존 연결과 장비 지정을 확인해 주세요.'}</span>
                {rank.map(({ point, ref }, i) => <button key={`${ref.kind}:${ref.f}:${ref.i}`} type="button" className="btn b-sec sm" onClick={() => focusOn(ref.f, [[point.x, point.y]])}>{i+1}. {point.floor ?? '층 미확인'} {frags[ref.f].systemKey} {ref.kind === 'unit' ? '실외기' : '배관 끝'} 위치 보기</button>)}
                {outsidePartners.length > 0 && <button type="button" className="btn b-sec sm" onClick={() => { setScopeKey(''); setFocus(null); }}>전체 계통에서 상대 찾기</button>}
                {!partners.length && !outsidePartners.length && total > 0 && <button type="button" className="btn b-sec sm" onClick={showAssigned}>지정한 목록 보기</button>}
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
            preview={selectedRecommendation} previewMembers={preview ? groups.get(preview)?.members : undefined} ranks={rank.map(({ ref }) => ref)} scope={scopeKey ? scope : undefined}
            scopeFit={scopeFit} canPick={canPick} onPick={onPick} onSelectFragment={focusDrawing} />
        </div>

        <button type="button" className="lk-panel-toggle lk-right-toggle" aria-controls="lk-right-panel" aria-expanded={!rightCollapsed}
          aria-label={rightCollapsed ? '오른쪽 추천 및 지정 펼치기' : '오른쪽 추천 및 지정 접기'}
          title={rightCollapsed ? '오른쪽 추천 및 지정 펼치기' : '오른쪽 추천 및 지정 접기'}
          onClick={() => setRightCollapsed(v => !v)}><Icon name={rightCollapsed ? 'i-left' : 'i-right'} /></button>
        <aside id="lk-right-panel" className="lk-hints card" aria-label="지정한 목록">
          <div className="lk-recommend">
            <b className="lk-h">추천 배관 잇기 {recommendations.length}묶음</b>
            {batch.length > 0 && <button type="button" className="btn b-pri sm" disabled={hints.links.length + batch.reduce((n, [, group]) => n + group.links.length, 0) > 500} onClick={() => applyRecommendations(batch.map(([key]) => key))}>추천 모두 잇기 ({batch.length})</button>}
            {!recommendations.length && <p className="mut12">{canStartLink ? '근거를 확인할 수 있는 추천이 남아 있지 않습니다. 도면에서 열린 끝을 확인하고 직접 이으세요.' : '현재 추천할 배관이 없습니다. 배관 묶음의 보류 이유와 자동 연결 근거를 확인하세요.'}</p>}
            {recommendations.map(([key, { links }]) => {
              const stale = hints.links.some((l) => l.candidate === key);
              const first = links[0];
              const investigated = investigation?.linkProposals?.find((proposal) => proposal.candidate === key);
              return <div className="lk-recommend-card" key={key}>
                <button type="button" className={`lk-item ${preview === key ? 'on' : ''}`} aria-pressed={preview === key} onClick={() => showRecommendation(key, links)}>
                  <b>{titleOf(first)}</b>{links.length > 1 && <span>접속 {links.length}곳 함께 잇기</span>}
                  <span className="mut12">{strong(links) ? '확인된 근거' : '끝 위치 확인 필요'} / {floorsText(first.floors, false)}</span>
                  {investigated && <span className="mut12">AI가 조사함</span>}
                  {first.choiceGroup && <span className="mut12">같은 실외기의 대안 중 한 곳을 선택합니다.</span>}
                  {!key.startsWith('RISER-') && links.filter((l) => l.floors === 0).map((l) => <span className="mut12" key={ptKey(...l.from)}>{Math.hypot(l.to[0]-l.from[0], l.to[1]-l.from[1]).toFixed(3)} mm</span>)}
                </button>
                <button type="button" className="lk-reason" onClick={() => {
                  setPreview(key); setPick(null); setUnitPicks([]);
                  if (first.evidence?.length) focusOn(-1, first.evidence);
                  else showLinks(links);
                }}>{first.reason ?? (key.startsWith('CONTACT-') ? '실외기 접속면 확인' : '배관 공백 확인')} <span>근거 위치 보기</span></button>
                {!!first.evidenceHandles?.length && <details className="lk-evidence-ids"><summary>원본 개체 {first.evidenceHandles.length}개</summary><span className="mut12">{first.evidenceHandles.join(', ')}</span></details>}
                {investigated && <details className="lk-evidence-ids"><summary>AI 조사 근거 보기</summary><ul className="mut12">{investigated.evidence.map((fact, i) => <li key={i}>{fact}</li>)}</ul></details>}
                {stale && <p className="mut12">이전 지정이 현재 추천과 다릅니다. 지우고 다시 선택해 주세요.</p>}
                {!stale && choiceTaken(links) && <p className="mut12">같은 실외기의 다른 연결을 먼저 적용하거나 되돌려 주세요.</p>}
                <button type="button" className="btn b-sec sm" disabled={!stale && !canRecommend(links)} onClick={() => stale ? cancelGroup(key) : applyRecommendations([key])}>{stale ? '이전 지정 지우기' : '잇기'}</button>
              </div>;
            })}
            {investigation && <InvestigationDetails result={investigation} />}
          </div>
          <div className="lk-assigned">
          <b className="lk-h">지정 <span className="num">{total}</span>개 {changed && <span className="mut12">적용 전</span>}</b>
          {history.length > 0 && <button type="button" className="btn b-sec sm" onClick={undo}>되돌리기</button>}
          {total === 0 && <p className="mut12">아직 지정한 것이 없습니다.</p>}
          <ul>
            {hints.links.map((l, i) => {
              const result = resultOf(l);
              const saved = applied?.links.some((row) => sameLink(row, l));
              const recommendation = groups.get(l.candidate ?? '')?.links.find((row) => sameLink(row, l));
              const row = { ...(result?.row ?? recommendation ?? l), fromLabel: l.fromLabel ?? result?.row.fromLabel ?? recommendation?.fromLabel,
                toLabel: l.toLabel ?? result?.row.toLabel ?? recommendation?.toLabel };
              return <li key={'l' + i}>
                <button type="button" className="lk-saved" onClick={() => { setPreview(null); showLinks([l]); }}>
                  <b>{titleOf(row)}</b><small>{floorsText(l.floors, isOutdoorAt(l.to))}</small>
                  {saved && <small className="lk-why">{result ? result.fr.holdReason === null && !result.row.remainingReason ? '완성' : `이어졌지만 아직 미완성. ${result.row.remainingReason ?? `${holdLabel(result.fr.holdReason)}. ${holdAction(result.fr.holdReason)}`}`
                    : frags.some((fr) => fr.appliedLinks != null) ? '자리를 찾지 못함. 원래 접속 위치를 확인하고 다시 지정해 주세요.' : '이 분석에 적용 결과 기록이 없습니다. 다시 분석하여 확인해 주세요.'}</small>}
                  {!saved && <small className="mut12">적용 전</small>}
                </button>
                <button type="button" className="btn b-ghost sm" aria-label={`잇기 ${i + 1} 지우기`} onClick={() => l.candidate ? cancelGroup(l.candidate) : updateHints({ ...hints, links: hints.links.filter((_, j) => j !== i) })}><Icon name="i-x" /></button>
              </li>;
            })}
            {hints.units.map((u, i) => <li key={'u' + i}>
              <button type="button" className="lk-saved" onClick={() => focusOn(-1, [[u.x, u.y]])}><b>{nameOf([u.x, u.y], 'end')}</b> → {u.kind === 'OUTDOOR' ? '실외기로 지정' : '실내기로 지정'}</button>
              <button type="button" className="btn b-ghost sm" aria-label={`지정 ${i + 1} 지우기`} onClick={() => updateHints({ ...hints, units: hints.units.filter((_, j) => j !== i) })}><Icon name="i-x" /></button>
            </li>)}
          </ul>
          {list.some(({ fr }) => fr.automaticLinks?.length) && <b className="lk-h">자동 연결 근거</b>}
          {list.flatMap(({ fr }) => (fr.automaticLinks ?? []).map((link) => (
            <div key={link.id}>
              <button type="button" className="lk-item" onClick={() => showLinks([link])}>
                <b>{fr.systemNames?.join(', ') || fr.systemKey}</b>
                <span className="lk-why">{link.reason}</span>
              </button>
              <button type="button" className="btn b-sec sm" disabled={!excluded.includes(link.id) && excluded.length >= 500}
                onClick={() => updateHints({ ...hints, excludedAutoLinks: excluded.includes(link.id) ? excluded.filter((id) => id !== link.id) : [...excluded, link.id] })}>
                {excluded.includes(link.id) ? '해제 취소' : '자동 연결 해제'}
              </button>
            </div>
          )))}
          {visibleExcluded.filter((id) => !frags.some((fr) => fr.automaticLinks?.some((link) => link.id === id))).map((id) => {
            const fragment = frags.find((fr) => fr.excludedAutomaticLinks?.some((link) => link.id === id));
              const link = fragment?.excludedAutomaticLinks?.find((item) => item.id === id);
            return <div key={id}>
              {link && fragment ? <button type="button" className="lk-item" onClick={() => showLinks([link])}>
                <b>{fragment.systemNames?.join(', ') || fragment.systemKey}</b>
                <span className="lk-why">{link.reason}</span>
              </button> : <span className="lk-why">해제한 연결 {id.slice(-6)}</span>}
              <button type="button" className="btn b-sec sm" onClick={() => updateHints({ ...hints, excludedAutoLinks: excluded.filter((key) => key !== id) })}>해제한 자동 연결 다시 허용</button>
            </div>;
          })}
          </div>
        </aside>
      </div>

      <FloorsDialog ask={ask} knownFloors={[...frags.flatMap((fr) => [...fr.terminals, ...fr.units]), ...(t.floorRegions ?? []).filter(r => r.purpose !== 'UNKNOWN')]} onCancel={() => setAsk(null)} onDone={addLink} />

      <Modal open={confirm} onClose={() => !busy && setConfirm(false)} label="배관 잇기 적용">
        <h2>배관 잇기를 적용할까요?</h2>
        <p><b>이은 곳 {hints.links.length}개, 실외기 및 장비 지정 {hints.units.length}개, 자동 연결 해제 {visibleExcluded.length}개</b>를 모두 보내 새 분석을 시작합니다.</p>
        <p className="mut13">DWG 변환부터 다시 하므로 시간이 걸립니다. 이전 분석은 남고 확정한 레이어 역할은 유지됩니다. 필요한 도면 문구는 다시 판독합니다.</p>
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
  const existing = fr.terminals.filter(x => x.kind === 'EXISTING_PIPE').length;
  const future = fr.terminals.filter(x => x.kind === 'FUTURE_END').length;
  const name = fragmentName(fr, false);
  return (
    <li>
      <button type="button" className={`lk-item ${on ? 'on' : ''}`} onClick={onClick} aria-label={`${fr.systemKey} 묶음 보기`}>
        <span className="lk-name"><b>{name}</b>{name !== fr.systemKey && <span className="mut12">{fr.systemKey}</span>}</span>
        <span className="lk-why">{fr.holdReason === 'DISCONNECTED' && !ends.length && (existing || future) ? '배관 구간 확인 필요' : holdLabel(fr.holdReason)}{ends.length > 0 && <> · 열린 끝 {ends.length}{linked ? ` (이음 ${linked})` : ''}</>}</span>
        {existing > 0 && <span className="lk-why">기존 배관에 접속 {existing}곳 (길이 확인 필요)</span>}
        {future > 0 && <span className="lk-why">추후 공사를 위한 배관 끝 {future}곳</span>}
        {fr.connectionReasons?.map((reason) => <span className="lk-why" key={reason}>{reason}</span>)}
      </button>
    </li>
  );
}

function NoteText({ note }: { note: TopologyPipeNote }) {
  const medium = ({ REFRIGERANT: '냉매', DRAIN: '드레인', OTHER: '냉매 외', MIXED: '혼합', UNKNOWN: '배관 종류 확인 필요' } as Record<string, string>)[note.medium];
  const meaning = pipeNoteLabel(note.kind);
  return <>
    <b>{note.medium === 'DRAIN' ? `드레인 / ${meaning}` : meaning}{note.globalCondition && ' (공사 조건)'}</b>
    <span className="lk-note-original">{note.text}</span>
    <span className="mut12">{[medium, note.floor, note.sheet, `원문 (${note.point.map(n => Number(n.toFixed(3))).join(', ')} mm)`].filter(Boolean).join(' / ')}</span>
    {note.terminal && <span className="mut12">접속 ({note.terminal.map(n => Number(n.toFixed(3))).join(', ')} mm)</span>}
    {note.reason && <span className="lk-why">{note.reason}</span>}
  </>;
}

function FloorsDialog({ ask, knownFloors, onCancel, onDone }: { ask: { fromLevel?: number | null; toLevel?: number | null; toOutdoor: boolean; label: string } | null; knownFloors: { floor?: string | null; level?: number | null }[]; onCancel: () => void; onDone: (n: number) => void }) {
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [fromManual, setFromManual] = useState('');
  const [toManual, setToManual] = useState('');
  useEffect(() => {
    setFrom(ask?.fromLevel?.toString() ?? '');
    setTo(ask?.toLevel?.toString() ?? '');
    setFromManual('');
    setToManual('');
  }, [ask]);
  if (!ask) return null;
  const known = new Map<number, string>();
  for (const p of knownFloors) {
    if (p.level != null && p.floor && p.floor !== UNKNOWN_FLOOR) known.set(p.level, p.floor);
  }
  for (const level of [ask.fromLevel, ask.toLevel]) {
    if (level != null && !known.has(level)) known.set(level, `도면 층 번호 ${level}`);
  }
  const options = [...known].sort(([a], [b]) => b - a).map(([level, name]) => <option value={level} key={level}>{name}</option>);
  const physicalLevel = (manual: string) => {
    const match = manual.trim().match(/^(?:(지하|B|지상)\s*)?(\d+)\s*(?:층|F)?$/i);
    const number = Number(match?.[2]);
    const basement = match?.[1] === '지하' || match?.[1]?.toUpperCase() === 'B';
    return Number.isSafeInteger(number) && number >= 1 ? (basement ? 1-number : number) : NaN;
  };
  const offsets = new Set(knownFloors.flatMap(({ level, floor }) => {
    const physical = physicalLevel(floor ?? '');
    return level != null && Number.isFinite(physical) ? [level - physical] : [];
  }));
  const parseLevel = (value: string, manual: string) => {
    if (known.size && value !== 'manual') return value ? Number(value) : NaN;
    const physical = physicalLevel(manual);
    if (!known.size) return physical;
    const matches = [...known].filter(([, name]) => physicalLevel(name) === physical);
    if (matches.length === 1) return matches[0][0];
    return offsets.size === 1 ? physical + [...offsets][0] : NaN;
  };
  const fromLevel = parseLevel(from, fromManual), toLevel = parseLevel(to, toManual);
  const delta = toLevel - fromLevel;
  const invalid = !Number.isFinite(delta) || Math.abs(delta) > 100;
  const field = (name: string, value: string, setValue: (v: string) => void, fixed: boolean, manual: string, setManual: (v: string) => void) => <>
    {known.size > 0 && <label className="f">{name}
      <select value={value} disabled={fixed} onChange={(e) => setValue(e.target.value)}><option value="">층 선택</option>{options}<option value="manual">직접 입력</option></select>
    </label>}
    {(!known.size || value === 'manual') && <label className="f">{known.size ? `${name} 직접 입력` : name}
      <input value={manual} placeholder="3층 또는 지하1층" onChange={(e) => setManual(e.target.value)} />
    </label>}
  </>;
  return (
    <Modal open onClose={onCancel} label="배관이 있는 층">
      <h2>두 끝이 있는 층을 확인해 주세요.</h2>
      <p className="mut13">{ask.label}</p>
      {field('출발 층', from, setFrom, ask.fromLevel != null, fromManual, setFromManual)}
      {field('도착 층', to, setTo, ask.toLevel != null, toManual, setToManual)}
      {!invalid && <p className="mut12">{floorsText(delta, ask.toOutdoor)}</p>}
      {Math.abs(delta) > 100 && <p className="info warn">층 차이는 100층까지 지정할 수 있습니다.</p>}
      {known.size > 0 && offsets.size !== 1 && ((from === 'manual' && fromManual.trim() && !Number.isFinite(fromLevel)) || (to === 'manual' && toManual.trim() && !Number.isFinite(toLevel))) && <p className="info warn">직접 입력한 층과 도면 층 번호의 관계를 확인할 수 없습니다.</p>}
      <div className="mact">
        <button className="btn b-ghost sm" onClick={onCancel}>취소</button>
        <button className="btn b-pri sm" disabled={invalid} onClick={() => onDone(delta)}>잇기</button>
      </div>
    </Modal>
  );
}

const floorsText = (n: number, outdoor: boolean) => {
  const who = outdoor ? '실외기' : '도착 지점';
  return n > 0 ? who + ' ' + n + '층 위' : n < 0 ? who + ' ' + -n + '층 아래' : '같은 층';
};
