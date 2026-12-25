<script setup>
import { computed, nextTick, onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useAuthStore } from '../stores/auth'
import { useChatStore } from '../stores/chat'
import { renderMarkdown } from '../utils/markdown'
import CitationVisuals from '../components/CitationVisuals.vue'

const router = useRouter()
const auth = useAuthStore()
const chat = useChatStore()
const draft = ref('')
const composer = ref(null)
const messageList = ref(null)
const mobileSidebarOpen = ref(false)

const userInitial = computed(() => (auth.user?.username || 'S').slice(0, 1).toUpperCase())
const currentTitle = computed(() => chat.currentSession?.title || '新建课程问答')
const canSend = computed(() => Boolean(draft.value.trim()) && !chat.sending && draft.value.trim().length <= 2000)

const suggestions = [
  '什么是软件危机？它有哪些典型表现？',
  '软件生命周期通常包括哪些阶段？',
  '数据流图的四种基本符号分别是什么？',
]

function formatTime(value) {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return String(value)
  return date.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
}

function citationPages(citation) {
  const rawPages = Array.isArray(citation?.printed_pages) ? citation.printed_pages : []
  const pages = [...new Set(rawPages.map(Number).filter((page) => Number.isInteger(page) && page > 0))]
  if (pages.length) {
    const contiguous = pages.every((page, index) => index === 0 || page === pages[index - 1] + 1)
    if (pages.length === 1) return `印刷页 ${pages[0]}`
    return contiguous
      ? `印刷页 ${pages[0]}–${pages[pages.length - 1]}`
      : `印刷页 ${pages.join('、')}`
  }
  const start = Number(citation?.printed_page_start)
  const end = Number(citation?.printed_page_end || citation?.printed_page_start)
  if (Number.isInteger(start) && start > 0) {
    return start === end ? `印刷页 ${start}` : `印刷页 ${start}–${end}`
  }
  return '印刷页码未记录'
}

function citationHeading(citation, index) {
  const parts = []
  if (citation?.source_title) parts.push(`《${citation.source_title}》`)
  if (citation?.chapter_no !== null && citation?.chapter_no !== undefined) {
    parts.push(`第${citation.chapter_no}章${citation.chapter_title ? ` ${citation.chapter_title}` : ''}`)
  }
  if (citation?.section_id || citation?.section_title) {
    parts.push([citation.section_id, citation.section_title].filter(Boolean).join(' '))
  }
  if (citation?.asset_no) parts.push(citation.asset_no)
  return parts.join(' · ') || citation?.label?.replace(/^【\d+】/, '').replace(/[。.]$/, '') || `教材引用 ${index + 1}`
}

function citationExtra(citation) {
  return citation?.source_author ? `作者：${citation.source_author}` : ''
}

function citationStatusText(status) {
  const labels = {
    verified: '引用已核验',
    partial: '部分引用已核验',
    no_evidence: '未找到可用教材证据',
    missing: '缺少有效引用',
    invalid: '引用无效',
    untraceable: '出处信息不完整',
    not_required: '本次回答无需教材引用',
  }
  return labels[status] || ''
}

function citationNotice(message) {
  if (message?.role !== 'assistant' || message.pending || message.failed || message.citations?.length) return ''
  const notices = {
    no_evidence: '当前已发布的知识库中未找到可核验的教材依据。',
    missing: '本次回答未能建立有效的答案—教材证据关系，请谨慎参考。',
    invalid: '本次回答未能提供有效的教材引用，请谨慎参考。',
    untraceable: '检索结果缺少完整的教材出处信息，因此未展示引用。',
    partial: '部分引用未能核验，当前没有可展示的有效教材出处。',
    not_required: '本次回答未调用教材检索工具，因此未附教材引用。',
    verified: '引用状态与引用列表不一致，当前没有可展示的教材出处。',
  }
  return notices[message.citation_status] || '本条回答暂无可展示的教材引用信息。'
}

function renderAnswer(content) {
  return renderMarkdown(content)
}

async function scrollToBottom() {
  await nextTick()
  if (messageList.value) messageList.value.scrollTop = messageList.value.scrollHeight
}

async function loadWorkspace() {
  try {
    await chat.loadSessions()
    if (chat.sessions.length) await chat.openSession(chat.sessions[0].id)
  } catch {
    // The store retains the API error for display.
  }
}

async function startNew() {
  if (chat.sending) return
  try {
    await chat.startNewSession()
    mobileSidebarOpen.value = false
    await scrollToBottom()
    composer.value?.focus()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '创建会话失败。')
  }
}

async function openSession(session) {
  if (chat.sending || session.id === chat.currentSessionId) return
  try {
    await chat.openSession(session.id)
    mobileSidebarOpen.value = false
    await scrollToBottom()
  } catch {
    // Store error is displayed in the workspace.
  }
}

