import { defineStore } from 'pinia'
import { fetchCurrentUser, loginRequest } from '../api/auth'
import { TOKEN_KEY } from '../api/client'

const VALID_ROLES = ['student', 'admin']

export const useAuthStore = defineStore('auth', {
  state: () => ({
    token: window.localStorage.getItem(TOKEN_KEY) || '',
    user: null,
    initialized: false,
    loading: false,
  }),
  getters: {
    isAuthenticated: (state) => Boolean(state.token && state.user),
    isStudent: (state) => state.user?.role === 'student',
    isAdmin: (state) => state.user?.role === 'admin',
    homePath: (state) => state.user?.role === 'admin' ? '/admin' : '/',
  },
  actions: {
    async initialize() {
      if (this.initialized) return this.user
      this.initialized = true
      if (!this.token) return null
      try {
        const user = await fetchCurrentUser()
        if (!VALID_ROLES.includes(user?.role)) {
          this.clearSession()
          return null
        }
        this.user = user
        return user
      } catch (error) {
        if ([401, 403].includes(error?.response?.status)) {
          this.clearSession()
        } else {
          // A temporary network/API outage is not proof that the token expired.
          // Keep the stored token, but do not grant access without a verified user.
          this.user = null
        }
        return null
      }
    },
    async login(username, password) {
      this.loading = true
      try {
        const result = await loginRequest(username, password)
        if (!VALID_ROLES.includes(result?.user?.role) || !result?.access_token) {
          throw new Error('服务器返回的账号角色或登录凭证无效。')
        }
        this.token = result.access_token
        this.user = result.user
        this.initialized = true
        window.localStorage.setItem(TOKEN_KEY, result.access_token)
        return result.user
      } finally {
        this.loading = false
      }
    },
    clearSession() {
      this.token = ''
      this.user = null
      this.initialized = true
      window.localStorage.removeItem(TOKEN_KEY)
    },
    logout() {
      this.clearSession()
    },
  },
})
