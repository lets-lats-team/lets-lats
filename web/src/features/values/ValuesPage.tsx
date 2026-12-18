import { useCallback, useEffect, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { api } from '../../api/adapter';
import { ApiError, type Analysis, type CatalogModel, type ReviewAction, type ReviewValue, type ValueItem } from '../../api/contracts';
import { Badge, Info, Modal } from '../../components/ui';
import { BusyLabel } from '../../components/Loading';
import { Guide } from '../../components/Shell';
import { useSaveReviews } from '../../hooks/queries';
import { useSession } from '../../api/session';
import { currentSystem, shdBlockers } from '../../lib/system';
import { holdText, installationHeightNote, installationHeightWarnings, needsFloorHeight, needsLink } from '../../lib/triage';
import { elementName } from '../../lib/names';
import { bySeries, KIND_LABEL } from '../../lib/catalog';
import { go, useRoute } from '../../lib/router';
import { useUi } from '../../store/uiStore';
import { useReviewReady } from '../review/ReviewPage';
import { SystemSelect } from '../review/SystemSelect';

type Of<T extends ReviewValue['valueType']> = Extract<ReviewValue, { valueType: T }>;
const valueOf = <T extends ReviewValue['valueType']>(v: ValueItem) => (v.adopted ?? v.original) as Of<T>;

/**
 * SHD 값 확인: 구간 길이 말고 SHD에 필요한 값(도면 단위 · 장비 모델 · 고저차 · 관경)을 확인하고 확정한다.
 * 고른 계통(계통 · 도면과 같다)의 항목과 계통에 속하지 않은 항목(도면 단위)을 보인다.
 * 장비 모델 후보는 먼저 보여 주기만 하고 자동으로 확정하지 않는다. 담당자가 고르고 [확정]을 눌러야 한다.
 */
export function ValuesPage() {
  const { a, block } = useReviewReady();
  if (block || !a) return <section className="view"><Guide view="values" />{block}</section>;
  return <Values a={a} />;
}

function Values({ a }: { a: Analysis }) {
  const notify = useUi((s) => s.notify);
  const actor = useSession((s) => s.account?.displayName) ?? '담당자';
  const save = useSaveReviews(a.analysisId, a);
  const [only, setOnly] = useState(true);
  const [confirmMissingHeights, setConfirmMissingHeights] = useState(false);
  // 문서 대조 항목은 문서 대조 화면에서 본다
  const items = (a.valueItems ?? []).filter((v) => v.valueType !== 'COMPARISON');
  const show = (v: ValueItem) => !only || v.status !== 'CONFIRMED';
  const unit = items.filter((v) => v.valueType === 'DRAWING_UNIT');
  const equip = items.filter((v) => v.valueType === 'EQUIPMENT');
  const height = items.filter((v) => v.valueType === 'SEGMENT_HEIGHT');
  const dia = items.filter((v) => v.valueType === 'SEGMENT_DIAMETER');
  const left = shdBlockers(a);
  const rowName = useMemo(() => {
    const nodes = Object.fromEntries(a.nodes.map((n) => [n.id, n.label]));
    return Object.fromEntries(a.reviewItems.map((r) => [r.elementId ?? r.itemId, `${elementName(r.elementId, r.itemId)} · ${nodes[r.from] ?? '?'} → ${nodes[r.to] ?? '?'}`]));
  }, [a]);

  const submit = async (ops: ReviewAction[], what: string) => {
    try {
      const next = await save.mutateAsync({ reviewVersion: a.reviewVersion, items: ops, actor });
      notify(`${what} · 검토 v${next.reviewVersion}`, 'ok');
      return true;
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) notify('다른 곳에서 먼저 고쳤습니다. 최신 값을 다시 불러왔으니 확인하고 다시 저장해 주세요.');
      else notify(e instanceof Error ? e.message : '저장하지 못했습니다');
      return false;
    }
  };
  const busy = save.isPending;
  /** 값을 고치고 확정하지 않은 줄(itemId). 해당 항목의 일괄 확정을 막는다 */
  const [drafts, setDrafts] = useState<Record<string, boolean>>({});
  const setDraft = useCallback((id: string, dirty: boolean) => setDrafts((d) => (!!d[id] === dirty ? d : { ...d, [id]: dirty })), []);
  const unsaved = height.filter((v) => drafts[v.itemId]).length;
  /** 한 번에 확정할 고저차: 확정 · 보류가 아니고 서버에 값이 있는 것. 화면에 적고 저장하지 않은 값이 있으면 버튼을 막는다 */
  const heightReady = height.filter((v) => v.status === 'PENDING' && valueOf<'SEGMENT_HEIGHT'>(v).heightDiffM != null);
  const segmentOf = (v: ValueItem) => a.reviewItems.find(i => i.systemId === v.systemKey && i.elementId === v.elementId);
  const heightWarnings = installationHeightWarnings(heightReady.map(segmentOf));
  const confirmHeights = () => submit(heightReady.map((v) => ({
    itemId: v.itemId, action: 'CONFIRM', reason: '고저차 일괄 확인',
    full: { valueType: 'SEGMENT_HEIGHT', heightDiffM: valueOf<'SEGMENT_HEIGHT'>(v).heightDiffM ?? null },
  })), `고저차 ${heightReady.length}개 확정`);
  const diaUnsaved = dia.filter((v) => drafts[v.itemId]).length;
  const visibleDia = dia.filter((v) => show(v) || drafts[v.itemId]);
  // 연결되지 않은 계통은 서버가 root의 구간 수를 0으로 반환한다.
  const canConfirmDiameter = (v: ValueItem) => !redirected(v) && (!v.shdRequired || v.systemKey == null
    || a.systems.some(s => s.systemId === v.systemKey && s.segmentCount > 0));
  const diaReady = dia.filter((v) => {
    const value = valueOf<'SEGMENT_DIAMETER'>(v);
    return v.status === 'PENDING' && canConfirmDiameter(v)
      && validDiameter(v, value.gasMm ?? null, value.liquidMm ?? null);
  });
  const confirmDiameters = () => submit(diaReady.map((v) => ({
    itemId: v.itemId, action: 'CONFIRM', reason: '관경 일괄 확인',
  })), `관경 ${diaReady.length}개 확정`);

  return (
    <section className="view shdv">
      <Guide view="values" />
      <div className="vh">
        <div>
          <h1>SHD 값 확인</h1>
          <p>계통 {currentSystem(a)?.name ?? '—'} · 구간 길이 말고 SHD에 필요한 값(도면 단위 · 장비 모델 · 고저차 · 관경)을 확인합니다.</p>
        </div>
        <span className="sp" />
        <SystemSelect a={a} />
      </div>
      <Info kind={left ? 'warn' : 'ok'}>
        {left ? <>이 계통에서 확정하지 않은 SHD 필수 항목이 <b className="num">{left}</b>개 남았습니다. 0이 되면 SHD를 만들 수 있습니다.</> : <>이 계통의 SHD 필수 항목을 모두 확정했습니다.</>}
      </Info>
      <label className="row mut13 vals-only"><input type="checkbox" checked={only} onChange={(e) => setOnly(e.target.checked)} /> 확정하지 않은 항목만 보기</label>
      {!items.length && <Info>이 계통에는 확인할 값 항목이 없습니다.</Info>}

      {unit.filter(show).length > 0 && (
        <div className="card pad20 vals-sec">
          <h2>도면 단위</h2>
          {unit.filter(show).map((v) => <UnitRow key={v.itemId} v={v} busy={busy} submit={submit} />)}
        </div>
      )}
      {equip.filter(show).length > 0 && (
        <EquipmentSection key={a.analysisId} items={equip.filter(show)} all={equip} busy={busy} submit={submit} />
      )}
      {height.filter(show).length > 0 && (
        <div className="card pad20 vals-sec">
          <div className="row">
            <h2>고저차 <span className="mut12">구간 양 끝의 높이 차이(m). 아래로 내려가면 음수(예: -12), 위로 올라가면 양수</span></h2>
            <span className="sp" />
            <button type="button" className="btn b-pri sm" disabled={busy || !heightReady.length || unsaved > 0} onClick={() => heightWarnings.length ? setConfirmMissingHeights(true) : void confirmHeights()}
              aria-describedby={unsaved ? 'height-unsaved' : undefined}
              title={unsaved ? '입력한 값을 먼저 확정해 주세요' : '보류된 항목과 값이 없는 항목은 빼고 한 번에 확정합니다'}>
              {busy ? <BusyLabel>저장 중</BusyLabel> : `값이 있는 고저차 모두 확정 (${heightReady.length})`}
            </button>
          </div>
          {unsaved > 0 && <p id="height-unsaved" className="info warn" role="status">입력한 값을 먼저 확정해 주세요. 값을 고치고 [확정]을 누르지 않은 줄이 {unsaved}개 있습니다.</p>}
          {height.filter(show).map((v) => <NumberRow key={v.itemId} v={v} label={rowName[v.elementId ?? ''] ?? elementName(v.elementId, v.itemId)} heightNote={installationHeightNote(segmentOf(v), true)} unitLabel="m" busy={busy} submit={submit} onDirty={setDraft} />)}
        </div>
      )}
      {visibleDia.length > 0 && (
        <div className="card pad20 vals-sec">
          <div className="row">
            <h2>관경 <span className="mut12">기존 배관을 다시 쓸 때만 SHD 필수</span></h2>
            <span className="sp" />
            <button type="button" className="btn b-pri sm" disabled={busy || !diaReady.length || diaUnsaved > 0} onClick={confirmDiameters}
              aria-describedby={diaUnsaved ? 'diameter-unsaved' : undefined}
              title={diaUnsaved ? '입력한 값을 먼저 확정해 주세요' : '보류된 항목과 확정할 수 없는 항목은 빼고 한 번에 확정합니다'}>
              {busy ? <BusyLabel>저장 중</BusyLabel> : `값이 있는 관경 모두 확정 (${diaReady.length})`}
            </button>
          </div>
          {diaUnsaved > 0 && <p id="diameter-unsaved" className="info warn" role="status">입력한 값을 먼저 확정해 주세요. 값을 고치고 확정하지 않은 줄이 {diaUnsaved}개 있습니다.</p>}
          {visibleDia.map((v) => <DiameterRow key={v.itemId} v={v} label={rowName[v.elementId ?? ''] ?? elementName(v.elementId, v.itemId)} busy={busy} submit={submit} onDirty={setDraft} canConfirm={canConfirmDiameter(v)} />)}
        </div>
      )}
        <Modal open={confirmMissingHeights} onClose={() => setConfirmMissingHeights(false)} label="고저차 일괄 확정">
          <h2>고저차 일괄 확정</h2>
          {heightWarnings.map(w => <Info key={w} kind="warn">{w}</Info>)}
          <div className="mact">
            <button className="btn b-ghost sm" onClick={() => setConfirmMissingHeights(false)}>취소</button>
            <button className="btn b-pri sm" disabled={busy || !heightReady.length || unsaved > 0} onClick={async () => { if (await confirmHeights()) setConfirmMissingHeights(false); }}>{heightReady.length}개 확정</button>
          </div>
        </Modal>
      </section>
  );
}

