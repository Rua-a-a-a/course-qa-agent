import api from './client'

export async function loginRequest(username, password) {
  const { data } = await api.post('/auth/login', { username, password })
  return data
}

export async function fetchCurrentUser() {
  const { data } = await api.get('/auth/me')
  return data
}

export async function registerStudent(username, password, confirmPassword) {
  const { data } = await api.post('/auth/register', { username, password, confirm_password: confirmPassword })
  return data
}
