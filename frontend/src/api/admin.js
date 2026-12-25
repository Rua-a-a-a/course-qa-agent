import api from './client'

export async function fetchAdminTraces(limit = 50, offset = 0) {
  const { data } = await api.get('/admin/traces', { params: { limit, offset } })
  return data
}

export async function fetchAdminTrace(traceId) {
  const { data } = await api.get(`/admin/traces/${encodeURIComponent(traceId)}`)
  return data
}
