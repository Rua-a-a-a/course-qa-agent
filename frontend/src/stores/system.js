import { defineStore } from 'pinia'
import { fetchHealth } from '../api/health'

export const useSystemStore = defineStore('system', {
  state: () => ({
    health: null,
    loading: false,
    error: '',
    checkedAt: null,
  }),
  actions: {
    async checkHealth() {
      this.loading = true
      this.error = ''
      try {
        this.health = await fetchHealth()
        this.checkedAt = new Date()
      } catch (error) {
        this.health = null
        this.error = error?.response?.data?.detail || '无法连接后端，请确认 FastAPI 已启动。'
      } finally {
        this.loading = false
      }
    },
  },
})
