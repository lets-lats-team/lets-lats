import { useCallback, useState } from 'react';
import { ApiError, type DocumentCreated, type DocumentMeta, type DocumentRole, type RegisterDocumentBody, type UploadRequestBody, type UploadTicket } from '../../api/contracts';
import { acceptFor, ROLE_EXTENSIONS, ROLE_LABEL, uploadProblem } from '../../api/uploadRules';
import { Badge } from '../../components/ui';
import { LoaderGrid } from '../../components/Loading';
import { Icon } from '../../components/Sprite';
import { fmtMB, newRequestId } from '../../lib/util';

/** A02A → 서명 PUT → A02. Mock 어댑터, 실제 어댑터, drawingApi가 모두 이 모양이다(생성 타입) */
export interface UploadClient {
  requestUpload(projectId: string, body: UploadRequestBody): Promise<UploadTicket>;
  putFile(ticket: UploadTicket, file: File, onProgress?: (pct: number) => void, signal?: AbortSignal): Promise<void>;
  registerDocument(projectId: string, body: RegisterDocumentBody): Promise<DocumentCreated>;
}

export interface UploadRow {
  key: string;
  file: File;
  role: DocumentRole;
  pct: number;
  state: 'uploading' | 'done' | 'failed';
  error?: string;
  /** 실패했지만 같은 파일을 다시 올려 볼 수 있는지 */
  retryable?: boolean;
  documentId?: string;
  /** 파일은 올라갔고 등록(A02) 응답만 못 받았을 때의 본문. 다시 올리기는 이 본문 그대로 A02만 보낸다(같은 requestId면 서버가 처음 문서를 돌려준다) */
  resend?: RegisterDocumentBody;
}

const NOT_UPLOADED = '파일이 올라가지 않았습니다. 다시 올려 주세요.';

/** 실패 응답 → 사용자 안내. retryable이면 [다시 올리기]를 보인다 */
function describe(e: unknown): { error: string; retryable: boolean } {
  if (!(e instanceof ApiError)) return { error: (e as Error)?.message || NOT_UPLOADED, retryable: true };
  const field = (e.details?.errors as { field?: string }[] | undefined)?.[0]?.field;
  if (e.status === 400 && field === 'objectKey') return { error: NOT_UPLOADED, retryable: true };
  if (e.status === 400 && field === 'fileSize') return { error: '50 MB 이하 파일만 올릴 수 있습니다.', retryable: false };
  if (e.status === 415) return { error: '이 문서 종류에 쓸 수 없는 파일 형식입니다.', retryable: false };
  if (e.status === 409 && e.code === 'IDEMPOTENCY_CONFLICT') return { error: '같은 요청이 다른 내용으로 처리되었습니다. 다시 올려 주세요.', retryable: true };
  if (e.code === 'UPLOAD_FAILED') return { error: e.message || NOT_UPLOADED, retryable: true };
  return { error: e.message, retryable: transient(e) };
}

/** 네트워크 끊김 · 429 · 5xx: 같은 요청을 다시 보내면 될 수 있는 실패 */
const transient = (e: unknown) => e instanceof ApiError && (e.status === 0 || e.status === 429 || e.status >= 500);

/**
 * 파일 올리기 상태. 50 MiB 초과와 역할에 맞지 않는 확장자는 A02A를 부르기 전에 막는다.
 * 다시 올릴 때는 A02A부터 새로 받고 requestId도 새로 만든다.
 */