type Submit = (ops: ReviewAction[], what: string) => Promise<boolean>;

/** 상태 배지와 보류 이유 */
function State({ v }: { v: ValueItem }) {
  return (
    <span className="vals-state">
      <Badge s={v.status} />
      {v.shdRequired && <span className="vals-req">SHD 필수</span>}
      {v.status !== 'CONFIRMED' && v.holdCode && <span className="mut12">{holdText(v.holdCode, v.holdReason)}</span>}
    </span>
  );
}

/** 이어지지 않은 계통(서버가 확정을 받지 않음)이면 [배관 잇기], 층고가 없어 보류면 [층고 입력하러 가기]. 아니면 null */
function Redirect({ v }: { v: ValueItem }) {
  const { projectId } = useRoute();
  if (needsLink(v.holdCode)) return <button type="button" className="btn b-pri sm" onClick={() => go('link', projectId)}>배관 잇기</button>;
  return null;
}
/** 확정을 감추는 항목: 이어지지 않은 계통(서버가 확정을 받지 않음) */
const redirected = (v: ValueItem) => needsLink(v.holdCode);

/** 층고가 없어 보류된 고저차: 직접 넣어 확정할 수도 있지만, 층고를 넣고 다시 분석하면 구간 길이까지 함께 계산된다 */
function FloorHeightLink({ v }: { v: ValueItem }) {
  const { projectId } = useRoute();
  if (!needsFloorHeight(v.holdCode)) return null;
  return <button type="button" className="btn b-ghost sm" title="층고를 넣고 다시 분석하면 구간 길이와 고저차를 함께 계산합니다" onClick={() => go('layers', projectId)}>층고 입력하러 가기</button>;
}

