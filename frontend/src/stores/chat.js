import { defineStore } from 'pinia'
import {
  createSession,
  fetchSessionMessages,
  fetchSessions,
  removeSession,
  submitQuestion,
} from '../api/sessions'

function apiErrorMessage(error, fallback) {
  return error?.response?.data?.detail || error?.message || fallback
}

function normalizeMessages(messages) {
  return messages.map((item) => ({ ...item, citations: item.citations || [], pending: false }))
}

export const useChatStore = defineStore('chat', {
  state: () => ({
    sessions: [],
    currentSessionId: null,
    messages: [],
    loadingSessions: false,
    loadingMessages: false,
    creatingSession: false,
    sending: false,
    error: '',
    _loadSequence: 0,
  }),
  getters: {
    currentSession: (state) => state.sessions.find((item) => item.id === state.currentSessionId) || null,
  },
  actions: {
    async loadSessions() {
      this.loadingSessions = true
      this.error = ''
      try {
        this.sessions = await fetchSessions()
        if (this.currentSessionId && !this.sessions.some((item) => item.id === this.currentSessionId)) {
          this.currentSessionId = null
          this.messages = []
        }
        return this.sessions
      } catch (error) {
        this.error = apiErrorMessage(error, '读取历史会话失败。')
        throw error
      } finally {
        this.loadingSessions = false
      }
    },

    async openSession(sessionId) {
      if (this.sending || !sessionId) return
      const sequence = ++this._loadSequence
      this.currentSessionId = sessionId
      this.messages = []
      this.error = ''
      this.loadingMessages = true
      try {
        const messages = await fetchSessionMessages(sessionId)
        if (sequence === this._loadSequence && this.currentSessionId === sessionId) {
          this.messages = normalizeMessages(messages)
        }
      } catch (error) {
        if (sequence === this._loadSequence) {
          this.error = apiErrorMessage(error, '读取会话消息失败。')
        }
        throw error
      } finally {
        if (sequence === this._loadSequence) this.loadingMessages = false
      }
    },

    async startNewSession() {
      if (this.sending || this.creatingSession) return null
      this.creatingSession = true
      this.error = ''
      try {
        const session = await createSession('新会话')
        this.sessions = [session, ...this.sessions.filter((item) => item.id !== session.id)]
        this.currentSessionId = session.id
        this.messages = []
        this._loadSequence += 1
        return session
      } finally {
        this.creatingSession = false
      }
    },

    async sendQuestion(question) {
      const cleanQuestion = String(question || '').trim()
      if (!cleanQuestion || this.sending) return false

      this.sending = true
      this.error = ''
      let sessionId = this.currentSessionId
      const previousMessageCount = this.messages.length
      const requestStartedAt = Date.now()
      const localUserId = `local-user-${requestStartedAt}`
      const localAssistantId = `local-assistant-${requestStartedAt}`

      try {
        if (!sessionId) {
          const created = await createSession('新会话')
          sessionId = created.id
          this.currentSessionId = sessionId
          this.sessions = [created, ...this.sessions.filter((item) => item.id !== created.id)]
        }

        this.messages.push(
          {
            id: localUserId,
            role: 'user',
            content: cleanQuestion,
            citations: [],
            created_at: new Date().toISOString(),
            pending: false,
          },
          {
            id: localAssistantId,
            role: 'assistant',
            content: '',
            citations: [],
            created_at: new Date().toISOString(),
            pending: true,
          },
        )

        const result = await submitQuestion(sessionId, cleanQuestion)
        const target = this.messages.find((item) => item.id === localAssistantId)
        if (target) {
          Object.assign(target, {
            server_message_id: result.message_id || null,
            content: result.answer || '',
            citations: result.citations || [],
            citation_status: result.citation_status || null,
            status: result.status || null,
            trace_id: result.trace_id || null,
            warning: result.warning || null,
            pending: false,
            created_at: new Date().toISOString(),
          })
        }

        // A history-list refresh failure must not turn a successfully generated
        // and persisted answer into a failed chat turn.
        try {
          await this.loadSessions()
        } catch {
          this.error = '回答已生成并保存，但历史会话列表刷新失败。可以稍后重新加载。'
        }
        return true
      } catch (error) {
        // A response may be lost after the server has committed the turn. Sync
        // history before offering a retry, avoiding a duplicate local question.
        if (sessionId) {
          try {
            const persisted = await fetchSessionMessages(sessionId)
            const lastUser = persisted[persisted.length - 2]
            const lastAssistant = persisted[persisted.length - 1]
            const expectedLength = Math.min(previousMessageCount + 2, 200)
            if (
              persisted.length >= expectedLength &&
              lastUser?.role === 'user' &&
              lastUser.content === cleanQuestion &&
              lastAssistant?.role === 'assistant'
            ) {
              this.messages = normalizeMessages(persisted)
              try {
                await this.loadSessions()
              } catch {
                this.error = '本轮回答已保存，但历史会话列表刷新失败。'
              }
              return true
            }
          } catch {
            // The API may be unreachable; fall through and restore the draft.
          }
        }

        this.messages = this.messages.filter(
          (item) => item.id !== localUserId && item.id !== localAssistantId,
        )
        this.error = apiErrorMessage(error, '本次提问未能完成，请检查后端服务后重试。')
        return false
      } finally {
        this.sending = false
      }
    },

    async deleteSession(sessionId) {
      await removeSession(sessionId)
      this.sessions = this.sessions.filter((item) => item.id !== sessionId)
      if (this.currentSessionId === sessionId) {
        this.currentSessionId = null
        this.messages = []
        this._loadSequence += 1
        if (this.sessions.length) await this.openSession(this.sessions[0].id)
      }
    },

    reset() {
      this.sessions = []
      this.currentSessionId = null
      this.messages = []
      this.loadingSessions = false
      this.loadingMessages = false
      this.creatingSession = false
      this.sending = false
      this.error = ''
      this._loadSequence += 1
    },
  },
})
