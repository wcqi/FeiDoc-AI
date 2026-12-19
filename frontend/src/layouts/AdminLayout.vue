<template>
  <el-container class="admin-layout">
    <el-aside :width="collapsed ? '64px' : '232px'" class="sidebar">
      <div class="brand">
        <el-icon :size="22" color="#3b82f6"><Reading /></el-icon>
        <span v-show="!collapsed" class="brand-name">FeiDoc AI</span>
      </div>

      <el-menu
        :default-active="route.path"
        :collapse="collapsed"
        router
        background-color="#0f172a"
        text-color="#cbd5e1"
        active-text-color="#ffffff"
        class="sidebar-menu"
      >
        <el-menu-item index="/dashboard">
          <el-icon><Odometer /></el-icon>
          <template #title>概览仪表盘</template>
        </el-menu-item>
        <el-menu-item index="/chat">
          <el-icon><ChatDotRound /></el-icon>
          <template #title>知识库问答台</template>
        </el-menu-item>
        <el-menu-item index="/documents">
          <el-icon><Document /></el-icon>
          <template #title>文档与权限</template>
        </el-menu-item>
        <el-menu-item v-if="auth.isAdmin" index="/departments">
          <el-icon><OfficeBuilding /></el-icon>
          <template #title>部门组织架构</template>
        </el-menu-item>
        <el-menu-item v-if="auth.isAdmin" index="/users">
          <el-icon><User /></el-icon>
          <template #title>用户与飞书绑定</template>
        </el-menu-item>
        <el-menu-item index="/qa-logs">
          <el-icon><List /></el-icon>
          <template #title>问答审计日志</template>
        </el-menu-item>
      </el-menu>
    </el-aside>

    <el-container>
      <el-header class="topbar">
        <div class="topbar-left">
          <el-button text @click="collapsed = !collapsed" aria-label="切换侧边栏">
            <el-icon :size="18"><Fold v-if="!collapsed" /><Expand v-else /></el-icon>
          </el-button>
          <h1 class="page-title">{{ route.meta.title || 'FeiDoc AI' }}</h1>
        </div>

        <div class="topbar-right">
          <el-tag
            v-for="dept in auth.user?.departments || []"
            :key="dept.id"
            size="small"
            type="info"
            effect="plain"
          >
            {{ dept.name }}
          </el-tag>
          <el-tag size="small" :type="roleTagType">{{ roleLabel }}</el-tag>
          <span class="user-name">{{ auth.user?.full_name || auth.user?.username }}</span>
          <el-button type="danger" plain size="small" @click="handleLogout">退出</el-button>
        </div>
      </el-header>

      <el-main class="main-content">
        <router-view />
      </el-main>
    </el-container>
  </el-container>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const collapsed = ref(false)

const roleLabel = computed(() => {
  const map: Record<string, string> = {
    super_admin: '超级管理员',
    dept_admin: '部门管理员',
    member: '普通成员',
  }
  return map[auth.user?.role || 'member'] || '成员'
})

const roleTagType = computed(() => {
  if (auth.user?.role === 'super_admin') return 'danger'
  if (auth.user?.role === 'dept_admin') return 'warning'
  return 'success'
})

function handleLogout() {
  auth.logout()
  router.push('/login')
}
</script>

<style scoped>
.admin-layout {
  height: 100vh;
}

.sidebar {
  background-color: #0f172a;
  transition: width 0.2s ease;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.brand {
  height: 58px;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 0 20px;
  color: #f8fafc;
  font-size: 18px;
  font-weight: 700;
  border-bottom: 1px solid #1e293b;
}

.sidebar-menu {
  border-right: none;
  flex: 1;
}

.topbar {
  height: 58px;
  background: #ffffff;
  border-bottom: 1px solid #e5e7eb;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 20px;
}

.topbar-left,
.topbar-right {
  display: flex;
  align-items: center;
  gap: 10px;
}

.page-title {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
}

.user-name {
  font-size: 14px;
  font-weight: 500;
  color: #374151;
}

.main-content {
  padding: 20px;
  overflow-y: auto;
}
</style>