function HoldButton({ v, busy, submit }: { v: ValueItem; busy: boolean; submit: Submit }) {
  if (v.status === 'HELD') return null;
  return <button type="button" className="btn b-ghost sm" disabled={busy} onClick={() => submit([{ itemId: v.itemId, action: 'HOLD', reason: '현장 확인 필요' }], '보류')}>보류</button>;
}

function UnitRow({ v, busy, submit }: { v: ValueItem; busy: boolean; submit: Submit }) {
  const cur = valueOf<'DRAWING_UNIT'>(v);
  const [unit, setUnit] = useState(cur.unit ?? '');
  useEffect(() => setUnit(cur.unit ?? ''), [cur.unit]);
  const changed = unit !== (cur.unit ?? '');
  return (
    <div className="vals-row">
      <span className="vals-name"><b>도면 단위</b><span className="mut12">도면에서 읽은 값: {(v.original as Of<'DRAWING_UNIT'>).unit === 'M' ? 'm' : (v.original as Of<'DRAWING_UNIT'>).unit === 'MM' ? 'mm' : '모름'}{cur.scale ? ` · 축척 1/${cur.scale}` : ''}</span></span>
      <State v={v} />
      <select value={unit} onChange={(e) => setUnit(e.target.value)} aria-label="도면 단위">
        <option value="" disabled>고르세요</option>
        <option value="MM">mm</option>
        <option value="M">m</option>
      </select>
      {redirected(v) ? <Redirect v={v} /> : <button type="button" className="btn b-pri sm" disabled={busy || !unit || (v.status === 'CONFIRMED' && !changed)}
        onClick={() => submit([{ itemId: v.itemId, action: 'CONFIRM', reason: changed ? '도면 단위 지정' : '확인', ...(changed || !v.adopted ? { full: { valueType: 'DRAWING_UNIT', unit: unit as 'MM' | 'M', scale: cur.scale ?? null } } : {}) }], '도면 단위 확정')}>확정</button>}
      <HoldButton v={v} busy={busy} submit={submit} />
    </div>
  );
}

