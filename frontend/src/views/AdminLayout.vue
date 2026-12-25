<script setup>
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { useAuthStore } from '../stores/auth'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const username = computed(() => auth.user?.username || '管理员')
const pageTitle = computed(() => {
  if (['admin-documents','admin-document-detail'].includes(route.name)) return '知识库管理'
  if (route.name === 'admin-users') return '账号管理'
  if (route.name === 'admin-bad-cases') return 'Bad Case 管理'
  if (route.name === 'admin-evaluations') return '评测管理'
  if (route.name === 'admin-traces') return '问答记录'
  if (route.name === 'admin-trace-detail') return 'Trace 详情'
  return '管理概览'
})

function logout() {
  auth.logout()
  ElMessage.success('已退出登录')
  router.replace({ name: 'login' })
}
</script>

<template>
  <div class="admin-shell">
    <aside class="admin-sidebar">
      <div class="admin-brand">
        <div class="brand-mark small-mark">QA</div>
        <div class="admin-brand-copy">
          <strong>课程知识库问答 Agent</strong>
          <span>ADMIN WORKSPACE</span>
        </div>
      </div>

      <div class="admin-side-label">工作台</div>
      <nav class="admin-nav" aria-label="管理端导航">
        <RouterLink class="admin-nav-link" :class="{ active: route.name === 'admin-home' }" :to="{ name: 'admin-home' }">
          <span class="admin-nav-icon">⌂</span>
          <span>管理概览</span>
        </RouterLink>
        <RouterLink class="admin-nav-link" :class="{ active: ['admin-documents','admin-document-detail'].includes(route.name) }" :to="{ name: 'admin-documents' }">
          <span class="admin-nav-icon">▤</span>
          <span>知识库管理</span>
        </RouterLink>
        <RouterLink
          class="admin-nav-link"
          :class="{ active: ['admin-traces', 'admin-trace-detail'].includes(route.name) }"
          :to="{ name: 'admin-traces' }"
        >
          <span class="admin-nav-icon">≡</span>
          <span>问答记录</span>
        </RouterLink>
        <RouterLink class="admin-nav-link" :class="{ active: route.name === 'admin-evaluations' }" :to="{ name: 'admin-evaluations' }">
          <span class="admin-nav-icon">▥</span>
          <span>评测管理</span>
        </RouterLink>
        <RouterLink class="admin-nav-link" :class="{ active: route.name === 'admin-bad-cases' }" :to="{ name: 'admin-bad-cases' }">
          <span class="admin-nav-icon">⚑</span>
          <span>Bad Case 管理</span>
        </RouterLink>
        <RouterLink class="admin-nav-link" :class="{ active: route.name === 'admin-users' }" :to="{ name: 'admin-users' }">
          <span class="admin-nav-icon">♙</span>
          <span>账号管理</span>
        </RouterLink>
      </nav>

      <div class="admin-sidebar-note">
        <span class="admin-note-mark">i</span>
        <div>
          <strong>使用说明</strong>
          <p>可维护学生账号及教材资料，查看问答记录、评测和错误案例。</p>
        </div>
      </div>

      <div class="admin-sidebar-user">
        <div class="admin-user-avatar">{{ username.slice(0, 1).toUpperCase() }}</div>
        <div class="admin-user-copy">
          <strong>{{ username }}</strong>
          <span>管理员</span>
        </div>
        <button class="admin-logout" type="button" title="退出登录" aria-label="退出登录" @click="logout">↗</button>
      </div>
    </aside>

    <main class="admin-main">
      <header class="admin-topbar">
        <div>
          <div class="admin-topbar-kicker">COURSE QA AGENT / ADMIN</div>
          <h1>{{ pageTitle }}</h1>
        </div>
        <div class="admin-topbar-account">
          <span class="admin-account-dot"></span>
          <span>{{ username }}</span>
          <el-tag size="small" effect="plain" type="info">管理员</el-tag>
        </div>
      </header>

      <section class="admin-content">
        <RouterView />
      </section>
      <footer class="admin-footer">
        <span>Course QA Agent</span>
        <span>管理端</span>
      </footer>
    </main>
  </div>
</template>
