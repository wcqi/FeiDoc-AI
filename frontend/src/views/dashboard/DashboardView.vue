<template>
  <div v-loading="loading" class="dashboard">
    <el-row :gutter="16" class="stat-row">
      <el-col :xs="24" :sm="12" :lg="6">
        <el-card shadow="never" class="stat-card">
          <div class="stat-label">知识库文档总数</div>
          <div class="stat-value">{{ stats.total_documents }}</div>
          <div class="stat-sub">
            已完成 {{ stats.completed_documents }} · 处理中 {{ stats.processing_documents }} · 失败
            {{ stats.failed_documents }}
          </div>
        </el-card>
      </el-col>
      <el-col :xs="24" :sm="12" :lg="6">
        <el-card shadow="never" class="stat-card">
          <div class="stat-label">活跃部门数</div>
          <div class="stat-value">{{ stats.total_departments }}</div>
          <div class="stat-sub">用于 Qdrant allowed_depts 检索前过滤</div>
        </el-card>
      </el-col>
      <el-col :xs="24" :sm="12" :lg="6">
        <el-card shadow="never" class="stat-card">
          <div class="stat-label">启用用户数</div>
          <div class="stat-value">{{ stats.total_users }}</div>
          <div class="stat-sub">支持 Web JWT 与飞书 open_id 映射</div>
        </el-card>
      </el-col>
      <el-col :xs="24" :sm="12" :lg="6">
        <el-card shadow="never" class="stat-card">
          <div class="stat-label">累计问答次数</div>
          <div class="stat-value">{{ stats.total_qa_logs }}</div>
          <div class="stat-sub">
            Web 端 {{ stats.web_qa_count }} · 飞书机器人 {{ stats.feishu_qa_count }}
          </div>
        </el-card>
      </el-col>
    </el-row>

    <div class="page-card">
      <div class="page-toolbar">
        <h2 class="section-title">最近问答审计记录</h2>
        <div class="toolbar-filters">
          <el-button type="primary" @click="router.push('/chat')">进入问答测试台</el-button>
          <el-button @click="router.push('/documents')">管理文档权限</el-button>
        </div>
      </div>

      <el-table :data="stats.recent_qa_logs" stripe empty-text="暂无问答记录">
        <el-table-column prop="source" label="渠道" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="row.source === 'feishu' ? 'primary' : 'info'">
              {{ row.source === 'feishu' ? '飞书' : 'Web' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="username" label="提问用户" width="130">
          <template #default="{ row }">{{ row.username || '未绑定用户' }}</template>
        </el-table-column>
        <el-table-column prop="question" label="问题内容" show-overflow-tooltip />
        <el-table-column prop="status" label="状态" width="110">
          <template #default="{ row }">
            <el-tag size="small" :type="statusTag(row.status)">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="latency_ms" label="耗时" width="100">
          <template #default="{ row }">{{ row.latency_ms }} ms</template>
        </el-table-column>
        <el-table-column prop="created_at" label="时间" width="180">
          <template #default="{ row }">{{ formatDate(row.created_at) }}</template>
        </el-table-column>
      </el-table>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { dashboardApi } from '@/api'
import type { DashboardStats } from '@/types'

const router = useRouter()
const loading = ref(false)
const stats = ref<DashboardStats>({
  total_documents: 0,
  completed_documents: 0,
  processing_documents: 0,
  failed_documents: 0,
  total_departments: 0,
  total_users: 0,
  total_qa_logs: 0,
  web_qa_count: 0,
  feishu_qa_count: 0,
  recent_qa_logs: [],
})

function statusTag(status: string) {
  if (status === 'success') return 'success'
  if (status === 'no_hit') return 'warning'
  return 'danger'
}

function formatDate(iso: string) {
  return new Date(iso).toLocaleString('zh-CN', { hour12: false })
}

async function fetchStats() {
  loading.value = true
  try {
    stats.value = await dashboardApi.stats()
  } finally {
    loading.value = false
  }
}

onMounted(fetchStats)
</script>

<style scoped>
.stat-row {
  margin-bottom: 16px;
}

.stat-card {
  margin-bottom: 12px;
  border-radius: 10px;
}

.stat-label {
  font-size: 13px;
  color: #6b7280;
}

.stat-value {
  font-size: 30px;
  font-weight: 700;
  margin: 8px 0 4px;
  color: #111827;
}

.stat-sub {
  font-size: 12px;
  color: #6b7280;
}

.section-title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
}
</style>