/** 숫자 하나(고저차 m) */
function NumberRow({ v, label, heightNote, unitLabel, busy, submit, onDirty }: {
  v: ValueItem; label: string; unitLabel: string; busy: boolean; submit: Submit;
  heightNote?: string;
  /** 저장된 값과 다른 값을 적어 두었는지 알린다(일괄 확정이 적어 둔 값을 덮어쓰지 않게) */
  onDirty: (itemId: string, dirty: boolean) => void;
}) {
  const cur = valueOf<'SEGMENT_HEIGHT'>(v).heightDiffM;
  const [s, setS] = useState(cur != null ? String(cur) : '');
  useEffect(() => setS(cur != null ? String(cur) : ''), [cur]);
  // 숫자로 비교한다('0'과 '0.0'은 같다). 숫자가 아닌 글자를 적어도 고친 것으로 본다
  const dirty = s.trim() === '' ? cur != null : Number(s) !== cur;
  useEffect(() => onDirty(v.itemId, dirty), [v.itemId, dirty, onDirty]);
  // 줄이 사라지면(확정해서 목록에서 빠지는 등) 적어 둔 값도 없는 것으로 본다
  useEffect(() => () => onDirty(v.itemId, false), [v.itemId, onDirty]);
  const n = s.trim() === '' ? null : Number(s);
  const ok = n != null && Number.isFinite(n);
  return (
    <div className="vals-row">
      <span className="vals-name"><b className="num">{label}</b><span className="mut12">{heightNote ?? `도면에서 읽은 값: ${(v.original as Of<'SEGMENT_HEIGHT'>).heightDiffM ?? '없음'}`}</span></span>
      <State v={v} />
      <label className="vals-num"><input type="text" inputMode="decimal" value={s} placeholder="예: -12" aria-label={`${label} 고저차`} onChange={(e) => setS(e.target.value)} /><span>{unitLabel}</span></label>
      {redirected(v) ? <Redirect v={v} /> : <button type="button" className="btn b-pri sm" disabled={busy || !ok}
        onClick={() => submit([{ itemId: v.itemId, action: 'CONFIRM', reason: n !== cur ? '고저차 입력' : '확인', full: { valueType: 'SEGMENT_HEIGHT', heightDiffM: n } }], `${label} 고저차 확정`)}>확정</button>}
      <FloorHeightLink v={v} />
      <HoldButton v={v} busy={busy} submit={submit} />
    </div>
  );
}

function validDiameter(v: ValueItem, gas: number | null, liquid: number | null) {
  // 서버는 소수 둘째 자리로 반올림하면 0이 되는 관경을 받지 않는다.
  return (v.shdRequired ? gas != null && liquid != null : gas != null || liquid != null)
    && [gas, liquid].every(value => value == null || Number.isFinite(value) && value >= 0.005);
}

