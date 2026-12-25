const processing = {
  pending: ['待处理', 'info'], processing: ['解析中', 'warning'], indexed: ['已索引', 'success'],
  failed: ['处理失败', 'danger'], deleting: ['清理待同步', 'warning'], deleted: ['已删除', 'info'],
}
const review = { pending_review: ['待审核', 'warning'], accepted: ['审核通过', 'success'],
  rejected: ['已驳回', 'danger'], legacy: ['未审核', 'info'], draft: ['草稿', 'info'] }
const vector = { pending: ['待索引', 'info'], indexed: ['已索引', 'success'], failed: ['索引失败', 'danger'],
  delete_pending: ['清理待同步', 'warning'], deleted: ['已移除', 'info'] }
export const processingLabel = (value) => processing[value] || [value || '未知', 'info']
export const reviewLabel = (value) => review[value] || [value || '未知', 'info']
export const vectorLabel = (value) => vector[value] || [value || '未知', 'info']

export function versionLabel(d) {
  if (d.status === 'deleted') return ['已删除', 'info']
  if (d.is_current === 1 && d.processing_status === 'indexed' && d.review_status === 'accepted'
      && d.published_at) return ['当前有效', 'success']
  return d.published_at ? ['历史版本', 'info'] : ['未发布', 'warning']
}
export function documentActions(d) {
  if (!d) return {}
  const active = d.status === 'active'
  const idle = d.processing_status !== 'processing'
  const draft = active && idle && d.is_current !== 1 && !d.published_at
  const hasChunks = d.chunk_count > 0
  return {
    process: draft && d.source_kind === 'upload' && d.review_status !== 'accepted',
    edit: draft && hasChunks,
    accept: draft && hasChunks && d.review_status !== 'accepted',
    reject: draft && hasChunks && d.review_status !== 'rejected',
    publish: active && idle && d.is_current !== 1 && d.review_status === 'accepted' && hasChunks,
    delete: active && idle,
    restore: d.status === 'deleted',
    cleanup: d.is_current !== 1 && d.cleanup_pending_count > 0,
  }
}
export function parsePrintedPages(value) {
  const normalized = String(value ?? '').trim()
  if (!normalized) return []
  const parts = normalized.split(/[,，\s]+/)
  if (parts.some((x) => !/^\d+$/.test(x) || !Number.isSafeInteger(Number(x)) || Number(x) < 1)) {
    throw new Error('请输入正整数印刷页码，以逗号分隔，例如 12,13。')
  }
  return [...new Set(parts.map(Number))].sort((a,b) => a-b)
}
export function errorMessage(err) {
  const detail = err?.response?.data?.detail
  if (typeof detail === 'string') return detail
  if (detail?.message) return [detail.message, detail.suggestion].filter(Boolean).join(' ')
  if (Array.isArray(detail)) return detail.map((d) => d.msg || '参数错误').join('；')
  if (err?.code === 'ECONNABORTED' || err?.code === 'ETIMEDOUT') return '请求超时，服务端可能仍在处理。请刷新状态后再决定是否重试。'
  return err?.message || '请求失败，请检查后端服务。'
}


// Presentation only: keep registered document IDs, types and stored titles unchanged.
function isReviewedExtension(d) {
  return d?.id === 'textbook_ch4_6_extension_v1'
}
export function documentDisplayTitle(d) {
  const title = d?.document_title || d?.filename || '教材详情'
  return isReviewedExtension(d) ? title.replace(/（第4—6章扩充资料）$/, '') : title
}
export function documentSourceLabel(d) {
  if (d?.source_kind === 'curated_jsonl' || isReviewedExtension(d)) return '人工校对语料'
  return d?.file_type?.toUpperCase() || '—'
}
