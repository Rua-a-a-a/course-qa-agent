<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { listDocuments, uploadDocument } from '../api/documents'
import { documentDisplayTitle, documentSourceLabel, errorMessage, processingLabel, reviewLabel, versionLabel } from '../utils/documentState'

const router = useRouter()
const rows = ref([])
const summary = ref(null)
const total = ref(0)
const page = ref(1)
const size = 20
const includeDeleted = ref(true)
const loading = ref(false)
const error = ref('')
const uploadOpen = ref(false)
const file = ref(null)
const title = ref('')
const uploading = ref(false)
const uploadError = ref('')
const duplicateId = ref('')
const progress = ref(0)
let reqId = 0
async function load() {
  const id = ++reqId
  loading.value = true
  error.value = ''
  try {
    const data = await listDocuments(size, (page.value-1)*size, includeDeleted.value)
    if (id !== reqId) return
    rows.value = data.items
    total.value = data.total
    summary.value = data.summary
    if (page.value > 1 && !rows.value.length) { page.value = Math.max(1, Math.ceil(total.value/size)); return load() }
  } catch (e) {
    if (id === reqId) error.value = errorMessage(e)
  } finally {
    if (id === reqId) loading.value = false
  }
}
function toggleDeleted() { page.value=1; load() }
function detail(id) { router.push({name:'admin-document-detail',params:{documentId:id}}) }
function openUpload() { file.value=null; title.value=''; uploadError.value=''; duplicateId.value=''; progress.value=0; uploadOpen.value=true }
function chooseFile(event) { file.value=event.target.files?.[0] || null; uploadError.value=''; duplicateId.value='' }
async function submitUpload() {
  if (uploading.value) return
  uploadError.value=''; duplicateId.value=''
  if (!file.value) { uploadError.value='请选择文件。'; return }
  if (!/\.(pdf|txt|md)$/i.test(file.value.name)) { uploadError.value='仅支持 PDF、TXT 和 Markdown（.md）。'; return }
  if (!file.value.size || file.value.size>50*1024*1024) { uploadError.value='文件必须非空且不超过50 MB。'; return }
  uploading.value=true; progress.value=0
  try {
    const data=await uploadDocument(file.value,title.value,(e)=>{if(e.total) progress.value=Math.round(e.loaded/e.total*100)})
    ElMessage.success(data.message || '上传成功')
    uploadOpen.value=false
    detail(data.document.id)
  } catch (e) {
    uploadError.value=errorMessage(e)
    duplicateId.value=e?.response?.data?.detail?.existing_document_id || ''
  } finally { uploading.value=false }
}
function sizeText(bytes) { return bytes == null ? '—' : bytes<1024*1024 ? `${(bytes/1024).toFixed(1)} KB` : `${(bytes/(1024*1024)).toFixed(1)} MB` }
onMounted(load)
</script>
<template>
  <div class="admin-page kb-page">
    <div class="admin-page-heading kb-heading">
      <div><h2>教材与知识库</h2><p>上传课程资料、校对文本，并管理学生可以检索的有效版本。</p></div>
      <div class="kb-actions"><el-button :loading="loading" @click="load">刷新</el-button><el-button type="primary" @click="openUpload">上传教材</el-button></div>
    </div>
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <div class="admin-stat-grid kb-stats">
      <div v-for="stat in [['当前有效资料','current_documents'],['可检索 Chunk','searchable_chunks'],['待审核资料','pending_review_documents'],['待清理向量','cleanup_pending_chunks']]" :key="stat[1]" class="kb-stat">
        <div>{{ stat[0] }}</div><strong>{{ summary?.[stat[1]] ?? '—' }}</strong>
      </div>
    </div>
    <section class="admin-panel kb-panel">
      <div class="admin-panel-heading kb-list-header">
        <div><h3>教材资料</h3><p>共 {{ total }} 个版本 · 统计依据 SQLite 登记状态</p></div>
        <el-checkbox v-model="includeDeleted" @change="toggleDeleted">显示已删除资料</el-checkbox>
      </div>
      <el-table v-loading="loading" :data="rows" class="kb-table" row-key="id" empty-text="暂无教材资料">
        <el-table-column label="教材 / 来源" min-width="240">
          <template #default="{row}">
            <button type="button" class="kb-title-link" @click="detail(row.id)">{{ documentDisplayTitle(row) }}</button>
            <div class="kb-muted kb-filename" :title="row.filename">{{ row.filename }} · {{ sizeText(row.file_size_bytes) }}</div>
            <div class="kb-muted">{{ documentSourceLabel(row) }} · {{ row.chapter }}</div>
          </template>
        </el-table-column>
        <el-table-column label="版本" min-width="125">
          <template #default="{row}"><div class="kb-stack"><span>V{{ row.version_no }}</span><el-tag size="small" :type="versionLabel(row)[1]">{{versionLabel(row)[0]}}</el-tag></div></template>
        </el-table-column>
        <el-table-column label="审核 / 索引" min-width="150">
          <template #default="{row}"><div class="kb-stack"><el-tag size="small" :type="reviewLabel(row.review_status)[1]">{{reviewLabel(row.review_status)[0]}}</el-tag><el-tag size="small" :type="processingLabel(row.processing_status)[1]">{{processingLabel(row.processing_status)[0]}}</el-tag><span v-if="row.cleanup_pending_count" class="kb-warn">待清理 {{row.cleanup_pending_count}} 条</span></div></template>
        </el-table-column>
        <el-table-column label="Chunk / 已索引" width="125" align="center"><template #default="{row}">{{row.chunk_count}} / {{row.indexed_chunk_count}}</template></el-table-column>
        <el-table-column label="操作" width="90" fixed="right"><template #default="{row}"><el-button link type="primary" @click="detail(row.id)">管理</el-button></template></el-table-column>
      </el-table>
      <div class="kb-pagination"><el-pagination v-model:current-page="page" :page-size="size" :total="total" layout="prev, pager, next, total" @current-change="load" /></div>
    </section>
    <el-dialog v-model="uploadOpen" title="上传教材" width="min(560px, 94vw)" :close-on-click-modal="false" :show-close="!uploading" :close-on-press-escape="!uploading" destroy-on-close>
      <div class="kb-upload-form">
        <label for="kb-file">资料文件</label>
        <input id="kb-file" type="file" accept=".pdf,.txt,.md" :disabled="uploading" @change="chooseFile">
        <p class="kb-muted">PDF 必须已有 OCR 文本层；TXT/MD 使用 UTF-8，含章节、小节和印刷页码标记。最大 50 MB。</p>
        <label for="kb-title">资料名称（可选）</label>
        <el-input id="kb-title" v-model="title" maxlength="120" placeholder="留空使用文件名；同名资料按版本管理" :disabled="uploading" />
        <el-alert v-if="uploadError" :title="uploadError" type="error" :closable="false" show-icon />
        <el-button v-if="duplicateId" link type="primary" @click="detail(duplicateId)">查看已存在的资料</el-button>
        <el-progress v-if="uploading" :percentage="progress" />
      </div>
      <template #footer><el-button :disabled="uploading" @click="uploadOpen=false">取消</el-button><el-button type="primary" :loading="uploading" @click="submitUpload">上传</el-button></template>
    </el-dialog>
  </div>
</template>