async function deleteSession(session, event) {
  event?.stopPropagation?.()
  if (chat.sending) return
  try {
    await ElMessageBox.confirm(
      `确定删除“${session.title || '新会话'}”吗？删除后，该会话中的问答记录也会一并删除。`,
      '删除会话',
      { confirmButtonText: '删除', cancelButtonText: '取消', type: 'warning' },
    )
    await chat.deleteSession(session.id)
    ElMessage.success('会话已删除')
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') ElMessage.error(error?.response?.data?.detail || '删除会话失败。')
  }
}

async function send() {
  const question = draft.value.trim()
  if (!question || !canSend.value) return
  draft.value = ''
  const succeeded = await chat.sendQuestion(question)
  if (!succeeded) draft.value = question
  await scrollToBottom()
}

function useSuggestion(question) {
  draft.value = question
  composer.value?.focus()
}

function onComposerKeydown(event) {
  // Enter sends; Shift+Enter inserts a newline. Do not intercept IME confirmation.
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
    event.preventDefault()
    send()
  }
}

function logout() {
  auth.logout()
  chat.reset()
  router.replace({ name: 'login' })
}

function handleResize() {
  if (window.innerWidth > 820) mobileSidebarOpen.value = false
}

watch(() => chat.messages.length, scrollToBottom)
onMounted(() => {
  loadWorkspace()
  window.addEventListener('resize', handleResize)
})
onBeforeUnmount(() => window.removeEventListener('resize', handleResize))
</script>

