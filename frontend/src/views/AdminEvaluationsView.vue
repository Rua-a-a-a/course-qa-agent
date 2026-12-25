<script setup>
import { computed, onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { listEvaluationRuns, fetchEvaluationRun, startEvaluation, downloadEvaluationReport } from '../api/evaluations'

import { categories, verdicts, getReviews, putReview, exportReviews, qualityError, listRegressions } from '../api/quality'

const reviews = ref({})
const archived = ref({})
const reviewError = ref('')
const reviewDialog = ref(false)
const reviewDraft = ref({})
const reviewTarget = ref(null)
const savingReview = ref(false)
const exportingReview = ref(false)
const reviewReady = ref(false)
let reviewSeq = 0
async function loadReviews() {
  const seq = ++reviewSeq
  reviews.value = {}; archived.value = {}; reviewReady.value = false; reviewError.value = ''
  const run = selected.value
  if (!run || run.status === 'running') return
  try {
    const data = await getReviews(run.id)
    if (seq === reviewSeq) {
      reviews.value = data.reviews; archived.value = data.bad_cases; reviewReady.value = true
    }
  } catch (err) {
    if (seq === reviewSeq) reviewError.value = qualityError(err, '人工复核记录读取失败')
  }
}
function editReview(row) {
  reviewTarget.value = { run: selected.value.id, caseId: row.case_id, question: row.question }
  const old = reviews.value[row.case_id]
  reviewDraft.value = { verdict: old?.verdict || 'pending', category: old?.category || null, notes: old?.notes || '' }
  reviewDialog.value = true
}
async function saveReview() {
  const target = reviewTarget.value
  if (!target || savingReview.value) return
  const draft = { ...reviewDraft.value, notes: reviewDraft.value.notes.trim() }
  if (['partial','fail'].includes(draft.verdict) && (!draft.category || !draft.notes)) {
    ElMessage.warning('请填写错误类别和原因'); return
  }
  savingReview.value = true
  try {
    const data = await putReview(target.run, target.caseId, draft)
    if (selected.value?.id === target.run) { reviews.value = data.reviews; archived.value = data.bad_cases }
    reviewDialog.value = false; ElMessage.success('复核已保存')
  } catch (err) { ElMessage.error(qualityError(err, '保存复核失败')) }
  finally { savingReview.value = false }
}
async function downloadReviews() {
  if (!selected.value || exportingReview.value) return
  exportingReview.value = true
  try { await exportReviews(selected.value.id) }
  catch { ElMessage.error('人工复核导出失败') }
  finally { exportingReview.value = false }
}

const scope = ref('smoke')
const regressionSamples=ref([])
const regressionId=ref(null)
const regressionLoading=ref(false)
const chosenRegression=computed(()=>regressionSamples.value.find(s=>s.bad_case_id===regressionId.value))
async function loadRegressionSamples(){
  regressionLoading.value=true
  try{
    regressionSamples.value=await listRegressions()
    if(!regressionSamples.value.some(s=>s.bad_case_id===regressionId.value&&s.source_status==='resolved')) regressionId.value=null
  }catch(err){ElMessage.error(qualityError(err,'回归样本读取失败'))}
  finally{regressionLoading.value=false}
}
watch(scope,v=>{if(v==='regression')loadRegressionSamples()})
const runs = ref([])
const selected = ref(null)
const active = ref(null)
const busy = ref(false)
const starting = ref(false)
const downloading = ref('')
const error = ref('')
const page = ref(1)
const total = ref(0)
const PAGE_SIZE = 20
let timer
let disposed = false
const summary = computed(() => selected.value?.summary)
const statusLabels = { running: '运行中', completed: '已结束', failed: '失败', interrupted: '已中断' }
const statusTypes = { running: 'warning', completed: 'success', failed: 'danger', interrupted: 'info' }
const reportLabels = { jsonl: '原始 JSONL', csv: '明细 CSV', summary: '汇总 JSON', review: '人工复核 CSV', markdown: '汇总 Markdown' }
const percent = value => value == null ? '—' : (value * 100).toFixed(1) + '%'
const date = value => value ? new Date(value).toLocaleString() : '—'
const scopeText = value => ({smoke:'冒烟评测 (Q01)',full:'完整评测 (20题)',regression:'正式回归 (1题)',regression_test:'验收回归 (1题)'})[value] || value
const errorText = (err, fallback) => typeof err?.response?.data?.detail === 'string' ? err.response.data.detail : fallback

function schedule() {
  clearTimeout(timer)
  if (!disposed && (active.value || error.value)) timer = setTimeout(refresh, 2000)
}

async function refresh(preferredId) {
  if (busy.value || disposed) return
  busy.value = true
  error.value = ''
  try {
    const result = await listEvaluationRuns(PAGE_SIZE, (page.value - 1) * PAGE_SIZE)
    if (disposed) return
    runs.value = result.items
    total.value = result.total
    active.value = result.active
    const id = typeof preferredId === 'string' ? preferredId : selected.value?.id || result.active || result.items[0]?.id
    if (id) {
      const detail = await fetchEvaluationRun(id)
      if (!disposed) selected.value = detail
    }
  } catch (err) {
    error.value = errorText(err, '无法读取评测记录，请检查登录状态及后端服务。')
  } finally {
    busy.value = false
    schedule()
  }
}

async function start() {
  if (starting.value || active.value || busy.value) return
  clearTimeout(timer)
  const choice = scope.value
  const sample = choice==='regression' ? chosenRegression.value : null
  if(choice==='regression' && (!sample || sample.source_status!=='resolved')) { ElMessage.warning('请选择已处理的回归样本');return }
  const runScope=sample ? (sample.sample_type==='test'?'regression_test':'regression') : choice
  starting.value = true
  try {
    await ElMessageBox.confirm(
      sample ? '将执行所选回归样本 BC'+sample.bad_case_id+'（'+(sample.sample_type==='test'?'验收测试':'正式回归')+'），调用真实模型并可能产生 API 费用。' : choice === 'smoke' ? '将执行冻结评测集 Q01，调用真实模型并可能产生 API 费用。运行期间问答和知识库发布等操作将暂停。' : '将执行冻结评测集全部 20 题（每题可能含多次模型调用），可能产生 API 费用并占用较长时间。运行期间问答和知识库发布等操作将暂停。',
      '确认启动评测', { type: 'warning', confirmButtonText: '确认执行', cancelButtonText: '取消' }
    )
    if (disposed) return
    const run = await startEvaluation(runScope,sample?.bad_case_id)
    active.value = run.id
    page.value = 1
    // If an earlier poll is still running, the next poll will load the new selection.
    selected.value = { ...run, rows: [], reports: [] }
    await refresh(run.id)
    schedule()
    ElMessage.success('评测已启动')
  } catch (err) {
    if (err !== 'cancel' && err !== 'close') {
      ElMessage.error(errorText(err, '启动评测失败'))
      await refresh()
    }
  } finally {
    starting.value = false
    schedule()
  }
}

async function open(row) { await refresh(row.id) }
function changePage(value) { page.value = value; refresh() }
async function download(kind) {
  if (!selected.value || downloading.value) return
  downloading.value = kind
  try { await downloadEvaluationReport(selected.value.id, kind) }
  catch { ElMessage.error('报告下载失败，请刷新记录后重试。') }
  finally { downloading.value = '' }
}
watch(() => [selected.value?.id, selected.value?.status].join(":"), loadReviews)
onMounted(refresh)
onBeforeUnmount(() => { disposed = true; clearTimeout(timer) })
</script>

<template>
  <div class="admin-page">
    <div class="admin-page-heading">
      <div><h2>评测管理</h2><p>使用冻结的 V1.1 评测集执行 Agent 端到端评测，查看自动指标并导出人工复核材料。</p></div>
      <el-button :loading="busy" :disabled="starting" @click="refresh()">刷新记录</el-button>
    </div>
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <section class="admin-panel">
      <div class="admin-panel-heading"><div><h3>启动评测</h3><p>评测将使用当前已发布的知识库与模型配置；不会修改评测集。</p></div></div>
      <div class="eval-actions">
        <el-radio-group v-model="scope" :disabled="starting || !!active">
          <el-radio-button value="smoke">冒烟评测 · 1题</el-radio-button>
          <el-radio-button value="full">完整评测 · 20题</el-radio-button>
          <el-radio-button value="regression">Bad Case 回归 · 1题</el-radio-button>
        </el-radio-group>
        <el-select v-if="scope==='regression'" v-model="regressionId" placeholder="选择回归样本" style="width:340px" :loading="regressionLoading" :disabled="starting || !!active">
          <el-option v-for="sample in regressionSamples" :key="sample.bad_case_id" :value="sample.bad_case_id" :disabled="sample.source_status!=='resolved'" :label="'BC'+sample.bad_case_id+' · '+(sample.sample_type==='test'?'验收测试':'正式回归')+' · '+sample.case.original_question"/>
        </el-select>
        <el-button v-if="scope==='regression'" :loading="regressionLoading" @click="loadRegressionSamples">刷新样本</el-button>
        <el-button type="primary" :disabled="!!active || busy || (scope==='regression' && !chosenRegression)" :loading="starting" @click="start">启动评测</el-button>
      </div>
      <p v-if="scope==='regression'" class="eval-note">仅运行所选样本，不修改原20题冻结评测集；验收回归不计入正式结果。</p>
      <p v-if="active" class="eval-note">当前有任务运行中，评测可在离开页面后继续。</p>
      <p v-else class="eval-note">启动前需要确认真实 API 调用费用。</p>
    </section>
    <section class="admin-panel">
      <div class="admin-panel-heading"><div><h3>评测历史</h3><p>此页面启动的任务及执行状态。</p></div></div>
      <el-empty v-if="!runs.length" description="暂无网页评测记录" />
      <el-table v-else :data="runs" row-key="id" highlight-current-row @row-click="open">
        <el-table-column label="开始时间" min-width="175"><template #default="{ row }">{{ date(row.created_at) }}</template></el-table-column>
        <el-table-column label="范围" min-width="145"><template #default="{ row }">{{ scopeText(row.scope) }}<span v-if="row.bad_case_id"> · BC{{row.bad_case_id}}</span></template></el-table-column>
        <el-table-column label="任务状态" width="105"><template #default="{ row }"><el-tag :type="statusTypes[row.status]">{{ statusLabels[row.status] || row.status }}</el-tag></template></el-table-column>
        <el-table-column label="已执行" width="100"><template #default="{ row }">{{ row.progress }}/{{ row.total }}</template></el-table-column>
        <el-table-column label="操作" width="90"><template #default="{ row }"><el-button link type="primary" @click.stop="open(row)">查看</el-button></template></el-table-column>
      </el-table>
      <el-pagination v-if="total > PAGE_SIZE" :current-page="page" :page-size="PAGE_SIZE" :total="total" :disabled="busy" layout="prev, pager, next" @current-change="changePage" />
    </section>
    <section v-if="selected" class="admin-panel">
      <div class="admin-panel-heading">
        <div><h3>评测详情 · {{ scopeText(selected.scope) }}<span v-if="selected.bad_case_id"> · BC{{ selected.bad_case_id }}</span></h3><p>{{ date(selected.created_at) }} · {{ selected.id }}</p></div>
        <el-tag :type="statusTypes[selected.status]">{{ statusLabels[selected.status] }}</el-tag>
      </div>
      <el-progress :percentage="Math.round(selected.progress / Math.max(1,selected.total) * 100)" />
      <p class="eval-note">已执行 {{ selected.progress }} / {{ selected.total }} 题（包含执行异常的题目）</p>
      <el-alert v-if="selected.error" :title="selected.error" type="warning" :closable="false" show-icon />
      <template v-if="summary">
        <div class="eval-metrics">
          <div><small>预期工具通过率</small><strong>{{ percent(summary.expected_tool_pass_rate) }}</strong></div>
          <div><small>引用核验率</small><strong>{{ percent(summary.citation_verified_rate) }}</strong></div>
          <div><small>执行异常题数</small><strong>{{ summary.execution_error_cases }}</strong></div>
          <div><small>平均响应时间</small><strong>{{ summary.mean_response_ms == null ? '—' : (summary.mean_response_ms / 1000).toFixed(2) + 's' }}</strong></div>
          <div><small>已记录 Token</small><strong>{{ summary.total_tokens }}</strong></div>
        </div>
        <el-alert v-if="selected.scope==='regression_test'" title="该运行属于验收测试，不计入正式回归结果。" type="warning" :closable="false" />
        <el-alert title="自动指标不等于答案正确率；事实准确性及引用语义需人工复核。" type="info" :closable="false" show-icon />
        <div class="eval-actions">
          <el-button v-for="kind in selected.reports" :key="kind" :loading="downloading === kind" :disabled="!!downloading" @click="download(kind)">{{ reportLabels[kind] }}</el-button>
        </div>
      </template>
      <div class="eval-actions">
        <h3>逐题执行结果</h3>
        <el-button v-if="reviewReady" :loading="exportingReview" @click="downloadReviews">导出已保存的人工复核</el-button>
        <span v-if="reviewReady" class="eval-note">已复核 {{ Object.values(reviews).filter(r => r.verdict !== 'pending').length }} / {{ selected.rows?.length || 0 }} 题</span>
      </div>
      <el-alert v-if="reviewError" :title="reviewError" type="warning" :closable="false" show-icon />
      <el-button v-if="reviewError" @click="loadReviews">重读复核记录</el-button>
      <el-empty v-if="!selected.rows?.length" description="暂无已执行题目" />
      <el-table v-else :data="selected.rows" row-key="case_id">
        <el-table-column type="expand">
          <template #default="{ row }">
            <div class="eval-detail">
              <h4>问题</h4><p>{{ row.question }}</p>
              <h4>回答</h4><p>{{ row.answer || row.error_message || '—' }}</p>
              <h4>参考要点</h4><ul><li v-for="(point, i) in row.verified_answer_points" :key="i">{{ point }}</li></ul>
              <h4>验收标准</h4><p>{{ row.acceptance_criteria || '—' }}</p>
              <h4>预期 / 实际工具</h4><p>{{ row.expected_tool }} / {{ row.actual_tools?.join('、') || '—' }}</p>
              <h4 v-if="row.citation_expectation">引用预期</h4><p v-if="row.citation_expectation">{{ row.citation_expectation==='required'?'需要教材引用':'不应引用教材' }} · {{row.expected_citation_candidate_pass?'预检符合':'预检不符合'}}</p>
              <h4>引用</h4><pre>{{ JSON.stringify(row.citations || [], null, 2) }}</pre>
            </div>
          </template>
        </el-table-column>
        <el-table-column prop="case_id" label="题号" width="75" />
        <el-table-column prop="question" label="问题" min-width="220" show-overflow-tooltip />
        <el-table-column label="执行" width="105"><template #default="{ row }"><el-tag :type="row.error_type ? 'danger' : 'info'">{{ row.error_type ? '异常' : '已返回' }}</el-tag></template></el-table-column>
        <el-table-column label="工具" width="90"><template #default="{ row }">{{ row.expected_tool_pass == null ? '—' : row.expected_tool_pass ? '符合' : '不符合' }}</template></el-table-column>
        <el-table-column prop="citation_status" label="引用状态" min-width="120" />
        <el-table-column label="人工复核" min-width="135">
          <template #default="{ row }">
            <el-tag :type="reviews[row.case_id]?.verdict === 'pass' ? 'success' : ['fail','partial'].includes(reviews[row.case_id]?.verdict) ? 'warning' : 'info'">{{ verdicts[reviews[row.case_id]?.verdict || 'pending'] }}</el-tag>
            <el-button v-if="reviewReady" link type="primary" @click="editReview(row)">编辑</el-button>
            <div v-if="archived[row.case_id]"><RouterLink :to="{name:'admin-bad-cases',query:{case:archived[row.case_id].id}}">案例 #{{ archived[row.case_id].id }}</RouterLink></div>
          </template>
        </el-table-column>
        <el-table-column label="耗时" width="95"><template #default="{ row }">{{ (row.elapsed_ms / 1000).toFixed(2) }}s</template></el-table-column>
      </el-table>
    </section>
    <el-dialog v-model="reviewDialog" title="人工复核" width="min(620px, 94vw)" :close-on-click-modal="false" :before-close="done => { if (!savingReview) done() }">
      <p>{{ reviewTarget?.caseId }} · {{ reviewTarget?.question }}</p>
      <el-form label-position="top">
        <el-form-item label="复核结果">
          <el-select v-model="reviewDraft.verdict"><el-option v-for="(label,key) in verdicts" :key="key" :label="label" :value="key" /></el-select>
        </el-form-item>
        <el-form-item v-if="['partial','fail'].includes(reviewDraft.verdict)" label="错误类别（必填）">
          <el-select v-model="reviewDraft.category"><el-option v-for="(label,key) in categories" :key="key" :label="label" :value="key" /></el-select>
        </el-form-item>
        <el-form-item label="复核说明（部分通过或不通过必填）"><el-input v-model="reviewDraft.notes" type="textarea" :rows="4" maxlength="4000" show-word-limit /></el-form-item>
      </el-form>
      <el-alert title="部分通过或不通过将自动归档一个 Bad Case；再次复核不会重复建档，也不会自动删除或关闭历史案例。" type="info" :closable="false" />
      <template #footer><el-button :disabled="savingReview" @click="reviewDialog=false">取消</el-button><el-button :loading="savingReview" type="primary" @click="saveReview">保存复核</el-button></template>
    </el-dialog>
  </div>
</template>

<style scoped>
.eval-actions { display:flex; align-items:center; flex-wrap:wrap; gap:10px; margin:14px 0; }
.eval-actions :deep(.el-button) { margin-left:0; }
.eval-note { color:var(--el-text-color-secondary); font-size:13px; margin:10px 0; }
.eval-metrics { display:grid; grid-template-columns:repeat(auto-fit,minmax(126px,1fr)); gap:12px; margin:16px 0; }
.eval-metrics > div { border:1px solid var(--el-border-color-light); padding:14px; border-radius:8px; display:flex; flex-direction:column; gap:8px; }
.eval-metrics small { color:var(--el-text-color-secondary); }
.eval-metrics strong { font-size:23px; }
.eval-detail { padding:12px 24px; white-space:pre-wrap; overflow-wrap:anywhere; }
.eval-detail h4 { margin:14px 0 6px; }
.eval-detail pre { white-space:pre-wrap; font-size:12px; max-height:260px; overflow:auto; }
</style>
