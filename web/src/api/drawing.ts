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
  async putFile(ticket: Schema['UploadTicket'], file: File) {
    const response = await fetch(ticket.uploadUrl, {
      method: 'PUT', headers: ticket.headers, body: file, credentials: 'omit',
    });
    if (!response.ok) throw new ApiError(response.status, 'UPLOAD_FAILED', '도면을 올리지 못했습니다. 다시 시도해 주세요.');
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
