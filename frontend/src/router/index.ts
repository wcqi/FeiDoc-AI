import { createRouter, createWebHistory } from 'vue-router'
import { useAuthStore } from '@/stores/auth'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/login',
      name: 'Login',
      component: () => import('@/views/login/LoginView.vue'),
      meta: { public: true, title: '登录' },
    },
    {
      path: '/',
      component: () => import('@/layouts/AdminLayout.vue'),
      redirect: '/dashboard',
      children: [
        {
          path: 'dashboard',
          name: 'Dashboard',
          component: () => import('@/views/dashboard/DashboardView.vue'),
          meta: { title: '概览仪表盘' },
        },
        {
          path: 'chat',
          name: 'Chat',
          component: () => import('@/views/chat/ChatPlaygroundView.vue'),
          meta: { title: '知识库问答台' },
        },
        {
          path: 'documents',
          name: 'Documents',
          component: () => import('@/views/documents/DocumentListView.vue'),
          meta: { title: '文档与权限管理' },
        },
        {
          path: 'departments',
          name: 'Departments',
          component: () => import('@/views/organization/DepartmentView.vue'),
          meta: { title: '部门组织架构', requireAdmin: true },
        },
        {
          path: 'users',
          name: 'Users',
          component: () => import('@/views/organization/UserView.vue'),
          meta: { title: '用户与飞书绑定', requireAdmin: true },
        },
        {
          path: 'qa-logs',
          name: 'QaLogs',
          component: () => import('@/views/logs/QaLogView.vue'),
          meta: { title: '问答审计日志' },
        },
      ],
    },
  ],
})

router.beforeEach(async (to) => {
  const auth = useAuthStore()
  if (!auth.initialized && auth.token) {
    await auth.fetchMe()
  }

  if (to.meta.public) {
    return auth.isAuthenticated ? '/dashboard' : true
  }

  if (!auth.isAuthenticated) {
    return { path: '/login', query: { redirect: to.fullPath } }
  }

  if (to.meta.requireAdmin && !auth.isAdmin) {
    return '/dashboard'
  }

  return true
})

export default router
