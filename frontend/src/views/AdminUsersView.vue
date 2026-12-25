<script setup>
import { ref, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { listAccounts, createStudent, updateAccountStatus, resetAccountPassword, accountError, validateStudentForm } from '../api/accounts'

const pageSize = 20
const items = ref([]), total = ref(0), page = ref(1)
const query = ref(''), role = ref(''), status = ref('')
const loading = ref(false), saving = ref(false), error = ref('')
const dialog = ref(false), target = ref(null)
const form = ref({username:'',password:'',confirm_password:''})
let requestId = 0

async function load() {
  const id = ++requestId
  loading.value = true
  error.value = ''
  try {
    const params = {q:query.value.trim(), limit:pageSize, offset:(page.value-1)*pageSize}
    if (role.value) params.role = role.value
    if (status.value) params.is_active = status.value === 'active'
    const data = await listAccounts(params)
    if (requestId === id) {
      items.value = data.items
      total.value = data.total
    }
  } catch (e) {
    if (requestId === id) error.value = accountError(e, '账号列表读取失败。')
  } finally {
    if (requestId === id) loading.value = false
  }
}
function search() { page.value=1; load() }
function open(row=null) {
  target.value = row
  form.value = {username:row?.username || '',password:'',confirm_password:''}
  dialog.value = true
}
function clearPasswords() { form.value.password=''; form.value.confirm_password='' }
async function save() {
  if (saving.value) return
  const issue = validateStudentForm(form.value, !target.value)
  if (issue) { ElMessage.warning(issue); return }
  saving.value = true
  try {
    const {password, confirm_password} = form.value
    if (target.value) {
      await resetAccountPassword(target.value.id, {password, confirm_password})
      ElMessage.success('密码已重置，旧登录凭证已失效。')
    } else {
      await createStudent({username:form.value.username.trim(), password, confirm_password})
      ElMessage.success('学生账号已创建。')
    }
    dialog.value = false
    search()
  } catch (e) {
    ElMessage.error(accountError(e, '保存失败。'))
  } finally {
    clearPasswords()
    saving.value = false
  }
}
async function toggle(row) {
  if (saving.value || row.role !== 'student') return
  const active = !row.is_active
  try {
    await ElMessageBox.confirm(
      active ? `启用学生账号 ${row.username}？` : `禁用学生账号 ${row.username}？该账号的旧登录凭证将失效，历史记录仍保留。`,
      active ? '启用账号' : '禁用账号',
      {type: active ? 'info' : 'warning', confirmButtonText:'确认', cancelButtonText:'取消'}
    )
  } catch { return }
  saving.value = true
  try {
    await updateAccountStatus(row.id, active)
    ElMessage.success(active ? '已启用，请重新登录。' : '已禁用。')
    await load()
  } catch (e) {
    ElMessage.error(accountError(e, '账号状态更新失败。'))
  } finally { saving.value = false }
}
onMounted(load)
</script>

<template>
  <div class="admin-page">
    <div class="admin-page-heading">
      <div><h2>账号管理</h2><p>创建、查询及维护学生账号。禁用账号不会删除历史问答记录。</p></div>
      <el-button type="primary" :disabled="saving" @click="open()">创建学生账号</el-button>
    </div>
    <section class="admin-panel">
      <div class="account-filters">
        <el-input v-model="query" clearable placeholder="搜索用户名" maxlength="64" @keyup.enter="search" @clear="search" />
        <el-select v-model="role" placeholder="全部角色" clearable @change="search">
          <el-option label="学生" value="student" /><el-option label="管理员" value="admin" />
        </el-select>
        <el-select v-model="status" placeholder="全部状态" clearable @change="search">
          <el-option label="已启用" value="active" /><el-option label="已禁用" value="disabled" />
        </el-select>
        <el-button :loading="loading" @click="search">查询</el-button>
        <el-button :disabled="loading" @click="load">刷新</el-button>
      </div>
      <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
      <el-table v-loading="loading" :data="items" row-key="id" style="width:100%" empty-text="暂无符合条件的账号">
        <el-table-column prop="id" label="编号" width="85" />
        <el-table-column prop="username" label="用户名" min-width="150" />
        <el-table-column label="角色" width="110"><template #default="{row}">{{ row.role === 'admin' ? '管理员' : '学生' }}</template></el-table-column>
        <el-table-column label="状态" width="115"><template #default="{row}"><el-tag :type="row.is_active ? 'success' : 'info'">{{ row.is_active ? '已启用' : '已禁用' }}</el-tag></template></el-table-column>
        <el-table-column prop="created_at" label="注册时间（UTC）" min-width="175" />
        <el-table-column label="操作" min-width="190">
          <template #default="{row}">
            <template v-if="row.role === 'student'">
              <el-button link type="primary" :disabled="saving" @click="open(row)">重置密码</el-button>
              <el-button link :type="row.is_active ? 'danger' : 'success'" :disabled="saving" @click="toggle(row)">{{ row.is_active ? '禁用' : '启用' }}</el-button>
            </template>
            <span v-else class="account-protected">受保护</span>
          </template>
        </el-table-column>
      </el-table>
      <el-pagination class="account-pages" layout="total, prev, pager, next" :total="total" :page-size="pageSize" v-model:current-page="page" @current-change="load" />
    </section>
    <el-dialog v-model="dialog" :title="target ? '重置学生密码' : '创建学生账号'" width="min(90vw, 480px)"
      :close-on-click-modal="!saving" :close-on-press-escape="!saving" :show-close="!saving" @closed="clearPasswords">
      <el-form label-position="top" @submit.prevent="save">
        <el-form-item label="用户名"><el-input v-model="form.username" :disabled="Boolean(target) || saving" maxlength="64" placeholder="3—64位用户名" /></el-form-item>
        <el-form-item label="密码"><el-input v-model="form.password" type="password" autocomplete="new-password" :disabled="saving" maxlength="128" show-password placeholder="8—128位密码" /></el-form-item>
        <el-form-item label="确认密码"><el-input v-model="form.confirm_password" type="password" autocomplete="new-password" :disabled="saving" maxlength="128" show-password @keyup.enter="save" /></el-form-item>
        <p v-if="target" class="account-protected">重置后，原密码及旧登录凭证将失效。</p>
      </el-form>
      <template #footer><el-button :disabled="saving" @click="dialog=false">取消</el-button><el-button type="primary" :loading="saving" @click="save">保存</el-button></template>
    </el-dialog>
  </div>
</template>

<style scoped>
.account-filters { display:flex; flex-wrap:wrap; gap:12px; align-items:center; margin-bottom:18px; }
.account-filters .el-input { width:min(100%, 260px); }
.account-filters .el-select { width:145px; }
.account-pages { margin-top:18px; justify-content:flex-end; flex-wrap:wrap; }
.account-protected { color:#64748b; font-size:13px; }
</style>
