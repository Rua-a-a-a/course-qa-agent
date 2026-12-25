import api from './client'

export async function listEvaluationRuns(limit = 20, offset = 0) {
  return (await api.get('/admin/evaluations', { params: { limit, offset } })).data
}
export async function fetchEvaluationRun(id) {
  return (await api.get('/admin/evaluations/' + encodeURIComponent(id))).data
}
export async function startEvaluation(scope, badCaseId = null) {
  return (await api.post('/admin/evaluations', { scope, confirm_api_cost: true, ...(badCaseId == null ? {} : { bad_case_id: badCaseId }) })).data
}
const names = {
  jsonl: 'agent_evaluation_results.jsonl',
  csv: 'agent_evaluation_results.csv',
  summary: 'agent_evaluation_summary.json',
  review: 'agent_manual_review.csv',
  markdown: 'agent_evaluation_summary.md',
}
export async function downloadEvaluationReport(id, kind) {
  if (!Object.hasOwn(names, kind)) throw new Error('未知报告类型')
  const { data } = await api.get('/admin/evaluations/' + encodeURIComponent(id) + '/reports/' + kind, { responseType: 'blob' })
  const url = URL.createObjectURL(data)
  const link = document.createElement('a')
  link.href = url
  link.download = names[kind]
  document.body.appendChild(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
