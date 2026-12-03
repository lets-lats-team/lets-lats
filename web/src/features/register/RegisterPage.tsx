import { useEffect, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { api } from '../../api/adapter';
import { type Project } from '../../api/contracts';
import { MockApiAdapter } from '../../api/mock/mockAdapter';
import { Badge, Empty, ErrorBox, Info, Skeleton } from '../../components/ui';
import { BusyLabel, Loading, STAGE_LABEL } from '../../components/Loading';
import { Guide } from '../../components/Shell';
import { Icon } from '../../components/Sprite';
import { useCurrent } from '../../hooks/useCurrent';
import { qk } from '../../hooks/queries';
import { go } from '../../lib/router';
import { newRequestId } from '../../lib/util';
import { acceptFor } from '../../api/uploadRules';
import { DocumentUploadCard, Drop, FileRow, SavedRow, useDocumentUpload } from './DocumentUpload';
import { useUi } from '../../store/uiStore';

const STAGES: [string, string][] = [['QUEUED', '작업 대기열 등록'], ['CONVERTING', 'DWG → DXF 변환'], ['EXTRACTING', '레이어 · 개체 추출'], ['LAYER_ROLES', 'LAYER_ROLES · 역할 지정 대기']];

export function RegisterPage() {
  const { projectId, project, analysis } = useCurrent();
  const qc = useQueryClient();
  const { setDirty, dirty, notify } = useUi();
  const p = project.data;
  const [form, setForm] = useState<Pick<Project, 'name' | 'siteKey' | 'revision' | 'floor' | 'scope' | 'unit' | 'aiEnabled'> | null>(null);
  const [saving, setSaving] = useState(false);
  const [starting, setStarting] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const formFor = useRef<string | null>(null);

  // 작업이 바뀌면 폼을 서버 값으로 다시 채움 (입력 중에는 덮어쓰지 않음)
  useEffect(() => {
    if (p && formFor.current !== p.projectId) {
      formFor.current = p.projectId;
      setForm({ name: p.name, siteKey: p.siteKey, revision: p.revision, floor: p.floor, scope: p.scope, unit: p.unit, aiEnabled: p.aiEnabled });
      uploader.clear();
      setDirty(false);
    }
  }, [p, setDirty]); // eslint-disable-line react-hooks/exhaustive-deps

  // 저장 안 한 상태로 창을 닫으려 하면 확인
  useEffect(() => {
    const h = (e: BeforeUnloadEvent) => {
      if (useUi.getState().dirty) e.preventDefault();
    };
    addEventListener('beforeunload', h);
    return () => removeEventListener('beforeunload', h);
  }, []);

  const set = <K extends keyof NonNullable<typeof form>>(k: K, v: NonNullable<typeof form>[K]) => {
    setForm((f) => (f ? { ...f, [k]: v } : f));
    setDirty(true);
  };

  const refresh = async () => {
    await Promise.all([qc.invalidateQueries({ queryKey: qk.project(projectId!) }), qc.invalidateQueries({ queryKey: qk.projects })]);
  };
  // 문서 목록은 A02 응답이 아니라 작업 상세(A11)로 다시 읽는다
  const uploader = useDocumentUpload(api, projectId, refresh);

  const save = async () => {
    if (!form || !projectId) return false;
    if (!form.name.trim()) {
      notify('작업명을 입력해 주세요');
      return false;
    }
    if (uploader.busy) {
      notify('업로드가 끝난 뒤 저장해 주세요');
      return false;
    }
    setSaving(true);
    try {
      await api.updateProject(projectId, { ...form, name: form.name.trim() });
      await refresh();
      setDirty(false);
      notify('저장했어요 · 상단 작업명과 작업 목록에 반영했습니다');
      return true;
    } catch (e) {
      setErr(e);
      return false;
    } finally {
      setSaving(false);
    }
  };

  // Ctrl+S
  useEffect(() => {
    const k = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
        e.preventDefault();
        void save();
      }
    };
    addEventListener('keydown', k);
    return () => removeEventListener('keydown', k);
  });

  const start = async (fail = false) => {
    if (!p || !projectId) return;
    if (dirty && !(await save())) return;
    if (!p.drawing) {
      notify('설비 도면(DWG/DXF)을 먼저 등록해 주세요');
      return;
    }
    if (fail && api instanceof MockApiAdapter) api.failNext = true;
    setStarting(true);
    setErr(null);
    try {
      // 사용자의 명시적 재실행 → 새 requestId (원본 · 이전 분석 · 검토 이력은 서버에 보존)
      await api.startAnalysis(projectId, { drawingId: p.drawing.documentId, documentIds: p.documents.map((d) => d.documentId), floor: form?.floor, unit: form?.unit, requestId: newRequestId() });
      await refresh();
      void api.sendEvent({ name: 'analysis_started', projectId, at: new Date().toISOString() });
    } catch (e) {
      setErr(e);
    } finally {
      setStarting(false);
    }
  };

  if (!projectId) {
    return (
      <section className="view">
        <Empty title="열린 작업이 없습니다.">
          <button className="btn b-pri sm" style={{ marginTop: 10 }} onClick={() => go('projects')}>작업 목록으로</button>
        </Empty>
      </section>
    );
  }
  if (project.isLoading || !form) return <section className="view"><Skeleton rows={6} /></section>;
  if (project.error) return <section className="view"><ErrorBox error={project.error} onRetry={() => project.refetch()} /></section>;

  const a = analysis.data;
  const stageIdx = !a ? -1 : a.state === 'QUEUED' ? 0 : a.stage === 'CONVERTING' ? 1 : a.stage === 'EXTRACTING' ? 2 : 3;
  const running = a && (a.state === 'QUEUED' || a.state === 'RUNNING');
  const drawingRows = uploader.rows.filter((u) => u.role === 'DRAWING');
  const mock = api.mode === 'mock';

  const saveBar = (
    <>
      <span className={`savest ${dirty ? 'dirty' : ''}`}><Icon name={dirty ? 'i-alert' : 'i-ok'} />{dirty ? '저장 안 됨' : '저장됨'}</span>
      <button className="btn b-pri sm" onClick={() => void save()} disabled={saving}>{saving ? <BusyLabel>저장 중</BusyLabel> : <><Icon name="i-check" />저장</>}</button>
    </>
  );

  return (
    <section className="view">
      <Guide view="register" />
      <div className="vh">
        <div>
          <h1>작업 등록</h1>
          <p>UI-01 · A01 → A02A → S3 PUT → A02 → A03 → A04 · Ctrl+S로 저장</p>
        </div>
        <span className="sp" />
        {saveBar}
      </div>
      {err != null && <ErrorBox error={err} />}
      <div className="grid2">
        <div className="card pad20 stack14">
          <label className="f"><span>작업명<em>필수</em></span><input type="text" value={form.name} onChange={(e) => set('name', e.target.value)} placeholder="예: 인하대 공조 교체 · OAC-5-1" /></label>
          <div className="grid2 g12">
            <label className="f">현장 식별값<input type="text" value={form.siteKey} onChange={(e) => set('siteKey', e.target.value)} placeholder="예: INHA-2026" /></label>
            <label className="f">개정본<input type="text" value={form.revision} onChange={(e) => set('revision', e.target.value)} placeholder="예: B" /></label>
          </div>
          <div className="grid2 g12">
            <label className="f">건물 · 층<input type="text" value={form.floor} onChange={(e) => set('floor', e.target.value)} placeholder="예: 5F" /></label>
            <label className="f">설치 / 철거
              <select value={form.scope} onChange={(e) => set('scope', e.target.value as Project['scope'])}>
                <option>설치</option><option>철거</option><option>설치 + 철거</option>
              </select>
            </label>
          </div>
          <label className="f">단위 · 축척
            <select value={form.unit} onChange={(e) => set('unit', e.target.value)}>
              <option>mm · 1:100</option><option>mm · 1:50</option><option>미확인 (길이 항목 보류)</option>
            </select>
            <small>근거가 없으면 길이 항목은 보류 상태로 유지됩니다.</small>
          </label>
          <div className="aibox">
            <div style={{ flex: 1 }}>
              <b>AI 외부 전송 동의</b>
              <div className="mut12">기본 OFF · A01 aiEnabled. 꺼도 P0 판독은 모두 사용할 수 있습니다. 동의 시 필요한 crop만 서버 워커가 외부 AI로 보냅니다.</div>
            </div>
            <button className="switch" role="switch" aria-checked={form.aiEnabled} aria-label="AI 외부 전송 동의" onClick={() => set('aiEnabled', !form.aiEnabled)} />
          </div>
          <div className="row-end">{saveBar}</div>
        </div>

        <div className="stack14">
          <div className="card pad20">
            <b>설비 도면</b> <span className="req">필수 · DWG/DXF 1개</span>
            <Drop icon="i-up" title="파일을 끌어 놓거나 선택" hint=".dwg · .dxf · 50 MB 이하 · 원본은 S3에 저장되고 서버 워커가 판독" accept={acceptFor('DRAWING')} label="설비 도면 파일"
              onFiles={(fs) => fs[0] && uploader.upload(fs[0], 'DRAWING', { revisionLabel: form.revision })} />
            <div className="files">
              {drawingRows.length
                ? drawingRows.map((u) => <FileRow key={u.key} u={u} mock={mock} onRetry={() => uploader.retry(u.key, { revisionLabel: form.revision })} />)
                : p?.drawing
                  ? <SavedRow doc={p.drawing} mock={mock} />
                  : <Info kind="warn" style={{ margin: 0 }}>설비 도면(DWG/DXF)을 추가해야 판독할 수 있습니다.</Info>}
            </div>
          </div>
          <DocumentUploadCard uploader={uploader} existing={p?.documents ?? []} mock={mock} revisionLabel={form.revision} />
          <div className="card pad20">
            <div className="row" style={{ marginBottom: 8 }}>
              <b style={{ flex: 1 }}>판독</b>
              {a && (a.state === 'FAILED' ? <Badge s="FAILED" /> : <Badge s={a.state} text={a.stage === 'LAYER_ROLES' ? '역할 지정 대기' : a.stage === 'SYSTEM_REVIEW' ? '검토 대기' : undefined} />)}
              {a?.isDemo && <Badge s="DEMO" text="Mock 결과" />}
            </div>
            <ol className="stagel">
              {STAGES.map(([code, label], i) => {
                const failed = a?.state === 'FAILED' && i === 1;
                const st = !a ? '' : failed ? '' : i < stageIdx || a.stage === 'SYSTEM_REVIEW' ? 'done' : i === stageIdx ? 'now' : '';
                return (
                  <li key={code} className={st}>
                    <i>{st === 'done' ? <Icon name="i-check" style={{ width: 14 }} /> : failed ? <Icon name="i-xc" style={{ width: 14, color: 'var(--err)' }} /> : i + 1}</i>
                    {label}
                    <small>{code}</small>
                  </li>
                );
              })}
            </ol>
            {(running || starting) && <div style={{ margin: '10px 0 2px' }}>
              <Loading label={running ? `${STAGE_LABEL[a?.state === 'QUEUED' ? 'QUEUED' : a?.stage ?? ''] ?? '판독'} 중` : '판독 요청 중'} />
            </div>}
            <div className="mut13" style={{ margin: '8px 0 12px' }} aria-live="polite">
              {!a ? (p?.drawing ? '도면이 등록되었습니다. [판독 시작]을 누르세요.' : '설비 도면을 등록하면 판독을 시작할 수 있습니다.')
                : a.state === 'FAILED' ? <span style={{ color: 'var(--err)' }}><b>{a.errorCode}</b> · 같은 개정본의 DXF를 제출해 주세요. 원본 · 이전 분석 · 검토 이력은 보존됩니다.</span>
                : a.stage === 'LAYER_ROLES' ? <>첫 분석이 끝났습니다. 계통 분석 완료가 아니라 <b>레이어 역할 지정 대기</b> 상태입니다.</>
                : a.stage === 'SYSTEM_REVIEW' ? '계통 분석까지 끝났습니다. 계통 · 도면에서 검토하세요.'
                : <>서버가 준 stage만 표시합니다 · requestId <span className="num">{a.requestId}</span></>}
            </div>
            <div className="row wrap">
              <button className="btn b-pri sm" onClick={() => start()} disabled={!p?.drawing || !!running || starting}>
                {starting ? <BusyLabel>요청 중</BusyLabel> : a?.state === 'FAILED' ? '다시 판독' : a ? '새로 판독' : '판독 시작'}
              </button>
              {api instanceof MockApiAdapter && <button className="btn b-ghost sm" onClick={() => start(true)} disabled={!p?.drawing || !!running}>실패 흐름 보기</button>}
              {a?.stage === 'LAYER_ROLES' && <button className="btn b-sec sm" onClick={() => go('layers', projectId)}>레이어 역할 지정으로 →</button>}
              {a?.stage === 'SYSTEM_REVIEW' && <button className="btn b-sec sm" onClick={() => go('review', projectId)}>계통 · 도면으로 →</button>}
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
