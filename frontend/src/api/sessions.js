import api from './client.js'

export async function fetchSessions() {
  const { data } = await api.get('/sessions')
  return data
}

export async function createSession(title = '新会话') {
  const { data } = await api.post('/sessions', { title })
  return data
}

export async function fetchSessionMessages(sessionId) {
  const { data } = await api.get(`/sessions/${encodeURIComponent(sessionId)}/messages`, { params: { limit: 200 } })
  return data
}

export async function submitQuestion(sessionId, question) {
  const { data } = await api.post(`/sessions/${encodeURIComponent(sessionId)}/messages`, { question })
  return data
}

export async function removeSession(sessionId) {
  const { data } = await api.delete(`/sessions/${encodeURIComponent(sessionId)}`)
  return data
}

export async function fetchCitationImage(sessionId, messageId, citationIndex, signal) {
  const { data } = await api.get(
    `/sessions/${encodeURIComponent(sessionId)}/messages/${encodeURIComponent(messageId)}/visuals/${encodeURIComponent(citationIndex)}`,
    { responseType: 'blob', signal },
  )
  return data
}
