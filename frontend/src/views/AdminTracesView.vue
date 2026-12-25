<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { fetchAdminTraces } from '../api/admin'

const router = useRouter()
const PAGE_SIZE = 50
const loading = ref(false)
const error = ref('')
const traces = ref([])
const offset = ref(0)
const page = computed(() => Math.floor(offset.value / PAGE_SIZE) + 1)
const hasNext = computed(() => traces.value.length === PAGE_SIZE)

function formatDate(value) {
  if (!value) return '—'
  const date = new Date(value.includes('T') ? value : `${value.replace(' ', 'T')}Z`)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

function citationLabel(status) {
  const labels = {
    verified: '已核验',
    no_evidence: '无证据',
    missing: '缺少引用',
    invalid: '引用无效',
    partial: '部分有效',
    not_required: '无需引用',
  }
  return labels[status] || '未记录'
}

function citationType(status) {
  if (status === 'verified') return 'success'
  if (status === 'no_evidence' || status === 'not_required') return 'info'
  if (status === 'missing' || status === 'invalid' || status === 'partial') return 'warning'
  return ''
}

async function loadTraces() {
  loading.value = true
  error.value = ''
  try {
    traces.value = await fetchAdminTraces(PAGE_SIZE, offset.value)
  } catch (err) {
    error.value = err?.response?.data?.detail || '无法读取问答记录，请检查管理员登录状态和后端服务。'
  } finally {
    loading.value = false
  }
}

function openTrace(row) {
  router.push({ name: 'admin-trace-detail', params: { traceId: row.id } })
}

function previousPage() {
  if (offset.value === 0 || loading.value) return
  offset.value = Math.max(0, offset.value - PAGE_SIZE)
  loadTraces()
}

function nextPage() {
  if (!hasNext.value || loading.value) return
  offset.value += PAGE_SIZE
  loadTraces()
}

onMounted(loadTraces)
</script>

<template>
  <div class="admin-page">
    <div class="admin-page-heading">
      <div>
        <div class="admin-eyebrow">QUESTION & TRACE LOGS</div>
        <h2>问答记录</h2>
        <p>查看学生提交的问题、Agent 回答摘要及工具调用情况。</p>
      </div>
      <el-button :loading="loading" @click="loadTraces">刷新记录</el-button>
    </div>

    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon class="admin-alert" />

    <section class="admin-panel">
      <div class="admin-panel-heading">
        <div>
          <h3>Agent 执行记录</h3>
          <p>按时间倒序排列；每页最多 {{ PAGE_SIZE }} 条。</p>
        </div>
        <div class="admin-page-counter">第 {{ page }} 页</div>
      </div>

      <el-skeleton v-if="loading && !traces.length" :rows="6" animated />
      <el-empty v-else-if="!traces.length && !error" description="当前没有问答执行记录" />
      <el-table v-else :data="traces" class="admin-table" v-loading="loading" @row-click="openTrace">
        <el-table-column prop="created_at" label="执行时间" width="175">
          <template #default="{ row }">{{ formatDate(row.created_at) }}</template>
        </el-table-column>
        <el-table-column prop="username" label="学生账号" width="112" />
        <el-table-column prop="user_query" label="学生问题" min-width="250" show-overflow-tooltip />
        <el-table-column prop="tool_call_count" label="工具调用" width="90" align="center" />
        <el-table-column prop="elapsed_ms" label="耗时" width="95" align="right">
          <template #default="{ row }">{{ row.elapsed_ms }} ms</template>
        </el-table-column>
        <el-table-column label="执行状态" width="95">
          <template #default="{ row }">
            <el-tag size="small" :type="row.status === 'success' ? 'success' : 'danger'">
              {{ row.status === 'success' ? '成功' : '异常' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="引用状态" width="112">
          <template #default="{ row }">
            <el-tag size="small" :type="citationType(row.citation_status)" effect="plain">
              {{ citationLabel(row.citation_status) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="90" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click.stop="openTrace(row)">查看详情</el-button>
          </template>
        </el-table-column>
      </el-table>

      <div class="admin-pagination">
        <span>当前显示 {{ traces.length }} 条记录</span>
        <div>
          <el-button size="small" :disabled="offset === 0 || loading" @click="previousPage">上一页</el-button>
          <el-button size="small" type="primary" :disabled="!hasNext || loading" @click="nextPage">下一页</el-button>
        </div>
      </div>
    </section>
  </div>
</template>
