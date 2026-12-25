<script setup>
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { fetchAdminTrace } from '../api/admin'
import { ElMessage } from 'element-plus'
import { archiveTrace, categories, qualityError } from '../api/quality'
const caseDialog = ref(false)
const caseDraft = ref({category: 'other', reason: ''})
const caseTarget = ref('')
const savingCase = ref(false)
function openCase() {
  caseTarget.value = trace.value.id
  caseDraft.value = {category: trace.value.status === 'error' ? 'execution' : 'other', reason:''}
  caseDialog.value = true
}
async function saveCase() {
  if (!caseDraft.value.reason.trim()) { ElMessage.warning('请填写错误原因'); return }
  savingCase.value = true
  try {
    const row = await archiveTrace(caseTarget.value, caseDraft.value)
    caseDialog.value = false
    ElMessage.success('已归档案例 #' + row.id)
    router.push({name:'admin-bad-cases',query:{case:row.id}})
  } catch (err) { ElMessage.error(qualityError(err,'归档失败')) }
  finally { savingCase.value = false }
}

const route = useRoute()
const router = useRouter()
const loading = ref(false)
const error = ref('')
const trace = ref(null)
const traceId = computed(() => String(route.params.traceId || ''))

function formatDate(value) {
  if (!value) return '—'
  const date = new Date(value.includes('T') ? value : `${value.replace(' ', 'T')}Z`)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

function pretty(value) {
  try { return JSON.stringify(value ?? {}, null, 2) } catch { return String(value) }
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

async function loadTrace() {
  if (!traceId.value) return
  loading.value = true
  error.value = ''
  trace.value = null
  try {
    trace.value = await fetchAdminTrace(traceId.value)
  } catch (err) {
    error.value = err?.response?.data?.detail || '无法读取 Trace 详情。'
  } finally {
    loading.value = false
  }
}

watch(traceId, loadTrace, { immediate: true })
</script>

<template>
  <div class="admin-page">
    <div class="admin-page-heading">
      <div>
        <div class="admin-eyebrow">TRACE DETAIL</div>
        <h2>Trace 详情</h2>
        <p class="admin-id-line">记录 ID：{{ traceId }}</p>
      </div>
      <div><el-button v-if="trace" type="warning" plain @click="openCase">归档为 Bad Case</el-button>
      <el-button @click="router.push({ name: 'admin-traces' })">返回问答记录</el-button></div>
    </div>

    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon class="admin-alert" />
    <el-skeleton v-if="loading" :rows="8" animated />
    <template v-else-if="trace">
      <section class="admin-detail-grid">
        <el-card shadow="never" class="admin-detail-card">
          <div class="admin-detail-label">执行状态</div>
          <div class="admin-detail-value">
            <el-tag :type="trace.status === 'success' ? 'success' : 'danger'">
              {{ trace.status === 'success' ? '成功' : '异常' }}
            </el-tag>
          </div>
        </el-card>
        <el-card shadow="never" class="admin-detail-card">
          <div class="admin-detail-label">工具调用次数</div>
          <div class="admin-detail-value">{{ trace.tool_call_count ?? 0 }}</div>
        </el-card>
        <el-card shadow="never" class="admin-detail-card">
          <div class="admin-detail-label">执行耗时</div>
          <div class="admin-detail-value">{{ trace.elapsed_ms ?? 0 }} <small>ms</small></div>
        </el-card>
        <el-card shadow="never" class="admin-detail-card">
          <div class="admin-detail-label">引用状态</div>
          <div class="admin-detail-value">{{ citationLabel(trace.citation_status) }}</div>
        </el-card>
      </section>

      <section class="admin-panel">
        <div class="admin-panel-heading"><h3>基本信息</h3></div>
        <el-descriptions :column="2" border class="admin-descriptions">
          <el-descriptions-item label="学生账号">{{ trace.username || '—' }}</el-descriptions-item>
          <el-descriptions-item label="执行时间">{{ formatDate(trace.created_at) }}</el-descriptions-item>
          <el-descriptions-item label="Session ID">{{ trace.session_id || '—' }}</el-descriptions-item>
          <el-descriptions-item label="模型">{{ trace.model_name || '—' }}</el-descriptions-item>
          <el-descriptions-item label="Prompt Tokens">{{ trace.prompt_tokens ?? '—' }}</el-descriptions-item>
          <el-descriptions-item label="Completion Tokens">{{ trace.completion_tokens ?? '—' }}</el-descriptions-item>
          <el-descriptions-item label="Total Tokens">{{ trace.total_tokens ?? '—' }}</el-descriptions-item>
          <el-descriptions-item label="错误代码">{{ trace.error_code || '—' }}</el-descriptions-item>
        </el-descriptions>
      </section>

      <section class="admin-panel">
        <div class="admin-panel-heading"><h3>学生问题</h3></div>
        <div class="admin-text-block">{{ trace.user_query || '未记录问题内容' }}</div>
      </section>

      <section class="admin-panel">
        <div class="admin-panel-heading"><h3>Agent 最终回答</h3></div>
        <div v-if="trace.final_answer" class="admin-text-block answer-block">{{ trace.final_answer }}</div>
        <el-empty v-else description="该记录没有保存最终回答" :image-size="72" />
      </section>

      <section class="admin-panel">
        <div class="admin-panel-heading">
          <div>
            <h3>教材引用</h3>
            <p>引用信息来自该轮助手消息保存的教材元数据。</p>
          </div>
        </div>
        <el-empty v-if="!trace.citations?.length" description="该轮问答没有保存教材引用" :image-size="72" />
        <div v-else class="admin-citation-list">
          <article v-for="(citation, index) in trace.citations" :key="citation.evidence_id || index" class="admin-citation-item">
            <div class="admin-citation-index">{{ citation.evidence_id || `E${citation.index || index + 1}` }}</div>
            <div class="admin-citation-copy">
              <strong>{{ citation.source_title || '教材来源' }}</strong>
              <span>
                <template v-if="citation.chapter_no">第 {{ citation.chapter_no }} 章</template>
                {{ citation.chapter_title || '' }}
                <template v-if="citation.section_title"> · {{ citation.section_title }}</template>
              </span>
              <small>
                印刷页码：{{ citation.printed_pages?.length ? citation.printed_pages.join('、') : '未记录' }}
                <template v-if="citation.asset_no"> · 图表：{{ citation.asset_no }}</template>
              </small>
            </div>
          </article>
        </div>
      </section>

      <section class="admin-panel">
        <div class="admin-panel-heading">
          <div>
            <h3>工具调用 Trace</h3>
            <p>展示后端保存的工具调用摘要，不包含隐藏思维链或完整提示词。</p>
          </div>
        </div>
        <el-empty v-if="!trace.steps?.length" description="该轮问答没有记录工具调用" :image-size="72" />
        <el-collapse v-else class="admin-trace-steps">
          <el-collapse-item v-for="(step, index) in trace.steps" :key="step.tool_call_id || index" :name="String(index)">
            <template #title>
              <div class="admin-step-title">
                <strong>{{ step.tool_name || 'unknown' }}</strong>
                <el-tag size="small" :type="step.ok ? 'success' : 'danger'" effect="plain">
                  {{ step.ok ? '成功' : '失败' }}
                </el-tag>
                <span>第 {{ step.round ?? '—' }} 轮</span>
                <span>{{ step.duration_ms ?? '—' }} ms</span>
              </div>
            </template>
            <div class="admin-step-body">
              <div>
                <strong>输入摘要</strong>
                <pre>{{ pretty(step.arguments_summary) }}</pre>
              </div>
              <div>
                <strong>输出摘要</strong>
                <pre>{{ pretty(step.result_summary) }}</pre>
              </div>
              <div v-if="step.error_code">
                <strong>错误代码</strong>
                <pre>{{ step.error_code }}</pre>
              </div>
              <div v-if="step.evidence_ids?.length">
                <strong>证据编号</strong>
                <pre>{{ pretty(step.evidence_ids) }}</pre>
              </div>
            </div>
          </el-collapse-item>
        </el-collapse>
      </section>
    </template>
    <el-dialog v-model="caseDialog" title="归档问答案例" width="min(560px, 94vw)" :close-on-click-modal="false">
      <el-form label-position="top">
        <el-form-item label="错误类别"><el-select v-model="caseDraft.category"><el-option v-for="(label,key) in categories" :key="key" :label="label" :value="key" /></el-select></el-form-item>
        <el-form-item label="错误原因"><el-input type="textarea" v-model="caseDraft.reason" :rows="4" maxlength="4000" show-word-limit /></el-form-item>
      </el-form>
      <template #footer><el-button :disabled="savingCase" @click="caseDialog=false">取消</el-button><el-button :loading="savingCase" type="primary" @click="saveCase">归档</el-button></template>
    </el-dialog>
  </div>
</template>
