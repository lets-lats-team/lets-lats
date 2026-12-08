import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { api } from '../../api/adapter';
import { ApiError, type ExportFormat, type MissingRequiredItem } from '../../api/contracts';
import { Badge, Info, Modal } from '../../components/ui';
import { BusyLabel, Loading } from '../../components/Loading';
import { Guide } from '../../components/Shell';
import { Icon } from '../../components/Sprite';
import { useExportJob } from '../../hooks/queries';
import { go } from '../../lib/router';
import { newRequestId, safeStorage } from '../../lib/util';
import { useUi } from '../../store/uiStore';
import { useSession } from '../../api/session';
import { useReviewReady } from '../review/ReviewPage';
import { DeleteProjectData } from '../projects/DeleteProjectData';
import { SystemSelect } from '../review/SystemSelect';
import { currentSystem, shdBlockers } from '../../lib/system';
import { nameOfId } from '../../lib/names';

/** 실제 서버에는 SHD만 보낸다(시연). SHDX는 Mock에서만 고를 수 있다 */
const FMT: [ExportFormat, string, boolean][] = [['SHD', 'P0 · 시험', true], ['SHDX', api.mode === 'mock' ? 'P0 · 실물 확인 전' : '준비 중', api.mode === 'mock'], ['CSV', 'P1 · 준비 중', false], ['PDF', 'P2 · 준비 중', false]];
/** 작업별 마지막 exportId (새로고침 후 출력 상태 복원) */
const lastExport = safeStorage<Record<string, string>>('letslats-last-export', {});

