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
import { holdText, needsFloorHeight, needsLink } from '../../lib/triage';
import { elementName } from '../../lib/names';
import { bySeries, comparisonLabel, KIND_LABEL } from '../../lib/catalog';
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
  const items = a.valueItems ?? [];
  const show = (v: ValueItem) => !only || v.status !== 'CONFIRMED';
  const unit = items.filter((v) => v.valueType === 'DRAWING_UNIT');
  const equip = items.filter((v) => v.valueType === 'EQUIPMENT');
  const height = items.filter((v) => v.valueType === 'SEGMENT_HEIGHT');
  const dia = items.filter((v) => v.valueType === 'SEGMENT_DIAMETER');
  const cmp = items.filter((v) => v.valueType === 'COMPARISON');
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
  /** 고저차 줄 중 값을 고치고 [확정]을 누르지 않은 줄(itemId). 이게 있으면 일괄 확정을 막는다 */
  const [drafts, setDrafts] = useState<Record<string, boolean>>({});
  const setDraft = useCallback((id: string, dirty: boolean) => setDrafts((d) => (!!d[id] === dirty ? d : { ...d, [id]: dirty })), []);
  const unsaved = height.filter((v) => drafts[v.itemId]).length;
  /** 한 번에 확정할 고저차: 확정 · 보류가 아니고 서버에 값이 있는 것. 화면에 적고 저장하지 않은 값이 있으면 버튼을 막는다 */
  const heightReady = height.filter((v) => v.status === 'PENDING' && valueOf<'SEGMENT_HEIGHT'>(v).heightDiffM != null);
  const confirmHeights = () => submit(heightReady.map((v) => ({
    itemId: v.itemId, action: 'CONFIRM', reason: '고저차 일괄 확인',
    full: { valueType: 'SEGMENT_HEIGHT', heightDiffM: valueOf<'SEGMENT_HEIGHT'>(v).heightDiffM ?? null },
  })), `고저차 ${heightReady.length}개 확정`);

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
        <EquipmentSection items={equip.filter(show)} all={equip} busy={busy} submit={submit} />
      )}
      {height.filter(show).length > 0 && (
        <div className="card pad20 vals-sec">
          <div className="row">
            <h2>고저차 <span className="mut12">구간 양 끝의 높이 차이(m). 아래로 내려가면 음수(예: -12), 위로 올라가면 양수</span></h2>
            <span className="sp" />
            <button type="button" className="btn b-pri sm" disabled={busy || !heightReady.length || unsaved > 0} onClick={confirmHeights}
              aria-describedby={unsaved ? 'height-unsaved' : undefined}
              title={unsaved ? '입력한 값을 먼저 확정해 주세요' : '보류된 항목과 값이 없는 항목은 빼고 한 번에 확정합니다'}>
              {busy ? <BusyLabel>저장 중</BusyLabel> : `값이 있는 고저차 모두 확정 (${heightReady.length})`}
            </button>
          </div>
          {unsaved > 0 && <p id="height-unsaved" className="info warn" role="status">입력한 값을 먼저 확정해 주세요. 값을 고치고 [확정]을 누르지 않은 줄이 {unsaved}개 있습니다.</p>}
          {height.filter(show).map((v) => <NumberRow key={v.itemId} v={v} label={rowName[v.elementId ?? ''] ?? elementName(v.elementId, v.itemId)} unitLabel="m" busy={busy} submit={submit} onDirty={setDraft} />)}
        </div>
      )}
      {dia.filter(show).length > 0 && (
        <div className="card pad20 vals-sec">
          <h2>관경 <span className="mut12">기존 배관을 다시 쓸 때만 SHD 필수</span></h2>
          {dia.filter(show).map((v) => <DiameterRow key={v.itemId} v={v} label={rowName[v.elementId ?? ''] ?? elementName(v.elementId, v.itemId)} busy={busy} submit={submit} />)}
        </div>
      )}
      {cmp.filter(show).length > 0 && (
        <div className="card pad20 vals-sec">
          <h2>내역서 대조 <span className="mut12">도면에서 센 값과 내역서 값. 보기만 하는 칸이며 SHD 출력과는 따로입니다</span></h2>
          {cmp.filter(show).map((v) => <ComparisonRow key={v.itemId} v={v} />)}
        </div>
      )}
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
function NumberRow({ v, label, unitLabel, busy, submit, onDirty }: {
  v: ValueItem; label: string; unitLabel: string; busy: boolean; submit: Submit;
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
      <span className="vals-name"><b className="num">{label}</b><span className="mut12">도면에서 읽은 값: {(v.original as Of<'SEGMENT_HEIGHT'>).heightDiffM ?? '없음'}</span></span>
      <State v={v} />
      <label className="vals-num"><input type="text" inputMode="decimal" value={s} placeholder="예: -12" aria-label={`${label} 고저차`} onChange={(e) => setS(e.target.value)} /><span>{unitLabel}</span></label>
      {redirected(v) ? <Redirect v={v} /> : <button type="button" className="btn b-pri sm" disabled={busy || !ok}
        onClick={() => submit([{ itemId: v.itemId, action: 'CONFIRM', reason: n !== cur ? '고저차 입력' : '확인', full: { valueType: 'SEGMENT_HEIGHT', heightDiffM: n } }], `${label} 고저차 확정`)}>확정</button>}
      <FloorHeightLink v={v} />
      <HoldButton v={v} busy={busy} submit={submit} />
    </div>
  );
}

