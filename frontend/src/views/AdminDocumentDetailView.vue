<script setup>
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import * as docs from '../api/documents'
import { documentDisplayTitle, documentSourceLabel, documentActions, errorMessage, parsePrintedPages, processingLabel, reviewLabel, vectorLabel, versionLabel } from '../utils/documentState'

const props = defineProps({documentId:{type:String,required:true}})
const router = useRouter()
const item=ref(null), chunks=ref([]), total=ref(0), page=ref(1)
const loading=ref(false), busy=ref(''), error=ref(''), outcome=ref(''), warnings=ref([])
const editorOpen=ref(false), editMode=ref(false), selected=ref(null), form=ref({}), editError=ref('')
const actions=computed(()=>documentActions(item.value))
const size=20
let generation=0
async function load() {
  const id=props.documentId, seq=++generation
  loading.value=true
  error.value=''
  try {
    const [d,c]=await Promise.all([docs.getDocument(id),docs.listChunks(id,size,(page.value-1)*size)])
    if (seq!==generation) return
    item.value=d; chunks.value=c.items; total.value=c.total
    if (!c.items.length && page.value>1) { page.value=Math.max(1,Math.ceil(total.value/size)); return load() }
  } catch(e) { if(seq===generation) error.value=errorMessage(e) }
  finally { if(seq===generation) loading.value=false }
}
watch(()=>props.documentId,()=>{item.value=null;chunks.value=[];page.value=1;outcome.value='';warnings.value=[];busy.value='';editorOpen.value=false;load()},{immediate:true})
const labels={
  process:'文本解析',accept:'通过审核',reject:'驳回审核',publish:'发布知识库',
  delete:'逻辑删除',restore:'恢复资料',cleanup:'重试向量清理',
}
function messageFor(key) {
  if(key==='process'&&item.value.chunk_count) return '重新解析会替换尚未发布的 Chunk，已有人工校对内容可能丢失。是否继续？'
  if(key==='accept') return '确认所有 Chunk 的正文、章节、小节和印刷页码均已人工核对？审核通过后仍需要单独发布。'
  if(key==='reject') return '驳回后资料不会发布，可以继续编辑并重新审核。'
  if(key==='publish') return '发布成功后将成为同名资料的当前有效版本；原当前版本成为历史版本。确认继续？'
  if(key==='delete') return '逻辑删除会立即停止该版本的学生检索，保留原文件及历史引用，不会自动启用其他版本。确认删除？'
  if(key==='restore') return '恢复资料记录后仍未生效，需要管理员明确审核（如未审核）并发布。确认恢复？'
  if(key==='cleanup') return '重试清理待同步的历史向量；不会删除原教材受保护的索引。'
  return ''
}
async function run(key) {
  if(busy.value || loading.value || !actions.value[key]) return
  const id=props.documentId
  const message=messageFor(key)
  if(message) {
    try { await ElMessageBox.confirm(message,labels[key],{type:key==='delete'||key==='reject'?'warning':'info',confirmButtonText:'确认',cancelButtonText:'取消'}) }
    catch { return }
  }
  if(id!==props.documentId || busy.value || loading.value) return
  busy.value=key; error.value=''; outcome.value=''; warnings.value=[]
  let failure=''
  try {
    let result
    if(key==='process') {result=await docs.processDocument(id);page.value=1}
    if(key==='accept'||key==='reject') result=await docs.reviewDocument(id,key)
    if(key==='publish') result=await docs.publishDocument(id)
    if(key==='delete') result=await docs.deleteDocument(id)
    if(key==='restore') result=await docs.restoreDocument(id)
    if(key==='cleanup') result=await docs.retryCleanup(id)
    if(props.documentId!==id) return
    warnings.value=result.warnings || []
    const pending=result.status==='delete_pending'||(Array.isArray(result.cleanup)?result.cleanup.some(x=>x.status==='delete_pending'):result.cleanup?.status==='delete_pending')
    outcome.value=pending?'状态已更新，但仍存在待同步的向量；可以重试清理。':result.message || (key==='publish'?'发布成功，当前版本已生效。':key==='cleanup'?'向量清理同步完成。':`${labels[key]}完成。`)
    if(pending) ElMessage.warning(outcome.value)
    else ElMessage.success(outcome.value)
  } catch(e) { failure=errorMessage(e) }
  finally {
    if(props.documentId===id) {await load();if(failure) error.value=failure;busy.value=''}
  }
}
function openChunk(row, editing=false) {
  selected.value=row; editMode.value=editing&&actions.value.edit
  form.value={ content:row.content, chapter_no:row.chapter_no??undefined,chapter_title:row.chapter_title||'',
    section_id:row.section_id||'',section_title:row.section_title||'',printed_pages:(row.printed_pages||[]).join(', '),
    asset_no:row.asset_no||'',asset_type:row.asset_type||'',label:row.label||'' }
  editError.value='';editorOpen.value=true
}
async function saveChunk() {
  if(!editMode.value||!actions.value.edit||busy.value) return
  editError.value=''
  let payload
  try {
    if(!form.value.content.trim()) throw new Error('Chunk 正文不能为空。')
    payload={content:form.value.content,chapter_no:form.value.chapter_no??null,chapter_title:form.value.chapter_title,
      section_id:form.value.section_id,section_title:form.value.section_title,printed_pages:parsePrintedPages(form.value.printed_pages)}
    if(selected.value.chunk_type==='visual_asset') Object.assign(payload,{asset_no:form.value.asset_no,asset_type:form.value.asset_type,label:form.value.label})
  } catch(e) { editError.value=e.message;return }
  const id=props.documentId
  busy.value='edit'
  try {
    await docs.editChunk(id,selected.value.id,payload)
    if(id!==props.documentId) return
    editorOpen.value=false
    outcome.value='Chunk 已保存，资料需要重新审核。'
    ElMessage.success(outcome.value)
    await load()
  } catch(e) {if(id===props.documentId) editError.value=errorMessage(e)}
  finally {if(id===props.documentId) busy.value=''}
}
function dateText(value) {
  if(!value) return '—'
  const d=new Date(value.includes('T')?value:`${value.replace(' ','T')}Z`)
  return Number.isNaN(d.getTime())?value:d.toLocaleString()
}
</script>
<template>
  <div class="admin-page kb-page" v-loading="loading && !item">
    <div class="admin-page-heading kb-heading">
      <div>
        <el-button link type="primary" @click="router.push({name:'admin-documents'})">← 返回教材列表</el-button>
        <h2>{{documentDisplayTitle(item)}}</h2>
        <p v-if="item">{{item.filename}} · V{{item.version_no}}</p>
      </div>
      <el-button :disabled="!!busy" :loading="loading" @click="load">刷新状态</el-button>
    </div>
    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false"/>
    <el-alert v-if="outcome" :title="outcome" type="info" show-icon :closable="false"/>
    <el-alert v-for="(warning,i) in warnings" :key="i" :title="warning" type="warning" show-icon :closable="false"/>
    <template v-if="item">
      <section class="admin-panel kb-panel">
        <div class="admin-panel-heading kb-list-header">
          <h3>资料状态</h3>
          <div class="kb-actions">
            <el-tag :type="versionLabel(item)[1]">{{versionLabel(item)[0]}}</el-tag>
            <el-tag :type="reviewLabel(item.review_status)[1]">{{reviewLabel(item.review_status)[0]}}</el-tag>
            <el-tag :type="processingLabel(item.processing_status)[1]">{{processingLabel(item.processing_status)[0]}}</el-tag>
          </div>
        </div>
        <div class="kb-data-grid">
          <div><span>来源</span><strong>{{documentSourceLabel(item)}}</strong></div>
          <div><span>章节范围</span><strong>{{item.chapter||'—'}}</strong></div>
          <div><span>Chunk 总数 / 已索引</span><strong>{{item.chunk_count}} / {{item.indexed_chunk_count}}</strong></div>
          <div><span>待清理向量</span><strong>{{item.cleanup_pending_count ?? 0}}</strong></div>
          <div><span>发布时间</span><strong>{{dateText(item.published_at)}}</strong></div>
          <div><span>索引模型</span><strong>{{item.index_model||'—'}}</strong></div>
          <div class="kb-full"><span>索引 collection</span><strong>{{item.index_collection||'—'}}</strong></div>
        </div>
        <el-alert v-if="item.processing_error" :title="item.processing_error" type="error" show-icon :closable="false" class="kb-inline-alert"/>
        <div class="kb-operation-bar">
          <el-button v-if="actions.process" :disabled="!!busy||loading" :loading="busy==='process'" @click="run('process')">{{item.chunk_count?'重新解析':'文本解析'}}</el-button>
          <el-button v-if="actions.accept" type="success" plain :disabled="!!busy||loading" :loading="busy==='accept'" @click="run('accept')">通过审核</el-button>
          <el-button v-if="actions.reject" :disabled="!!busy||loading" :loading="busy==='reject'" @click="run('reject')">驳回审核</el-button>
          <el-button v-if="actions.publish" type="primary" :disabled="!!busy||loading" :loading="busy==='publish'" @click="run('publish')">{{item.processing_status==='failed'?'重试发布':item.published_at?'设为当前版本':'发布知识库'}}</el-button>
          <el-button v-if="actions.cleanup" type="warning" plain :disabled="!!busy||loading" :loading="busy==='cleanup'" @click="run('cleanup')">重试向量清理</el-button>
          <el-button v-if="actions.restore" :disabled="!!busy||loading" :loading="busy==='restore'" @click="run('restore')">恢复资料</el-button>
          <el-button v-if="actions.delete" type="danger" plain :disabled="!!busy||loading" :loading="busy==='delete'" @click="run('delete')">逻辑删除</el-button>
        </div>
        <p v-if="busy" class="kb-muted" role="status">{{labels[busy]||'保存修改'}}进行中，请等待结果；发布可能需要加载本地模型。</p>
        <p v-else-if="item.status==='deleted'" class="kb-muted">资料已从学生检索中排除；原文件和历史引用仍保留。</p>
        <p v-else-if="item.published_at" class="kb-muted">已发布资料只读；如需修改，上传新版本并重新审核。</p>
        <p v-else-if="item.review_status==='accepted'" class="kb-muted">已通过审核，尚未生效；发布成功后才进入学生知识库。</p>
      </section>
      <section class="admin-panel kb-panel">
        <div class="admin-panel-heading kb-list-header">
          <div><h3>Chunk 文本校对</h3><p>{{total}} 条 · 页码以教材印刷页码为准</p></div>
          <el-tag effect="plain" :type="actions.edit?'warning':'info'">{{actions.edit?'可编辑':'只读'}}</el-tag>
        </div>
        <el-table v-loading="loading" :data="chunks" row-key="id" class="kb-table" empty-text="暂无 Chunk，请先执行文本解析">
          <el-table-column label="序号" width="68"><template #default="{ $index }">{{(page-1)*size+$index+1}}</template></el-table-column>
          <el-table-column label="章节 / 印刷页" min-width="145">
            <template #default="{row}">
              <span>{{row.chapter_no? '第'+row.chapter_no+'章':'待校对'}} {{row.section_id||''}}</span>
              <div class="kb-muted">页码：{{row.printed_pages?.join(', ')||'待校对'}}</div>
            </template>
          </el-table-column>
          <el-table-column label="文本内容" min-width="245">
            <template #default="{row}"><div class="kb-chunk-snippet">{{row.content}}</div><span v-if="row.asset_no" class="kb-muted">{{row.asset_no}}</span></template>
          </el-table-column>
          <el-table-column label="状态" min-width="128"><template #default="{row}"><div class="kb-stack">
            <el-tag size="small" :type="row.rag_ready?'success':'warning'">{{row.rag_ready?'信息完整':'待校对'}}</el-tag>
            <el-tag size="small" :type="vectorLabel(row.vector_status)[1]">{{vectorLabel(row.vector_status)[0]}}</el-tag>
          </div></template></el-table-column>
          <el-table-column label="操作" width="108" fixed="right"><template #default="{row}"><el-button link type="primary" :disabled="!!busy" @click="openChunk(row)">查看</el-button><el-button v-if="actions.edit" link type="primary" :disabled="!!busy" @click="openChunk(row,true)">编辑</el-button></template></el-table-column>
        </el-table>
        <div class="kb-pagination"><el-pagination v-model:current-page="page" :page-size="size" :total="total" layout="prev, pager, next, total" :disabled="!!busy" @current-change="load"/></div>
      </section>
    </template>
    <el-dialog v-model="editorOpen" :title="editMode?'校对 Chunk':'Chunk 详情'" width="min(790px, 94vw)" :close-on-click-modal="false" :show-close="!busy" :close-on-press-escape="!busy" destroy-on-close>
      <div v-if="selected" class="kb-editor">
        <div class="kb-muted kb-wrap">{{selected.id}} · {{selected.chunk_type==='visual_asset'?'视觉资源描述':'正文'}} · {{reviewLabel(selected.review_status)[0]}}</div>
        <div class="kb-editor-grid">
          <label>章节号<el-input-number v-model="form.chapter_no" :min="1" :max="99" :disabled="!editMode||!!busy" controls-position="right"/></label>
          <label>章节名称<el-input v-model="form.chapter_title" maxlength="200" :readonly="!editMode" :disabled="!!busy"/></label>
          <label>小节编号<el-input v-model="form.section_id" maxlength="40" :readonly="!editMode" :disabled="!!busy"/></label>
          <label>小节名称<el-input v-model="form.section_title" maxlength="200" :readonly="!editMode" :disabled="!!busy"/></label>
          <label class="kb-full">教材印刷页码（逗号分隔）<el-input v-model="form.printed_pages" placeholder="例如 12,13；不确定可留空" :readonly="!editMode" :disabled="!!busy"/></label>
          <template v-if="selected.chunk_type==='visual_asset'">
            <label>图表编号<el-input v-model="form.asset_no" maxlength="40" :readonly="!editMode" :disabled="!!busy"/></label>
            <label>资源类型<el-input v-model="form.asset_type" maxlength="40" :readonly="!editMode" :disabled="!!busy"/></label>
            <label class="kb-full">资源名称<el-input v-model="form.label" maxlength="500" :readonly="!editMode" :disabled="!!busy"/></label>
          </template>
          <label class="kb-full">正文 / 视觉描述<el-input v-model="form.content" type="textarea" :rows="10" maxlength="100000" :readonly="!editMode" :disabled="!!busy"/></label>
        </div>
        <el-alert v-if="editError" :title="editError" type="error" :closable="false" show-icon/>
        <p v-if="editMode" class="kb-muted">保存后整份资料恢复待审核状态；无法确认的印刷页码请留空，不要使用 PDF 文件页序代替。</p>
      </div>
      <template #footer><el-button :disabled="!!busy" @click="editorOpen=false">{{editMode?'取消':'关闭'}}</el-button><el-button v-if="editMode" type="primary" :loading="busy==='edit'" @click="saveChunk">保存修改</el-button></template>
    </el-dialog>
  </div>
</template>