export function useDocumentUpload(client: UploadClient, projectId: string | null, onUploaded?: () => void | Promise<void>) {
  const [rows, setRows] = useState<UploadRow[]>([]);
  const [building, setBuilding] = useState('');
  const [floors, setFloors] = useState('');
  const floorList = floors.split(',').map(s => s.trim()).filter(Boolean);
  const scope = building.trim() && floorList.length ? { building: building.trim(), floors: floorList } : undefined;

  const run = useCallback(async (row: UploadRow, extra?: Pick<RegisterDocumentBody, 'revisionLabel'>) => {
    const patch = (r: Partial<UploadRow>) => setRows((all) => all.map((x) => (x.key === row.key ? { ...x, ...r } : x)));
    if (!projectId) return;
    let body = row.resend;
    try {
      if (!body) {
        const { file, role } = row;
        const ticket = await client.requestUpload(projectId, { fileName: file.name, fileSize: file.size, contentType: file.type || 'application/octet-stream', role });
        await client.putFile(ticket, file, (pct) => patch({ pct: Math.min(pct, 99) }));
        body = { objectKey: ticket.objectKey, fileName: file.name, role, requestId: newRequestId() };
        if (extra?.revisionLabel?.trim()) body.revisionLabel = extra.revisionLabel.trim();
        if (scope && role !== 'DRAWING') body.scope = scope;
      }
      const { documentId } = await client.registerDocument(projectId, body);
      patch({ pct: 100, state: 'done', documentId, error: undefined, resend: undefined });
      await onUploaded?.();
    } catch (e) {
      // A02 응답을 못 받은 경우(0 · 429 · 5xx)는 서버에 이미 등록됐을 수 있으니, 다시 올릴 때 같은 본문으로 A02만 보낸다.
      // 400 objectKey와 서명 PUT 실패는 A02A부터 새로 한다
      patch({ state: 'failed', ...describe(e), resend: body && transient(e) ? body : undefined });
    }
  }, [client, projectId, onUploaded, scope]);

  const upload = useCallback((file: File, role: DocumentRole, extra?: Pick<RegisterDocumentBody, 'revisionLabel'>) => {
    const problem = uploadProblem(file.name, file.size, role);
    const row: UploadRow = { key: `${role}:${file.name}:${Date.now()}:${Math.random()}`, file, role, pct: 0, state: problem ? 'failed' : 'uploading', error: problem ?? undefined };
    setRows((all) => [...all.filter((x) => !(role === 'DRAWING' && x.role === 'DRAWING')), row]);
    if (!problem) void run(row, extra);
  }, [run]);

  const retry = useCallback((key: string, extra?: Pick<RegisterDocumentBody, 'revisionLabel'>) => {
    const old = rows.find((x) => x.key === key);
    if (!old) return;
    const row: UploadRow = { ...old, key: `${old.key}:retry${Date.now()}`, pct: 0, state: 'uploading', error: undefined, retryable: undefined };
    setRows((all) => all.map((x) => (x.key === key ? row : x)));
    void run(row, extra);
  }, [rows, run]);

  const busy = rows.some((x) => x.state === 'uploading');
  const clear = useCallback(() => { setRows([]); setBuilding(''); setFloors(''); }, []);
  return { rows, upload, retry, busy, clear, building, setBuilding, floors, setFloors, scope };
}

export type DocumentUploader = ReturnType<typeof useDocumentUpload>;

const DOC_ROLES: DocumentRole[] = ['BOQ', 'SPEC', 'NOTICE'];

/** 내역서 · 시방서 · 공고문 올리기. 문서마다 종류를 고르고, 이미 등록된 문서(A11)와 함께 보인다 */
export function DocumentUploadCard({ uploader, existing, mock, revisionLabel, disabled }: {
  uploader: DocumentUploader;
  existing: DocumentMeta[];
  mock?: boolean;
  revisionLabel?: string;
  disabled?: boolean;
}) {
  const [role, setRole] = useState<DocumentRole>('BOQ');
  const rows = uploader.rows.filter((r) => r.role !== 'DRAWING');
  const shown = new Set(rows.map((r) => r.documentId).filter(Boolean));
  const saved = existing.filter((d) => !shown.has(d.documentId));
  return (
    <div className="card pad20">
      <b>선택 문서</b> <span className="mut12">내역서 · 시방서 · 공고문 · 문서 대조에 씁니다</span>
      <div className="grid2 g12">
        <label className="f">대조 건물<input value={uploader.building} disabled={disabled || uploader.busy}
          placeholder="연구동" onChange={e => uploader.setBuilding(e.target.value)} /></label>
        <label className="f">대조 층<input value={uploader.floors} disabled={disabled || uploader.busy}
          placeholder="2층, 3층" onChange={e => uploader.setFloors(e.target.value)} /></label>
      </div>
      <p className="mut12">건물과 층을 모두 입력하면 지금부터 올리는 문서와 이번 판독에 적용됩니다. 이미 등록한 문서의 범위는 바뀌지 않습니다.</p>
      {!uploader.scope && (uploader.building || uploader.floors) && <span role="status">범위가 불완전해 문서의 모델을 장비에 지정할 수 없습니다.</span>}
      <div className="doc-role" role="radiogroup" aria-label="올릴 문서 종류">
        {DOC_ROLES.map((r) => (
          <label key={r} className={role === r ? 'on' : ''}>
            <input type="radio" name="doc-role" value={r} checked={role === r} disabled={disabled} onChange={() => setRole(r)} />
            <b>{ROLE_LABEL[r]}</b><small>{ROLE_EXTENSIONS[r].map((e) => e.toUpperCase()).join(' · ')}</small>
          </label>
        ))}
      </div>
      <Drop icon="i-file" title={`${ROLE_LABEL[role]} 추가`} hint={`${ROLE_EXTENSIONS[role].map((e) => '.' + e).join(' · ')} · 50 MB 이하`}
        accept={acceptFor(role)} multiple disabled={disabled} label={`${ROLE_LABEL[role]} 파일`}
        onFiles={(fs) => fs.forEach((f) => uploader.upload(f, role, { revisionLabel }))} />
      <div className="files">
        {saved.map((d) => <SavedRow key={d.documentId} doc={d} mock={mock} />)}
        {rows.map((u) => <FileRow key={u.key} u={u} mock={mock} onRetry={() => uploader.retry(u.key, { revisionLabel })} />)}
        {!saved.length && !rows.length && <div className="mut12" style={{ marginTop: 8 }}>아직 올린 문서가 없습니다.</div>}
      </div>
    </div>
  );
}

