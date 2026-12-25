<script setup>
import { ref, onMounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { categories, getBadCases, updateBadCase, exportBadCases, getBadCase, qualityError, getRegression, saveRegression } from '../api/quality'
const route = useRoute(), router = useRouter()
const items = ref([]), total = ref(0), page = ref(1)
const filters = ref({status:'',category:'',source_type:''})
const selected = ref(null), draft = ref({})
const loading = ref(false), saving = ref(false), exporting = ref(false), error = ref('')
const dialog = ref(false)
const regressionDialog=ref(false), regressionLoading=ref(false), regressionSaving=ref(false)
const regressionDraft=ref({}), regressionTarget=ref(null)
async function openRegression(row) {
  if (regressionLoading.value) return
  regressionLoading.value=true
  try {
    const saved=await getRegression(row.id)
    const old=saved?.case
    regressionTarget.value=row
    regressionDraft.value={
      sample_type:saved?.sample_type || 'test',
      question:old?.original_question || row.question,
      expected_tool:old?.expected_tool || '教材检索',
      answer_points:old?.verified_answer_points?.join('\n') || '',
      citation_expectation:old?.citation_expectation || 'required',
      expected_chapters:old?.expected_chapters?.join(',') || '',
      expected_pages:old?.expected_printed_pages?.join(',') || '',
      acceptance_criteria:old?.acceptance_criteria || '',
      confirm_standalone:false,
    }
    regressionDialog.value=true
  } catch(err){ElMessage.error(qualityError(err,'回归样本读取失败'))}
  finally{regressionLoading.value=false}
}
function numbers(text) {
  if (!text.trim()) return []
  const values=text.split(/[,，、\s]+/).filter(Boolean)
  if(values.some(v=>!/^\d+$/.test(v)||Number(v)<1||Number(v)>10000)) throw new Error('请输入正整数章号及页码')
  return values.map(Number)
}
async function storeRegression() {
  if(regressionSaving.value||!regressionTarget.value)return
  const d=regressionDraft.value
  if(!d.question.trim()||!d.answer_points.trim()||!d.acceptance_criteria.trim()||!d.confirm_standalone){
    ElMessage.warning('请填写问题、答案要点、验收标准并确认独立问题');return
  }
  let payload
  try {
    payload={...d,answer_points:d.answer_points.split('\n').map(x=>x.trim()).filter(Boolean),
      expected_chapters:d.citation_expectation==='required'?numbers(d.expected_chapters):[],
      expected_pages:d.citation_expectation==='required'?numbers(d.expected_pages):[]}
    if(d.citation_expectation==='required'&&(!payload.expected_chapters.length||!payload.expected_pages.length)){
      ElMessage.warning('请填写预期章号与印刷页码');return
    }
  } catch(err){ElMessage.warning(err.message);return}
  regressionSaving.value=true
  try {
    await saveRegression(regressionTarget.value.id,payload)
    regressionDialog.value=false
    ElMessage.success('回归样本已保存（未执行模型）')
  } catch(err){ElMessage.error(qualityError(err,'保存失败，请检查字段及样本类型'))}
  finally{regressionSaving.value=false}
}
const PAGE_SIZE = 20
let seq = 0
const params = () => Object.fromEntries(Object.entries(filters.value).filter(([,v]) => v))
async function load() {
  const n = ++seq
  loading.value=true; error.value=''
  try {
    const data=await getBadCases({...params(),limit:PAGE_SIZE,offset:(page.value-1)*PAGE_SIZE})
    if (seq===n) { items.value=data.items; total.value=data.total }
  } catch(err) { if(seq===n) error.value=qualityError(err,'无法读取错误案例') }
  finally { if(seq===n) loading.value=false }
}
function filterChange() { page.value=1; load() }
function open(row) {
  selected.value=row
  draft.value={category:row.category,reason:row.reason,status:row.status,resolution_note:row.resolution_note || ''}
  dialog.value=true
}
let detailSeq=0
async function fromRoute() {
  const n=++detailSeq
  const id=Number(route.query.case)
  if (!Number.isSafeInteger(id) || id<=0) return
  try { const row=await getBadCase(id); if(n===detailSeq) open(row) }
  catch(err) { if(n===detailSeq) ElMessage.error(qualityError(err,'案例不存在或无法读取')) }
}
async function save() {
  if (saving.value || !selected.value) return
  if (!draft.value.reason.trim() || (draft.value.status==='resolved' && !draft.value.resolution_note.trim())) {
    ElMessage.warning('请填写错误原因及必要的处理说明'); return
  }
  saving.value=true
  try {
    selected.value=await updateBadCase(selected.value.id,draft.value)
    dialog.value=false; ElMessage.success('案例已更新'); await load()
  } catch(err) { ElMessage.error(qualityError(err,'更新案例失败')) }
  finally {saving.value=false}
}
async function download() {
  exporting.value=true
  try { await exportBadCases(params()) }
  catch { ElMessage.error('导出失败') }
  finally { exporting.value=false }
}
function closeRoute() { if(route.query.case) router.replace({name:'admin-bad-cases'}) }
watch(() => route.query.case,fromRoute)
onMounted(()=>{load();fromRoute()})
</script>

<template>
  <div class="admin-page">
    <div class="admin-page-heading"><div><h2>Bad Case 管理</h2><p>归档评测复核与学生问答案例，记录问题类别及处理结果。</p></div>
      <el-button :loading="exporting" @click="download">导出 CSV</el-button></div>
    <section class="admin-panel">
      <div class="quality-filters">
        <el-select v-model="filters.status" placeholder="全部状态" clearable @change="filterChange">
          <el-option label="待处理" value="open"/><el-option label="已处理" value="resolved"/>
        </el-select>
        <el-select v-model="filters.category" placeholder="全部类别" clearable @change="filterChange">
          <el-option v-for="(label,key) in categories" :key="key" :label="label" :value="key"/>
        </el-select>
        <el-select v-model="filters.source_type" placeholder="全部来源" clearable @change="filterChange">
          <el-option label="评测复核" value="evaluation"/><el-option label="学生问答" value="trace"/>
        </el-select>
        <el-button :loading="loading" @click="load">刷新</el-button>
      </div>
      <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon/>
      <el-table :data="items" v-loading="loading" row-key="id" empty-text="暂无匹配案例">
        <el-table-column prop="id" label="编号" width="80"/>
        <el-table-column label="来源" width="130"><template #default="{row}">{{ row.source_type==='evaluation' ? '评测 · '+row.case_id : '学生问答' }}</template></el-table-column>
        <el-table-column prop="question" label="问题" min-width="220" show-overflow-tooltip/>
        <el-table-column label="类别" width="115"><template #default="{row}">{{ categories[row.category] || row.category }}</template></el-table-column>
        <el-table-column label="状态" width="108"><template #default="{row}"><el-tag :type="row.status==='resolved'?'success':'warning'">{{row.status==='resolved'?'已处理':'待处理'}}</el-tag></template></el-table-column>
        <el-table-column label="操作" min-width="165"><template #default="{row}"><el-button link type="primary" @click="open(row)">查看</el-button><el-button v-if="row.status==='resolved'" link type="primary" :loading="regressionLoading" @click="openRegression(row)">回流评测</el-button></template></el-table-column>
      </el-table>
      <el-pagination v-if="total>PAGE_SIZE" :current-page="page" :page-size="PAGE_SIZE" :total="total" layout="prev,pager,next" @current-change="v=>{page=v;load()}" />
      <p class="quality-note">共 {{total}} 条案例；CSV 导出当前筛选范围内全部记录。</p>
    </section>
    <el-dialog v-model="dialog" title="案例详情与处理" width="min(800px, 94vw)" :close-on-click-modal="false" @closed="closeRoute">
      <template v-if="selected">
        <p>案例 #{{ selected.id }} · {{ selected.source_type==='evaluation' ? selected.run_id+' / '+selected.case_id : selected.trace_id }}</p>
        <p class="quality-note">创建：{{new Date(selected.created_at).toLocaleString()}} · 更新：{{new Date(selected.updated_at).toLocaleString()}}</p>
        <h4>原始问题</h4><p class="quality-text">{{selected.question}}</p>
        <h4>原始回答</h4><p class="quality-text">{{selected.answer || '无回答'}}</p>
        <el-collapse><el-collapse-item title="原始引用"><pre class="quality-text">{{JSON.stringify(selected.citations,null,2)}}</pre></el-collapse-item></el-collapse>
        <el-form label-position="top">
          <el-form-item label="错误类别"><el-select v-model="draft.category"><el-option v-for="(label,key) in categories" :key="key" :label="label" :value="key"/></el-select></el-form-item>
          <el-form-item label="错误原因"><el-input v-model="draft.reason" type="textarea" :rows="3" maxlength="4000" show-word-limit/></el-form-item>
          <el-form-item label="处理状态"><el-radio-group v-model="draft.status"><el-radio value="open">待处理</el-radio><el-radio value="resolved">已处理</el-radio></el-radio-group></el-form-item>
          <el-form-item label="处理说明（已处理必填）"><el-input v-model="draft.resolution_note" :disabled="draft.status==='open'" type="textarea" :rows="3" maxlength="4000" show-word-limit/></el-form-item>
        </el-form>
        <p class="quality-note">标记为已处理只记录人工处理结论，不会执行模型评测或修改知识库。</p>
      </template>
      <template #footer><el-button :disabled="saving" @click="dialog=false">取消</el-button><el-button :loading="saving" type="primary" @click="save">保存处理记录</el-button></template>
    </el-dialog>
    <el-dialog v-model="regressionDialog" title="回流为回归评测样本" width="min(680px, 94vw)" :close-on-click-modal="false">
      <p>来源案例 #{{regressionTarget?.id}}。请人工提供正确答案标准，不会使用错误回答充当标准答案。</p>
      <el-form label-position="top">
        <el-form-item label="样本类型"><el-radio-group v-model="regressionDraft.sample_type"><el-radio value="test">验收测试（隔离）</el-radio><el-radio value="real">正式回归</el-radio></el-radio-group></el-form-item>
        <el-form-item label="独立问题"><el-input v-model="regressionDraft.question" type="textarea" :rows="2" maxlength="2000"/></el-form-item>
        <el-form-item label="预期工具"><el-select v-model="regressionDraft.expected_tool"><el-option v-for="tool in ['教材检索','课程信息查询','计算器']" :key="tool" :label="tool" :value="tool"/></el-select></el-form-item>
        <el-form-item label="正确答案要点（每行一条）"><el-input v-model="regressionDraft.answer_points" type="textarea" :rows="4"/></el-form-item>
        <el-form-item label="教材引用要求"><el-radio-group v-model="regressionDraft.citation_expectation"><el-radio value="required">需要教材引用</el-radio><el-radio value="none">不应引用教材</el-radio></el-radio-group></el-form-item>
        <template v-if="regressionDraft.citation_expectation==='required'">
          <el-form-item label="预期章号（逗号分隔）"><el-input v-model="regressionDraft.expected_chapters" placeholder="例如 1"/></el-form-item>
          <el-form-item label="预期印刷页码（逗号分隔）"><el-input v-model="regressionDraft.expected_pages" placeholder="例如 1,2"/></el-form-item>
        </template>
        <el-form-item label="验收标准"><el-input v-model="regressionDraft.acceptance_criteria" type="textarea" :rows="3" maxlength="4000"/></el-form-item>
        <el-checkbox v-model="regressionDraft.confirm_standalone">已确认该问题无需原会话历史，且不含不必要的个人信息</el-checkbox>
      </el-form>
      <el-alert title="每个案例仅保存一份回归样本；再次保存更新该样本。已执行评测的快照保持不变。验收测试与正式回归分开执行。" :closable="false" type="info"/>
      <template #footer><el-button :disabled="regressionSaving" @click="regressionDialog=false">取消</el-button><el-button type="primary" :loading="regressionSaving" @click="storeRegression">保存样本</el-button></template>
    </el-dialog>
  </div>
</template>
<style scoped>
.quality-filters{display:flex;gap:12px;flex-wrap:wrap;margin-bottom:20px}
.quality-filters :deep(.el-select){width:165px}
.quality-note{color:var(--el-text-color-secondary);font-size:13px;margin:10px 0;overflow-wrap:anywhere}
.quality-text{white-space:pre-wrap;overflow-wrap:anywhere;background:var(--el-fill-color-light);padding:12px;border-radius:6px;max-height:300px;overflow:auto}
</style>
