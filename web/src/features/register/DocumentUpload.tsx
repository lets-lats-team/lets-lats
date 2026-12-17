import { useCallback, useRef, useState } from 'react';
import { ApiError, type DocumentCreated, type DocumentMeta, type DocumentRole, type RegisterDocumentBody, type UploadRequestBody, type UploadTicket } from '../../api/contracts';
import { acceptFor, ROLE_EXTENSIONS, ROLE_LABEL, uploadProblem } from '../../api/uploadRules';
import { Badge } from '../../components/ui';
import { LoaderGrid } from '../../components/Loading';
import { Icon } from '../../components/Sprite';
import { useUi } from '../../store/uiStore';
import { fmtMB, newRequestId } from '../../lib/util';

/** A02A → 서명 PUT → A02, 지우기는 A02B. Mock 어댑터, 실제 어댑터, drawingApi가 모두 이 모양이다(생성 타입) */
export interface UploadClient {
  requestUpload(projectId: string, body: UploadRequestBody): Promise<UploadTicket>;
  putFile(ticket: UploadTicket, file: File, onProgress?: (pct: number) => void, signal?: AbortSignal): Promise<void>;
  registerDocument(projectId: string, body: RegisterDocumentBody): Promise<DocumentCreated>;
  deleteDocument(projectId: string, documentId: string): Promise<void>;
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
  const [removing, setRemoving] = useState(0);
  /** 올리는 중인 줄의 취소 신호 */
  const aborts = useRef(new Map<string, AbortController>());
  const [building, setBuilding] = useState('');
  const [floors, setFloors] = useState('');
  const floorList = floors.split(',').map(s => s.trim()).filter(Boolean);
  const scope = building.trim() && floorList.length ? { building: building.trim(), floors: floorList } : undefined;

