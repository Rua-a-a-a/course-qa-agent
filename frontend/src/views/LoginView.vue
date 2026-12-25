<script setup>
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { useAuthStore } from '../stores/auth'
import { registerStudent } from '../api/auth'
import { accountError, validateStudentForm } from '../api/accounts'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const username = ref('')
const password = ref('')
const localError = ref('')
const registering = ref(false)
const confirmPassword = ref('')
const registerLoading = ref(false)
const busy = computed(() => auth.loading || registerLoading.value)
function toggleMode() {
  if (busy.value) return
  registering.value = !registering.value
  password.value = ''
  confirmPassword.value = ''
  localError.value = ''
}
async function handleSubmit() {
  if (busy.value) return
  if (!registering.value) return handleLogin()
  localError.value = validateStudentForm({username: username.value, password: password.value, confirm_password: confirmPassword.value})
  if (localError.value) return
  registerLoading.value = true
  try {
    await registerStudent(username.value.trim(), password.value, confirmPassword.value)
    registering.value = false
    ElMessage.success('注册成功，请登录学生账号')
  } catch (error) {
    localError.value = accountError(error, '注册失败，请稍后重试。')
  } finally {
    password.value = ''
    confirmPassword.value = ''
    registerLoading.value = false
  }
}
const expired = computed(() => route.query.expired === '1')

async function handleLogin() {
  if (busy.value) return
  localError.value = ''
  if (!username.value.trim() || !password.value) {
    localError.value = '请输入用户名和密码。'
    return
  }
  try {
    await auth.login(username.value.trim(), password.value)
    ElMessage.success('登录成功')
    router.replace(auth.homePath)
  } catch (error) {
    localError.value = accountError(error, '登录失败，请稍后重试。')
  }
}
</script>

<template>
  <main class="login-page">
    <div class="login-decoration decoration-one"></div>
    <div class="login-decoration decoration-two"></div>

    <section class="login-layout">
      <div class="login-intro">
        <div class="brand-lockup">
          <div class="brand-mark">QA</div>
          <div>
            <div class="brand-name">COURSE QA AGENT</div>
            <div class="brand-caption">软件工程课程学习助手</div>
          </div>
        </div>

        <div class="login-copy">
          <div class="eyebrow light-eyebrow">TEXTBOOK-GROUNDED LEARNING</div>
          <h1>让教材知识<br /><span>更容易理解。</span></h1>
          <p>围绕《软件工程导论（第6版）》构建的课程知识库问答助手。提问、追问，并查看答案对应的教材出处。</p>
        </div>

        <div class="login-footnote">
          <span class="footnote-line"></span>
          <span>以教材证据为依据 · 保留章节与印刷页码</span>
        </div>
      </div>

      <div class="login-panel-wrap">
        <el-card class="login-card" shadow="never">
          <div class="login-card-heading">
            <div class="login-icon">↗</div>
            <div class="eyebrow">STUDENT & ADMIN ACCESS</div>
            <h2>{{ registering ? '注册学生账号' : '登录课程空间' }}</h2>
            <p>{{ registering ? '创建学生账号后即可登录课程空间。' : '系统将根据账号角色进入学生端或管理端。' }}</p>
          </div>

          <el-alert
            v-if="expired && !registering"
            title="登录状态已失效，请重新登录。"
            type="warning"
            :closable="false"
            show-icon
            class="login-alert"
          />
          <el-alert
            v-if="localError"
            :title="localError"
            type="error"
            :closable="false"
            show-icon
            class="login-alert"
          />

          <el-form @submit.prevent="handleSubmit" class="login-form">
            <el-form-item label="用户名">
              <el-input
                v-model="username"
                size="large"
                placeholder="请输入用户名"
                autocomplete="username"
                maxlength="64"
                clearable
                @keyup.enter="handleSubmit"
              />
            </el-form-item>

            <el-form-item label="密码">
              <el-input
                v-model="password"
                size="large"
                type="password"
                :placeholder="registering ? '请输入8—128位密码' : '请输入密码'"
                :autocomplete="registering ? 'new-password' : 'current-password'"
                maxlength="128"
                show-password
                @keyup.enter="handleSubmit"
              />
            </el-form-item>

            <el-form-item v-if="registering" label="确认密码">
              <el-input v-model="confirmPassword" size="large" type="password" maxlength="128"
                autocomplete="new-password" placeholder="请再次输入密码" show-password @keyup.enter="handleSubmit" />
            </el-form-item>
            <el-button class="login-submit" type="primary" size="large" :loading="busy" @click="handleSubmit">
              {{ registering ? '注册账号' : '登录并进入工作区' }} <span aria-hidden="true">→</span>
            </el-button>
          </el-form>

          <div class="login-notice">
            <span class="notice-dot"></span>
            <span>{{ registering ? '已有账号？' : '还没有学生账号？' }}
              <el-button link type="primary" :disabled="busy" @click="toggleMode">{{ registering ? '返回登录' : '立即注册' }}</el-button>
            </span>
          </div>
        </el-card>
        <div class="login-panel-footer">COURSE QA AGENT <span>·</span> LEARNING PORTAL</div>
      </div>
    </section>
  </main>
</template>
