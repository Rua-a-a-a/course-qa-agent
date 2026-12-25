import api from './client'

export async function listAccounts(params) {
  const { data } = await api.get('/admin/users', { params })
  return data
}
export async function createStudent(payload) {
  const { data } = await api.post('/admin/users', payload)
  return data
}
export async function updateAccountStatus(id, isActive) {
  const { data } = await api.patch(`/admin/users/${id}/status`, { is_active: isActive })
  return data
}
export async function resetAccountPassword(id, payload) {
  const { data } = await api.put(`/admin/users/${id}/password`, payload)
  return data
}
export function accountError(error, fallback) {
  const detail = error?.response?.data?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) return '请检查用户名格式、密码长度及两次输入是否一致。'
  return fallback
}
export function validateStudentForm(form, includeUsername = true) {
  const name = (form.username || '').trim()
  if (includeUsername && (name.length < 3 || name.length > 64 || !/^[\p{L}\p{N}][\p{L}\p{N}_.-]*$/u.test(name))) {
    return '用户名须为3—64位字母、数字、汉字或 _ . -，以字母或数字开头。'
  }
  if (typeof form.password !== 'string' || form.password.length < 8 || form.password.length > 128 || !form.password.trim()) {
    return '密码须为8—128位且不能全为空白。'
  }
  if (form.password !== form.confirm_password) return '两次密码输入不一致。'
  return ''
}
