import { createRouter, createWebHistory } from 'vue-router'
import { useAuthStore } from '../stores/auth'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/login',
      name: 'login',
      component: () => import('../views/LoginView.vue'),
      meta: { guestOnly: true },
    },
    {
      path: '/',
      name: 'student-chat',
      component: () => import('../views/StudentChatView.vue'),
      meta: { requiresStudent: true },
    },
    {
      path: '/admin',
      component: () => import('../views/AdminLayout.vue'),
      meta: { requiresAdmin: true },
      children: [
        {
          path: '',
          name: 'admin-home',
          component: () => import('../views/AdminDashboardView.vue'),
        },
        {
          path: 'documents',
          name: 'admin-documents',
          component: () => import('../views/AdminDocumentsView.vue'),
        },
        {
          path: 'documents/:documentId',
          name: 'admin-document-detail',
          component: () => import('../views/AdminDocumentDetailView.vue'),
          props: true,
        },
        {
          path: 'evaluations',
          name: 'admin-evaluations',
          component: () => import('../views/AdminEvaluationsView.vue'),
        },
        {
          path: 'bad-cases',
          name: 'admin-bad-cases',
          component: () => import('../views/AdminBadCasesView.vue'),
        },
        {
          path: 'users',
          name: 'admin-users',
          component: () => import('../views/AdminUsersView.vue'),
        },
        {
          path: 'traces',
          name: 'admin-traces',
          component: () => import('../views/AdminTracesView.vue'),
        },
        {
          path: 'traces/:traceId',
          name: 'admin-trace-detail',
          component: () => import('../views/AdminTraceDetailView.vue'),
          props: true,
        },
      ],
    },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})

router.beforeEach(async (to) => {
  const auth = useAuthStore()
  await auth.initialize()

  if (to.meta.requiresAdmin && !auth.isAdmin) {
    return auth.isStudent ? { name: 'student-chat' } : { name: 'login', query: to.query }
  }

  if (to.meta.requiresStudent && !auth.isStudent) {
    return auth.isAdmin ? { name: 'admin-home' } : { name: 'login', query: to.query }
  }

  if (to.meta.guestOnly && auth.isAuthenticated) {
    return auth.homePath
  }

  return true
})

export default router