function DiameterRow({ v, label, busy, submit, onDirty, canConfirm }: { v: ValueItem; label: string; busy: boolean; submit: Submit; onDirty: (itemId: string, dirty: boolean) => void; canConfirm: boolean }) {
  const cur = valueOf<'SEGMENT_DIAMETER'>(v);
  const [g, setG] = useState(cur.gasMm != null ? String(cur.gasMm) : '');
  const [l, setL] = useState(cur.liquidMm != null ? String(cur.liquidMm) : '');
  const num = (x: string) => (x.trim() === '' ? null : Number(x));
  const ok = validDiameter(v, num(g), num(l));
  const changed = num(g) !== (cur.gasMm ?? null) || num(l) !== (cur.liquidMm ?? null);
  useEffect(() => onDirty(v.itemId, changed), [v.itemId, changed, onDirty]);
  useEffect(() => () => onDirty(v.itemId, false), [v.itemId, onDirty]);
  return (
    <div className="vals-row">
      <span className="vals-name"><b className="num">{label}</b><span className="mut12">도면에서 읽은 값: Ø{(v.original as Of<'SEGMENT_DIAMETER'>).gasMm ?? '?'}/{(v.original as Of<'SEGMENT_DIAMETER'>).liquidMm ?? '?'}</span>
        {changed && <span className="mut12">저장된 값: Ø{cur.gasMm ?? '?'}/{cur.liquidMm ?? '?'}</span>}</span>
      <State v={v} />
      <label className="vals-num"><span>가스</span><input type="text" inputMode="decimal" value={g} aria-label={`${label} 가스관`} onChange={(e) => setG(e.target.value)} /></label>
      <label className="vals-num"><span>액</span><input type="text" inputMode="decimal" value={l} aria-label={`${label} 액관`} onChange={(e) => setL(e.target.value)} /><span>mm</span></label>
      {redirected(v) ? <Redirect v={v} /> : <button type="button" className="btn b-pri sm" disabled={busy || !ok || !canConfirm} title={!canConfirm ? '배관을 먼저 이어 주세요' : undefined}
        onClick={() => submit([{ itemId: v.itemId, action: 'CONFIRM', reason: changed ? '관경 수정' : '확인', ...(changed ? { full: { valueType: 'SEGMENT_DIAMETER', gasMm: num(g), liquidMm: num(l), legendSymbol: cur.legendSymbol ?? null } } : {}) }], `${label} 관경 확정`)}>확정</button>}
      <HoldButton v={v} busy={busy} submit={submit} />
    </div>
  );
}

/** 고른 모델. kw는 전체 목록에서 골랐을 때 그 목록의 용량(undefined면 후보에서 고름) */
interface Pick { model: string; kw?: number | null }


const modelKey = (kind?: string | null, name?: string | null) => kind + ':' + (name ?? '').replace(/[\s-]+/g, '').toUpperCase();

function supplyDifferences(v: ValueItem, model?: CatalogModel) {
  const req = v.requirements;
  const differences: string[] = [];
  if (req?.powerSupply && req.powerSupply !== model?.powerSupply) {
    differences.push(`전원 요구 ${req.powerSupply} / 제품 ${model?.powerSupply || '미확인'}`);
  }
  if (req?.refrigerant && req.refrigerant !== model?.refrigerant) {
    differences.push(`냉매 요구 ${req.refrigerant} / 제품 ${model?.refrigerant || '미확인'}`);
  }
  return differences;
}

function equipmentWarnings(v: ValueItem, model: CatalogModel, indoor: (CatalogModel | undefined)[]) {
  const req = v.requirements;
  const warnings: string[] = [];
  const { capacityKw: kw, model: original } = v.original as Of<'EQUIPMENT'>;
  const specified = modelKey(model.kind, original || req?.documentModel) === modelKey(model.kind, model.model);
  if (!model.shdVerified) warnings.push(model.shdDraft ? 'SHD 초안 가능 (전력과 전류 확인 필요)' : 'LATSER에서 SHD 출력 보류 (검증 미완료)');
  if (kw && ((model.coolingKw ?? 0) < kw || (specified && (model.coolingKw ?? 0) > kw * 1.05))) {
    warnings.push('냉방 용량 확인 필요');
  }
  if (req?.heatingKw && (model.heatingKw ?? 0) < req.heatingKw) warnings.push('난방 용량 확인 필요');
  warnings.push(...supplyDifferences(v, model));
  const way = /([124])\s*-?\s*(?:WAY|방향)/i;
  const required = v.typeText?.match(way)?.[1];
  if (required && ![model.name, model.typeName].some(t => t?.match(way)?.[1] === required)) {
    warnings.push('토출 방향 확인 필요');
  }
  if (model.kind === 'OUTDOOR_UNIT') {
    if (model.maxIndoor != null && indoor.length > model.maxIndoor) warnings.push('허용 실내기 수 초과');
    if (indoor.length && indoor.every(m => m?.coolingKw) && model.coolingKw && model.minRatio && model.maxRatio) {
      const ratio = indoor.reduce((s, m) => s + (m?.coolingKw ?? 0), 0) / model.coolingKw;
      if (ratio < model.minRatio - 1e-9 || ratio > model.maxRatio + 1e-9) {
        warnings.push(`조합비 ${(ratio * 100).toFixed(1)}%로 허용 범위 밖입니다`);
      }
    }
  }
  return warnings.join(' / ');
}