export function Drop({ icon, title, hint, accept, multiple, disabled, label, onFiles }: {
  icon: string; title: string; hint: string; accept: string; multiple?: boolean; disabled?: boolean; label?: string; onFiles: (f: File[]) => void;
}) {
  const [over, setOver] = useState(false);
  return (
    <label
      className={`drop ${over ? 'over' : ''}`}
      style={{ marginTop: 10, opacity: disabled ? 0.5 : undefined }}
      onDragOver={(e) => { e.preventDefault(); if (!disabled) setOver(true); }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => { e.preventDefault(); setOver(false); if (!disabled) onFiles([...e.dataTransfer.files]); }}
    >
      <span className="ic"><Icon name={icon} /></span>
      <span style={{ flex: 1 }}><b style={{ display: 'block' }}>{title}</b><span className="mut12">{hint}</span></span>
      <input type="file" accept={accept} multiple={multiple} hidden disabled={disabled} aria-label={label ?? title}
        onChange={(e) => { onFiles([...(e.target.files ?? [])]); e.target.value = ''; }} />
    </label>
  );
}

export function SavedRow({ doc, mock }: { doc: DocumentMeta; mock?: boolean }) {
  return (
    <div className="file">
      <span><b>{doc.fileName}</b> <span className="mut12">· {doc.sizeBytes ? fmtMB(doc.sizeBytes) + ' · ' : ''}{ROLE_LABEL[doc.role] ?? doc.role}</span></span>
      {doc.scope?.building && <span>{doc.scope.building} {doc.scope.floors?.join(', ')}</span>}
      <span style={{ fontSize: 12, color: 'var(--ok)', fontWeight: 700 }}>{mock ? '등록됨 · 서버 미전송(Mock)' : '등록됨'}</span>
    </div>
  );
}

export function FileRow({ u, mock, onRetry }: { u: UploadRow; mock?: boolean; onRetry?: () => void }) {
  const failed = u.state === 'failed';
  return (
    <div className="file">
      <span>
        <b>{u.file.name}</b> <span className="mut12">· {fmtMB(u.file.size)} · {ROLE_LABEL[u.role]}</span>
        {u.error && <><br /><span role="alert" style={{ color: 'var(--err)', fontSize: 12 }}>{u.error}</span></>}
      </span>
      <span className="row" style={{ gap: 6 }}>
        {failed ? <>
          <Badge s="FAILED" text={u.retryable ? '업로드 실패' : '올릴 수 없음'} />
          {u.retryable && onRetry && <button type="button" className="btn b-ghost sm" style={{ minHeight: 30 }} onClick={onRetry}>다시 올리기</button>}
        </> : u.state === 'uploading'
          ? <span className="row num mut12" style={{ gap: 6 }}><LoaderGrid />올리는 중 {u.pct}%</span>
          : <span style={{ fontSize: 12, color: 'var(--ok)', fontWeight: 700 }}>{mock ? '등록됨 · 서버 미전송(Mock)' : '등록됨'}</span>}
      </span>
      {!failed && <span className="pb"><i style={{ width: `${u.pct}%` }} /></span>}
    </div>
  );
}
