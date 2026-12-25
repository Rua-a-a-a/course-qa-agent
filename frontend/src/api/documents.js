import api from './client.js'

const url = (id) => `/admin/documents/${encodeURIComponent(id)}`
const longRequest = { timeout: 15 * 60 * 1000 }

export async function listDocuments(limit = 20, offset = 0, includeDeleted = true) {
  return (await api.get('/admin/documents', { params: { limit, offset, include_deleted: includeDeleted } })).data
}
export async function getDocument(id) { return (await api.get(url(id))).data }
export async function listChunks(id, limit = 20, offset = 0) {
  return (await api.get(`${url(id)}/chunks`, { params: { limit, offset } })).data
}
export async function uploadDocument(file, title, onUploadProgress) {
  return (await api.post('/admin/documents/upload', file, {
    ...longRequest, headers: {
      'Content-Type': 'application/octet-stream',
      'X-Filename': encodeURIComponent(file.name),
      ...(title.trim() ? { 'X-Document-Title': encodeURIComponent(title.trim()) } : {}),
    }, onUploadProgress,
  })).data
}
export async function processDocument(id) { return (await api.post(`${url(id)}/process`, null, longRequest)).data }
export async function editChunk(id, chunkId, changes) {
  return (await api.patch(`${url(id)}/chunks/${encodeURIComponent(chunkId)}`, changes)).data
}
export async function reviewDocument(id, decision) {
  return (await api.post(`${url(id)}/review`, { decision })).data
}
export async function publishDocument(id) { return (await api.post(`${url(id)}/publish`, null, longRequest)).data }
export async function deleteDocument(id) { return (await api.delete(url(id), longRequest)).data }
export async function restoreDocument(id) { return (await api.post(`${url(id)}/restore`)).data }
export async function retryCleanup(id) { return (await api.post(`${url(id)}/retry-cleanup`, null, longRequest)).data }
