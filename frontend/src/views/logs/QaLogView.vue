<template>
  <div class="page-card">
    <div class="page-toolbar">
      <div class="toolbar-filters">
        <el-input
          v-model="filters.keyword"
          placeholder="搜索提问或回答内容"
          clearable
          style="width: 240px"
          @keyup.enter="loadLogs"
        />
        <el-select v-model="filters.source" placeholder="渠道" clearable style="width: 120px" @change="loadLogs">
          <el-option label="Web 管理台" value="web" />
          <el-option label="飞书机器人" value="feishu" />
        </el-select>
        <el-select v-model="filters.status" placeholder="状态" clearable style="width: 140px" @change="loadLogs">
          <el-option label="success" value="success" />
          <el-option label="no_hit" value="no_hit" />
          <el-option label="unauthorized" value="unauthorized" />
          <el-option label="error" value="error" />
        </el-select>
        <el-button @click="loadLogs">查询</el-button>
      </div>
    </div>

    <el-table v-loading="loading" :data="logs" stripe empty-text="暂无问答审计记录">
      <el-table-column prop="id" label="ID" width="70" />
      <el-table-column prop="source" label="渠道" width="90">
        <template #default="{ row }">
          <el-tag size="small" :type="row.source === 'feishu' ? 'primary' : 'info'">
            {{ row.source === 'feishu' ? '飞书' : 'Web' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="username" label="用户" width="120">
        <template #default="{ row }">{{ row.username || '未绑定' }}</template>
      </el-table-column>
      <el-table-column prop="question" label="问题" min-width="220" show-overflow-tooltip />
      <el-table-column label="检索过滤部门快照" width="160">
        <template #default="{ row }">
          <el-space wrap :size="4">
            <el-tag v-for="id in row.queried_dept_ids" :key="id" size="small" effect="plain">
              部门 #{{ id }}
            </el-tag>
            <span v-if="!row.queried_dept_ids.length" class="muted">[] (空)</span>
          </el-space>
        </template>
      </el-table-column>
      <el-table-column prop="status" label="状态" width="110">
        <template #default="{ row }">
          <el-tag size="small" :type="statusTag(row.status)">{{ row.status }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="latency_ms" label="耗时" width="95">
        <template #default="{ row }">{{ row.latency_ms }} ms</template>
      </el-table-column>
      <el-table-column prop="feedback" label="反馈" width="80">
        <template #default="{ row }">
          <span v-if="row.feedback === 1">👍</span>
          <span v-else-if="row.feedback === -1">👎</span>
          <span v-else class="muted">-</span>
        </template>
      </el-table-column>
      <el-table-column prop="created_at" label="时间" width="175">
        <template #default="{ row }">{{ formatDate(row.created_at) }}</template>
      </el-table-column>
      <el-table-column label="详情" width="80" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openDetail(row)">查看</el-button>
        </template>
      </el-table-column>
    </el-table>

    <div class="pagination-wrap">
      <el-pagination
        v-model:current-page="page"
        v-model:page-size="pageSize"
        :total="total"
        layout="total, prev, pager, next"
        @current-change="loadLogs"
      />
    </div>

    <el-drawer v-model="drawerVisible" title="问答审计与召回溯源详情" size="560px">
      <template v-if="activeLog">
        <el-descriptions :column="1" border size="small">
          <el-descriptions-item label="Trace ID">{{ activeLog.trace_id }}</el-descriptions-item>
          <el-descriptions-item label="渠道 / 状态">
            {{ activeLog.source }} / {{ activeLog.status }}
          </el-descriptions-item>
          <el-descriptions-item label="模型 / 耗时">
            {{ activeLog.model_name || '-' }} / {{ activeLog.latency_ms }} ms
          </el-descriptions-item>
          <el-descriptions-item label="预过滤部门 IDs">
            {{ JSON.stringify(activeLog.queried_dept_ids) }}
          </el-descriptions-item>
          <el-descriptions-item v-if="activeLog.feishu_message_id" label="飞书消息 ID">
            {{ activeLog.feishu_message_id }}
          </el-descriptions-item>
        </el-descriptions>

        <h4 class="detail-heading">用户提问</h4>
        <div class="detail-box">{{ activeLog.question }}</div>

        <h4 class="detail-heading">助手回复</h4>
        <div class="detail-box">{{ activeLog.answer || activeLog.error_message || '-' }}</div>

        <h4 class="detail-heading">召回分块明细（{{ activeLog.retrieved_chunks.length }}）</h4>
        <div v-if="!activeLog.retrieved_chunks.length" class="muted">本次未召回任何授权分块</div>
        <el-card
          v-for="(chunk, idx) in activeLog.retrieved_chunks"
          :key="chunk.chunk_id || idx"
          shadow="never"
          class="chunk-card"
        >
          <div class="chunk-meta">
            <strong>#{{ idx + 1 }} {{ chunk.title }}</strong>
            <span>得分: {{ chunk.score }} | allowed_depts: {{ JSON.stringify(chunk.allowed_depts) }}</span>
          </div>
          <p class="chunk-snippet">{{ chunk.snippet || '-' }}</p>
        </el-card>
      </template>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { qaApi } from '@/api'
import type { QALogItem } from '@/types'

const loading = ref(false)
const logs = ref<QALogItem[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(15)
const drawerVisible = ref(false)
const activeLog = ref<QALogItem | null>(null)

const filters = reactive({
  keyword: '',
  source: '',
  status: '',
})

function statusTag(status: string) {
  if (status === 'success') return 'success'
  if (status === 'no_hit') return 'warning'
  return 'danger'
}

function formatDate(iso: string) {
  return new Date(iso).toLocaleString('zh-CN', { hour12: false })
}

async function loadLogs() {
  loading.value = true
  try {
    const res = await qaApi.logs({
      page: page.value,
      page_size: pageSize.value,
      keyword: filters.keyword || undefined,
      source: filters.source || undefined,
      status: filters.status || undefined,
    })
    logs.value = res.items
    total.value = res.total
  } finally {
    loading.value = false
  }
}

function openDetail(row: QALogItem) {
  activeLog.value = row
  drawerVisible.value = true
}

onMounted(loadLogs)
</script>

<style scoped>
.pagination-wrap {
  margin-top: 16px;
  display: flex;
  justify-content: flex-end;
}

.muted {
  color: #9ca3af;
  font-size: 12px;
}

.detail-heading {
  margin: 16px 0 8px;
  font-size: 14px;
}

.detail-box {
  background: #f9fafb;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  padding: 12px;
  white-space: pre-wrap;
  font-size: 13px;
  line-height: 1.6;
}

.chunk-card {
  margin-bottom: 10px;
}

.chunk-meta {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
  color: #4b5563;
  margin-bottom: 6px;
}

.chunk-snippet {
  margin: 0;
  font-size: 13px;
  color: #1f2937;
  line-height: 1.5;
}
</style>