export function ExportsPage() {
  const { projectId, project, a, block } = useReviewReady();
  const { select, notify } = useUi();
  const role = useSession((s) => s.account?.role ?? 'USER');
  const [fmt, setFmt] = useState<ExportFormat>('SHD');
  const [tv, setTv] = useState('1.9.14.0');
  const [exportId, setExportId] = useState<string | null>(() => (projectId ? lastExport.get()[projectId] ?? null : null));
  const [missing422, setMissing422] = useState<MissingRequiredItem[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [verOpen, setVerOpen] = useState<string | null>(null);
  const job = useExportJob(exportId);
  const verifierList = useQuery({ queryKey: ['verifier-exports'], queryFn: () => api.listVerifierExports(), enabled: role === 'VERIFIER' });

  // 마지막 단계라 검토가 끝나지 않았어도 도면 관련 데이터는 지울 수 있다.
  // 불러오는 중 화면과 출력 화면에서 같은 key를 써서, 분석을 다 불러와도 열린 확인 창이 닫히지 않게 한다
  const forget = () => { const all = { ...lastExport.get() }; delete all[projectId!]; lastExport.set(all); };
  const deleteZone = projectId && project.data
    ? <DeleteProjectData key="delete-zone" projectId={projectId} projectName={project.data.name} onDeleted={forget} />
    : null;

  if (block || !a) return <section className="view"><Guide view="exports" />{block}{deleteZone}</section>;

  // 고른 계통(계통 · 도면에서 고른 것과 같다). 확정하지 않은 SHD 필수는 구간 행과 값 항목(장비 · 고저차 · 단위 …) 모두
  const sys = currentSystem(a);
  const valueIds = new Set((a.valueItems ?? []).map((v) => v.itemId));
  const missing = [
    ...a.reviewItems.filter((i) => i.systemId === sys?.systemId && i.shdRequired && i.status !== 'CONFIRMED'),
    ...(a.valueItems ?? []).filter((v) => v.shdRequired && v.status !== 'CONFIRMED'),
  ];
  const blockers = shdBlockers(a);
  const e = job.data;
  const running = !!e && ['QUEUED', 'RUNNING'].includes(e.state);

  const gen = async () => {
    if (!tv.trim()) return notify('targetVersion이 필요합니다 (400)');
    if (!sys) return notify('출력할 계통이 없습니다.');
    setBusy(true);
    setMissing422(null);
    try {
      const r = await api.createExport(a.analysisId, { systemKey: sys.systemId, reviewVersion: a.reviewVersion, format: fmt, targetVersion: tv.trim(), requestId: newRequestId() });
      setExportId(r.exportId);
      lastExport.set({ ...lastExport.get(), [projectId!]: r.exportId });
      void api.sendEvent({ name: 'export_requested', projectId: projectId!, analysisId: a.analysisId, at: new Date().toISOString(), props: { format: fmt } });
    } catch (err) {
      if (err instanceof ApiError && err.status === 422 && err.details?.missing) setMissing422(err.details.missing);
      else notify((err as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const goItem = (id: string) => {
    if (valueIds.has(id)) return go('values', projectId);
    select(id);
    go('review', projectId);
  };

  const list = missing422 ?? (fmt === 'SHD' || fmt === 'SHDX' ? missing.map((i) => ({ itemId: i.itemId, status: i.status, reason: i.holdReason || '확인 필요' })) : []);

  return (
    <section className="view">
      <Guide view="exports" />
      <div className="vh">
        <div>
          <h1>산출물 · LATS 실물 검증</h1>
          <p>UI-04 · A06 → A07 폴링 · A07A / A08A / A08 (VERIFIER)</p>
        </div>
        <span className="sp" />
        <span className="mut13">{role === 'VERIFIER' ? '검증 담당' : '일반 사용자'}</span>
      </div>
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
                    <b className="num">{nameOfId(a, m.itemId)}</b><Badge s={m.status} /><span className="mut13" style={{ flex: 1 }}>{m.reason}</span>
                    <button className="btn b-ghost sm" style={{ minHeight: 30 }} onClick={() => goItem(m.itemId)}>{valueIds.has(m.itemId) ? 'SHD 값 확인으로' : '구간으로 이동'}</button>
                  </div>
                ))}
              </div>
            </div>
          ) : (
            <Info kind="ok" style={{ margin: 0 }}>shd_required 항목이 모두 확정되었습니다. 출력할 수 있어요.</Info>
          )}
          <button className="btn b-pri" onClick={gen} disabled={busy || running}>{busy ? <BusyLabel>출력 요청 중</BusyLabel> : running ? <BusyLabel>출력 생성 중</BusyLabel> : '출력 생성 (A06)'}</button>
        </div>
        <div className="stack14">
          <div className="card pad20">
            <div className="row" style={{ marginBottom: 12 }}><b style={{ flex: 1 }}>출력 상태</b>{e ? <Badge s={e.state} /> : <span className="mut13">아직 없음</span>}</div>
            {exportId && !e && job.isLoading && <Loading label="출력 상태 불러오는 중" />}
            {e ? (
              <>
                {running && <div style={{ marginBottom: 12 }}><Loading label={e.state === 'QUEUED' ? '대기열에서 순서 기다리는 중' : `${e.format} 파일 만드는 중`} hint="완료되면 내려받기 버튼이 나타납니다" /></div>}
                <dl className="kv">
                  <dt>exportId</dt><dd>{e.exportId}</dd>
                  <dt>형식 · targetVersion</dt><dd>{e.format} · {e.targetVersion}</dd>
                  <dt>출력 시점 검토 버전</dt><dd>v{e.reviewVersion}</dd>
                  <dt>SHA-256</dt><dd>{e.sha256 ? e.sha256.slice(0, 12) + '…' : '—'}</dd>
                </dl>
                {e.state === 'READY' && e.reviewVersion !== a.reviewVersion && <Info kind="warn" style={{ margin: '12px 0 0' }}>출력 시점 v{e.reviewVersion} · 이후 v{a.reviewVersion}로 수정됨 — 재생성 권장</Info>}
                {e.state === 'READY' && e.downloadUrl
                  ? <a className="btn b-sec sm" href={e.downloadUrl}><Icon name="i-down" />내려받기</a>
                  : <span className="mut12">{e.state === 'READY' ? '다운로드 파일 없음' : e.state === 'FAILED' ? '출력 실패' : ''}</span>}
                {e.isDemo && <div className="mut12" style={{ marginTop: 8 }}>Mock 모드: 실제 SHD 파일은 생성하지 않습니다.</div>}
              </>
            ) : <div className="mut13">분석 상태와 출력 상태(QUEUED · RUNNING · READY · FAILED)는 따로 표시됩니다.</div>}
          </div>
          <div className="card pad20">
            <div className="row" style={{ marginBottom: 10 }}><b style={{ flex: 1 }}>LATS 실물 검증</b><Badge s={e?.latsCheck?.status ?? 'UNVERIFIED'} /></div>
            <div className="mut13" style={{ marginBottom: 12 }}>대상: Windows 북미판 LATS HVAC 1.9.14.0 · SHDX 지원과 국내판 적용은 실물 확인 전입니다. PASS는 서버에 등록된 검증 기록이 있을 때만 표시되고, 해시가 다른 파일에는 적용되지 않습니다.</div>
            <div className="vstep">
              <div><b>Import CAD</b>{fmtStep(e?.latsCheck?.steps?.importCad)}</div>
              <div><b>LATS HVAC 저장 · 재열기</b>{fmtStep(e?.latsCheck?.steps?.saveReopen)}</div>
              <div><b>System Check</b>{fmtStep(e?.latsCheck?.steps?.systemCheck)}</div>
            </div>
            {role === 'VERIFIER' ? (
              <div className="verbox">
                <b className="fs13">VERIFIER · 검증 대상 (A07A)</b>
                {verifierList.isLoading ? <Loading label="검증 대상 불러오는 중" timer={false} /> : verifierList.data?.length ? verifierList.data.map((x) => (
                  <div key={x.exportId} className="row fs13"><span className="num" style={{ flex: 1 }}>{x.exportId} · {x.format} · v{x.reviewVersion}</span><Badge s={x.state} /><button className="btn b-ghost sm" style={{ minHeight: 30 }} disabled={x.state !== 'READY'} onClick={() => setVerOpen(x.exportId)}>결과 등록</button></div>
                )) : <div className="mut12">검증할 SHD/SHDX 출력이 없습니다.</div>}
              </div>
            ) : <div className="mut12" style={{ marginTop: 12 }}>검증 등록은 VERIFIER 전용입니다.</div>}
          </div>
        </div>
      </div>
      {deleteZone}
      <VerifyModal exportId={verOpen} sha={verifierList.data?.find((x) => x.exportId === verOpen)?.sha256 ?? ''} onClose={() => setVerOpen(null)} />
    </section>
  );
}

