import { API_BASE, ApiError } from './client'

export const documentFormats = ['pdf', 'docx', 'xlsx', 'csv', 'txt', 'md', 'json'] as const
export type DocumentFormat = (typeof documentFormats)[number]
export type DocumentStatus = 'pending' | 'processing' | 'ready' | 'partial' | 'failed'

export const documentStatuses: Record<DocumentStatus, string> = {
  pending: 'Awaiting processing', processing: 'Processing', ready: 'Ready',
  partial: 'Partial extraction', failed: 'Processing failed',
}

export interface LibraryDocument {
  id: string
  name: string
  format: DocumentFormat
  mediaType: string
  size: number
  projectId: string | null
  createdAt: string
  status: DocumentStatus
  issue: string | null
  segments: number
}

export interface Evidence {
  documentId: string
  fileName: string
  segment: number
  location: {
    page: number | null
    section: string | null
    worksheet: string | null
    rowStart: number | null
    rowEnd: number | null
    cells: string | null
  }
  text: string
}

export function documentLocation(source: Evidence) {
  const place = source.location
  return [
    place.page && `Page ${place.page}`,
    place.section,
    place.worksheet && `Worksheet ${place.worksheet}`,
    place.cells ?? (place.rowStart && (place.rowEnd && place.rowEnd !== place.rowStart
      ? `Rows ${place.rowStart}–${place.rowEnd}` : `Row ${place.rowStart}`)),
  ].filter(Boolean).join(' · ') || `Passage ${source.segment}`
}

export interface DocumentAnswer {
  evidence: Evidence[]
  warnings: string[]
  blocks: { text: string; citations: number[] }[]
  model: string | null
}

export interface DocumentPage {
  documents: LibraryDocument[]
  more: boolean
}

export const MAX_DOCUMENT_BYTES = 12 * 1024 * 1024

function endpoint(path: string, projectId: string, params: Record<string, string> = {}) {
  const query = new URLSearchParams({ ...params, ...(projectId ? { projectId } : {}) })
  return `${API_BASE}/api/documents${path}${query.size ? '?' + query.toString() : ''}`
}

function ensureSuccess(status: number, body: { error?: { code: string; message: string } } | null) {
  if (status < 200 || status >= 300) {
    throw new ApiError(body?.error?.code ?? 'DOCUMENT_REQUEST_FAILED',
      body?.error?.message ?? 'The document request failed. Check the local API and try again.', status)
  }
}

async function call<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, { cache: 'no-store', redirect: 'error', ...init })
  if (response.status === 204) return undefined as T
  const body = await response.json()
  ensureSuccess(response.status, body)
  return body.data as T
}

export const documentsApi = {
  list: (project: string, params: Record<string, string>, signal: AbortSignal) =>
    call<DocumentPage>(endpoint('', project, params), { signal }),
  upload: (file: File, project: string, onProgress: (value: number) => void) =>
    new Promise<LibraryDocument>((resolve, reject) => {
      const xhr = new XMLHttpRequest()
      xhr.upload.addEventListener('progress', event => {
        if (event.lengthComputable) onProgress(Math.round(100 * event.loaded / event.total))
      })
      xhr.open('POST', endpoint('', project, { name: file.name }))
      xhr.timeout = 60_000
      xhr.responseType = 'json'
      xhr.setRequestHeader('Content-Type', file.type || 'application/octet-stream')
      xhr.onload = () => {
        try {
          ensureSuccess(xhr.status, xhr.response)
          if (!xhr.response?.data) throw new Error('The API did not return the uploaded document.')
          resolve(xhr.response.data as LibraryDocument)
        } catch (error) { reject(error) }
      }
      xhr.onerror = xhr.ontimeout = () => reject(new Error('The upload did not complete. You can retry it.'))
      xhr.send(file)
    }),
  process: (id: string, project: string) =>
    call<LibraryDocument>(endpoint('/' + id + '/process', project), { method: 'POST' }),
  get: (id: string, project: string, signal?: AbortSignal) =>
    call<LibraryDocument>(endpoint('/' + id, project), { signal }),
  section: (id: string, index: number, project: string, signal: AbortSignal) =>
    call<Evidence>(endpoint('/' + id + '/segments/' + index, project), { signal }),
  delete: (id: string, project: string) =>
    call<void>(endpoint('/' + id, project), { method: 'DELETE' }),
  async original(document: LibraryDocument, project: string) {
    const response = await fetch(endpoint('/' + document.id + '/original', project), { cache: 'no-store', redirect: 'error' })
    if (!response.ok) ensureSuccess(response.status, await response.json().catch(() => null))
    return response.blob()
  },
  attach: (project: string, documentIds: string[], conversationId: string) =>
    call<void>(endpoint('/attachments', ''), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ projectId: project || null, documentIds, conversationId }),
    }),
  question: (project: string, documentIds: string[], question: string, mode: 'answer' | 'evidence',
    conversationId: string) =>
    call<DocumentAnswer>(endpoint('/question', ''), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ projectId: project || null, documentIds, question, mode, conversationId: conversationId || null }),
    }),
}