  const run = useCallback(async (row: UploadRow, extra?: Pick<RegisterDocumentBody, 'revisionLabel'>) => {
    const patch = (r: Partial<UploadRow>) => setRows((all) => all.map((x) => (x.key === row.key ? { ...x, ...r } : x)));
    if (!projectId) return;
    const abort = new AbortController();
    aborts.current.set(row.key, abort);
    let body = row.resend;
    try {
      if (!body) {
        const { file, role } = row;
        const ticket = await client.requestUpload(projectId, { fileName: file.name, fileSize: file.size, contentType: file.type || 'application/octet-stream', role });
        if (abort.signal.aborted) return;
        await client.putFile(ticket, file, (pct) => patch({ pct: Math.min(pct, 99) }), abort.signal);
        if (abort.signal.aborted) return;
        body = { objectKey: ticket.objectKey, fileName: file.name, role, requestId: newRequestId() };
        if (extra?.revisionLabel?.trim()) body.revisionLabel = extra.revisionLabel.trim();
        if (scope && role !== 'DRAWING') body.scope = scope;
      }
      const { documentId } = await client.registerDocument(projectId, body);
      if (abort.signal.aborted) {
        // 등록 요청이 나간 뒤 취소했다. 등록된 문서를 지우고, 못 지웠으면 목록에 다시 보인다
        await client.deleteDocument(projectId, documentId).catch(() => undefined);
        await onUploaded?.();
        return;
      }
      patch({ pct: 100, state: 'done', documentId, error: undefined, resend: undefined });
      await onUploaded?.();
    } catch (e) {
      if (abort.signal.aborted) {
        if (body) await onUploaded?.();
        return;
      }
      // A02 응답을 못 받은 경우(0 · 429 · 5xx)는 서버에 이미 등록됐을 수 있으니, 다시 올릴 때 같은 본문으로 A02만 보낸다.
      // 400 objectKey와 서명 PUT 실패는 A02A부터 새로 한다
      patch({ state: 'failed', ...describe(e), resend: body && transient(e) ? body : undefined });
    } finally {
      aborts.current.delete(row.key);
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

  /** A02B. 이미 지워진 문서(404)는 지운 것으로 본다. 목록을 다시 읽을 때까지 removing이라 지운 문서로 판독을 요청하지 않는다 */
  const removeDocument = useCallback(async (documentId: string) => {
    if (!projectId) return;
    setRemoving((n) => n + 1);
    try {
      await client.deleteDocument(projectId, documentId).catch((e) => {
        if (!(e instanceof ApiError && e.status === 404)) throw e;
      });
      await onUploaded?.();
      setRows((all) => all.filter((x) => x.documentId !== documentId));
    } finally {
      setRemoving((n) => n - 1);
    }
  }, [client, projectId, onUploaded]);

  /** 올린 줄 하나 빼기: 올리는 중이면 멈추고, 실패한 줄은 치우고, 등록된 파일은 서버에서 지운다 */
  const remove = useCallback(async (row: UploadRow) => {
    if (row.state === 'done' && row.documentId) return removeDocument(row.documentId);
    aborts.current.get(row.key)?.abort();
    setRows((all) => all.filter((x) => x.key !== row.key));
    // 등록 응답만 잃은 줄은 서버에 이미 있을 수 있어 목록을 다시 읽는다
    if (row.resend) await onUploaded?.();
  }, [removeDocument, onUploaded]);

  const busy = rows.some((x) => x.state === 'uploading');
  const clear = useCallback(() => { setRows([]); setBuilding(''); setFloors(''); }, []);
  return { rows, upload, retry, remove, removeDocument, busy, removing: removing > 0,
    clear, building, setBuilding, floors, setFloors, scope };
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
        {saved.map((d) => <SavedRow key={d.documentId} doc={d} mock={mock} disabled={disabled} onRemove={() => uploader.removeDocument(d.documentId)} />)}
        {rows.map((u) => <FileRow key={u.key} u={u} mock={mock} disabled={disabled} onRemove={() => uploader.remove(u)} onRetry={() => uploader.retry(u.key, { revisionLabel })} />)}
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

const REMOVE_FAIL: Record<string, string> = {
  DOCUMENT_IN_USE: '이미 판독에 쓴 파일이라 지울 수 없습니다. 도면을 바꾸려면 새 도면을 올려 주세요.',
  STORAGE_DELETE_FAILED: '파일을 지우지 못했습니다. 잠시 뒤 다시 시도하세요.',
};

/** 파일 줄 끝의 X. 지우지 못하면 이유를 알리고 줄은 그대로 둔다 */
export function RemoveFile({ name, label = '파일 지우기', disabled, onRemove }: {
  name: string; label?: string; disabled?: boolean; onRemove: () => void | Promise<void>;
}) {
  const notify = useUi((s) => s.notify);
  const [busy, setBusy] = useState(false);
  async function run() {
    setBusy(true);
    try {
      await onRemove();
    } catch (e) {
      notify(e instanceof ApiError ? REMOVE_FAIL[e.code] ?? e.message : '지우지 못했습니다. 다시 시도해 주세요.');
    } finally {
      setBusy(false);
    }
  }
  return (
    <button type="button" className="file-x" aria-label={`${label}: ${name}`} title={label} disabled={disabled || busy} onClick={() => void run()}>
      {busy ? <LoaderGrid /> : <Icon name="i-x" />}
    </button>
  );
}

export function SavedRow({ doc, mock, disabled, onRemove }: { doc: DocumentMeta; mock?: boolean; disabled?: boolean; onRemove?: () => void | Promise<void> }) {
  return (
    <div className="file">
      <span><b>{doc.fileName}</b> <span className="mut12">· {doc.sizeBytes ? fmtMB(doc.sizeBytes) + ' · ' : ''}{ROLE_LABEL[doc.role] ?? doc.role}</span></span>
      {doc.scope?.building && <span>{doc.scope.building} {doc.scope.floors?.join(', ')}</span>}
      <span className="row" style={{ gap: 6 }}>
        <span style={{ fontSize: 12, color: 'var(--ok)', fontWeight: 700 }}>{mock ? '등록됨 · 서버 미전송(Mock)' : '등록됨'}</span>
        {onRemove && <RemoveFile name={doc.fileName} disabled={disabled} onRemove={onRemove} />}
      </span>
    </div>
  );
}

export function FileRow({ u, mock, disabled, onRetry, onRemove }: {
  u: UploadRow; mock?: boolean; disabled?: boolean; onRetry?: () => void; onRemove?: () => void | Promise<void>;
}) {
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
        {onRemove && <RemoveFile name={u.file.name} label={u.state === 'uploading' ? '올리기 취소' : failed ? '목록에서 빼기' : '파일 지우기'}
          disabled={disabled} onRemove={onRemove} />}
      </span>
      {!failed && <span className="pb"><i style={{ width: `${u.pct}%` }} /></span>}
    </div>
  );
}