const fmtStep = (v: boolean | null | undefined) => (v == null ? '미실행' : v ? '통과' : '실패');

function VerifyModal({ exportId, sha, onClose }: { exportId: string | null; sha: string; onClose: () => void }) {
  const notify = useUi((s) => s.notify);
  const [app, setApp] = useState('1.9.14.0');
  const [file, setFile] = useState<File | null>(null);
  const [steps, setSteps] = useState({ importCad: true, saveReopen: true, systemCheck: true });
  const [err, setErr] = useState<string | null>(null);
  const [sending, setSending] = useState('');
  const submit = async () => {
    if (!exportId || sending) return;
    setErr(null);
    setSending(file ? '근거 파일 올리는 중' : '검증 결과 등록 중');
    try {
      let evidenceKey: string | undefined;
      if (file) {
        const t = await api.requestEvidenceUpload(exportId, file.name); // A08A
        await api.putFile(t, file, () => undefined);
        evidenceKey = t.objectKey;
        setSending('검증 결과 등록 중');
      }
      await api.submitLatsCheck(exportId, { appVersion: app, sha256: sha, steps, evidenceKey }); // A08
      notify('검증 결과를 등록했습니다', 'ok');
      onClose();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setSending('');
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
        {(['importCad', 'saveReopen', 'systemCheck'] as const).map((k) => (
          <label key={k} className="row fs13"><input type="checkbox" checked={steps[k]} onChange={(e) => setSteps({ ...steps, [k]: e.target.checked })} />{{ importCad: 'Import CAD 통과', saveReopen: 'LATS HVAC 저장 · 재열기 통과', systemCheck: 'System Check 통과' }[k]}</label>
        ))}
        <label className="f">근거 파일<input type="file" onChange={(e) => setFile(e.target.files?.[0] ?? null)} /></label>
        {err && <Info kind="err" style={{ margin: 0 }}>{err}</Info>}
      </div>
      <div className="mact">
        <button className="btn b-ghost sm" onClick={onClose} disabled={!!sending}>취소</button>
        <button className="btn b-pri sm" onClick={submit} disabled={!!sending}>{sending ? <BusyLabel>{sending}</BusyLabel> : '등록 (A08A → A08)'}</button>
      </div>
    </Modal>
  );
}
