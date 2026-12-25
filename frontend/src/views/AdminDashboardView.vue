<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { fetchAdminTraces } from '../api/admin'

const router = useRouter()
const loading = ref(false)
const error = ref('')
const traces = ref([])
const recentLimit = 10

const successCount = computed(() => traces.value.filter((item) => item.status === 'success').length)
const errorCount = computed(() => traces.value.filter((item) => item.status !== 'success').length)
const verifiedCount = computed(() => traces.value.filter((item) => item.citation_status === 'verified').length)

function formatDate(value) {
  if (!value) return '—'
  const date = new Date(value.includes('T') ? value : `${value.replace(' ', 'T')}Z`)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

function statusType(status) {
  return status === 'success' ? 'success' : 'danger'
}

async function loadOverview() {
  loading.value = true
  error.value = ''
  try {
    traces.value = await fetchAdminTraces(recentLimit, 0)
  } catch (err) {
    error.value = err?.response?.data?.detail || '暂时无法读取问答执行记录。'
  } finally {
    loading.value = false
  }
}

function openTrace(row) {
  router.push({ name: 'admin-trace-detail', params: { traceId: row.id } })
}

onMounted(loadOverview)
</script>

<template>
  <div class="admin-page">
    <div class="admin-page-heading">
      <div>
        <div class="admin-eyebrow">OVERVIEW</div>
        <h2>系统运行概览</h2>
        <p>查看最近的课程问答执行情况与 Agent 运行记录。</p>
      </div>
      <el-button :loading="loading" @click="loadOverview">刷新数据</el-button>
    </div>

    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon class="admin-alert" />

    <div class="admin-stat-grid">
      <el-card shadow="never" class="admin-stat-card">
        <div class="admin-stat-label">最近执行记录</div>
        <div class="admin-stat-value">{{ traces.length }}</div>
        <div class="admin-stat-note">当前展示最近 {{ recentLimit }} 条以内</div>
      </el-card>
      <el-card shadow="never" class="admin-stat-card">
        <div class="admin-stat-label">成功执行</div>
        <div class="admin-stat-value success-text">{{ successCount }}</div>
        <div class="admin-stat-note">在当前加载记录中</div>
      </el-card>
      <el-card shadow="never" class="admin-stat-card">
        <div class="admin-stat-label">异常执行</div>
        <div class="admin-stat-value danger-text">{{ errorCount }}</div>
        <div class="admin-stat-note">在当前加载记录中</div>
      </el-card>
      <el-card shadow="never" class="admin-stat-card">
        <div class="admin-stat-label">引用状态已核验</div>
        <div class="admin-stat-value">{{ verifiedCount }}</div>
        <div class="admin-stat-note">citation_status = verified</div>
      </el-card>
    </div>

    <section class="admin-panel">
      <div class="admin-panel-heading">
        <div>
          <h3>最近问答执行</h3>
          <p>以下数据来自最近 {{ recentLimit }} 条 Trace，不代表系统累计总量。</p>
        </div>
        <el-button link type="primary" @click="router.push({ name: 'admin-traces' })">查看全部记录</el-button>
      </div>

      <el-skeleton v-if="loading && !traces.length" :rows="4" animated />
      <el-empty v-else-if="!traces.length && !error" description="暂时没有问答执行记录" />
      <el-table v-else :data="traces" class="admin-table" @row-click="openTrace">
        <el-table-column prop="created_at" label="时间" width="175">
          <template #default="{ row }">{{ formatDate(row.created_at) }}</template>
        </el-table-column>
        <el-table-column prop="username" label="学生账号" width="120" />
        <el-table-column prop="user_query" label="学生问题" min-width="260" show-overflow-tooltip />
        <el-table-column prop="tool_call_count" label="工具调用" width="95" align="center" />
        <el-table-column prop="elapsed_ms" label="耗时" width="100" align="right">
          <template #default="{ row }">{{ row.elapsed_ms }} ms</template>
        </el-table-column>
        <el-table-column label="状态" width="95">
          <template #default="{ row }">
            <el-tag size="small" :type="statusType(row.status)" effect="light">
              {{ row.status === 'success' ? '成功' : '异常' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="详情" width="80" align="center">
          <template #default><span class="admin-row-link">查看</span></template>
        </el-table-column>
      </el-table>
    </section>

    <div class="admin-scope-note">
      <strong>功能范围说明</strong>
      <span>教材上传、人工校对、审核和索引发布请进入知识库管理。</span>
      <el-button link type="primary" style="align-self:flex-start" @click="router.push({name: 'admin-documents'})">进入知识库管理</el-button>
    </div>
  </div>
</template>
