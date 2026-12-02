import { useState, type FormEvent } from 'react';
import { useQuery } from '@tanstack/react-query';
import { drawingApi } from '../../api/drawing';
import { Badge, ErrorBox, Info } from '../../components/ui';
import { BusyLabel, Loading, STAGE_LABEL } from '../../components/Loading';
import { newRequestId } from '../../lib/util';

const pollMs = Number(import.meta.env.VITE_POLL_MS ?? 2000);

export function DrawingRegistration() {
  const [name, setName] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [projectId, setProjectId] = useState('');
  const [objectKey, setObjectKey] = useState('');
  const [documentId, setDocumentId] = useState('');
  const [analysisId, setAnalysisId] = useState('');
  const [exportId, setExportId] = useState('');
  const [requestIds, setRequestIds] = useState(() => ({
    document: newRequestId(), analysis: newRequestId(), output: newRequestId(),
  }));
  const [busy, setBusy] = useState('');
  const [error, setError] = useState<Error | null>(null);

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

  function chooseFile(next: File | null) {
    setError(null);
    setObjectKey('');
    setDocumentId('');
    setAnalysisId('');
    setExportId('');
    setRequestIds({ document: newRequestId(), analysis: newRequestId(), output: newRequestId() });
    if (next && (!/\.(dwg|dxf)$/i.test(next.name) || next.size === 0)) {
      setFile(null);
      setError(new Error('내용이 있는 DWG 또는 DXF 파일을 선택해 주세요.'));
    } else {
      setFile(next);
    }
  }

  async function start(event: FormEvent) {
    event.preventDefault();
    if (busy || !name.trim() || !file) return;
    setError(null);
    try {
      let project = projectId;
      if (!project) {
        setBusy('프로젝트 만드는 중');
        project = (await drawingApi.createProject({ name: name.trim() })).projectId;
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
      let drawing = documentId;
      if (!drawing) {
        setBusy('도면 등록 중');
        drawing = (await drawingApi.registerDocument(project, {
          objectKey: key, fileName: file.name, role: 'DRAWING', requestId: requestIds.document,
        })).documentId;
        setDocumentId(drawing);
      }
      setBusy('판독 요청 중');
      const id = analysis.data?.state === 'FAILED' ? newRequestId() : requestIds.analysis;
      if (analysis.data?.state === 'FAILED') setAnalysisId('');
      setRequestIds((prev) => ({ ...prev, analysis: id }));
      const accepted = await drawingApi.startAnalysis(project, { drawingId: drawing, requestId: id });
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
        <form className="card pad20 stack14" onSubmit={start}>
          <label className="f">작업명
            <input value={name} onChange={(e) => setName(e.target.value)} required disabled={!!busy || !!projectId} />
          </label>
          <label className="f">설비 도면 (DWG 또는 DXF)
            <input type="file" accept=".dwg,.dxf" disabled={!!busy || !canStart}
              onChange={(e) => chooseFile(e.target.files?.[0] ?? null)} />
          </label>
          {canStart && <button className="btn b-pri sm" disabled={!name.trim() || !file || !!busy}>
            {busy ? <BusyLabel>처리 중</BusyLabel> : analysis.data?.state === 'FAILED' ? '판독 다시 요청' : '판독 시작'}
          </button>}
        </form>
        {busy && <Loading label={busy} />}
        {error && <ErrorBox error={error} />}
        {analysis.error && <ErrorBox error={analysis.error} onRetry={() => void analysis.refetch()} />}
        {analysisId && <div className="card pad20 stack14">
          <h2>판독 상태</h2>
          <div role="status">{analysis.data ? <Badge s={analysis.data.state} /> : '조회 중'}
            {' '}{analysis.data?.stage}</div>
          {(!analysis.data || ['QUEUED', 'RUNNING'].includes(analysis.data.state)) && !analysis.error &&
            <Loading label={`${STAGE_LABEL[analysis.data?.state === 'QUEUED' ? 'QUEUED' : analysis.data?.stage ?? ''] ?? '판독'} 중`}
              hint="완료되면 이 화면이 자동으로 바뀝니다" />}
          {analysis.data?.state === 'FAILED' && <Info kind="err">{analysis.data.errorCode || '도면 판독에 실패했습니다.'}</Info>}
          {review && <>
            <h3>레이어 목록</h3>
            {review.layers.length ? <ul>{review.layers.map((layer) =>
              <li key={layer.name}>{layer.name} · 개체 {Object.values(layer.entityCounts).reduce((sum, count) => sum + count, 0)}개</li>
            )}</ul> : <p>도면에서 찾은 레이어가 없습니다.</p>}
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
