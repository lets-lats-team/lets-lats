import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { api } from '../../api/adapter';
import { LAYER_ROLE_LABEL, SYSTEM_ROLES, type Layer, type LayerRole } from '../../api/contracts';
import { Empty, ErrorBox, Info, Modal, Skeleton } from '../../components/ui';
import { BusyLabel, LoadingPanel, STAGE_LABEL } from '../../components/Loading';
import { Guide } from '../../components/Shell';
import { useCurrent } from '../../hooks/useCurrent';
import { qk } from '../../hooks/queries';
import { go } from '../../lib/router';
import { newRequestId } from '../../lib/util';
import { failureMessage, retryNote } from '../../lib/analysisFailure';
import { floorBody, parseFloorCount, parseFloorHeight } from '../../lib/floorInputs';
import { candidateLabel, candidateOf, groupOf, HOLD_LABEL, initialRoleOf, type LayerGroup } from '../../lib/layerRoles';
import { useUi } from '../../store/uiStore';

const ROLES = Object.keys(LAYER_ROLE_LABEL) as LayerRole[];

export function LayersPage() {
  const { projectId, project, analysis } = useCurrent();
  const qc = useQueryClient();
  const notify = useUi((s) => s.notify);
  const a = analysis.data;
  const [roles, setRoles] = useState<Record<string, LayerRole>>({});
  /** 담당자가 선택 칸을 바꾼 레이어. 후보를 미리 채운 칸이라도 바꾸면 'AI 후보' 표시를 지운다 */
  const [changed, setChanged] = useState<Set<string>>(new Set());
  const [confirm, setConfirm] = useState(false);
  /** 수직 구간 계산 입력(선택). 다시 분석할 때는 A04 input 값으로, 처음이면 도면에서 찾은 층 수로 미리 채운다 */
  const [floorCount, setFloorCount] = useState('');
  const [floorHeight, setFloorHeight] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);

  useEffect(() => {
    // 서버 역할이 없으면 AI 후보로 미리 채운다(담당자가 확인 · 확정해야 반영, G7). 후보도 없으면 해당 없음
    if (a?.layers.length) setRoles(Object.fromEntries(a.layers.map((l) => [l.name, initialRoleOf(l)])));
    setChanged(new Set());
  }, [a?.analysisId, a?.layers]);

  useEffect(() => {
    const suggested = a?.suggestedInputs?.floorCount?.value;
    setFloorCount(a?.input.floorCount != null ? String(a.input.floorCount) : suggested != null ? String(suggested) : '');
    setFloorHeight(a?.input.floorHeightM != null ? String(a.input.floorHeightM) : '');
  }, [a?.analysisId]); // eslint-disable-line react-hooks/exhaustive-deps

  const aiOn = !!project.data?.aiEnabled && a?.stage === 'LAYER_ROLES';
  /** 묶음은 화면을 열 때 값으로 정한다. 역할도 후보도 하나 없으면(AI를 끈 첫 분석) 묶지 않고 모두 위에 보인다 */
  const groups = useMemo(() => {
    const out: Record<LayerGroup, Layer[]> = { check: [], unsure: [], rest: [] };
    const layers = a?.layers ?? [];
    const grouped = layers.some((l) => l.role !== null || candidateOf(l));
    layers.forEach((l) => out[grouped ? groupOf(l, aiOn) : 'check'].push(l));
    return { ...out, grouped };
  }, [a?.layers, aiOn]);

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
        <button className="btn b-sec sm" onClick={() => go('register', projectId)}>작업 등록으로</button>
      </section>
    );
  }

  const unknown = Object.values(roles).filter((r) => r === 'UNKNOWN').length;
  const hasPipe = Object.values(roles).includes('REFRIGERANT_PIPE');
  const candidates = a.layers.filter((l) => candidateOf(l)).length;
  const withEntities = a.layers.filter((l) => l.entityCount > 0).length;
  const held = groups.check.filter((l) => candidateOf(l)?.status === 'HELD' || (!candidateOf(l) && aiOn && l.role === null && l.entityCount > 0)).length;
  /** 미리 채운 후보를 담당자가 바꾸지 않은 레이어 */
  const aiKept = (l: Layer) => {
    const c = candidateOf(l);
    return !!c && !changed.has(l.name) && roles[l.name] === c.role;
  };
  const keptCount = a.layers.filter(aiKept).length;
  const editedCount = a.layers.filter((l) => roles[l.name] && roles[l.name] !== initialRoleOf(l)).length;
  const count = parseFloorCount(floorCount);
  const height = parseFloorHeight(floorHeight);
  const floorError = count.error ?? height.error;
  const suggestion = a.suggestedInputs?.floorCount ?? null;
  const usingSuggestion = !!suggestion && count.value === suggestion.value;
  const openConfirm = () => {
    if (!hasPipe) return notify('냉매 배관 역할 레이어가 최소 1개 필요합니다');
    if (floorError) return notify(floorError);
    setConfirm(true);
  };
  const choose = (name: string, v: LayerRole) => {
    setRoles({ ...roles, [name]: v });
    setChanged(new Set(changed).add(name));
  };
  const rows = (layers: Layer[]) => <LayerRows layers={layers} roles={roles} onChoose={choose} note={(l) => <LayerNote layer={l} kept={aiKept(l)} aiOn={aiOn} />} />;

  /** 확인 창 요약: AI 후보 그대로 n개, 담당자가 바꾼 n개, 계통 역할별 개수, 층 수, 층고 */
  const summary = [
    candidates > 0 && `AI 후보 그대로 ${keptCount}개`,
    `담당자가 바꾼 ${editedCount}개`,
    ...SYSTEM_ROLES.map((r) => {
      const n = Object.values(roles).filter((v) => v === r).length;
      return n > 0 && `${LAYER_ROLE_LABEL[r]} ${n}개`;
    }),
    count.value != null && `층 수 ${count.value}`,
    height.value != null && `층고 ${height.value} m`,
  ].filter(Boolean).join(', ');

  const submit = async () => {
    const p = project.data;
    if (!p?.drawing) return;
    setBusy(true);
    setErr(null);
    try {
      // 역할 확정 · 수정은 항상 새 분석 (A03 + layerRoles). 이전 분석은 덮어쓰지 않음
      const r = await api.startAnalysis(projectId, { drawingId: p.drawing.documentId, documentIds: p.documents.map((d) => d.documentId), layerRoles: roles, ...floorBody(count, height), requestId: newRequestId() });
      setConfirm(false);
      await qc.invalidateQueries({ queryKey: qk.project(projectId) });
      await qc.invalidateQueries({ queryKey: qk.projects });
      notify(`새 analysisId ${r.analysisId} · 계통 분석을 시작했습니다`);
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
      {candidates > 0
        ? <Info kind="demo">
          <b>AI가 {candidates === withEntities ? `${candidates}개를 모두` : `레이어 ${candidates}개를`} 채웠습니다.</b>{' '}
          계통에 쓰는 {groups.check.length - held}개{held ? `와 확인 필요 ${held}개` : ''}만 확인하세요.{' '}
          <span className="ai-tag">AI 후보</span> 표시가 남은 칸은 아직 확정값이 아닙니다. 바꾸지 않고 [역할 확정]을 누르면 담당자가 확인한 역할로 반영됩니다.
        </Info>
        : aiOn && <Info kind="warn">표시할 AI 후보가 없습니다. 역할을 직접 지정해 주세요.</Info>}
      {err != null && <ErrorBox error={err} />}
      <div className="card pad20 stack14">
        <b>층 수와 층고 <span className="mut12">선택 · 수직 구간 계산용</span></b>
        <div className="grid2 g12">
          <div className="stack14" style={{ gap: 6 }}>
            <label className="f">층 수
              <input type="number" inputMode="numeric" min={1} step={1} value={floorCount} placeholder="예: 3"
                onChange={(e) => setFloorCount(e.target.value)} aria-invalid={!!count.error} aria-describedby={count.error ? 'floor-count-error' : undefined} />
            </label>
            {count.error && <small id="floor-count-error" role="alert" style={{ color: 'var(--err)', fontSize: 12 }}>{count.error}</small>}
            {suggestion && (usingSuggestion
              ? <div className="mut12" role="note">도면에서 찾은 층 수입니다. 근거: {suggestion.evidenceText}</div>
              : <div className="mut12" role="note">
                도면에서 찾은 층 수: <b className="num">{suggestion.value}</b> (근거: {suggestion.evidenceText}){' '}
                <button type="button" className="btn b-ghost sm" aria-label={`도면에서 찾은 층 수 ${suggestion.value} 적용`}
                  onClick={() => setFloorCount(String(suggestion.value))}>적용</button>
              </div>)}
          </div>
          <div className="stack14" style={{ gap: 6 }}>
            <label className="f">층고 (m)
              <input type="number" inputMode="decimal" min={0} step="any" value={floorHeight} placeholder="예: 3.6"
                onChange={(e) => setFloorHeight(e.target.value)} aria-invalid={!!height.error} aria-describedby={height.error ? 'floor-height-error' : undefined} />
            </label>
            {height.error && <small id="floor-height-error" role="alert" style={{ color: 'var(--err)', fontSize: 12 }}>{height.error}</small>}
            {!floorHeight.trim() && <div className="mut12" role="note">도면에 층고가 없어 직접 입력합니다. 비우면 수직 구간은 보류됩니다.</div>}
          </div>
        </div>
        {!floorError && count.value == null && height.value != null
          && <Info kind="warn" style={{ margin: 0 }}>층 수가 비어 있습니다. 수직 구간은 층 수와 층고가 모두 있어야 계산됩니다. 지금은 수직 구간이 보류됩니다.</Info>}
        {!floorError && count.value != null && height.value != null && <span className="mut12">층 수와 층고로 수직 구간을 계산합니다.</span>}
      </div>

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
        <p>{unknown ? `해당 없음 ${unknown}개는 계통 구성에 쓰지 않습니다. ` : ''}
          {count.value != null && height.value != null
            ? `층 수 ${count.value} · 층고 ${height.value} m로 수직 구간을 계산합니다.`
            : '층 수와 층고가 모두 있지 않아 수직 구간은 보류됩니다.'}</p>
        <p className="mut12">이전 분석 <span className="num">{a.analysisId}</span>은 그대로 두고 새 분석을 만듭니다.</p>
        <div className="mact">
          <button className="btn b-ghost sm" onClick={() => setConfirm(false)} disabled={busy}>취소</button>
          <button className="btn b-pri sm" onClick={submit} disabled={busy}>{busy ? <BusyLabel>분석 요청 중</BusyLabel> : '새 분석 생성'}</button>
        </div>
      </Modal>
    </section>
  );
}

