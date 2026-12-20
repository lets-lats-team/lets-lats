import { useEffect, useMemo, useRef, useState, type MouseEvent, type ReactNode } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { api } from '../../api/adapter';
import { LAYER_ROLE_LABEL, PIPING_MODE_LABEL, SYSTEM_ROLES, type FloorHeightInput, type Layer, type LayerRole, type PipingMode } from '../../api/contracts';
import { InvestigationDetails } from '../investigation/InvestigationDetails';
import { AnalysisIdLabel, Empty, ErrorBox, Info, Modal, Skeleton } from '../../components/ui';
import { BusyLabel, LoadingPanel, STAGE_LABEL } from '../../components/Loading';
import { Guide } from '../../components/Shell';
import { useCurrent } from '../../hooks/useCurrent';
import { qk } from '../../hooks/queries';
import { go } from '../../lib/router';
import { initialPipingMode, isPipingMode, reanalysisBody } from '../../lib/reanalysis';
import { useHiddenLayers, useTrash } from '../../store/trashStore';
import { failureMessage, retryNote } from '../../lib/analysisFailure';
import { parseFloorCount, parseFloorHeight, parseInstallationHeight } from '../../lib/floorInputs';
import { candidateLabel, candidateOf, describeLayerContent, disagreedOf, groupOf, holdText, initialRoleOf, needsCheck, type LayerGroup } from '../../lib/layerRoles';
import { useUi } from '../../store/uiStore';
import { confirmedCount } from '../../lib/names';

const ROLES = Object.keys(LAYER_ROLE_LABEL) as LayerRole[];
const PIPING_MODES = Object.keys(PIPING_MODE_LABEL) as PipingMode[];
type FloorRow = Omit<FloorHeightInput, 'heightM'> & { height: string; evidence?: string };
const HEIGHT_SOURCE = { LATS: 'LATS 높이', DRAWING: '도면 층고', COPIED: '다른 층 값으로 채움', MANUAL: '직접 입력' };

