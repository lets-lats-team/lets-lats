import type { components } from './generated/openapi';
import { ApiError } from './contracts';
import { http } from './real/realAdapter';

type Schema = components['schemas'];

export const drawingApi = {
  createProject(body: Schema['CreateProjectRequest']) {
    return http<Schema['ProjectCreated']>('POST', '/api/projects', body);
  },
  requestUpload(projectId: string, body: Schema['CreateUploadRequest']) {
    return http<Schema['UploadTicket']>('POST', `/api/projects/${projectId}/uploads`, body);
  },
  /**
   * 서명 주소로 한 번에 PUT. 받은 headers를 그대로 붙인다(빠지면 S3 서명 불일치 403).
   * 실패하면 다시 올릴 때 A02A부터 새로 받는다(주소는 15분 뒤 만료)
   */
  putFile(ticket: Schema['UploadTicket'], file: File, onProgress?: (pct: number) => void, signal?: AbortSignal) {
    return new Promise<void>((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open(ticket.method ?? 'PUT', ticket.uploadUrl);
      for (const [name, value] of Object.entries(ticket.headers ?? {})) xhr.setRequestHeader(name, value);
      xhr.upload.onprogress = (e) => e.lengthComputable && onProgress?.(Math.round((e.loaded / e.total) * 100));
      xhr.onload = () => (xhr.status >= 200 && xhr.status < 300 ? resolve()
        : reject(new ApiError(xhr.status, 'UPLOAD_FAILED', '파일이 올라가지 않았습니다. 다시 올려 주세요.')));
      xhr.onerror = () => reject(new ApiError(0, 'UPLOAD_FAILED', '업로드 중 연결이 끊겼습니다. 다시 올려 주세요.'));
      xhr.onabort = () => reject(new DOMException('업로드를 취소했습니다.', 'AbortError'));
      signal?.addEventListener('abort', () => xhr.abort());
      xhr.send(file);
    });
  },
  registerDocument(projectId: string, body: Schema['CreateDocumentRequest']) {
    return http<Schema['DocumentCreated']>('POST', `/api/projects/${projectId}/documents`, body);
  },
  startAnalysis(projectId: string, body: Schema['CreateAnalysisRequest']) {
    return http<Schema['AnalysisAccepted']>('POST', `/api/projects/${projectId}/analyses`, body);
  },
  analysis(id: string, signal: AbortSignal) {
    return http<Schema['AnalysisView']>('GET', `/api/analyses/${id}`, undefined, signal);
  },
  requestShd(id: string, body: Schema['ShdExportRequest']) {
    return http<Schema['ExportAccepted']>('POST', `/api/analyses/${id}/exports`, body);
  },
  exportJob(id: string, signal: AbortSignal) {
    return http<Schema['ExportView']>('GET', `/api/exports/${id}`, undefined, signal);
  },
};