/** 넓은 화면은 표, 좁은 화면은 카드로 같은 레이어들을 보인다 */
function LayerRows({ layers, roles, onChoose, note }: {
  layers: Layer[]; roles: Record<string, LayerRole>; onChoose: (name: string, v: LayerRole) => void; note: (l: Layer) => ReactNode;
}) {
  return <>
    <div className="card hide-m" style={{ overflow: 'auto' }}>
      <table className="t">
        <thead><tr><th>레이어</th><th className="r">개체 수</th><th>글자 예시</th><th>미리보기</th><th style={{ width: 280 }}>역할</th></tr></thead>
        <tbody>
          {layers.map((l) => (
            <tr key={l.name}>
              <td><b className="num">{l.name}</b></td>
              <td className="r num">{l.entityCount.toLocaleString()}</td>
              <td className="mut13">{l.textSample ? `“${l.textSample}”` : '—'}</td>
              <td><svg width="64" height="18"><line x1="2" y1="9" x2="62" y2="9" stroke={l.previewColor} strokeWidth="3" strokeDasharray={roles[l.name] === 'UNKNOWN' ? '4 3' : undefined} /></svg></td>
              <td><RoleSelect name={l.name} value={roles[l.name]} onChange={(v) => onChoose(l.name, v)} />{note(l)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
    <div className="mcards show-m">
      {layers.map((l) => (
        <div key={l.name} className="mcard">
          <span className="mcard-h"><b className="num">{l.name}</b><span className="mut12 num">{l.entityCount.toLocaleString()}개</span></span>
          <span className="mut12">{l.textSample ? `“${l.textSample}”` : '—'}</span>
          <RoleSelect name={l.name} value={roles[l.name]} onChange={(v) => onChoose(l.name, v)} />
          {note(l)}
        </div>
      ))}
    </div>
  </>;
}

/**
 * 역할 칸 아래 한 줄. 후보를 담당자가 바꾸면 후보 표시는 지운다.
 * SURE: AI 후보와 근거, 이유는 마우스를 올리거나 펼쳐서. HELD: 확인 필요와 이유. UNSURE: 판단 재료 없음과 이유(강조하지 않음)
 */
function LayerNote({ layer, kept, aiOn }: { layer: Layer; kept: boolean; aiOn: boolean }) {
  const c = candidateOf(layer);
  if (!c) {
    if (layer.role !== null) return null;
    if (layer.entityCount === 0) return <div className="mut12 lr-note">개체 없음</div>;
    return aiOn ? <div className="mut12 lr-note"><span className="ai-tag hold">AI 후보 없음</span> · 직접 지정해 주세요</div> : null;
  }
  if (!kept) return null;
  if (c.status === 'HELD') {
    return (
      <div className="mut12 lr-note">
        <span className="ai-tag hold">AI 후보 보류 · {HOLD_LABEL[c.holdCode ?? ''] ?? c.holdCode ?? '확인 필요'}</span>
        {c.reason && <div className="lr-why">{c.reason}</div>}
      </div>
    );
  }
  if (c.status === 'UNSURE') {
    return (
      <div className="mut12 lr-note">
        <span className="ai-tag quiet">AI 판단 재료 없음</span>
        {c.reason && <div className="lr-why">{c.reason}</div>}
      </div>
    );
  }
  return (
    <div className="mut12 lr-note" title={c.reason ?? undefined}>
      <span className="ai-tag">{candidateLabel(c)}</span>
      {c.evidenceSamples.length > 0 && <> · 근거 {c.evidenceSamples.map((t) => `“${t}”`).join(', ')}</>}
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