function DiameterRow({ v, label, busy, submit }: { v: ValueItem; label: string; busy: boolean; submit: Submit }) {
  const cur = valueOf<'SEGMENT_DIAMETER'>(v);
  const [g, setG] = useState(cur.gasMm != null ? String(cur.gasMm) : '');
  const [l, setL] = useState(cur.liquidMm != null ? String(cur.liquidMm) : '');
  const num = (x: string) => (x.trim() === '' ? null : Number(x));
  const ok = [num(g), num(l)].every((x) => x == null || Number.isFinite(x)) && (num(g) != null || num(l) != null);
  const changed = num(g) !== (cur.gasMm ?? null) || num(l) !== (cur.liquidMm ?? null);
  return (
    <div className="vals-row">
      <span className="vals-name"><b className="num">{label}</b><span className="mut12">도면에서 읽은 값: Ø{(v.original as Of<'SEGMENT_DIAMETER'>).gasMm ?? '?'}/{(v.original as Of<'SEGMENT_DIAMETER'>).liquidMm ?? '?'}</span></span>
      <State v={v} />
      <label className="vals-num"><span>가스</span><input type="text" inputMode="decimal" value={g} aria-label={`${label} 가스관`} onChange={(e) => setG(e.target.value)} /></label>
      <label className="vals-num"><span>액</span><input type="text" inputMode="decimal" value={l} aria-label={`${label} 액관`} onChange={(e) => setL(e.target.value)} /><span>mm</span></label>
      {redirected(v) ? <Redirect v={v} /> : <button type="button" className="btn b-pri sm" disabled={busy || !ok}
        onClick={() => submit([{ itemId: v.itemId, action: 'CONFIRM', reason: changed ? '관경 수정' : '확인', ...(changed ? { full: { valueType: 'SEGMENT_DIAMETER', gasMm: num(g), liquidMm: num(l), legendSymbol: cur.legendSymbol ?? null } } : {}) }], `${label} 관경 확정`)}>확정</button>}
      <HoldButton v={v} busy={busy} submit={submit} />
    </div>
  );
}

function ComparisonRow({ v }: { v: ValueItem }) {
  const c = valueOf<'COMPARISON'>(v);
  const u = c.unit ? ` ${c.unit}` : '';
  const val = (x: string | null | undefined) => (x == null || x === '' ? '—' : `${x}${u}`);
  return (
    <div className="vals-row">
      <span className="vals-name"><b>{comparisonLabel(c)}</b>{c.reason && <span className="mut12">{c.reason}</span>}</span>
      <State v={v} />
      <span className="mut13">도면 <b className="num">{val(c.drawingValue)}</b> · 내역서 <b className="num">{val(c.documentValue)}</b>{c.difference && c.difference !== '0' ? <> · 차이 <b className="num">{c.difference}{u}</b></> : null}</span>
    </div>
  );
}

/** 고른 모델. kw는 전체 목록에서 골랐을 때 그 목록의 용량(undefined면 후보에서 고름) */
interface Pick { model: string; kw?: number | null }


/**
 * 장비 모델: 도면의 다른 회사 모델을 LG 모델로 바꾼다. 후보를 먼저 보이고, 원하는 것이 없으면 전체 목록에서 고른다.
 * 고른 모델은 [확정]이나 [고른 n개 확정]을 눌러야 저장된다(자동 확정 없음)
 */
