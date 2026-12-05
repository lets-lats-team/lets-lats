import { useEffect, useRef, useState, type FormEvent } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../api/adapter';
import { drawingApi } from '../../api/drawing';
import { uploadProblem } from '../../api/uploadRules';
import { qk, useProject } from '../../hooks/queries';
import { go, useRoute } from '../../lib/router';
import { DocumentUploadCard, useDocumentUpload } from './DocumentUpload';
import { Badge, ErrorBox, Info } from '../../components/ui';
import { BusyLabel, Loading, STAGE_LABEL } from '../../components/Loading';
import { newRequestId } from '../../lib/util';
import { failureMessage, retryNote } from '../../lib/analysisFailure';
import { AiConsent } from './AiConsent';
import { LAYER_ROLE_LABEL, type LayerRole } from '../../api/contracts';

const pollMs = Number(import.meta.env.VITE_POLL_MS ?? 2000);

export function DrawingRegistration() {
  const route = useRoute();
  const qc = useQueryClient();
  // 실제 API 모드에서 #register?p=…로 연 작업은 그 작업에 문서를 더 올린다
  const opened = api.mode === 'real' ? route.projectId : null;
  const [name, setName] = useState('');
  /** A01 aiEnabled. 기본은 꺼짐이고 작업을 만든 뒤에는 바꾸는 API가 없다 */
  const [aiEnabled, setAiEnabled] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [projectId, setProjectId] = useState(opened ?? '');
  // 작업 상세(A11)의 문서 목록. Mock의 이 화면은 MSW 메모리 작업이라 A11이 없고, 올린 것만 보인다
  const project = useProject(api.mode === 'real' && projectId ? projectId : null);
  const uploader = useDocumentUpload(drawingApi, projectId || null, () => qc.invalidateQueries({ queryKey: qk.project(projectId) }));

  useEffect(() => {
    if (opened && opened !== projectId) {
      setProjectId(opened); uploader.clear();
      setFile(null); setObjectKey(''); setDocumentId(''); setAnalysisId(''); setExportId('');
    }
  }, [opened]); // eslint-disable-line react-hooks/exhaustive-deps
  const [objectKey, setObjectKey] = useState('');
  /** 등록된 도면의 documentId. 이것이 있으면 문서를 올리고 판독을 요청할 수 있다 */
  const [documentId, setDocumentId] = useState('');
  const [analysisId, setAnalysisId] = useState('');
  const [exportId, setExportId] = useState('');
  const [requestIds, setRequestIds] = useState(() => ({ document: newRequestId(), output: newRequestId() }));
  /**
   * A03 requestId와 그 요청 본문. 서버는 같은 requestId에 다른 본문이면 409(PR 10 이전에는 처음 분석을 돌려준다)라서
   * 본문(도면 · 문서 ID)이 바뀌거나 판독이 실패하면 새로 만든다
   */
  const analysisRequest = useRef<{ id: string; body: string | null }>({ id: newRequestId(), body: null });
  const [busy, setBusy] = useState('');
  const [error, setError] = useState<Error | null>(null);

  useEffect(() => {
    if (!project.data) return;
    if (!name) setName(project.data.name);
    // 이미 도면이 있는 작업을 열었으면 도면을 다시 올리지 않고 문서와 판독으로 넘어간다
    if (!documentId && !file && project.data.drawing) setDocumentId(project.data.drawing.documentId);
  }, [project.data]); // eslint-disable-line react-hooks/exhaustive-deps

  const analysis = useQuery({
    queryKey: ['drawing-analysis', analysisId],
    queryFn: ({ signal }) => drawingApi.analysis(analysisId, signal),
    enabled: !!analysisId,
    refetchInterval: ({ state }) =>
      state.status !== 'error' && (!state.data || ['QUEUED', 'RUNNING'].includes(state.data.state)) ? pollMs : false,
  });
  const output = useQuery({
    queryKey: ['drawing-output', exportId],
    queryFn: ({ signal }) => drawingApi.exportJob(exportId, signal),
    enabled: !!exportId,
    refetchInterval: ({ state }) =>
      state.status !== 'error' && (!state.data || ['QUEUED', 'RUNNING'].includes(state.data.state)) ? pollMs : false,
  });
  const review = analysis.data?.state === 'REVIEW' && analysis.data.stage === 'LAYER_ROLES' ? analysis.data : null;

  /** 판독에 넣을 문서: 작업 상세(A11)에 등록된 문서와 이 화면에서 등록을 마친 문서. 실패했거나 올리는 중인 문서는 빠진다 */
  const documentIds = [...new Set([
    ...(project.data?.documents ?? []).filter((d) => d.role !== 'DRAWING').map((d) => d.documentId),
    ...uploader.rows.filter((r) => r.role !== 'DRAWING' && r.state === 'done' && r.documentId).map((r) => r.documentId!),
  ])].sort();

  function chooseFile(next: File | null) {
    setError(null);
    setObjectKey('');
    setDocumentId('');
    setAnalysisId('');
    setExportId('');
    setRequestIds({ document: newRequestId(), output: newRequestId() });
    const problem = next && uploadProblem(next.name, next.size, 'DRAWING');
    if (problem) {
      setFile(null);
      setError(new Error(problem));
    } else {
      setFile(next);
    }
  }

  /** A01(작업이 없을 때) → A02A → 서명 PUT → A02. 판독은 아직 요청하지 않는다 */
  async function prepare(event: FormEvent) {
    event.preventDefault();
    if (busy || !name.trim() || !file || documentId) return;
    setError(null);
    try {
      let project = projectId;
      if (!project) {
        setBusy('작업 만드는 중');
        project = (await drawingApi.createProject({ name: name.trim(), aiEnabled })).projectId;
        setProjectId(project);
      }
      let key = objectKey;
      if (!key) {
        setBusy('도면 올리는 중');
        const ticket = await drawingApi.requestUpload(project, {
          fileName: file.name, fileSize: file.size, contentType: file.type || 'application/octet-stream', role: 'DRAWING',
        });
        await drawingApi.putFile(ticket, file);
        key = ticket.objectKey;
        setObjectKey(key);
      }
      setBusy('도면 등록 중');
      const drawing = (await drawingApi.registerDocument(project, {
        objectKey: key, fileName: file.name, role: 'DRAWING', requestId: requestIds.document,
      })).documentId;
      setDocumentId(drawing);
      if (api.mode === 'real') void qc.invalidateQueries({ queryKey: qk.project(project) });
    } catch (cause) {
      setError(cause as Error);
    } finally {
      setBusy('');
    }
  }

  /** A03. 그 시점에 등록을 마친 문서를 모두 documentIds에 넣는다 */
  async function analyze() {
    if (busy || uploader.busy || !projectId || !documentId) return;
    setError(null);
    setBusy('판독 요청 중');
    try {
      const failed = analysis.data?.state === 'FAILED';
      const body = JSON.stringify({ drawingId: documentId, documentIds });
      const prev = analysisRequest.current;
      const id = failed || (prev.body !== null && prev.body !== body) ? newRequestId() : prev.id;
      analysisRequest.current = { id, body };
      if (failed) setAnalysisId('');
      const accepted = await drawingApi.startAnalysis(projectId, { drawingId: documentId, documentIds, requestId: id });
      setAnalysisId(accepted.analysisId);
    } catch (cause) {
      setError(cause as Error);
    } finally {
      setBusy('');
    }
  }

  async function exportShd() {
    const system = review?.systems[0];
    if (!review || !system || busy) return;
    setBusy('SHD 출력 요청 중');
    setError(null);
    try {
      const id = output.data?.state === 'FAILED' ? newRequestId() : requestIds.output;
      if (output.data?.state === 'FAILED') setExportId('');
      setRequestIds((prev) => ({ ...prev, output: id }));
      const accepted = await drawingApi.requestShd(analysisId, {
        format: 'SHD', systemKey: system.systemKey, reviewVersion: review.reviewVersion,
        targetVersion: '1.9.14.0', requestId: id,
      });
      setExportId(accepted.exportId);
    } catch (cause) {
      setError(cause as Error);
    } finally {
      setBusy('');
    }
  }

  const canStart = !analysisId || analysis.data?.state === 'FAILED';
  const artifact = output.data;
  return (
    <section className="view">
      <div className="vh"><h1>도면 등록</h1></div>
      <div className="stack14">
        <form className="card pad20 stack14" onSubmit={prepare}>
          <b>작업과 도면</b>
          <label className="f">작업명
            <input value={name} onChange={(e) => setName(e.target.value)} required disabled={!!busy || !!projectId} />
          </label>
          {projectId
            // 작업이 생긴 뒤에는 A11 값을 읽기 전용으로 보인다. Mock(MSW)에는 A11이 없어 보낸 값을 보인다
            ? <AiConsent locked checked={api.mode === 'real' ? project.data?.aiEnabled ?? null : aiEnabled} />
            : <AiConsent checked={aiEnabled} onChange={setAiEnabled} disabled={!!busy} />}
          <label className="f">설비 도면 (DWG 또는 DXF · 50 MB 이하)
            <input type="file" accept=".dwg,.dxf" disabled={!!busy || !canStart}
              onChange={(e) => chooseFile(e.target.files?.[0] ?? null)} />
          </label>
          {documentId
            ? <div className="file" role="status">
              <span><b>{file?.name ?? project.data?.drawing?.fileName ?? '도면'}</b> <span className="mut12">· 설비 도면</span></span>
              <span style={{ fontSize: 12, color: 'var(--ok)', fontWeight: 700 }}>등록됨</span>
            </div>
            : <button className="btn b-pri sm" disabled={!name.trim() || !file || !!busy}>
              {busy ? <BusyLabel>처리 중</BusyLabel> : projectId ? '도면 올리기' : '작업 만들기'}
            </button>}
        </form>
        {projectId
          ? <DocumentUploadCard uploader={uploader} existing={project.data?.documents ?? []} mock={api.mode === 'mock'} disabled={!!busy} />
          : <Info kind="demo">작업명과 도면으로 작업을 만들면 내역서 · 시방서 · 공고문을 올릴 수 있습니다. 첫 판독에 넣을 문서는 판독 전에 올려 주세요.</Info>}
        {documentId && canStart && <div className="card pad20 stack14">
          <b>{analysis.data?.state === 'FAILED' ? '판독 다시 요청' : '판독'}</b>
          {uploader.busy
            ? <Info kind="warn">문서 업로드가 끝난 뒤 판독할 수 있습니다.</Info>
            : <span className="mut12" role="status">{documentIds.length
              ? `등록된 문서 ${documentIds.length}개를 함께 판독합니다.`
              : '문서 없이 도면만 판독합니다. 문서는 선택입니다.'}</span>}
          <button className="btn b-pri sm" type="button" onClick={() => void analyze()} disabled={!!busy || uploader.busy}>
            {busy ? <BusyLabel>처리 중</BusyLabel> : analysis.data?.state === 'FAILED' ? '판독 다시 요청' : '판독 시작'}
          </button>
        </div>}
        {busy && <Loading label={busy} />}
        {error && <ErrorBox error={error} />}
        {analysis.error && <ErrorBox error={analysis.error} onRetry={() => void analysis.refetch()} />}
        {analysisId && <div className="card pad20 stack14">
          <h2>판독 상태</h2>
          <div role="status">{analysis.data ? <Badge s={analysis.data.state} /> : '조회 중'}
            {' '}{analysis.data?.stage}</div>
          {(!analysis.data || ['QUEUED', 'RUNNING'].includes(analysis.data.state)) && !analysis.error &&
            <Loading label={retryNote(analysis.data) ?? `${STAGE_LABEL[analysis.data?.state === 'QUEUED' ? 'QUEUED' : analysis.data?.stage ?? ''] ?? '판독'} 중`}
              hint="완료되면 이 화면이 자동으로 바뀝니다" />}
          {analysis.data?.state === 'FAILED' && <Info kind="err">{failureMessage(analysis.data.errorCode)}</Info>}
          {review && <>
            <h3>레이어 목록</h3>
            {review.layers.length ? <ul>{review.layers.map((layer) => {
              // 서버 역할이 아직 없을 때만 L1 후보를 보인다(확정값 아님). UNKNOWN 후보는 기본값과 같아 생략
              const candidate = !layer.role && layer.aiCandidate && layer.aiCandidate.role !== 'UNKNOWN' ? layer.aiCandidate.role as LayerRole : null;
              return <li key={layer.name}>{layer.name} · 개체 {Object.values(layer.entityCounts).reduce((sum, count) => sum + count, 0)}개
                {candidate && <> · <span className="ai-tag">AI 후보: {LAYER_ROLE_LABEL[candidate] ?? candidate}</span></>}</li>;
            })}</ul> : <p>도면에서 찾은 레이어가 없습니다.</p>}
            {api.mode === 'real' && <button className="btn b-sec sm" type="button" onClick={() => go('layers', projectId)}>
              레이어 역할 지정으로 →</button>}
            {!review.systems.length && <Info kind="warn">출력할 계통이 없습니다.</Info>}
            {(!exportId || artifact?.state === 'FAILED') && <button className="btn b-pri sm" type="button"
              onClick={exportShd} disabled={!!busy || !review.systems.length}>{busy ? <BusyLabel>요청 중</BusyLabel> : 'SHD 출력'}</button>}
          </>}
        </div>}
        {output.error && <ErrorBox error={output.error} onRetry={() => void output.refetch()} />}
        {exportId && <div className="card pad20 stack14">
          <h2>SHD 출력 상태</h2>
          <div role="status">{artifact ? <Badge s={artifact.state} /> : '조회 중'}</div>
          {(!artifact || ['QUEUED', 'RUNNING'].includes(artifact.state)) && !output.error &&
            <Loading label="SHD 파일 만드는 중" hint="완료되면 내려받기 버튼이 나타납니다" />}
          {artifact?.state === 'FAILED' && <Info kind="err">{artifact.errorCode || '출력에 실패했습니다.'}</Info>}
          {artifact?.state === 'READY' && artifact.downloadUrl &&
            <a className="btn b-sec sm" href={artifact.downloadUrl} download={artifact.fileName || true}>
              {artifact.fileName || 'SHD'} 내려받기
            </a>}
          {artifact?.state === 'READY' && <button className="btn b-ghost sm" type="button"
            disabled={output.isFetching} onClick={() => void output.refetch()}>{output.isFetching ? <BusyLabel>갱신 중</BusyLabel> : '내려받기 링크 갱신'}</button>}
        </div>}
      </div>
    </section>
  );
}
