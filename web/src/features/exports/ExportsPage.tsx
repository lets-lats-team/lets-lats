import { useEffect, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { api } from '../../api/adapter';
import { ApiError, LATS_STEPS, type CheckStep, type CheckStepResult, type ExportFormat, type ExportJob, type LatsStep, type MissingRequiredItem } from '../../api/contracts';
import { Badge, Info, Modal } from '../../components/ui';
import { BusyLabel, Loading } from '../../components/Loading';
import { Guide } from '../../components/Shell';
import { Icon } from '../../components/Sprite';
import { qk, useExportJob } from '../../hooks/queries';
import { go } from '../../lib/router';
import { newRequestId, safeStorage } from '../../lib/util';
import { useUi } from '../../store/uiStore';
import { useSession } from '../../api/session';
import { useReviewReady } from '../review/ReviewPage';
import { DeleteProjectData } from '../projects/DeleteProjectData';
import { SystemSelect } from '../review/SystemSelect';
import { currentSystem, shdBlockers } from '../../lib/system';
import { nameOfId, targetName } from '../../lib/names';
import { latsCheckBody, overallResult, RESULT_UNDECIDED } from '../../lib/latsCheck';
import { ShdxComparison } from './ShdxComparison';

/** 실제 서버에는 SHD만 보낸다(시연). CSV · PDF는 시연 뒤 */
const FMT: [ExportFormat, string, boolean][] = [['SHD', 'P0 · 시험', true], ['CSV', 'P1 · 준비 중', false], ['PDF', 'P2 · 준비 중', false]];
/** 작업ID:계통키별 마지막 exportId (새로고침하거나 계통을 바꿔도 그 계통의 출력 상태 복원) */
const lastExport = safeStorage<Record<string, string>>('letslats-last-export', {});
type DownloadReceipt = { sha256: string; receipt: string };
const pendingDownloads = safeStorage<Record<string, DownloadReceipt>>('letslats-pending-download', {});

const accessoryNotice = (
  <Info kind="warn">
    <b>장비 부속품 수량은 LATS 실물 검증 대상에서 제외됩니다.</b>{' '}
    견적을 작성할 때는 도면과 내역서에서 따로 확인하세요.
  </Info>
);

export function ExportsPage() {
  const { projectId, project, analysis, a, block } = useReviewReady();
  const { select, notify } = useUi();
  const qc = useQueryClient();
  const role = useSession((s) => s.account?.role ?? 'USER');
  const userId = useSession((s) => s.account?.userId ?? 'anon');
  const [fmt, setFmt] = useState<ExportFormat>('SHD');
  const [tv, setTv] = useState('1.9.14.0');
  const sys = a ? currentSystem(a) : undefined;
  const memoKey = projectId && sys ? `${projectId}:${sys.systemId}` : null;
  const oldDrawing = project.data?.analysisMatchesDrawing === false;
  const candidates = project.data?.latestExports?.filter(x => x.systemId === sys?.systemId && x.format === 'SHD') ?? [];
  const isCurrent = (x: typeof candidates[number]) => x.current ?? x.reviewVersion === a?.reviewVersion;
  const ready = candidates.find(x => isCurrent(x) && x.state === 'READY');
  const active = candidates.find(x => isCurrent(x) && ['QUEUED', 'RUNNING'].includes(x.state));
  const preferredId = (ready ?? candidates.find(isCurrent) ?? candidates[0])?.exportId;
  // 새 계통을 불러올 때는 이전 계통이 잠시 화면에 남는다
  const requestScope = analysis.isPlaceholderData ? null : JSON.stringify([memoKey, a?.analysisId, a?.reviewVersion, fmt]);
  const draftScope = JSON.stringify([requestScope, tv.trim()]);
  const [draft, setDraft] = useState<{ scope: string; items: MissingRequiredItem[] } | null>(null);
  useEffect(() => setDraft(null), [draftScope]);
  const [exportId, setExportId] = useState<string | null>(null);
  const [missing422, setMissing422] = useState<MissingRequiredItem[] | null>(null);
  /** 422 SHD_MODEL_UNSUPPORTED: 서버 detail을 제목으로, 다시 골라야 하는 장비 항목 */
  const [model422, setModel422] = useState<{ title: string; items: MissingRequiredItem[] } | null>(null);
  const [busy, setBusy] = useState(false);
  const [downloadingId, setDownloadingId] = useState<string | null>(null);
  const [pendingConfirmations, setPendingConfirmations] = useState(pendingDownloads.get);
  const trackedDownload = api.mode === 'real' && role !== 'VERIFIER' && !!globalThis.crypto?.subtle
    && !/LetsLatsApp\/|; wv\)/i.test(navigator.userAgent);
  const [verOpen, setVerOpen] = useState(false);
  /** 등록 창을 열 때마다 늘려 창을 새로 만든다(앞에서 고른 결과 · 실패 원인을 남기지 않는다) */
  const [verKey, setVerKey] = useState(0);
  /** VERIFIER가 직접 넣는 출력 ID(검증 대상 목록 A07A는 서버에 없다) */
  const [openId, setOpenId] = useState('');
  /** [열기]로 연 출력 ID. 계통이나 분석과 상관없이 검증 칸에만 쓴다 */
  const [openedId, setOpenedId] = useState<string | null>(null);
  const job = useExportJob(exportId);
  const opened = useExportJob(openedId);
  const scopeRef = useRef({ requestScope, draftScope });
  scopeRef.current = { requestScope, draftScope };
  /** 마지막으로 불러온 계통 키. 작업을 처음 불러올 때(null에서 바뀔 때)는 [열기]로 연 출력을 두려고 따로 기억한다 */
  const shownKey = useRef<string | null>(null);
  // 계통을 바꾸면 그 계통의 마지막 출력을 불러오고 앞 계통의 422 안내를 지운다. 예전 저장 형식은 작업 ID만 키로 썼다
  useEffect(() => {
    const store = lastExport.get();
    const localId = memoKey ? store[memoKey] ?? (projectId ? store[projectId] : undefined) : undefined;
    setExportId(memoKey ? preferredId ?? localId ?? null : null);
    setMissing422(null);
    setModel422(null);
    if (shownKey.current && memoKey && memoKey !== shownKey.current) setOpenedId(null);
    if (memoKey) shownKey.current = memoKey;
  }, [memoKey, projectId, a?.analysisId, preferredId]);
  useEffect(() => {
    if (projectId && !job.data?.isDemo && ['READY', 'FAILED'].includes(job.data?.state ?? '')) {
      void qc.invalidateQueries({ queryKey: qk.project(projectId) });
    }
  }, [projectId, job.data?.exportId, job.data?.state, qc]);

  // 마지막 단계라 검토가 끝나지 않았어도 도면 관련 데이터는 지울 수 있다.
  // 불러오는 중 화면과 출력 화면에서 같은 key를 써서, 분석을 다 불러와도 열린 확인 창이 닫히지 않게 한다
  const forget = () => {
    lastExport.set(Object.fromEntries(Object.entries(lastExport.get()).filter(([k]) => k !== projectId && !k.startsWith(`${projectId}:`))));
  };
  const deleteZone = projectId && project.data
    ? <DeleteProjectData key="delete-zone" projectId={projectId} projectName={project.data.name} onDeleted={forget} />
    : null;

  const output = job.data;
  const e = output && output.analysisId === a?.analysisId && output.systemId === sys?.systemId ? output : null;
  // 검증 칸은 [열기]로 연 출력을 먼저 보인다. 열지 않았으면 지금 분석과 계통의 출력만 보인다
  const verification = role === 'VERIFIER' && openedId ? opened.data : e;
  const showLatsCheck = role === 'VERIFIER' || verification?.latsCheck?.status === 'PASS' || verification?.latsCheck?.status === 'FAIL';
  const openExport = () => {
    const id = openId.trim();
    if (!id) return;
    if (id === openedId) void opened.refetch();
    else setOpenedId(id);
  };
  // 검증 담당자는 다른 사람의 작업을 열 수 없다(403). 작업이나 분석이 없어도 출력 ID로 출력을 열어 검증 기록을 등록한다
  const latsCard = (
    <>
    {showLatsCheck && <div className="card pad20">
      <div className="row" style={{ marginBottom: 10 }}><b style={{ flex: 1 }}>LATS 실물 검증</b><Badge s={verification?.latsCheck?.status ?? 'UNVERIFIED'} /></div>
      <div className="mut13" style={{ marginBottom: 12 }}>대상: Windows 북미판 LATS HVAC 1.9.14.0 · 국내판 적용은 실물 확인 전입니다. PASS는 서버에 등록된 검증 기록이 있을 때만 표시되고, 해시가 다른 파일에는 적용되지 않습니다.</div>
      <div className="vstep">
        {LATS_STEPS.map((k) => <div key={k}><b>{STEP_LABEL[k]}</b>{fmtStep(verification?.latsCheck?.steps?.[k])}</div>)}
      </div>
      {role === 'VERIFIER' ? (
        <div className="verbox">
          <b className="fs13">VERIFIER · 출력 열기 (A07)</b>
          <div className="row">
            <input type="text" aria-label="출력 ID" placeholder="검증할 출력 ID" value={openId} style={{ flex: 1 }}
              onChange={(ev) => setOpenId(ev.target.value)} onKeyDown={(ev) => { if (ev.key === 'Enter') openExport(); }} />
            <button className="btn b-ghost sm" disabled={!openId.trim()} onClick={openExport}>열기</button>
          </div>
          {verification?.draft && <Info kind="warn">SHD 초안입니다. 실내기별 전력과 전류를 원본 정격값과 대조하세요.</Info>}
          {verification && <div className="row fs13"><span className="num" style={{ flex: 1 }}>{verification.exportId} · {verification.systemId} · {verification.format} · v{verification.reviewVersion}</span><Badge s={verification.state} />
            {verification.state === 'READY' && verification.downloadUrl && <a className="btn b-ghost sm" style={{ minHeight: 30 }} href={verification.downloadUrl}><Icon name="i-down" />내려받기</a>}
            <button className="btn b-ghost sm" style={{ minHeight: 30 }} disabled={verification.state !== 'READY' || !verification.sha256} onClick={() => { setVerKey((n) => n + 1); setVerOpen(true); }}>결과 등록</button></div>}
          {(openedId ? opened.error : job.error) && <div className="mut12">{((openedId ? opened.error : job.error) as Error).message}</div>}
        </div>
      ) : <div className="mut12" style={{ marginTop: 12 }}>검증 등록은 VERIFIER 전용입니다.</div>}
    </div>}
    {verification?.state === 'READY' && verification.format === 'SHD' && !verification.isDemo
      && !(openedId ? opened.error : job.error) && (
      <ShdxComparison key={JSON.stringify([memoKey, openedId, verification.exportId])} job={verification} />
    )}
    </>
  );
  const verifyModal = <VerifyModal key={verKey} exportId={verOpen && verification ? verification.exportId : null} sha={verification?.sha256 ?? ''} onClose={() => setVerOpen(false)} />;

  if (block || !a) {
    return (
      <section className="view">
        <Guide view="exports" />
        {block}
        {role === 'VERIFIER' && verification?.format === 'SHD' && accessoryNotice}
        {role === 'VERIFIER' && <div style={{ marginTop: 14 }}>{latsCard}</div>}
        {deleteZone}
        {role === 'VERIFIER' && verifyModal}
      </section>
    );
  }

  // 고른 계통(계통 · 도면에서 고른 것과 같다). 확정하지 않은 SHD 필수는 구간 행과 값 항목(장비 · 고저차 · 단위 …) 모두
  const valueIds = new Set((a.valueItems ?? []).map((v) => v.itemId));
  const missing = [
    ...a.reviewItems.filter((i) => i.systemId === sys?.systemId && i.shdRequired && i.status !== 'CONFIRMED'),
    ...(a.valueItems ?? []).filter((v) => v.shdRequired && v.status !== 'CONFIRMED'),
  ];
  const blockers = shdBlockers(a);
  const running = !!e && ['QUEUED', 'RUNNING'].includes(e.state);

  const gen = async (acknowledged = false) => {
    if (!requestScope || oldDrawing || (acknowledged && draft?.scope !== draftScope)) return;
    setDraft(null);
    if (!tv.trim()) return notify('targetVersion이 필요합니다 (400)');
    if (!sys) return notify('출력할 계통이 없습니다.');
    setBusy(true);
    setMissing422(null);
    setModel422(null);
    // 응답을 기다리는 동안 계통을 바꿀 수 있어 요청한 때의 키를 기억한다
    const reqKey = memoKey!;
    const sameRequestScope = () => scopeRef.current.requestScope === requestScope;
    try {
      const r = await api.createExport(a.analysisId, { systemKey: sys.systemId, reviewVersion: a.reviewVersion, format: fmt, targetVersion: tv.trim(),
        requestId: newRequestId(), ...(acknowledged ? { draftAcknowledged: true } : {}) });
      if (sameRequestScope()) {
        setExportId(r.exportId);
        setOpenedId(null);
      }
      lastExport.set({ ...lastExport.get(), [reqKey]: r.exportId });
      void qc.invalidateQueries({ queryKey: qk.project(projectId!) });
      void api.sendEvent({ name: 'export_requested', projectId: projectId!, analysisId: a.analysisId, at: new Date().toISOString(), props: { format: fmt } });
    } catch (err) {
      if (!sameRequestScope()) return;
      if (err instanceof ApiError && err.status === 422 && err.code === 'SHD_DRAFT_CONFIRMATION_REQUIRED') {
        if (scopeRef.current.draftScope === draftScope) setDraft({ scope: draftScope, items: err.details?.missing ?? [] });
        else notify('초안 출력 동의가 필요합니다. 바뀐 대상 버전으로 다시 요청하세요.');
      } else if (err instanceof ApiError && err.status === 422 && err.code === 'SHD_MODEL_UNSUPPORTED') setModel422({ title: err.message, items: err.details?.missing ?? [] });
      else if (err instanceof ApiError && err.status === 422 && err.details?.missing) setMissing422(err.details.missing);
      else notify((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const download = async (file: ExportJob, receiveAgain = false) => {
    if (downloadingId || !file.sha256) return;
    setDownloadingId(file.exportId);
    const key = `${userId}:${file.exportId}`;
    const remember = (value?: DownloadReceipt) => {
      const next = { ...pendingDownloads.get() };
      if (value) next[key] = value;
      else delete next[key];
      pendingDownloads.set(next);
      setPendingConfirmations(next);
    };
    let confirmation = receiveAgain ? undefined : pendingConfirmations[key];
    try {
      if (!confirmation) {
        const { bytes, receipt } = await api.getExportFile(file.exportId);
        const digest = await crypto.subtle.digest('SHA-256', bytes);
        const sha256 = Array.from(new Uint8Array(digest), n => n.toString(16).padStart(2, '0')).join('');
        if (sha256 !== file.sha256.toLowerCase()) throw new Error('파일 확인값이 다릅니다. 다시 내려받아 주세요.');
        const url = URL.createObjectURL(new Blob([bytes], { type: 'application/octet-stream' }));
        const anchor = document.createElement('a');
        anchor.href = url;
        anchor.download = file.fileName ?? `${file.systemId}_v${file.reviewVersion}.shd`;
        document.body.append(anchor);
        anchor.click();
        anchor.remove();
        window.setTimeout(() => URL.revokeObjectURL(url), 30_000);
        confirmation = { sha256, receipt };
        remember(confirmation);
      }
      await api.confirmExportDownload(file.exportId, confirmation.sha256, confirmation.receipt);
      remember();
      void qc.invalidateQueries({ queryKey: qk.export(file.exportId) });
      void qc.invalidateQueries({ queryKey: qk.projects });
      if (projectId) void qc.invalidateQueries({ queryKey: qk.project(projectId) });
      notify('SHD 다운로드를 기록했습니다.', 'ok');
    } catch (err) {
      if (confirmation && err instanceof ApiError && [400, 404].includes(err.status)) {
        remember();
        notify('완료 기록을 확인할 수 없습니다. 파일을 다시 내려받으세요.');
      } else notify(confirmation ? '파일 수신 후 완료 기록에 실패했습니다. 완료 기록을 다시 시도하세요.' : (err as Error).message);
    } finally {
      setDownloadingId(null);
    }
  };
  const goItem = (id: string) => {
    if (valueIds.has(id)) return go('values', projectId);
    select(id);
    go('review', projectId);
  };

  const label = (m: MissingRequiredItem) => targetName(m.targetKey) ?? nameOfId(a, m.itemId);
  const list = missing422 ?? (fmt === 'SHD' ? missing.map((i) => ({ itemId: i.itemId, status: i.status, reason: i.holdReason || '확인 필요' })) : []);

  return (
    <section className="view">
      <Guide view="exports" />
      <div className="vh">
        <div>
          <h1>산출물 · LATS 실물 검증</h1>
          <p>UI-04 · A06 → A07 폴링 · A08 (VERIFIER)</p>
        </div>
        <span className="sp" />
        <span className="mut13">{role === 'VERIFIER' ? '검증 담당' : '일반 사용자'}</span>
      </div>
      {fmt === 'SHD' && accessoryNotice}
      {oldDrawing && <Info kind="warn">새 도면의 판독이 필요합니다. 아래 출력은 이전 도면의 파일입니다.</Info>}
      <div className="grid2">
        <div className="card pad20 stack16">
          <label className="f">계통<SystemSelect a={a} compact /></label>
          <div>
            <div className="fs13 b700" style={{ marginBottom: 6 }}>출력 형식</div>
            <div className="fmt">
              {FMT.map(([f, l, ok]) => <button key={f} aria-pressed={fmt === f} disabled={!ok} onClick={() => setFmt(f)}><b>{f}</b><small>{l}</small></button>)}
            </div>
          </div>
          <div className="grid2 g12">
            <label className="f">targetVersion<input type="text" value={tv} onChange={(ev) => setTv(ev.target.value)} /><small>Windows 북미판 LATS HVAC</small></label>
            <label className="f">검토 버전<input type="text" value={`v${a.reviewVersion}`} readOnly /></label>
          </div>
          {list.length ? (
            <div className="info err" style={{ margin: 0, display: 'block' }}>
              <div className="row" style={{ marginBottom: 8 }}><Icon name="i-alert" /><b>미확정 필수 항목 {Math.max(list.length, blockers)}개 — SHD를 만들 수 없어요</b></div>
              <div className="stack4">
                {list.map((m) => (
                  <div key={m.itemId} className="row fs13">
                    <b className="num">{label(m)}</b><Badge s={m.status} /><span className="mut13" style={{ flex: 1 }}>{m.reason}</span>
                    <button className="btn b-ghost sm" style={{ minHeight: 30 }} onClick={() => goItem(m.itemId)}>{valueIds.has(m.itemId) ? 'SHD 값 확인으로' : '구간으로 이동'}</button>
                  </div>
                ))}
              </div>
            </div>
          ) : model422 ? null : (
            <Info kind="ok" style={{ margin: 0 }}>shd_required 항목이 모두 확정되었습니다. 출력할 수 있어요.</Info>
          )}
          {model422 && (
            <div className="info err" role="alert" style={{ margin: 0, display: 'block' }}>
              <div className="row" style={{ marginBottom: 8 }}><Icon name="i-alert" /><b>{model422.title}</b></div>
              <div className="stack4">
                {model422.items.map((m) => <div key={m.itemId} className="row fs13"><b className="num" style={{ flex: 1 }}>{label(m)}</b></div>)}
              </div>
              <button className="btn b-sec sm" style={{ marginTop: 10 }} onClick={() => go('values', projectId)}>SHD 값 확인으로</button>
            </div>
          )}
          <Modal open={draft?.scope === draftScope} onClose={() => setDraft(null)} label="SHD 초안 출력 확인">
            <h2>SHD 초안 출력 확인</h2>
            <p>{sys?.systemId} 계통에 가져오기만 확인한 장비가 있습니다. LATS에서 다시 내보내면 실내기별 전력과 전류가 0으로 바뀔 수 있습니다.</p>
            <ul style={{ maxHeight: '25vh', overflow: 'auto' }}>
              {draft?.items.map(item => {
                const v = a.valueItems?.find(v => v.itemId === item.itemId);
                const unit = v?.adopted ?? v?.original;
                return <li key={item.itemId}>{label(item)} {unit?.valueType === 'EQUIPMENT' && unit.model}</li>;
              })}
            </ul>
            <p>설계에 사용하기 전에 장비별 정격값을 원본과 대조하고 LATS 시스템 검사 결과를 확인하세요.</p>
            <div className="row" style={{ flexWrap: 'wrap' }}>
              <button type="button" className="btn b-sec" onClick={() => setDraft(null)}>취소</button>
              <button type="button" className="btn b-pri" disabled={busy} onClick={() => gen(true)}>동의하고 초안 출력</button>
            </div>
          </Modal>
          <button className="btn b-pri" onClick={() => gen()} disabled={!requestScope || oldDrawing || busy || running}>{busy ? <BusyLabel>출력 요청 중</BusyLabel> : running ? <BusyLabel>출력 생성 중</BusyLabel> : '출력 생성 (A06)'}</button>
        </div>
        <div className="stack14">
          <div className="card pad20">
            <div className="row" style={{ marginBottom: 12 }}><b style={{ flex: 1 }}>출력 상태</b>{e ? <Badge s={e.state} /> : <span className="mut13">아직 없음</span>}</div>
            {ready && ready.exportId !== exportId && <button className="btn b-ghost sm" onClick={() => setExportId(ready.exportId)}>기존 SHD 보기</button>}
            {active && active.exportId !== exportId && <button className="btn b-ghost sm" onClick={() => setExportId(active.exportId)}>생성 중 출력 보기</button>}
            {exportId && !e && job.isLoading && <Loading label="출력 상태 불러오는 중" />}
            {e ? (
              <>
                {e.draft && <Info kind="warn"><b>SHD 초안</b> 파일입니다. 실내기별 전력과 전류를 원본과 대조하세요.</Info>}
                {running && <div style={{ marginBottom: 12 }}><Loading label={e.state === 'QUEUED' ? '대기열에서 순서 기다리는 중' : `${e.format} 파일 만드는 중`} hint="완료되면 내려받기 버튼이 나타납니다" /></div>}
                <dl className="kv">
                  <dt>exportId</dt><dd>{e.exportId}</dd>
                  <dt>출력 계통</dt><dd>{sys?.name ?? e.systemId}</dd>
                  <dt>형식 · targetVersion</dt><dd>{e.format} · {e.targetVersion}</dd>
                  <dt>출력 시점 검토 버전</dt><dd>v{e.reviewVersion}</dd>
                  <dt>SHA-256</dt><dd>{e.sha256 ? e.sha256.slice(0, 12) + '…' : '—'}</dd>
                  {e.state === 'READY' && !showLatsCheck && <><dt>LATS 검증 상태</dt><dd><Badge s={e.latsCheck.status} /></dd></>}
                </dl>
                {e.state === 'READY' && !(e.current ?? e.reviewVersion === a.reviewVersion) && <Info kind="warn" style={{ margin: '12px 0 0' }}>이 계통의 검토값이 수정되었습니다. 현재 SHD를 다시 생성하고 내려받으세요.</Info>}
                {e.downloadedAt && <Info kind="ok">{!oldDrawing && (e.current ?? e.reviewVersion === a.reviewVersion) ? 'SHD 다운로드 확인됨' : '이전 SHD 다운로드 확인됨'}</Info>}
                {e.state === 'READY' && e.downloadUrl
                  ? trackedDownload
                    ? <button className="btn b-sec sm" disabled={!!downloadingId || !e.sha256} onClick={() => download(e)}>
                        {downloadingId === e.exportId ? <BusyLabel>확인 중</BusyLabel>
                          : <><Icon name="i-down" />{pendingConfirmations[`${userId}:${e.exportId}`] ? '완료 기록 다시 시도' : '내려받기'}</>}
                      </button>
                    : <a className="btn b-sec sm" href={e.downloadUrl}><Icon name="i-down" />내려받기</a>
                  : <span className="mut12">{e.state === 'READY' ? '다운로드 파일 없음' : e.state === 'FAILED' ? '출력 실패' : ''}</span>}
                {trackedDownload && e.state === 'READY' && e.downloadUrl && pendingConfirmations[`${userId}:${e.exportId}`] &&
                  <button className="btn b-ghost sm" disabled={!!downloadingId} onClick={() => download(e, true)}>파일 다시 내려받기</button>}
                {e.state === 'READY' && !e.isDemo && role !== 'VERIFIER' && <div className="mut12" style={{ marginTop: 8 }}>
                  {trackedDownload ? '파일 수신과 다운로드 요청을 확인하여 작업 완료에 반영합니다. LATS 실물 검증은 별도로 진행하세요.'
                    : '현재 환경에서는 파일을 직접 내려받습니다. 완료 기록은 HTTPS 웹 브라우저에서 내려받을 때 반영됩니다.'}
                </div>}
                {e.isDemo && <div className="mut12" style={{ marginTop: 8 }}>Mock 모드: 실제 SHD 파일은 생성하지 않습니다.</div>}
              </>
            ) : !job.isLoading && <div className="mut13">선택한 계통의 파일을 받으려면 출력 생성을 누르세요.</div>}
          </div>
          {latsCard}
        </div>
      </div>
      {deleteZone}
      {verifyModal}
    </section>
  );
}

/** 검증 단계 이름(차례대로) */
const STEP_LABEL: Record<LatsStep, string> = { shdImport: 'SHD 파일 열기', valueMatch: '값 대조', hvcReopen: '저장 후 다시 열기', systemCheck: 'System Check' };
const RESULT_LABEL: Record<CheckStepResult, string> = { PASS: '통과', FAIL: '실패', SKIPPED: '하지 않음' };
const fmtStep = (s: CheckStep | undefined) => (!s ? '미실행' : s.result === 'FAIL' && s.note ? `실패 · ${s.note}` : RESULT_LABEL[s.result]);

function VerifyModal({ exportId, sha, onClose }: { exportId: string | null; sha: string; onClose: () => void }) {
  const notify = useUi((s) => s.notify);
  const qc = useQueryClient();
  const [app, setApp] = useState('1.9.14.0');
  const [checks, setChecks] = useState<Record<LatsStep, CheckStep>>({
    shdImport: { result: 'PASS' }, valueMatch: { result: 'PASS' }, hvcReopen: { result: 'PASS' }, systemCheck: { result: 'PASS' },
  });
  const [err, setErr] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const result = overallResult(checks);
  const noteMissing = checks.systemCheck.result === 'FAIL' && !checks.systemCheck.note?.trim();
  /** 실패 없이 하지 않은 단계만 있으면 서버가 받지 않는다(400) */
  const undecided = result === null;
  const setStep = (k: LatsStep, v: CheckStep) => setChecks((c) => ({ ...c, [k]: v }));
  const submit = async () => {
    if (!exportId || sending || undecided) return;
    if (noteMissing) return setErr('System Check가 실패면 실패 원인을 적어 주세요.');
    setErr(null);
    setSending(true);
    try {
      await api.submitLatsCheck(exportId, latsCheckBody(app, sha, checks)); // A08
      // 응답은 latsCheckId뿐이라 출력 상태(A07)를 다시 불러 결과를 보인다
      await qc.invalidateQueries({ queryKey: qk.export(exportId) });
      notify('검증 결과를 등록했습니다', 'ok');
      onClose();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setSending(false);
    }
  };
  return (
    <Modal open={!!exportId} onClose={onClose} label="검증 결과 등록">
      <h2>LATS 실물 검증 결과 등록</h2>
      <p>Windows LATS HVAC에서 직접 시험한 결과만 등록하세요. 등록된 기록은 같은 SHA-256 파일에만 적용됩니다.</p>
      <div className="stack14">
        <div className="grid2 g12">
          <label className="f">앱 버전<input type="text" value={app} onChange={(e) => setApp(e.target.value)} /></label>
          <label className="f">SHA-256<input type="text" value={sha ? sha.slice(0, 16) + '…' : ''} readOnly /></label>
        </div>
        {LATS_STEPS.map((k) => (
          <div key={k} className="stack4">
            <label className="f">{STEP_LABEL[k]}
              <select aria-label={STEP_LABEL[k]} value={checks[k].result} onChange={(e) => setStep(k, { ...checks[k], result: e.target.value as CheckStepResult })}>
                <option value="PASS">통과 (PASS)</option>
                <option value="FAIL">실패 (FAIL)</option>
                <option value="SKIPPED">하지 않음 (SKIPPED)</option>
              </select>
            </label>
            {checks[k].result === 'FAIL' && (
              <label className="f">{STEP_LABEL[k]} 실패 원인{k === 'systemCheck' ? ' (필수)' : ''}
                <input type="text" aria-label={`${STEP_LABEL[k]} 실패 원인`} value={checks[k].note ?? ''} onChange={(e) => setStep(k, { ...checks[k], note: e.target.value })} />
              </label>
            )}
          </div>
        ))}
        <div className="row fs13"><b style={{ flex: 1 }}>전체 결과</b>{result ? <Badge s={result} /> : <span className="mut13">정할 수 없음</span>}</div>
        {undecided && <Info kind="warn" style={{ margin: 0 }}>{RESULT_UNDECIDED}</Info>}
        {err && <Info kind="err" style={{ margin: 0 }}>{err}</Info>}
      </div>
      <div className="mact">
        <button className="btn b-ghost sm" onClick={onClose} disabled={sending}>취소</button>
        <button className="btn b-pri sm" onClick={submit} disabled={sending || noteMissing || undecided}>{sending ? <BusyLabel>검증 결과 등록 중</BusyLabel> : '등록 (A08)'}</button>
      </div>
    </Modal>
  );
}