function EquipmentSection({ items, all, busy, submit }: { items: ValueItem[]; all: ValueItem[]; busy: boolean; submit: Submit }) {
  /** itemId → 고른 모델(아직 저장 전). 전체 목록에서 고르면 그 목록의 용량(coolingKw)도 함께 둔다 */
  const [picked, setPicked] = useState<Record<string, Pick>>({});
  const [catalogFor, setCatalogFor] = useState<ValueItem | null>(null);
  const pick = (v: ValueItem, model: string, kw?: number | null) => setPicked((p) => ({ ...p, [v.itemId]: { model, kw } }));
  const ops = (vs: ValueItem[]): ReviewAction[] => vs.map((v) => {
    const cur = valueOf<'EQUIPMENT'>(v);
    const p = picked[v.itemId];
    const model = p?.model ?? cur.model ?? null;
    const changed = model !== (v.original as Of<'EQUIPMENT'>).model;
    // 용량: 후보에 있으면 후보 값, 전체 목록에서 골랐으면 그 목록 값. 모델을 바꾸지 않았을 때만 지금 값을 쓴다
    const kw = v.modelCandidates.find((c) => c.model === model)?.coolingKw
      ?? (p && p.kw !== undefined ? p.kw : undefined)
      ?? (p && p.model !== cur.model ? null : cur.capacityKw ?? null);
    return { itemId: v.itemId, action: 'CONFIRM', reason: changed ? 'LG 모델로 변경' : '확인', full: { valueType: 'EQUIPMENT', elementKind: cur.elementKind, model, capacityKw: kw, tag: cur.tag ?? null } };
  });
  const pending = items.filter((v) => picked[v.itemId] && v.status !== 'CONFIRMED' && !redirected(v));
  const confirm = async (vs: ValueItem[], what: string) => {
    if (await submit(ops(vs), what)) setPicked((p) => Object.fromEntries(Object.entries(p).filter(([k]) => !vs.some((v) => v.itemId === k))));
  };
  /** 같은 도면 모델(다른 회사 모델)의 다른 장비에도 같은 LG 모델을 고른다(확정은 따로) */
  const pickSame = (v: ValueItem, model: string) => {
    const src = (v.original as Of<'EQUIPMENT'>).model;
    setPicked((p) => ({ ...p, ...Object.fromEntries(all.filter((x) => x.status !== 'CONFIRMED' && (x.original as Of<'EQUIPMENT'>).model === src).map((x) => [x.itemId, p[v.itemId] ?? { model }])) }));
  };

  return (
    <div className="card pad20 vals-sec">
      <div className="row">
        <h2>장비 모델 <span className="mut12">도면의 모델을 LG 모델로 바꿉니다. 후보는 고르기만 하고, 확정은 직접 누릅니다</span></h2>
        <span className="sp" />
        <button type="button" className="btn b-pri sm" disabled={busy || !pending.length} onClick={() => confirm(pending, `장비 ${pending.length}개 확정`)}>
          {busy ? <BusyLabel>저장 중</BusyLabel> : `고른 ${pending.length}개 확정`}
        </button>
      </div>
      {items.map((v) => {
        const cur = valueOf<'EQUIPMENT'>(v);
        const orig = v.original as Of<'EQUIPMENT'>;
        const chosen = picked[v.itemId]?.model ?? (v.adopted ? cur.model : null);
        const same = all.filter((x) => x.status !== 'CONFIRMED' && (x.original as Of<'EQUIPMENT'>).model === orig.model).length;
        return (
          <div key={v.itemId} className="vals-row vals-eq">
            <span className="vals-name">
              <b>{orig.tag ?? elementName(v.elementId)}</b>
              <span className="mut12">{KIND_LABEL[orig.elementKind] ?? orig.elementKind} · 도면 모델 {orig.model ?? '없음'}{orig.capacityKw != null ? ` · ${orig.capacityKw} kW` : ''}</span>
            </span>
            <State v={v} />
            <span className="vals-cands" role="group" aria-label={`${orig.tag ?? elementName(v.elementId)} 모델 후보`}>
              {v.modelCandidates.map((c) => (
                <button key={c.model} type="button" className="chip" aria-pressed={chosen === c.model} onClick={() => pick(v, c.model)}
                  title={[c.name, c.coolingKw != null ? `${c.coolingKw} kW` : '', c.reason === 'SAME_CAPACITY' ? '같은 용량' : c.reason ?? ''].filter(Boolean).join(' · ')}>
                  {c.model}{c.name ? <small> {c.name}</small> : null}
                </button>
              ))}
              {chosen && !v.modelCandidates.some((c) => c.model === chosen) && <span className="chip" aria-pressed="true">{chosen}</span>}
              <button type="button" className="btn b-ghost sm" onClick={() => setCatalogFor(v)}>전체 목록</button>
            </span>
            <span className="vals-act">
              {picked[v.itemId] && same > 1 && <button type="button" className="btn b-ghost sm" onClick={() => pickSame(v, picked[v.itemId].model)}>같은 모델 {same}대에 고르기</button>}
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
    <li key={m.model}><button type="button" onClick={() => onPick(m)}><b>{m.model}</b><span className="mut12">{m.name ?? ''}{m.coolingKw != null ? ` · ${m.coolingKw} kW` : ''}</span></button></li>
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