function EquipmentSection({ items, all, busy, submit }: { items: ValueItem[]; all: ValueItem[]; busy: boolean; submit: Submit }) {
  /** itemId → 고른 모델(아직 저장 전). null은 미리 선택한 모델까지 해제한 상태다 */
  const [picked, setPicked] = useState<Record<string, Pick | null>>({});
  const [catalogFor, setCatalogFor] = useState<ValueItem | null>(null);
  const catalog = useQuery({ queryKey: ['catalog-models'], queryFn: () => api.listModels(), enabled: all.length > 0, staleTime: 10 * 60_000 });
  const byModel = useMemo(() => new Map(catalog.data?.map(m => [modelKey(m.kind, m.model), m])), [catalog.data]);
  const conflict = (v: ValueItem) => v.requirements?.modelConflict
    || v.requirements?.documentNotes?.some(note => note.includes('모델 충돌'));
  const choice = (v: ValueItem): Pick | undefined => {
    if (picked[v.itemId] !== undefined) return picked[v.itemId] ?? undefined;
    if (v.adopted) {
      const cur = valueOf<'EQUIPMENT'>(v);
      return cur.model ? { model: cur.model, kw: cur.capacityKw } : undefined;
    }
    if (conflict(v) || v.requirements?.ambiguous) return;
    const orig = v.original as Of<'EQUIPMENT'>;
    const name = orig.model || v.requirements?.documentModel;
    if (!name) return;
    const key = modelKey(orig.elementKind, name);
    const match = byModel.get(key);
    if (supplyDifferences(v, match).length) return;
    const exact = v.modelCandidates.filter(c => c.reason === 'EXACT_MODEL' && modelKey(orig.elementKind, c.model) === key);
    if (exact.length === 1) return { model: exact[0].model, kw: exact[0].coolingKw };
    // 이전 분석은 문서 대조를 보류할 때 도면 지정 후보도 비웠다.
    if (orig.model && !v.modelCandidates.length && v.requirements?.documentNotes?.length && v.requirements.modelConflict == null) {
      if (!match || ['EEV KIT', '시스템 보일러'].includes(match.typeName?.trim().toUpperCase() ?? '')) return;
      if (orig.capacityKw && (!match.coolingKw || Math.abs(match.coolingKw - orig.capacityKw) > orig.capacityKw * 0.05)) return;
      return { model: match.model, kw: match.coolingKw };
    }
  };
  const selected = (v: ValueItem) => {
    if (picked[v.itemId] === null) return undefined;
    const cur = valueOf<'EQUIPMENT'>(v);
    return byModel.get(modelKey(cur.elementKind, choice(v)?.model ?? cur.model ?? v.requirements?.documentModel));
  };
  const pick = (v: ValueItem, model: string, kw?: number | null) => setPicked((p) => ({ ...p, [v.itemId]: { model, kw } }));
  const togglePick = (v: ValueItem, model: string, kw?: number | null) => setPicked((p) => ({
    ...p, [v.itemId]: p[v.itemId]?.model === model ? null : { model, kw },
  }));
  const ops = (vs: ValueItem[]): ReviewAction[] => vs.map((v) => {
    const cur = valueOf<'EQUIPMENT'>(v);
    const p = choice(v);
    const model = p?.model ?? cur.model ?? null;
    const changed = model !== (v.original as Of<'EQUIPMENT'>).model;
    // 용량: 후보에 있으면 후보 값, 전체 목록에서 골랐으면 그 목록 값. 모델을 바꾸지 않았을 때만 지금 값을 쓴다
    const kw = v.modelCandidates.find((c) => c.model === model)?.coolingKw
      ?? (p && p.kw !== undefined ? p.kw : undefined)
      ?? (p && p.model !== cur.model ? null : cur.capacityKw ?? null);
    return { itemId: v.itemId, action: 'CONFIRM', reason: changed ? 'LG 모델로 변경' : '확인', full: { valueType: 'EQUIPMENT', elementKind: cur.elementKind, model, capacityKw: kw, tag: cur.tag ?? null } };
  });
  const canGroup = (v: ValueItem) => v.status === 'PENDING' && !redirected(v) && !conflict(v);
  const pending = items.filter(v => picked[v.itemId] && canGroup(v));
  const confirm = async (vs: ValueItem[], what: string) => {
    if (await submit(ops(vs), what)) setPicked((p) => Object.fromEntries(Object.entries(p).filter(([k]) => !vs.some((v) => v.itemId === k))));
  };
  const sameUnits = (v: ValueItem) => {
    const src = v.original as Of<'EQUIPMENT'>;
    const canCopy = (x: ValueItem) => canGroup(x) && !x.requirements?.documentNotes?.length
      && !x.requirements?.ambiguous && !x.requirements?.powerSupply && !x.requirements?.refrigerant;
    return src.model && canCopy(v) ? all.filter(x => {
      const unit = x.original as Of<'EQUIPMENT'>;
      return canCopy(x) && unit.elementKind === src.elementKind && unit.model === src.model;
    }) : [];
  };
  const pickSame = (v: ValueItem, model: string) => {
    setPicked((p) => ({ ...p, ...Object.fromEntries(sameUnits(v).map((x) => [x.itemId, p[v.itemId] ?? { model }])) }));
  };

  return (
    <div className="card pad20 vals-sec">
      <div className="row">
        <h2>장비 모델<br /><span className="mut12">지정 모델은 미리 선택됩니다. 버튼을 누르면 직접 선택하고 다시 누르면 해제됩니다. 일괄 확정은 직접 고른 항목에 적용됩니다.</span></h2>
        <span className="sp" />
        <button type="button" className="btn b-pri sm" disabled={busy || !pending.length} onClick={() => confirm(pending, `장비 ${pending.length}개 확정`)}>
          {busy ? <BusyLabel>저장 중</BusyLabel> : `고른 ${pending.length}개 확정`}
        </button>
      </div>
      {items.map((v) => {
        const orig = v.original as Of<'EQUIPMENT'>;
        const chosenPick = choice(v);
        const chosen = chosenPick?.model;
        const manualPick = picked[v.itemId];
        const candidates = [...v.modelCandidates];
        // 문서 대조가 보류돼 후보가 비어도 지정된 제품을 직접 검토할 수 있다.
        for (const name of [orig.model, v.requirements?.documentModel]) {
          if (!name) continue;
          const key = modelKey(orig.elementKind, name);
          const entry = byModel.get(key);
          if (!entry || ['EEV KIT', '시스템 보일러'].includes(entry.typeName?.trim().toUpperCase() ?? '')) continue;
          if (!candidates.some(c => modelKey(orig.elementKind, c.model) === key)) {
            candidates.push({ model: entry.model, coolingKw: entry.coolingKw, reason: 'EXACT_MODEL' });
          }
        }
        const same = sameUnits(v).length;
        const model = selected(v);
        const indoor = orig.elementKind === 'OUTDOOR_UNIT' ? all.filter(x => x.systemKey === v.systemKey
          && (x.original as Of<'EQUIPMENT'>).elementKind === 'INDOOR_UNIT').map(selected) : [];
        const warning = manualPick === null ? '' : model ? equipmentWarnings(v, model, indoor)
          : (chosen ?? orig.model ?? v.requirements?.documentModel) && catalog.isSuccess ? '카탈로그에 없는 모델입니다. SHD 출력 전 확인하세요.' : '';
        return (
          <div key={v.itemId} className="vals-row vals-eq">
            <span className="vals-name">
              <b>{orig.tag ?? elementName(v.elementId)}</b>
              <span className="mut12">{KIND_LABEL[orig.elementKind] ?? orig.elementKind} {v.typeText} {orig.model
                ? `도면 지정 모델 ${orig.model}` : v.requirements?.documentModel ? `문서 지정 모델 ${v.requirements.documentModel}` : '모델 미지정'}</span>
              {orig.capacityKw != null && <span className="mut12">요구 냉방 {orig.capacityKw} kW{v.requirements?.heatingKw ? ` / 난방 ${v.requirements.heatingKw} kW` : ''}</span>}
              {v.requirements?.ambiguous && <span>일람표 규격 확인 필요</span>}
              {conflict(v) && <span>자료마다 지정 모델이 다릅니다. 사용할 모델을 직접 선택해 주세요.</span>}
              {v.requirements?.documentNotes?.map(note => <span key={note}>{note}</span>)}
              {warning && <span>{warning}</span>}
            </span>
            <State v={v} />
            <span className="vals-cands" role="group" aria-label={`${orig.tag ?? elementName(v.elementId)} 모델 후보`}>
              {candidates.map((c) => (
                <button key={c.model} type="button" className={`btn sm vals-model ${manualPick?.model === c.model ? 'b-pri' : chosen === c.model ? 'b-sec' : 'b-ghost'}`} aria-pressed={chosen === c.model} onClick={() => togglePick(v, c.model, c.coolingKw)}
                  title={[c.name, c.coolingKw != null ? `${c.coolingKw} kW` : '', c.reason === 'SAME_CAPACITY' ? '같은 용량' : c.reason ?? ''].filter(Boolean).join(' · ')}>
                  <span>{c.reason === 'EXACT_MODEL'
                    ? (conflict(v) && orig.model && modelKey(orig.elementKind, orig.model) === modelKey(orig.elementKind, c.model)
                      ? '도면 지정 모델' : conflict(v) ? '문서 지정 모델' : '지정 모델')
                    : '추천 후보'} {c.model}
                    {manualPick?.model === c.model && ' (선택됨)'}</span>
                  <small>{c.name} {c.coolingKw != null ? `냉방 ${c.coolingKw} kW` : ''}{c.reason === 'NEXT_LARGER' ? ' (요구 용량 초과)' : ''}
                    {byModel.get(modelKey(orig.elementKind, c.model))?.shdDraft && ' (SHD 초안)'}</small>
                </button>
              ))}
              {chosen && !candidates.some((c) => c.model === chosen) && <button type="button" className={`btn sm vals-model ${manualPick ? 'b-pri' : 'b-sec'}`} aria-pressed="true" onClick={() => togglePick(v, chosen, chosenPick?.kw)}>{chosen}{manualPick && ' (선택됨)'}</button>}
              <button type="button" className="btn b-ghost sm" onClick={() => setCatalogFor(v)}>전체 목록</button>
            </span>
            <span className="vals-act">
              {manualPick && same > 1 && <button type="button" className="btn b-ghost sm" onClick={() => pickSame(v, manualPick.model)}>같은 모델 {same}대에 고르기</button>}
              {redirected(v) ? <Redirect v={v} />
                : <button type="button" className="btn b-pri sm" disabled={busy || !chosen} onClick={() => confirm([v], `${orig.tag ?? '장비'} 확정`)}>확정</button>}
              <HoldButton v={v} busy={busy} submit={submit} />
            </span>
          </div>
        );
      })}
      <CatalogPicker item={catalogFor} onClose={() => setCatalogFor(null)} onPick={(m) => { if (catalogFor) pick(catalogFor, m.model, m.coolingKw ?? null); setCatalogFor(null); }} />
    </div>
  );
}

