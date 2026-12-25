<script setup>
import { computed, onMounted } from 'vue'
import { useSystemStore } from '../stores/system'

const system = useSystemStore()
const apiReady = computed(() => system.health?.status === 'ok')
const databaseStatus = computed(() => system.health?.database?.status || 'unknown')

onMounted(() => system.checkHealth())
</script>

<template>
  <main class="page-shell">
    <header class="topbar">
      <div class="brand-mark">QA</div>
      <div>
        <p class="eyebrow">SOFTWARE ENGINEERING · COURSE ASSISTANT</p>
        <h1>课程知识库问答 Agent</h1>
      </div>
      <el-tag effect="plain" type="info">课程问答平台</el-tag>
    </header>

    <section class="intro-card">
      <div>
        <p class="eyebrow">SYSTEM WORKSPACE</p>
        <h2>前后端基础环境</h2>
        <p class="description">
          当前页面用于验证 Vue 3 前端与 FastAPI 后端的通信，以及 SQLite V1.1 数据库连接状态。
          学生问答和管理功能将在后续步骤接入。
        </p>
      </div>
      <div class="intro-mark" aria-hidden="true">⌘</div>
    </section>

    <section class="status-grid">
      <el-card shadow="never" class="status-card">
        <div class="card-heading">
          <span class="status-dot" :class="apiReady ? 'is-ready' : 'is-waiting'"></span>
          <span>FastAPI 后端</span>
        </div>
        <h3>{{ apiReady ? '连接正常' : (system.error ? '连接失败' : '检查中') }}</h3>
        <p>{{ system.error || 'GET /api/health' }}</p>
      </el-card>

      <el-card shadow="never" class="status-card">
        <div class="card-heading">
          <span class="status-dot" :class="databaseStatus === 'ready' ? 'is-ready' : 'is-waiting'"></span>
          <span>SQLite 数据库</span>
        </div>
        <h3>{{ databaseStatus === 'ready' ? 'V1.1 已就绪' : databaseStatus }}</h3>
        <p v-if="system.health?.database?.user_version !== null && system.health?.database?.user_version !== undefined">
          user_version = {{ system.health.database.user_version }}
        </p>
        <p v-else>尚未检测到已配置的数据库文件</p>
      </el-card>

      <el-card shadow="never" class="status-card">
        <div class="card-heading">
          <span class="status-dot is-neutral"></span>
          <span>Agent 服务</span>
        </div>
        <h3>尚未接入</h3>
        <p>将在 5.2 后端接口开发中接入现有 ConversationAgent。</p>
      </el-card>
    </section>

    <section class="action-row">
      <div>
        <h2>环境检查</h2>
        <p>此步骤不会加载 BGE-M3、访问 DeepSeek API 或修改 ChromaDB。</p>
      </div>
      <el-button type="primary" :loading="system.loading" @click="system.checkHealth">
        重新检查
      </el-button>
    </section>

    <footer>
      <span>Course QA Agent</span>
      <span v-if="system.checkedAt">最近检查：{{ system.checkedAt.toLocaleTimeString() }}</span>
      <span v-else>等待首次检查</span>
    </footer>
  </main>
</template>