<template>
  <main class="workspace-shell">
    <div v-if="mobileSidebarOpen" class="mobile-scrim" @click="mobileSidebarOpen = false"></div>

    <aside class="workspace-sidebar" :class="{ 'is-open': mobileSidebarOpen }">
      <div class="sidebar-brand">
        <div class="brand-mark small-mark">QA</div>
        <div class="sidebar-brand-copy">
          <strong>课程知识库问答</strong>
          <span>SOFTWARE ENGINEERING</span>
        </div>
        <button class="mobile-close" aria-label="关闭侧边栏" @click="mobileSidebarOpen = false">×</button>
      </div>

      <button class="new-chat-button" :disabled="chat.sending || chat.creatingSession" @click="startNew">
        <span class="new-chat-plus">＋</span>
        <span>新建会话</span>
      </button>

      <div class="history-heading">
        <span>历史会话</span>
        <span class="history-count">{{ chat.sessions.length }}</span>
      </div>

      <div class="history-list">
        <div v-if="chat.loadingSessions" class="history-placeholder">正在读取会话…</div>
        <div v-else-if="!chat.sessions.length" class="history-placeholder">暂无历史会话</div>
        <div
          v-for="session in chat.sessions"
          :key="session.id"
          class="history-item"
          :class="{ active: session.id === chat.currentSessionId }"
        >
          <button
            type="button"
            class="history-open"
            :disabled="chat.sending || session.id === chat.currentSessionId"
            @click="openSession(session)"
          >
            <span class="history-item-icon">◷</span>
            <span class="history-item-copy">
              <strong>{{ session.title || '新会话' }}</strong>
              <small>{{ session.last_message || formatTime(session.updated_at) }}</small>
            </span>
          </button>
          <button
            type="button"
            class="history-delete"
            :disabled="chat.sending"
            :aria-label="`删除会话：${session.title || '新会话'}`"
            title="删除会话"
            @click.stop="deleteSession(session, $event)"
          >×</button>
        </div>
      </div>

      <div class="sidebar-bottom">
        <div class="source-note">
          <div class="source-note-icon">▤</div>
          <div>
            <strong>使用说明</strong>
            <span>教材问答、多轮追问</span>
            <small>查看教材引用及原图。</small>
          </div>
        </div>
        <div class="sidebar-user">
          <div class="user-avatar">{{ userInitial }}</div>
          <div class="sidebar-user-copy">
            <strong>{{ auth.user?.username }}</strong>
            <span>学生账号</span>
          </div>
          <button class="logout-button" title="退出登录" @click="logout">↗</button>
        </div>
      </div>
    </aside>

    <section class="workspace-main">
      <header class="workspace-topbar">
        <div class="topbar-left">
          <button class="mobile-menu" aria-label="打开会话列表" @click="mobileSidebarOpen = true">☰</button>
          <div>
            <div class="topbar-kicker">STUDENT WORKSPACE</div>
            <h1>{{ currentTitle }}</h1>
          </div>
        </div>
        <div class="topbar-right">
          <span class="connection-indicator"><i></i>课程问答</span>
          <div class="topbar-divider"></div>
          <div class="topbar-account">{{ auth.user?.username }}</div>
        </div>
      </header>

      <div class="chat-scroll-area" ref="messageList">
        <div v-if="chat.error" class="workspace-error">
          <span>{{ chat.error }}</span>
          <button @click="chat.error = ''">×</button>
        </div>

        <div v-if="chat.loadingMessages" class="loading-history">
          <span class="inline-spinner"></span>
          正在读取会话记录…
        </div>

        <section v-else-if="!chat.messages.length" class="welcome-panel">
          <div class="welcome-emblem"><span>QA</span><i></i></div>
          <div class="welcome-eyebrow">YOUR TEXTBOOK STUDY ASSISTANT</div>
          <h2>你好，{{ auth.user?.username }}。</h2>
          <p class="welcome-description">关于软件工程课程，你想从哪里开始？</p>
          <div class="welcome-source">
            <span class="welcome-source-mark">▤</span>
            <span>知识来源：<strong>《软件工程导论（第6版）》</strong></span>
            <span class="source-range">第1-6章</span>
          </div>
          <div class="suggestion-heading">你可以这样提问</div>
          <div class="suggestion-grid">
            <button v-for="question in suggestions" :key="question" class="suggestion-card" @click="useSuggestion(question)">
              <span>{{ question }}</span>
              <i>↗</i>
            </button>
          </div>
        </section>

        <section v-else class="conversation-thread">
          <div class="thread-intro">
            <span class="thread-line"></span>
            <span>本次对话</span>
            <span class="thread-line"></span>
          </div>

          <article
            v-for="message in chat.messages"
            :key="message.id"
            class="message-row"
            :class="message.role === 'user' ? 'is-user' : 'is-assistant'"
          >
            <div v-if="message.role === 'assistant'" class="message-avatar assistant-avatar">QA</div>
            <div class="message-column">
              <div class="message-meta">
                <strong>{{ message.role === 'user' ? '我' : '课程问答 Agent' }}</strong>
                <time>{{ formatTime(message.created_at) }}</time>
                <span v-if="message.citation_status" class="citation-status" :class="`status-${message.citation_status}`">
                  {{ citationStatusText(message.citation_status) }}
                </span>
              </div>
              <div class="message-bubble" :class="{ 'user-bubble': message.role === 'user', 'assistant-bubble': message.role === 'assistant', 'failed-bubble': message.failed }">
                <div v-if="message.pending" class="thinking-state">
                  <span class="thinking-dots"><i></i><i></i><i></i></span>
                  <span>正在检索教材并组织回答…</span>
                </div>
                <div
                  v-else-if="message.role === 'assistant'"
                  class="message-content markdown-body"
                  v-html="renderAnswer(message.content)"
                ></div>
                <div v-else class="message-content">{{ message.content }}</div>
              </div>

              <div v-if="message.warning" class="message-warning">{{ message.warning }}</div>

              <div
                v-if="citationNotice(message)"
                class="citation-notice"
                :class="`citation-notice-${message.citation_status || 'unknown'}`"
              >
                <span class="citation-notice-mark">i</span>
                <span>{{ citationNotice(message) }}</span>
              </div>

              <div v-if="message.role === 'assistant' && message.citations?.length" class="citation-section">
                <div class="citation-heading-row">
                  <div class="citation-heading-icon">⌁</div>
                  <strong>教材依据</strong>
                  <span>{{ message.citations.length }} 条引用</span>
                </div>
                <div class="citation-list">
                  <div v-for="(citation, index) in message.citations" :key="citation.evidence_id || citation.chunk_id || index" class="citation-card">
                    <div class="citation-index">{{ citation.index || index + 1 }}</div>
                    <div class="citation-copy">
                      <strong>{{ citationHeading(citation, index) }}</strong>
                      <span v-if="citationExtra(citation)">{{ citationExtra(citation) }}</span>
                    </div>
                    <div class="citation-page">{{ citationPages(citation) }}</div>
                  </div>
                </div>
              </div>
              <CitationVisuals
                v-if="message.role === 'assistant' && !message.pending && message.citations?.length && (message.server_message_id || Number.isInteger(message.id))"
                :session-id="chat.currentSessionId"
                :message-id="message.server_message_id || message.id"
                :citations="message.citations"
                :citation-heading="citationHeading"
                :citation-pages="citationPages"
              />
            </div>
            <div v-if="message.role === 'user'" class="message-avatar user-message-avatar">{{ userInitial }}</div>
          </article>
        </section>
      </div>

      <footer class="composer-area">
        <div class="composer-box" :class="{ 'is-disabled': chat.sending }">
          <el-input
            ref="composer"
            v-model="draft"
            type="textarea"
            :autosize="{ minRows: 1, maxRows: 5 }"
            maxlength="2000"
            resize="none"
            placeholder="输入你想了解的软件工程问题…"
            :disabled="chat.sending"
            @keydown="onComposerKeydown"
          />
          <div class="composer-toolbar">
            <div class="composer-hint">Enter 发送 · Shift + Enter 换行</div>
            <div class="composer-actions">
              <span class="char-count" :class="{ 'near-limit': draft.length > 1800 }">{{ draft.length }}/2000</span>
              <el-button class="send-button" type="primary" :disabled="!canSend" :loading="chat.sending" @click="send">
                发送 <span aria-hidden="true">↑</span>
              </el-button>
            </div>
          </div>
        </div>
        <div class="composer-disclaimer">回答由 AI 生成，请结合教材原文核对；引用页码以教材印刷页码为准。</div>
      </footer>
    </section>
  </main>
</template>
