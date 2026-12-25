import api from './client'

export const categories = {
  retrieval: '检索错误', factual: '事实错误', citation: '引用错误', tool: '工具错误',
  incomplete: '要点遗漏', execution: '执行异常', other: '其他',
}
export const verdicts = { pending: '待复核', pass: '通过', partial: '部分通过', fail: '不通过' }
export const qualityError = (err, fallback) =>
  typeof err?.response?.data?.detail === 'string' ? err.response.data.detail : fallback
const part = encodeURIComponent
const root = '/admin/quality'
export async function getReviews(id) { return (await api.get(root + '/reviews/' + part(id))).data }
export async function putReview(id, caseId, payload) {
  return (await api.put(root + '/reviews/' + part(id) + '/' + part(caseId), payload)).data
}
export async function archiveTrace(id, payload) {
  return (await api.post(root + '/traces/' + part(id) + '/bad-case', payload)).data
}
export async function getBadCases(params) { return (await api.get(root + '/bad-cases', { params })).data }
export async function updateBadCase(id,payload) {
  return (await api.patch(root + '/bad-cases/' + part(id),payload)).data
}
async function download(path, filename, params) {
  const { data } = await api.get(root + path, { responseType: 'blob', params })
  const url = URL.createObjectURL(data)
  const el = document.createElement('a')
  el.href = url; el.download = filename
  document.body.appendChild(el); el.click(); el.remove()
  setTimeout(() => URL.revokeObjectURL(url),1000)
}
export const exportReviews = id => download('/reviews/' + part(id) + '/export','admin_manual_reviews.csv')
export const exportBadCases = params => download('/bad-cases/export','bad_cases.csv',params)
export async function getBadCase(id) { return (await api.get(root + "/bad-cases/" + part(id))).data }
export async function getRegression(id) { return (await api.get('/admin/regressions/' + part(id))).data }
export async function saveRegression(id,payload) { return (await api.put('/admin/regressions/' + part(id),payload)).data }
export async function listRegressions() { return (await api.get('/admin/regressions')).data.items }