/** 전체 모델 목록에서 고르기(GET /api/catalog/models). 같은 종류(실내기 · 실외기)를 먼저 보이고 검색한다 */
function CatalogPicker({ item, onClose, onPick }: { item: ValueItem | null; onClose: () => void; onPick: (model: CatalogModel) => void }) {
  const q = useQuery({ queryKey: ['catalog-models'], queryFn: () => api.listModels(), enabled: !!item, staleTime: 10 * 60_000 });
  const [text, setText] = useState('');
  useEffect(() => setText(''), [item]);
  if (!item) return null;
  const kind = (item.original as Of<'EQUIPMENT'>).elementKind;
  const list: CatalogModel[] = (q.data ?? [])
    .filter((m) => !m.kind || m.kind === kind)
    .filter((m) => !text.trim() || `${m.model} ${m.name ?? ''} ${m.coolingKw ?? ''} ${m.series ?? ''}`.toLowerCase().includes(text.trim().toLowerCase()));
  // 실외기는 시리즈별로 묶는다(실내기는 모든 시리즈에 같아 묶지 않는다)
  const groups = kind === 'OUTDOOR_UNIT' ? bySeries(list) : [{ series: null, models: list }];
  const row = (m: CatalogModel) => (
    <li key={m.model}><button type="button" onClick={() => onPick(m)}><b>{m.model}</b><span className="mut12">{m.name} {m.coolingKw != null ? `냉방 ${m.coolingKw} kW` : ''} {m.heatingKw ? `난방 ${m.heatingKw} kW` : ''} {m.powerSupply} {m.refrigerant} {m.shdVerified ? '' : m.shdDraft ? 'SHD 초안 가능 (전력과 전류 확인 필요)' : 'LATSER에서 SHD 출력 보류 (검증 미완료)'}</span></button></li>
  );
  return (
    <Modal open onClose={onClose} label="모델 목록">
      <h2>LG 모델 고르기 <span className="mut12">{KIND_LABEL[kind] ?? kind}</span></h2>
      <input type="search" value={text} onChange={(e) => setText(e.target.value)} placeholder="모델명 · 이름 · 용량 검색" aria-label="모델 검색" />
      {q.isLoading ? <p className="mut13">목록을 불러오는 중입니다.</p>
        : q.error ? <p className="info err">모델 목록을 불러오지 못했습니다. {(q.error as Error).message}</p>
          : <ul className="vals-catalog">
            {groups.length === 1 && groups[0].series == null
              ? groups[0].models.map(row)
              : groups.map((g) => (
                <li key={g.series ?? '-'} className="vals-cat-group">
                  <h3>{g.series ?? '시리즈 없음'} <span className="mut12">{g.models.length}개</span></h3>
                  <ul role="group" aria-label={g.series ?? '시리즈 없음'}>{g.models.map(row)}</ul>
                </li>
              ))}
            {!list.length && <li className="mut13">맞는 모델이 없습니다.</li>}
          </ul>}
      <div className="mact"><button className="btn b-ghost sm" onClick={onClose}>닫기</button></div>
    </Modal>
  );
}