export function LayersPage() {
  const { projectId, project, analysis } = useCurrent();
  const qc = useQueryClient();
  const notify = useUi((s) => s.notify);
  const a = analysis.data;
  const [roles, setRoles] = useState<Record<string, LayerRole>>({});
  /** 담당자가 선택 칸을 바꾼 레이어. 후보를 미리 채운 칸이라도 바꾸면 'AI 후보' 표시를 지운다 */
  const [changed, setChanged] = useState<Set<string>>(new Set());
  const [confirm, setConfirm] = useState(false);
  const [appliedChange, setAppliedChange] = useState(false);
  /** 수직 구간 계산 입력(선택). 다시 분석할 때는 A04 input 값으로, 처음이면 도면에서 찾은 층 수로 미리 채운다 */
  const [floorCount, setFloorCount] = useState('');
  const [floorHeight, setFloorHeight] = useState('');
  const [floorRows, setFloorRows] = useState<FloorRow[]>([]);
  const [branchHeight, setBranchHeight] = useState('');
  const [indoorHeight, setIndoorHeight] = useState('');
  /** 도면 단위. ''(자동)이면 A03에 보내지 않고 서버가 읽는다 */
  const [unit, setUnit] = useState<'' | 'MM' | 'M'>('');
  const [pipingMode, setPipingMode] = useState<PipingMode>('NEW_ROUTE');
  /** 담당자가 이 칸들을 고친 뒤에는 분석 갱신으로 처음 값을 다시 채우지 않는다 */
  const inputsEdited = useRef(false);
  const editedFloor = useRef<number | null>(null);
  const filledFor = useRef<string | null>(null);
  const edit = <T,>(set: (v: T) => void) => (v: T) => { inputsEdited.current = true; set(v); };
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  /**
   * 목록에서 지운 레이어(휴지통, 작업마다). 도면의 레이어를 서버에서 지우는 API는 없으므로
   * 화면 목록에서만 빼고 역할은 해당 없음(UNKNOWN)으로 보낸다. 휴지통이나 [지운 레이어]에서 되돌릴 수 있다
   */
  const hiddenList = useHiddenLayers(projectId);
  const hidden = useMemo(() => new Set(hiddenList), [hiddenList]);
  const { hideLayers, restoreLayers } = useTrash();
  const [selecting, setSelecting] = useState(false);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [showHidden, setShowHidden] = useState(false);

  useEffect(() => {
    setSelecting(false);
    setPicked(new Set());
  }, [projectId]);

  useEffect(() => {
    // 서버 역할이 없으면 AI 후보로 미리 채운다(담당자가 확인 · 확정해야 반영, G7). 후보도 없으면 해당 없음.
    // 목록에서 지운 레이어는 해당 없음으로 둔다
    const gone = new Set(projectId ? useTrash.getState().layers[projectId] ?? [] : []);
    if (a?.layers.length) setRoles(Object.fromEntries(a.layers.map((l) => [l.name, gone.has(l.name) ? 'UNKNOWN' : initialRoleOf(l)])));
    setChanged(new Set());
    setAppliedChange(false);
  }, [a?.analysisId, a?.layers]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!a) return;
    // 분석이 바뀌면 처음부터. 같은 분석이 REVIEW가 되며 제안이 들어올 때는 고친 칸이 없을 때만 다시 채운다
    if (filledFor.current !== a.analysisId) { filledFor.current = a.analysisId; inputsEdited.current = false; editedFloor.current = null; } else if (inputsEdited.current) return;
    const suggested = a.suggestedInputs?.layerChange ? undefined : a.suggestedInputs?.floorCount?.value;
    setFloorCount(a.input.floorCount != null ? String(a.input.floorCount) : suggested != null ? String(suggested) : '');
    setFloorHeight(a.input.floorHeightM != null ? String(a.input.floorHeightM) : '');
    const initial = a.stage === 'LAYER_ROLES' && a.input.layerRoles == null;
    const suggestions = a.suggestedInputs?.floorHeights ?? [];
    const saved = a.input.floorHeights ?? [];
    const rows = new Map<number, FloorRow>();
    for (const s of suggestions) {
      const use = initial && a.input.floorHeights == null;
      rows.set(s.level, { level: s.level, floor: s.floor, height: use && s.heightM != null ? String(s.heightM) : '', source: use ? s.source : undefined, evidence: use || s.heightM == null ? s.evidenceText ?? undefined : undefined });
    }
    for (const s of saved) {
      const evidence = suggestions.find((r) => r.level === s.level && r.heightM === s.heightM && r.source === s.source)?.evidenceText;
      rows.set(s.level, { ...s, height: String(s.heightM), evidence: evidence ?? undefined });
    }
    setFloorRows([...rows.values()].sort((a, b) => a.level - b.level));
    const branch = a.input.branchHeightM ?? (initial ? a.suggestedInputs?.branchHeight?.heightM : undefined);
    const indoor = a.input.indoorHeightM ?? (initial ? a.suggestedInputs?.indoorHeight?.heightM : undefined);
    setBranchHeight(branch != null ? String(branch) : '');
    setIndoorHeight(indoor != null ? String(indoor) : '');
    setUnit(a.input.unit === 'MM' || a.input.unit === 'M' ? a.input.unit : '');
    setPipingMode(a.suggestedInputs?.layerChange && a.input.pipingMode === 'NEW_ROUTE' ? 'NEW_ROUTE' : initialPipingMode(a));
  }, [a?.analysisId, a?.state, a?.suggestedInputs, a?.input]); // eslint-disable-line react-hooks/exhaustive-deps

  const editFloor = (level: number, value: string) => {
    inputsEdited.current = true;
    editedFloor.current = level;
    setFloorRows((rows) => rows.map((row) => row.level === level
      ? { ...row, height: value, source: value.trim() ? 'MANUAL' : undefined, evidence: undefined }
      : row));
  };
  const fillOtherFloors = (level: number, value: string) => {
    if (editedFloor.current !== level) return;
    editedFloor.current = null;
    if (parseFloorHeight(value).value == null) return;
    setFloorRows((rows) => rows.map((row) => !row.height.trim()
      ? { ...row, height: value, source: 'COPIED', evidence: undefined } : row));
  };

  // 휴지통에서 되돌리거나 여기서 지우면 역할을 맞춘다: 지운 레이어는 해당 없음, 되돌린 레이어는 처음 값
  const prevHidden = useRef(hidden);
  useEffect(() => {
    const before = prevHidden.current;
    prevHidden.current = hidden;
    if (!a?.layers.length || before === hidden) return;
    const back = [...before].filter((n) => !hidden.has(n));
    const gone = [...hidden].filter((n) => !before.has(n));
    if (!back.length && !gone.length) return;
    setAppliedChange(false);
    setRoles((r) => {
      const next = { ...r };
      gone.forEach((n) => { next[n] = 'UNKNOWN'; });
      back.forEach((n) => { const l = a.layers.find((x) => x.name === n); if (l) next[n] = initialRoleOf(l); });
      return next;
    });
    setChanged((c) => {
      const next = new Set(c);
      gone.forEach((n) => next.add(n));
      back.forEach((n) => next.delete(n));
      return next;
    });
  }, [hidden]); // eslint-disable-line react-hooks/exhaustive-deps

  const aiOn = !!project.data?.aiEnabled && a?.stage === 'LAYER_ROLES';
  /** 묶음은 화면을 열 때 값으로 정한다. 역할도 후보도 하나 없으면(AI를 끈 첫 분석) 묶지 않고 모두 위에 보인다 */
  const groups = useMemo(() => {
    const out: Record<LayerGroup, Layer[]> = { check: [], unsure: [], rest: [] };
    const layers = a?.layers ?? [];
    const grouped = layers.some((l) => l.role !== null || candidateOf(l));
    layers.filter((l) => !hidden.has(l.name)).forEach((l) => out[grouped ? groupOf(l, aiOn) : 'check'].push(l));
    // 확인이 필요한 레이어(두 AI가 갈림 등)는 맨 위로. 나머지 순서는 그대로
    out.check = [...out.check.filter(needsCheck), ...out.check.filter((l) => !needsCheck(l))];
    return { ...out, grouped };
  }, [a?.layers, aiOn, hidden]);

  if (!projectId) return <section className="view"><Empty title="열린 작업이 없습니다." /></section>;
  if (project.isLoading || analysis.isLoading) return <section className="view"><Skeleton rows={6} /></section>;
  if (!a) {
    return (
      <section className="view">
        <Empty title="아직 첫 분석이 없습니다.">
          작업 등록에서 도면을 올리고 판독을 시작하세요.
          <div><button className="btn b-pri sm" style={{ marginTop: 10 }} onClick={() => go('register', projectId)}>작업 등록으로</button></div>
        </Empty>
      </section>
    );
  }
  if (a.state !== 'REVIEW') {
    return (
      <section className="view">
        {a.state === 'FAILED'
          ? <Info kind="err">{failureMessage(a.errorCode)} 판독이 실패해서 레이어 목록이 없습니다.</Info>
          : <LoadingPanel label={retryNote(a) ?? `${STAGE_LABEL[a.stage] ?? '첫 분석'} 중`} hint="레이어 목록은 역할 지정 대기 단계에서 자동으로 나타납니다" />}
        <AnalysisIdLabel id={a.analysisId} />
        <button className="btn b-sec sm" onClick={() => go('register', projectId)}>작업 등록으로</button>
      </section>
    );
  }

  const unknown = Object.values(roles).filter((r) => r === 'UNKNOWN').length;
  const reviewTarget = (l: Layer) => needsCheck(l) || (!candidateOf(l) && aiOn && l.role === null && l.entityCount > 0);
  /** 확인이 필요한데 담당자가 역할을 한 번도 건드리지 않은 레이어(목록에서 지운 것은 뺀다). 확정을 막지는 않는다 */
  const unchecked = a.layers.filter((l) => reviewTarget(l) && !changed.has(l.name) && !hidden.has(l.name)).length;
  const hasPipe = Object.values(roles).includes('REFRIGERANT_PIPE');
  const candidates = a.layers.filter((l) => candidateOf(l)).length;
  const withEntities = a.layers.filter((l) => l.entityCount > 0).length;
  const held = groups.check.filter(reviewTarget).length;
  /** 미리 채운 후보를 담당자가 바꾸지 않은 레이어 */
  const aiKept = (l: Layer) => {
    const c = candidateOf(l);
    return !!c && !changed.has(l.name) && roles[l.name] === c.role;
  };
  const keptCount = a.layers.filter(aiKept).length;
  const editedCount = a.layers.filter((l) => roles[l.name] && roles[l.name] !== initialRoleOf(l)).length;
  const count = parseFloorCount(floorCount);
  const height = parseFloorHeight(floorHeight);
  const branch = parseInstallationHeight(branchHeight);
  const indoor = parseInstallationHeight(indoorHeight);
  const installationError = branch.error ?? indoor.error ?? ((branch.value == null) !== (indoor.value == null) ? '분기관 높이와 실내기 높이를 함께 입력해 주세요.' : null);
  const floorError = count.error ?? height.error ?? floorRows.map((row) => parseFloorHeight(row.height).error).find(Boolean);
  const floorHeights: FloorHeightInput[] = floorRows.flatMap((row) => {
    const value = parseFloorHeight(row.height).value;
    return value == null ? [] : [{ level: row.level, floor: row.floor, heightM: value, source: row.source }];
  });
  const inputError = floorError ?? installationError;
  const suggestion = a.suggestedInputs?.floorCount ?? null;
  const change = a.suggestedInputs?.layerChange;
  const showChange = change && !hidden.has(change.layer) && !editedCount && !inputsEdited.current
    && roles[change.layer] === change.fromRole;
  const newRoute = pipingMode === 'NEW_ROUTE';
  const hasEquipment = a.layers.some((l) => l.entityCount > 0 && roles[l.name] === 'UNIT_LABEL');
  const first = a.stage === 'LAYER_ROLES';
  const roleWarnings = confirm && newRoute ? a.layers.flatMap((l) => {
    const candidate = candidateOf(l);
    const previous = first
      ? candidate?.status === 'SURE' && !candidate.statusInferred ? candidate.role : null
      : l.role;
    const current = roles[l.name];
    if (!l.entityCount || !current || previous === current
      || (previous !== 'REFRIGERANT_PIPE' && previous !== 'BRANCH_FITTING' && previous !== 'UNIT_LABEL')) return [];
    if (appliedChange && !inputsEdited.current && editedCount === 1 && change?.layer === l.name
      && change.fromRole === previous && change.role === current) return [];
    return [{ name: l.name, previous, current }];
  }) : [];
  const usingSuggestion = !!suggestion && count.value === suggestion.value;
  const modeSuggestion = a.suggestedInputs?.pipingMode && isPipingMode(a.suggestedInputs.pipingMode.value) ? a.suggestedInputs.pipingMode : null;
  const openConfirm = () => {
    if (inputError) return notify(inputError);
    setConfirm(true);
  };
  const choose = (name: string, v: LayerRole, suggested = false) => {
    setAppliedChange(suggested);
    setRoles({ ...roles, [name]: v });
    setChanged(new Set(changed).add(name));
  };
  const togglePick = (name: string) => {
    const next = new Set(picked);
    if (next.has(name)) next.delete(name); else next.add(name);
    setPicked(next);
  };
  /** 고른 레이어를 목록에서 지운다(휴지통). 역할은 위의 맞춤에서 해당 없음으로 바뀐다 */
  const removePicked = () => {
    if (!picked.size) return;
    hideLayers(projectId, [...picked]);
    notify(`레이어 ${picked.size}개를 지웠습니다. 해당 없음으로 보내고, 휴지통이나 [지운 레이어]에서 되돌릴 수 있습니다.`, 'ok');
    setPicked(new Set());
    setSelecting(false);
  };
  /** 지운 레이어를 목록에 되돌린다. 역할은 화면을 열 때 값(서버 역할 → AI 후보)으로 */
  const restore = (names: string[]) => {
    restoreLayers(projectId, names);
    if (names.length >= hidden.size) setShowHidden(false);
  };
  const hiddenLayers = a.layers.filter((l) => hidden.has(l.name));
  const rows = (layers: Layer[]) => <LayerRows layers={layers} roles={roles} onChoose={choose} kept={aiKept} note={(l) => <LayerNote layer={l} kept={aiKept(l)} aiOn={aiOn} role={roles[l.name]} onChoose={(v) => choose(l.name, v)} />}
    pick={selecting ? { picked, toggle: togglePick } : undefined} />;

  /** 확인 창 요약: AI 후보 그대로 n개, 담당자가 바꾼 n개, 계통 역할별 개수, 층 수, 층고 */
  const summary = [
    candidates > 0 && `AI 후보 그대로 ${keptCount}개`,
    `담당자가 바꾼 ${editedCount}개`,
    ...SYSTEM_ROLES.map((r) => {
      const n = Object.values(roles).filter((v) => v === r).length;
      return n > 0 && `${LAYER_ROLE_LABEL[r]} ${n}개`;
    }),
    hiddenLayers.length > 0 && `목록에서 지운 ${hiddenLayers.length}개`,
    count.value != null && `층 수 ${count.value}`,
    height.value != null && `층고 ${height.value} m`,
    `공사 방식 ${PIPING_MODE_LABEL[pipingMode]}`,
  ].filter(Boolean).join(', ');

  const submit = async () => {
    const p = project.data;
    if (!p?.drawing || inputError) return;
    setBusy(true);
    setErr(null);
    try {
      // 역할 확정 · 수정은 항상 새 분석 (A03 + layerRoles). 이전 분석은 덮어쓰지 않음.
      // A04 input(범위 · 단위 · 축척 · 배관 방식 · 배관 잇기 지정)은 그대로 다시 보낸다
      const r = await api.startAnalysis(projectId, reanalysisBody(a, p, { layerRoles: roles, floorCount: count.value ?? null, floorHeightM: height.value ?? null, floorHeights: floorRows.length || a.input.floorHeights != null ? floorHeights : undefined, branchHeightM: branch.value, indoorHeightM: indoor.value, unit: unit || null, pipingMode }));
      setConfirm(false);
      await qc.invalidateQueries({ queryKey: qk.project(projectId) });
      await qc.invalidateQueries({ queryKey: qk.projects });
      notify(`새 analysisId ${r.analysisId} · 계통 분석을 시작했습니다`, 'ok');
      go('review', projectId);
    } catch (e) {
      setErr(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="view">
      <Guide view="layers" />
      <div className="vh">
        <div>
          <h1>레이어 역할 지정</h1>
          <p>분석 <span className="num">{a.analysisId}</span> · REVIEW · {a.stage === 'LAYER_ROLES' ? 'LAYER_ROLES — 계통 분석 전 단계' : '역할 적용됨 · 수정하면 새 분석'}</p>
        </div>
        <span className="sp" />
        <button className="btn b-pri sm" onClick={openConfirm}>
          역할 확정 · 새 분석 만들기
        </button>
      </div>
      <Info>레이어마다 역할을 지정하면 <b>layerRoles</b>를 포함해 A03으로 <b>새 분석</b>을 만듭니다. 이전 분석 결과는 덮어쓰지 않습니다. AI를 켠 작업은 첫 분석에서 역할 후보가 함께 나옵니다. 후보는 담당자가 확인하고 확정해야 반영됩니다.</Info>
      {a.suggestedInputs?.investigation?.kind === 'LAYERS' && <>
        {a.suggestedInputs.investigation.roleProposals?.filter((proposal) => !hidden.has(proposal.layer)).map((proposal) =>
          <Info kind="warn" key={proposal.layer}><div style={{ overflowWrap: 'anywhere' }}>
            <b>AI가 조사함</b>
            <div>{proposal.layer} 레이어를 {LAYER_ROLE_LABEL[proposal.fromRole]}에서 {LAYER_ROLE_LABEL[proposal.role]}로 바꿔 검산했습니다.</div>
            <div>완성 계통 {proposal.beforeTrees}개 → {proposal.afterTrees}개, 연결 실내기 {proposal.beforeIndoor}대 → {proposal.afterIndoor}대</div>
            <details><summary>조사 근거 보기</summary><ul>{proposal.evidence.map((fact, i) => <li key={i}>{fact}</li>)}</ul></details>
            <button type="button" className="btn b-sec sm" disabled={roles[proposal.layer] !== proposal.fromRole || inputsEdited.current || editedCount > 0}
              onClick={() => choose(proposal.layer, proposal.role)}>AI 조사 제안 적용</button>
          </div></Info>)}
        <InvestigationDetails result={a.suggestedInputs.investigation} />
      </>}
      {showChange && <Info kind="warn">
        <div style={{ overflowWrap: 'anywhere' }}>
          <b>도면 연결 결과에 따른 제안</b>
          <div>{change.layer} 레이어를 {LAYER_ROLE_LABEL[change.fromRole]}에서 {LAYER_ROLE_LABEL[change.role]}로 바꿔 시험했습니다.</div>
          <div>완성 계통 {change.beforeTrees}개 → {change.afterTrees}개, 연결 실내기 {change.beforeIndoor}대 → {change.afterIndoor}대</div>
          <div>적용하면 이 레이어만 바뀝니다. 역할을 확정하면 새로 분석합니다.</div>
          <button className="btn b-sec sm" onClick={() => {
            choose(change.layer, change.role, true);
            notify(`${change.layer} 역할을 바꿨습니다. 확인 후 역할을 확정해 주세요.`, 'ok');
          }}>제안 적용</button>
        </div>
      </Info>}
      {candidates > 0
        ? <Info kind="demo">
          <b>AI가 {candidates === withEntities ? `${candidates}개를 모두` : `레이어 ${candidates}개를`} 채웠습니다.</b>{' '}
          계통에 쓰는 {groups.check.length - held}개{held ? `와 확인 필요 ${held}개` : ''}만 확인하세요.{' '}
          <span className="ai-tag">AI 후보</span> 표시가 남은 칸은 아직 확정값이 아닙니다. 바꾸지 않고 [역할 확정]을 누르면 담당자가 확인한 역할로 반영됩니다.
        </Info>
        : aiOn && <Info kind="warn">표시할 AI 후보가 없습니다. 역할을 직접 지정해 주세요.</Info>}
      {err != null && <ErrorBox error={err} />}
      <div className="card pad20 stack14">
        <b>층 수 · 층고 · 설치 높이 · 도면 단위 · 공사 방식 <span className="mut12">선택 · 수직 구간과 길이 계산용</span></b>
        <div className="grid3 g12">
          <div className="stack14" style={{ gap: 6 }}>
            <label className="f">층 수
              <input type="number" inputMode="numeric" min={1} step={1} value={floorCount} placeholder="예: 3"
                onChange={(e) => edit(setFloorCount)(e.target.value)} aria-invalid={!!count.error} aria-describedby={count.error ? 'floor-count-error' : undefined} />
            </label>
            {count.error && <small id="floor-count-error" role="alert" style={{ color: 'var(--err)', fontSize: 12 }}>{count.error}</small>}
            {suggestion && (usingSuggestion
              ? <div className="mut12" role="note">도면에서 찾은 층 수입니다. 근거: {suggestion.evidenceText}</div>
              : <div className="mut12" role="note">
                도면에서 찾은 층 수: <b className="num">{suggestion.value}</b> (근거: {suggestion.evidenceText}){' '}
                <button type="button" className="btn b-ghost sm" aria-label={`도면에서 찾은 층 수 ${suggestion.value} 적용`}
                  onClick={() => edit(setFloorCount)(String(suggestion.value))}>적용</button>
              </div>)}
          </div>
          <div className="stack14" style={{ gap: 6 }}>
            <label className="f">층고 (m)
              <input type="number" inputMode="decimal" min={0} step="any" value={floorHeight} placeholder="예: 3.6"
                onChange={(e) => edit(setFloorHeight)(e.target.value)} aria-invalid={!!height.error} aria-describedby={height.error ? 'floor-height-error' : undefined} />
            </label>
            {height.error && <small id="floor-height-error" role="alert" style={{ color: 'var(--err)', fontSize: 12 }}>{height.error}</small>}
            {floorRows.length > 0
              ? <div className="mut12" role="note">층별 값이 없는 층에 공통으로 적용합니다.</div>
              : !floorHeight.trim() && <div className="mut12" role="note">도면에 층고가 없어 직접 입력합니다. 비우면 수직 구간은 보류됩니다.</div>}
          </div>
          <div className="stack14" style={{ gap: 6 }}>
            <label className="f">분기관 높이 (m)
              <input type="text" inputMode="decimal" value={branchHeight} placeholder="예: 3.2"
                onChange={(e) => edit(setBranchHeight)(e.target.value)} aria-invalid={!!installationError} aria-describedby={installationError ? 'installation-error' : undefined} />
            </label>
            <div className="mut12">바닥에서 잰 높이입니다.</div>
            {a.suggestedInputs?.branchHeight?.heightM === branch.value && <div className="mut12">{a.suggestedInputs.branchHeight.evidenceText}</div>}
          </div>
          <div className="stack14" style={{ gap: 6 }}>
            <label className="f">실내기 높이 (m)
              <input type="text" inputMode="decimal" value={indoorHeight}
                onChange={(e) => edit(setIndoorHeight)(e.target.value)} aria-invalid={!!installationError} aria-describedby={installationError ? 'installation-error' : undefined} />
            </label>
            <div className="row" style={{ flexWrap: 'wrap', gap: 4 }}>
              {([['천장형', '2.7'], ['덕트형', '3.0'], ['벽걸이형', '2.0'], ['바닥형', '0.0']]).map(([name, value]) =>
                <button key={name} type="button" className="btn b-ghost sm" onClick={() => edit(setIndoorHeight)(value)}>{name} {value} m</button>)}
            </div>
            <div className="mut12">제안값 출처는 LATS CAD 매뉴얼 23쪽입니다.</div>
            {a.suggestedInputs?.indoorHeight?.heightM === indoor.value && <div className="mut12">{a.suggestedInputs.indoorHeight.evidenceText}</div>}
          </div>
          <div className="stack14" style={{ gap: 6 }}>
            <label className="f">도면 단위
              <select value={unit} onChange={(e) => edit(setUnit)(e.target.value as '' | 'MM' | 'M')}>
                <option value="">자동 (도면에서 읽음)</option>
                <option value="MM">mm</option>
                <option value="M">m</option>
              </select>
            </label>
            <div className="mut12">단위가 적혀 있지 않은 도면이면 mm나 m를 골라 주세요.</div>
          </div>
        </div>
        {floorRows.length > 0 && <div className="stack14">
          <b>층별 층고 (m)</b>
          <div className="mut12">층고 한 칸을 입력하면 비어 있는 층에 같은 값이 채워집니다. 층마다 고칠 수 있습니다.</div>
          <div style={{ overflowX: 'auto' }}>
            <table className="t" aria-label="층별 층고">
              <thead><tr><th>층</th><th>높이 (m)</th><th>출처</th></tr></thead>
              <tbody>{floorRows.map((row) => <tr key={row.level}>
                <td>{row.floor}</td>
                <td><input aria-label={`${row.floor} 높이 (m)`} type="number" min={0} step="any" inputMode="decimal" value={row.height}
                  aria-invalid={!!parseFloorHeight(row.height).error} onChange={(e) => editFloor(row.level, e.target.value)}
                  onBlur={(e) => fillOtherFloors(row.level, e.target.value)} /></td>
                <td className="mut12">{row.source && HEIGHT_SOURCE[row.source]}{row.evidence && <div>{row.evidence}</div>}</td>
              </tr>)}</tbody>
            </table>
          </div>
          {floorRows.some((row) => !!parseFloorHeight(row.height).error) && <div role="alert" className="mut12" style={{ color: 'var(--err)' }}>층고는 0보다 큰 m 값으로 입력해 주세요.</div>}
        </div>}
        {!!a.suggestedInputs?.ceilingNotes?.length && <details><summary>CH 표기 참고</summary><div className="mut12">천장 높이로 보이는 표기입니다. 층고 값은 별도로 확인해 주세요.</div><ul>
          {a.suggestedInputs.ceilingNotes.map((note, i) => <li key={i}>{note.floor ? `${note.floor} ` : ''}{note.text}</li>)}
        </ul></details>}
        {installationError && <Info kind="warn" style={{ margin: 0 }}><span id="installation-error" role="alert">{installationError}</span></Info>}
        <div className="mut12">{floorHeights.length ? '층별 층고와 함께 입력한 설치 높이를 적용합니다.' : '도면에 LATS 높이 정보가 없는 계통에 두 설치 높이를 함께 적용합니다.'} 실내기 유형이 섞이면 해당 구간을 검토 화면에서 고쳐 주세요.</div>
        <div className="stack14" style={{ gap: 6 }}>
          <label className="f">공사 방식
            <select value={pipingMode} onChange={(e) => edit(setPipingMode)(e.target.value as PipingMode)}>
              {PIPING_MODES.map((m) => <option key={m} value={m}>{PIPING_MODE_LABEL[m]}</option>)}
            </select>
          </label>
          {modeSuggestion && (modeSuggestion.value === pipingMode
            ? <div className="mut12" role="note">공고문 · 시방서에서 찾은 공사 방식입니다. 근거: {modeSuggestion.evidenceText}</div>
            : <div className="mut12" role="note">
              문서에서 찾은 공사 방식: <b>{PIPING_MODE_LABEL[modeSuggestion.value]}</b> (근거: {modeSuggestion.evidenceText}){' '}
              <button type="button" className="btn b-ghost sm" aria-label={`문서에서 찾은 공사 방식 ${PIPING_MODE_LABEL[modeSuggestion.value]} 적용`}
                onClick={() => edit(setPipingMode)(modeSuggestion.value)}>적용</button>
            </div>)}
          {pipingMode === 'REUSE_PIPE' && <div className="mut12" role="note">기존 배관 재사용은 관경도 SHD 필수 값이 됩니다.</div>}
        </div>
          {!floorError && !floorHeights.length && count.value == null && height.value != null
          && <Info kind="warn" style={{ margin: 0 }}>층 수가 비어 있습니다. 수직 구간은 층 수와 층고가 모두 있어야 계산됩니다. 지금은 수직 구간이 보류됩니다.</Info>}
          {!floorError && !floorHeights.length && count.value != null && height.value != null && <span className="mut12">층 수와 층고로 수직 구간을 계산합니다.</span>}
      </div>

      <div className="lr-tools" role="toolbar" aria-label="레이어 선택">
        {selecting ? <>
          <span className="mut13" aria-live="polite"><b className="num">{picked.size}</b>개 선택됨</span>
          <button type="button" className="btn b-danger sm" disabled={!picked.size} onClick={removePicked}>선택한 레이어 삭제</button>
          <button type="button" className="btn b-ghost sm" onClick={() => { setSelecting(false); setPicked(new Set()); }}>취소</button>
          <span className="mut12">지운 레이어는 목록에서 빠지고 해당 없음(계통 구성에 쓰지 않음)으로 보냅니다.</span>
        </> : (
          <button type="button" className="btn b-ghost sm" onClick={() => setSelecting(true)}>선택</button>
        )}
        {hiddenLayers.length > 0 && (
          <button type="button" className="btn b-ghost sm" aria-expanded={showHidden} aria-label={`지운 레이어 ${hiddenLayers.length}개 ${showHidden ? '닫기' : '보기'}`}
            onClick={() => setShowHidden(!showHidden)}>
            지운 레이어 <span className="num">{hiddenLayers.length}</span>개 {showHidden ? '닫기' : '보기'}
          </button>
        )}
      </div>
      {showHidden && hiddenLayers.length > 0 && (
        <div className="card pad16 lr-hidden" aria-label="지운 레이어">
          <div className="row">
            <b>지운 레이어 <span className="num">{hiddenLayers.length}</span>개</b>
            <span className="mut12">해당 없음으로 보냅니다.</span>
            <span className="sp" />
            <button type="button" className="btn b-ghost sm" onClick={() => restore(hiddenLayers.map((l) => l.name))}>모두 되돌리기</button>
          </div>
          <ul>
            {hiddenLayers.map((l) => (
              <li key={l.name}>
                <b className="num">{l.name}</b><span className="mut12 num">개체 {l.entityCount.toLocaleString()}개</span>
                <button type="button" className="btn b-ghost sm" aria-label={`${l.name} 되돌리기`} onClick={() => restore([l.name])}>되돌리기</button>
              </li>
            ))}
          </ul>
        </div>
      )}

      {a.layers.some(l => /^\d+$/.test(l.name)) && <p className="mut13 lr-number-note">0은 CAD 기본 레이어입니다. 다른 숫자는 도면 작성자가 붙인 이름이며 도면마다 의미가 다릅니다.</p>}
      <div className="lr-group">
        {groups.grouped && <div className="lr-h"><h2>확인할 레이어 <span className="num">{groups.check.length}</span>개</h2>
          <span className="mut12">계통에 쓰는 역할(냉매 배관 · 드레인 · 철거 · 기호표 · 장비 · 분기 · 배관 태그)과 확인이 필요한 레이어</span></div>}
        {groups.check.length
          ? rows(groups.check)
          : <Info kind="warn" style={{ margin: 0 }}>계통에 쓰는 역할로 채워진 레이어가 없습니다. 아래 목록을 펼쳐 냉매 배관 레이어를 골라 주세요.</Info>}
      </div>
      {groups.unsure.length > 0 && (
        <details className="lr-group lr-fold" open>
          <summary><b>AI가 판단할 재료가 없던 레이어 <span className="num">{groups.unsure.length}</span>개</b>
            <span className="mut12">이름이나 글자로 역할을 알 수 없던 레이어입니다. 대부분 해당 없음이니 훑어보고 다르면 바꾸세요.</span></summary>
          {rows(groups.unsure)}
        </details>
      )}
      {groups.rest.length > 0 && (
        <details className="lr-group lr-fold">
          <summary><b>계통에 쓰지 않는 레이어 <span className="num">{groups.rest.length}</span>개</b>
            <span className="mut12">실명 · 건축 배경 · 주석 · 도곽 · 해당 없음. 펼쳐서 바꿀 수 있습니다.</span></summary>
          {rows(groups.rest)}
        </details>
      )}

      <Modal open={confirm} onClose={() => setConfirm(false)} label="역할 확정">
        <h2>역할 확정 · 새 분석 만들기</h2>
        <p><b>{summary}</b></p>
        {roleWarnings.length > 0 && (
          <div className="info warn" role="alert">
            <div style={{ minWidth: 0, overflowWrap: 'anywhere' }}>
              <b>{first ? 'AI 추천' : '이전 확정값'}과 다른 역할이 {roleWarnings.length}개 있습니다.</b>
              <div>배관이나 장비가 계통에서 빠질 수 있습니다. 의도한 변경이면 그대로 진행하세요.</div>
              <ul style={{ maxHeight: '24vh', overflowY: 'auto', paddingLeft: 18 }} tabIndex={0} aria-label="변경된 주요 레이어">
                {roleWarnings.map(({ name, previous, current }) => (
                  <li key={name}><b>{name}</b>{hidden.has(name) && ' (목록에서 숨김)'}{' '}
                    {LAYER_ROLE_LABEL[previous]} → {LAYER_ROLE_LABEL[current]}</li>
                ))}
              </ul>
            </div>
          </div>
        )}
        {newRoute && !hasEquipment && <p className="info warn" role="alert">장비 라벨 역할로 읽을 개체가 없어 연결된 계통을 구성하기 어렵습니다. 실내기와 실외기가 있는 레이어를 확인해 주세요.</p>}
        {!hasPipe && <p className="info warn" role="alert">냉매 배관 역할 레이어가 없습니다. 이대로 확정하면 계통은 배관이 연결되지 않은 보류 상태가 되고 SHD 출력은 할 수 없습니다. 장비 수량 대조는 도면에서 모델이나 용량을 읽은 장비만 할 수 있습니다.</p>}
        {unchecked > 0 && <p className="info warn" role="alert">확인하지 않은 레이어가 {unchecked}개 있습니다. 이대로 확정하면 화면에 선택된 역할로 분석합니다.</p>}
        <p>{unknown ? `해당 없음 ${unknown}개는 계통 구성에 쓰지 않습니다. ` : ''}
          {floorHeights.length ? `층별 층고 ${floorHeights.length}개를 수직 구간 계산에 사용합니다.` : count.value != null && height.value != null
            ? `층 수 ${count.value} · 층고 ${height.value} m로 수직 구간을 계산합니다.`
            : '층 수와 층고가 모두 있지 않아 수직 구간은 보류됩니다.'}</p>
        {branch.value != null && indoor.value != null && <p>분기관 {branch.value} m, 실내기 {indoor.value} m로 {floorHeights.length ? '층별 수직 구간을' : '설치 높이가 없는 계통을'} 계산합니다.</p>}
        <p className="mut12">이전 분석 <span className="num">{a.analysisId}</span>은 그대로 두고 새 분석을 만듭니다.</p>
        {confirmedCount(a) > 0 && <p className="info warn" role="note">지금까지 확정한 값은 새 분석으로 이어지지 않습니다. 다시 확정해야 합니다.</p>}
        <div className="mact">
          <button className="btn b-ghost sm" onClick={() => setConfirm(false)} disabled={busy}>취소</button>
          <button className="btn b-pri sm" onClick={submit} disabled={busy}>{busy ? <BusyLabel>분석 요청 중</BusyLabel> : '새 분석 생성'}</button>
        </div>
      </Modal>
    </section>
  );
}

/** 넓은 화면은 표, 좁은 화면은 카드로 같은 레이어들을 보인다 */
function LayerRows({ layers, roles, onChoose, kept, note, pick }: {
  layers: Layer[]; roles: Record<string, LayerRole>; onChoose: (name: string, v: LayerRole) => void; note: (l: Layer) => ReactNode;
  kept: (l: Layer) => boolean;
  /** [선택] 중일 때만 있다. 줄마다 체크 칸을 보인다 */
  pick?: { picked: Set<string>; toggle: (name: string) => void };
}) {
  /** [선택] 중에는 줄(카드) 어디를 눌러도 고른다. 역할 칸 · 체크 칸 · 펼치기는 제 동작만 한다 */
  const rowClick = (l: Layer) => (e: MouseEvent) => {
    if (!pick) return;
    // 줄 안의 입력 칸 · 단추 · [이유] 펼치기를 누른 것이면 그 동작만 한다(줄을 감싼 접기 상자는 따지지 않는다)
    const hit = (e.target as HTMLElement).closest('select, input, button, a, summary');
    if (hit && (e.currentTarget as HTMLElement).contains(hit)) return;
    pick.toggle(l.name);
  };
  const box = (l: Layer) => pick && (
    <input type="checkbox" className="lr-pick" checked={pick.picked.has(l.name)} onChange={() => pick.toggle(l.name)} aria-label={`${l.name} 선택`} />
  );
  return <>
    <div className="card hide-m" style={{ overflow: 'auto' }}>
      <table className="t lr-table">
        <thead><tr>{pick && <th style={{ width: 44 }}><span className="sr-only">선택</span></th>}<th>레이어</th><th className="r">개체 수</th><th>내용</th><th>표시색</th><th style={{ width: 280 }}>역할</th></tr></thead>
        <tbody>
          {layers.map((l) => (
            <tr key={l.name} className={pick ? `pickable ${pick.picked.has(l.name) ? 'picked' : ''}` : undefined} onClick={rowClick(l)}>
              {pick && <td>{box(l)}</td>}
              <td className="lr-name"><b className="num">{l.name}</b></td>
              <td className="r num">{l.entityCount.toLocaleString()}</td>
              <td className="mut13 lr-description"><LayerDescription layer={l} kept={kept(l)} /></td>
              <td><svg width="64" height="18"><line x1="2" y1="9" x2="62" y2="9" stroke={l.previewColor} strokeWidth="3" strokeDasharray={roles[l.name] === 'UNKNOWN' ? '4 3' : undefined} /></svg></td>
              <td><RoleSelect name={l.name} value={roles[l.name]} onChange={(v) => onChoose(l.name, v)} />{note(l)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
    <div className="mcards show-m">
      {layers.map((l) => (
        <div key={l.name} className={`mcard lr-card ${pick ? 'pickable' : ''} ${pick?.picked.has(l.name) ? 'picked' : ''}`} onClick={rowClick(l)}>
          <span className="mcard-h">{box(l)}<b className="num lr-name">{l.name}</b><span className="mut12 num">{l.entityCount.toLocaleString()}개</span></span>
          <span className="mut12 lr-description"><LayerDescription layer={l} kept={kept(l)} /></span>
          <RoleSelect name={l.name} value={roles[l.name]} onChange={(v) => onChoose(l.name, v)} />
          {note(l)}
        </div>
      ))}
    </div>
  </>;
}

function LayerDescription({ layer, kept }: { layer: Layer; kept: boolean }) {
  const candidate = candidateOf(layer);
  return <>{describeLayerContent(layer)}{kept && candidate?.status === 'SURE' && <> / <span className="ai-tag">{candidateLabel(candidate)}</span></>}</>;
}

/**
 * 역할 칸 아래 한 줄. 후보를 담당자가 바꾸면 후보 표시는 지운다.
 * SURE는 후보와 근거를 표시한다. HELD는 확인 필요와 이유를 표시한다. UNSURE는 계통 역할일 때 후보와 확인 필요 이유를 함께 표시한다.
 */
function LayerNote({ layer, kept, aiOn, role, onChoose }: { layer: Layer; kept: boolean; aiOn: boolean; role?: LayerRole; onChoose: (v: LayerRole) => void }) {
  const c = candidateOf(layer);
  if (!c) {
    if (layer.role !== null) return null;
    if (layer.entityCount === 0) return <div className="mut12 lr-note">개체 없음</div>;
    return aiOn ? <div className="mut12 lr-note"><span className="ai-tag hold">AI 후보 없음</span> · 직접 지정해 주세요</div> : null;
  }
  // 확인 필요(HELD)는 담당자가 골라도 계속 보인다(두 AI의 답 중 무엇을 골랐는지 보이게)
  if (c.status === 'HELD') {
    const roles = disagreedOf(layer);
    return (
      <div className="mut12 lr-note lr-held">
        <span className="ai-tag hold">{holdText(c.holdCode) === '확인 필요' ? '확인 필요' : `확인 필요 · ${holdText(c.holdCode)}`}</span>
        {c.holdCode === 'AI_DISAGREE' && roles.length > 0 && (
          <div className="lr-pick-roles" role="group" aria-label={`${layer.name} 두 AI의 답`}>
            <span>두 AI의 답이 다릅니다</span>
            {roles.map((r, i) => (
              <button key={r + i} type="button" className="chip" aria-pressed={role === r} onClick={() => onChoose(r)}
                title={i === 0 ? '주 AI의 답' : '다른 AI의 답'}>{LAYER_ROLE_LABEL[r]}</button>
            ))}
          </div>
        )}
        {c.holdCode === 'AI_NO_RESPONSE' && <div className="lr-why">AI 하나가 답하지 못했습니다. 직접 골라 주세요.</div>}
        {c.holdCode === 'AI_DISAGREE' && !roles.length && <div className="lr-why">두 AI의 답이 다릅니다. 직접 골라 주세요.</div>}
        {c.reason && <div className="lr-why">{c.reason}</div>}
      </div>
    );
  }
  if (!kept) return null;
  if (c.status === 'UNSURE') {
    const system = SYSTEM_ROLES.includes(c.role);
    return (
      <div className="mut12 lr-note">
        <span className={`ai-tag ${system ? 'hold' : 'quiet'}`}>{system ? `확인 필요 · ${candidateLabel(c)}` : 'AI 판단 재료 없음'}</span>
        {c.reason && <div className="lr-why">{c.reason}</div>}
      </div>
    );
  }
  if (!c.evidenceSamples.length && !c.reason) return null;
  return (
    <div className="mut12 lr-note" title={c.reason ?? undefined}>
      {c.evidenceSamples.length > 0 && <>근거 {c.evidenceSamples.map((t) => `“${t}”`).join(', ')}</>}
      {c.reason && <details className="lr-reason"><summary>이유</summary>{c.reason}</details>}
    </div>
  );
}

function RoleSelect({ name, value, onChange }: { name: string; value?: LayerRole; onChange: (v: LayerRole) => void }) {
  return (
    <select value={value} onChange={(e) => onChange(e.target.value as LayerRole)} aria-label={`${name} 역할`}>
      {ROLES.map((r) => <option key={r} value={r}>{LAYER_ROLE_LABEL[r]} · {r}</option>)}
    </select>
  );
}
